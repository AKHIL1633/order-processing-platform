from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database import get_db
from app.deps import get_current_user
from app.models import Notification, Order, OrderItem, Product, User
from app.schemas import NotificationRead, OrderCreate, OrderRead
from app.tasks import process_order

router = APIRouter(tags=["orders"])


@router.post("/orders", response_model=OrderRead, status_code=status.HTTP_201_CREATED)
async def create_order(
    payload: OrderCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    product_ids = [item.product_id for item in payload.items]
    result = await db.execute(select(Product).where(Product.id.in_(product_ids)))
    products = {p.id: p for p in result.scalars().all()}

    missing = set(product_ids) - set(products.keys())
    if missing:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Unknown product ids: {sorted(missing)}")

    order = Order(user_id=current_user.id, total_amount=0.0)
    total = 0.0
    for item in payload.items:
        product = products[item.product_id]
        line_total = product.price * item.quantity
        total += line_total
        order.items.append(OrderItem(
            product_id=product.id,
            quantity=item.quantity,
            price_at_purchase=product.price,
        ))
    order.total_amount = total

    db.add(order)
    await db.commit()
    order_id = order.id

    # Enqueue for async processing. In production this runs on a separate
    # worker via the broker, so the order is still "pending" here. In tests
    # (task_always_eager=True) it runs synchronously through a *different*
    # DB session, so we must re-fetch rather than trust the in-memory object.
    process_order.delay(order_id)

    # populate_existing forces SQLAlchemy to overwrite this session's cached
    # copy of the order (it's already in the identity map from the insert
    # above) with whatever is now in the DB, since the worker may have
    # updated it through a different session in the meantime.
    result = await db.execute(
        select(Order)
        .options(selectinload(Order.items))
        .where(Order.id == order_id)
        .execution_options(populate_existing=True)
    )
    return result.scalar_one()


@router.get("/orders", response_model=list[OrderRead])
async def list_orders(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(Order)
        .options(selectinload(Order.items))
        .where(Order.user_id == current_user.id)
        .order_by(Order.id)
    )
    return result.scalars().all()


@router.get("/orders/{order_id}", response_model=OrderRead)
async def get_order(
    order_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(Order).options(selectinload(Order.items)).where(Order.id == order_id)
    )
    order = result.scalar_one_or_none()
    if order is None or order.user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")
    return order


@router.get("/notifications", response_model=list[NotificationRead])
async def list_notifications(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(Notification)
        .where(Notification.user_id == current_user.id)
        .order_by(Notification.id.desc())
    )
    return result.scalars().all()
