import tempfile
import threading
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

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


def test_process_order_logic_concurrent_orders_do_not_oversell(monkeypatch):
    """5 concurrent orders of 1 unit each against stock=3 must not let more
    than 3 succeed — regression test for the FOR UPDATE fix in issue 1.

    Needs a real shared file (not `sqlite:///:memory:`, which gives every
    connection its own isolated database) so the threads actually contend
    for the same rows, with a busy_timeout so a blocked writer waits for the
    lock instead of raising `database is locked`.
    """
    monkeypatch.setattr("app.tasks.settings.order_failure_rate", 0.0)

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        db_path = Path(tmpdir) / "concurrent.db"
        engine = create_engine(
            f"sqlite:///{db_path}", future=True, connect_args={"timeout": 30}
        )
        Base.metadata.create_all(engine)
        SessionLocal = sessionmaker(bind=engine, future=True)

        with SessionLocal() as setup_db:
            user = User(email="concurrent@example.com", hashed_password="x")
            product = Product(name="Widget", price=5.0, stock=3)
            setup_db.add_all([user, product])
            setup_db.commit()

            order_ids = []
            for _ in range(5):
                order = Order(user_id=user.id, total_amount=5.0)
                order.items.append(OrderItem(product_id=product.id, quantity=1, price_at_purchase=5.0))
                setup_db.add(order)
                setup_db.commit()
                order_ids.append(order.id)

            product_id = product.id

        results: list[str] = []
        errors: list[Exception] = []
        lock = threading.Lock()

        def _process(order_id: int) -> None:
            try:
                with SessionLocal() as db:
                    order = process_order_logic(db, order_id)
                    with lock:
                        results.append(order.status.value)
            except Exception as exc:  # pragma: no cover - surfaced via `errors`
                with lock:
                    errors.append(exc)

        threads = [threading.Thread(target=_process, args=(oid,)) for oid in order_ids]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert not errors, f"process_order_logic raised under concurrency: {errors}"

        with SessionLocal() as db:
            product = db.get(Product, product_id)
            assert product.stock >= 0
            completed = results.count("completed")
            assert completed <= 3
            assert product.stock == 3 - completed

        engine.dispose()
