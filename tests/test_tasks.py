from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import Order, OrderItem, OrderStatus, Product, User
from app.tasks import process_order_logic


def _make_session() -> Session:
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    return Session(engine)


def test_process_order_logic_completes_when_stock_available(monkeypatch):
    monkeypatch.setattr("app.tasks.settings.order_failure_rate", 0.0)
    with _make_session() as db:
        user = User(email="u@example.com", hashed_password="x")
        product = Product(name="Widget", price=5.0, stock=10)
        db.add_all([user, product])
        db.commit()

        order = Order(user_id=user.id, total_amount=10.0)
        order.items.append(OrderItem(product_id=product.id, quantity=2, price_at_purchase=5.0))
        db.add(order)
        db.commit()

        result = process_order_logic(db, order.id)

        assert result.status == OrderStatus.completed
        db.refresh(product)
        assert product.stock == 8


def test_process_order_logic_fails_on_insufficient_stock(monkeypatch):
    monkeypatch.setattr("app.tasks.settings.order_failure_rate", 0.0)
    with _make_session() as db:
        user = User(email="u2@example.com", hashed_password="x")
        product = Product(name="Widget", price=5.0, stock=1)
        db.add_all([user, product])
        db.commit()

        order = Order(user_id=user.id, total_amount=25.0)
        order.items.append(OrderItem(product_id=product.id, quantity=5, price_at_purchase=5.0))
        db.add(order)
        db.commit()

        result = process_order_logic(db, order.id)

        assert result.status == OrderStatus.failed
        db.refresh(product)
        assert product.stock == 1
