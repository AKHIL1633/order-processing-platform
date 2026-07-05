async def _create_product(client, name="Widget", price=10.0, stock=5):
    res = await client.post("/products", json={"name": name, "price": price, "stock": stock})
    return res.json()["id"]


async def test_create_order_completes_and_decrements_stock(auth_client):
    product_id = await _create_product(auth_client, stock=5)

    res = await auth_client.post("/orders", json={"items": [{"product_id": product_id, "quantity": 2}]})
    assert res.status_code == 201
    order = res.json()
    # The API always returns "pending" from the initial insert — this is the
    # true contract in both prod and tests (see app/routers/orders.py). In
    # eager mode the Celery task has already run by the time we poll below.
    assert order["status"] == "pending"

    res = await auth_client.get(f"/orders/{order['id']}")
    assert res.json()["status"] == "completed"
    assert res.json()["total_amount"] == 20.0

    products = (await auth_client.get("/products")).json()
    assert products[0]["stock"] == 3


async def test_create_order_fails_when_stock_insufficient(auth_client):
    # Since issue 11 added a soft stock check at the API layer, a request
    # that is *already* short on stock at submission time is now rejected
    # immediately with 400 rather than being accepted as "pending" and
    # failed later by the worker. (The worker's own insufficient-stock path
    # is still covered directly at the unit level in
    # tests/test_tasks.py::test_process_order_logic_fails_on_insufficient_stock,
    # since a sequential test can't otherwise create the race between the
    # API's soft check and the worker's locked check.)
    product_id = await _create_product(auth_client, stock=1)

    res = await auth_client.post("/orders", json={"items": [{"product_id": product_id, "quantity": 5}]})
    assert res.status_code == 400
    assert "Insufficient stock" in res.json()["detail"]

    products = (await auth_client.get("/products")).json()
    assert products[0]["stock"] == 1  # unchanged — no order was created


async def test_create_order_unknown_product_rejected(auth_client):
    res = await auth_client.post("/orders", json={"items": [{"product_id": 9999, "quantity": 1}]})
    assert res.status_code == 404


async def test_order_generates_notification(auth_client):
    product_id = await _create_product(auth_client, stock=5)
    await auth_client.post("/orders", json={"items": [{"product_id": product_id, "quantity": 1}]})

    res = await auth_client.get("/notifications")
    assert res.status_code == 200
    notifications = res.json()
    assert len(notifications) == 1
    assert "completed" in notifications[0]["message"]


async def test_orders_are_scoped_to_owner(client):
    await client.post("/auth/register", json={"email": "owner@example.com", "password": "password123"})
    owner_token = (await client.post(
        "/auth/login", data={"username": "owner@example.com", "password": "password123"}
    )).json()["access_token"]

    await client.post("/auth/register", json={"email": "other@example.com", "password": "password123"})
    other_token = (await client.post(
        "/auth/login", data={"username": "other@example.com", "password": "password123"}
    )).json()["access_token"]

    client.headers["Authorization"] = f"Bearer {owner_token}"
    product_id = await _create_product(client)
    order = (await client.post(
        "/orders", json={"items": [{"product_id": product_id, "quantity": 1}]}
    )).json()

    client.headers["Authorization"] = f"Bearer {other_token}"
    res = await client.get(f"/orders/{order['id']}")
    assert res.status_code == 404
