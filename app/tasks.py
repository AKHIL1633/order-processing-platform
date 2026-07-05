import random

from sqlalchemy import create_engine, update
from sqlalchemy import select as sync_select
from sqlalchemy.orm import Session, sessionmaker

from app.celery_app import celery_app
from app.config import settings
from app.models import Notification, Order, OrderStatus, Product, utcnow

sync_engine = create_engine(settings.sync_database_url, future=True)
SyncSessionLocal = sessionmaker(bind=sync_engine, expire_on_commit=False)


def process_order_logic(db: Session, order_id: int) -> Order:
    """Core order-fulfillment logic, kept separate from the Celery task
    so it can be unit-tested without a broker or worker process."""
    order = db.get(Order, order_id)
    if order is None:
        raise ValueError(f"Order {order_id} not found")

    order.status = OrderStatus.processing
    order.processing_started_at = utcnow()
    db.commit()

    # Lock all product rows referenced by this order — prevents oversell
    # under concurrent load on Postgres. SQLite ignores FOR UPDATE silently
    # (single-writer anyway), so it's the atomic conditional UPDATE below
    # (gated on `stock >= quantity` at the moment it executes, not on a
    # value read earlier) that actually guarantees no oversell regardless
    # of backend — a plain read-check-then-write has a lost-update race
    # even under SQLite's single-writer model, since the check happens
    # before either writer takes the write lock.
    product_ids = [item.product_id for item in order.items]
    db.execute(
        sync_select(Product).where(Product.id.in_(product_ids)).with_for_update()
    ).scalars().all()
    # Refresh items so we see the locked stock values
    for item in order.items:
        db.refresh(item.product)

    for item in order.items:
        product = item.product
        if product.stock < item.quantity:
            order.status = OrderStatus.failed
            db.add(Notification(
                user_id=order.user_id,
                order_id=order.id,
                message=f"Order #{order.id} failed: insufficient stock for '{product.name}'",
            ))
            db.commit()
            return order

    payment_failed = random.random() < settings.order_failure_rate
    if payment_failed:
        order.status = OrderStatus.failed
        db.add(Notification(
            user_id=order.user_id,
            order_id=order.id,
            message=f"Order #{order.id} failed: payment declined",
        ))
    else:
        oversold = False
        for item in order.items:
            result = db.execute(
                update(Product)
                .where(Product.id == item.product_id, Product.stock >= item.quantity)
                .values(stock=Product.stock - item.quantity)
            )
            if result.rowcount == 0:
                # Stock was consumed by a concurrent order between our
                # check above and this UPDATE — treat it the same as an
                # insufficient-stock failure.
                oversold = True
                break

        if oversold:
            order.status = OrderStatus.failed
            db.add(Notification(
                user_id=order.user_id,
                order_id=order.id,
                message=f"Order #{order.id} failed: stock became unavailable while processing",
            ))
        else:
            order.status = OrderStatus.completed
            db.add(Notification(
                user_id=order.user_id,
                order_id=order.id,
                message=f"Order #{order.id} completed successfully",
            ))

    db.commit()
    db.refresh(order)
    return order


@celery_app.task(name="app.tasks.process_order", bind=True, max_retries=3)
def process_order(self, order_id: int) -> str:
    with SyncSessionLocal() as db:
        order = process_order_logic(db, order_id)
        return order.status.value


@celery_app.task(name="app.tasks.reap_stuck_orders")
def reap_stuck_orders() -> int:
    """Beat-scheduled: reset orders left in `processing` by a crashed worker
    (no exception ever reached the task's own retry handling) back to
    `pending` and re-enqueue them."""
    from datetime import timedelta

    cutoff = utcnow() - timedelta(minutes=5)
    with SyncSessionLocal() as db:
        stuck = db.execute(
            sync_select(Order).where(
                Order.status == OrderStatus.processing,
                Order.processing_started_at < cutoff,
            )
        ).scalars().all()
        for o in stuck:
            o.status = OrderStatus.pending
            o.processing_started_at = None
            process_order.delay(o.id)
        db.commit()
        return len(stuck)
