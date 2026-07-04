async def test_list_products_empty(client):
    res = await client.get("/products")
    assert res.status_code == 200
    assert res.json() == []


async def test_create_product_requires_auth(client):
    res = await client.post("/products", json={"name": "Widget", "price": 9.99, "stock": 10})
    assert res.status_code == 401


async def test_create_and_list_product(auth_client):
    res = await auth_client.post("/products", json={"name": "Widget", "price": 9.99, "stock": 10})
    assert res.status_code == 201
    body = res.json()
    assert body["name"] == "Widget"
    assert body["stock"] == 10

    res = await auth_client.get("/products")
    assert len(res.json()) == 1
