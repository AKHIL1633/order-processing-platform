from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database import get_db
from app.deps import Pagination, get_current_user, pagination_params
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

    # Soft, non-locking check: fail fast on orders that can't possibly
    # succeed. The worker still does the authoritative locked check under
    # `FOR UPDATE` — stock may still change between this check and the
    # worker picking the job up, and that's fine, the worker is the source
    # of truth. This is just a fast-fail for the obviously-doomed case.
    for item in payload.items:
        product = products[item.product_id]
        if product.stock < item.quantity:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Insufficient stock for '{product.name}': have {product.stock}, need {item.quantity}",
            )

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

    # Eagerly load items for serialization (relationship was populated in-memory
    # during append but SQLAlchemy needs a fresh selectinload after commit to
    # avoid lazy access on an async session).
    result = await db.execute(
        select(Order).options(selectinload(Order.items)).where(Order.id == order.id)
    )
    order_with_items = result.scalar_one()

    # Enqueue AFTER commit so the worker never sees a missing row. The
    # response reflects the true API contract: the order is "pending" here
    # in both prod and tests — the worker (possibly eager, in tests) hasn't
    # necessarily run by the time this function returns.
    process_order.delay(order.id)

    return order_with_items


@router.get("/orders", response_model=list[OrderRead])
async def list_orders(
    pag: Pagination = Depends(pagination_params),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(Order)
        .options(selectinload(Order.items))
        .where(Order.user_id == current_user.id)
        .order_by(Order.id.desc())
        .limit(pag.page_size).offset(pag.offset)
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
    pag: Pagination = Depends(pagination_params),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(Notification)
        .where(Notification.user_id == current_user.id)
        .order_by(Notification.id.desc())
        .limit(pag.page_size).offset(pag.offset)
    )
    return result.scalars().all()
