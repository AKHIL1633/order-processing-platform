# Order Processing Platform

A small e-commerce-style backend demonstrating an async REST API in front of
a queue-based worker: placing an order returns immediately, while a Celery
worker validates stock, simulates payment, updates the order status, and
writes a notification — all out of the request/response cycle.

## Architecture

```
                 ┌──────────────┐        ┌───────────────┐
  Browser  ───▶  │  FastAPI API │  ───▶  │ Redis (broker)│
 (static/index)  │   (async)    │        └───────┬───────┘
                 └──────┬───────┘                │
                        │                         ▼
                        │                 ┌───────────────┐
                        ▼                 │ Celery worker │
                 ┌──────────────┐         │ (sync)        │
                 │  PostgreSQL  │ ◀───────┤ process_order │
                 └──────────────┘         └───────────────┘
```

- **API** (`app/`, FastAPI + SQLAlchemy async engine/`asyncpg`) — auth,
  products, and order endpoints. Creating an order writes it as `pending`
  and enqueues a Celery task; it does not wait for processing.
- **Worker** (`app/tasks.py`, Celery + SQLAlchemy sync engine/`psycopg2`) —
  consumes `process_order` jobs from Redis, checks stock, simulates a
  payment (configurable failure rate), updates the order to
  `completed`/`failed`, and writes a `Notification` row.
- **Postgres** — orders/users/products. **Redis** — Celery broker/backend.
- A single static HTML/JS page (`app/static/index.html`) exercises the
  whole flow (register, login, add product, place order, poll status)
  without needing a frontend build toolchain.

## Running it

```bash
cp .env.example .env
docker compose up --build
```

Then open http://localhost:8000 for the demo UI, or http://localhost:8000/docs
for interactive API docs.

## Running tests

```bash
python -m venv .venv
.venv/Scripts/activate      # .venv/bin/activate on macOS/Linux
pip install -r requirements.txt
pytest -v
```

Tests run against a throwaway SQLite file and execute the Celery task
synchronously (`task_always_eager`), so no Postgres/Redis/broker is needed
to run the suite — this is also what CI does (`.github/workflows/ci.yml`).

Note: the SQLite file (`tests/test.db`) is shared by every test via a
session-scoped fixture in `conftest.py`, which drops/recreates tables around
each test rather than isolating them into separate databases. That means the
suite is **not** safe to run in parallel with `pytest-xdist` as-is — worker
processes would stomp on the same file. Running it sequentially (`pytest -v`,
no `-n`) is required unless the fixture is reworked to give each xdist worker
its own database file.

## API overview

| Method | Path                | Auth | Description |
|--------|---------------------|------|-------------|
| POST   | `/auth/register`    | –    | Create a user |
| POST   | `/auth/login`       | –    | Get a JWT (OAuth2 password flow) |
| GET    | `/products`         | –    | List products |
| POST   | `/products`         | yes  | Create a product |
| POST   | `/orders`           | yes  | Place an order (enqueues processing) |
| GET    | `/orders`           | yes  | List your orders |
| GET    | `/orders/{id}`      | yes  | Get one order (yours only) |
| GET    | `/notifications`    | yes  | List your notifications |

## Notable design choices

- The API uses an **async** SQLAlchemy engine (`asyncpg`); the worker uses a
  separate **sync** engine (`psycopg2`), since Celery workers are inherently
  synchronous. Both point at the same database.
- Order-processing logic (`process_order_logic`) is a plain function taking
  a DB session, kept separate from the `@celery_app.task` wrapper so it can
  be unit-tested directly without a broker or worker process
  (`tests/test_tasks.py`).
- After enqueueing a task, the order is re-fetched with
  `populate_existing=True` rather than trusting the in-memory object —
  a worker (in tests, running eagerly/synchronously) may have updated the
  row through a different session in the meantime, and SQLAlchemy's
  identity map won't overwrite already-loaded attributes on a plain
  re-`select()` otherwise.
- `OrderStatus` uses `native_enum=False` so the same models work against
  SQLite (tests) and Postgres (dev/prod) without migration differences.

## Possible extensions

- Alembic migrations instead of `create_all` on startup.
- WebSocket/SSE push for order status instead of polling.
- Role-based access control (e.g., only admins can create products).
- Swap the vanilla-JS page for a React frontend.
