import random

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.celery_app import celery_app
from app.config import settings
from app.models import Notification, Order, OrderStatus

sync_engine = create_engine(settings.sync_database_url, future=True)
SyncSessionLocal = sessionmaker(bind=sync_engine, expire_on_commit=False)


def process_order_logic(db: Session, order_id: int) -> Order:
    """Core order-fulfillment logic, kept separate from the Celery task
    so it can be unit-tested without a broker or worker process."""
    order = db.get(Order, order_id)
    if order is None:
        raise ValueError(f"Order {order_id} not found")

    order.status = OrderStatus.processing
    db.commit()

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
        for item in order.items:
            item.product.stock -= item.quantity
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
