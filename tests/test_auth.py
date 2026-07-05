async def test_register_and_login(client):
    res = await client.post("/auth/register", json={"email": "a@example.com", "password": "password123"})
    assert res.status_code == 201
    assert res.json()["email"] == "a@example.com"

    res = await client.post("/auth/login", data={"username": "a@example.com", "password": "password123"})
    assert res.status_code == 200
    assert "access_token" in res.json()


async def test_duplicate_registration_rejected(client):
    await client.post("/auth/register", json={"email": "dupe@example.com", "password": "password123"})
    res = await client.post("/auth/register", json={"email": "dupe@example.com", "password": "password123"})
    assert res.status_code == 409


async def test_login_wrong_password_rejected(client):
    await client.post("/auth/register", json={"email": "b@example.com", "password": "password123"})
    res = await client.post("/auth/login", data={"username": "b@example.com", "password": "wrong"})
    assert res.status_code == 401


async def test_registration_email_case_insensitive_duplicate(client):
    await client.post("/auth/register", json={"email": "Alice@X.com", "password": "password123"})
    res = await client.post("/auth/register", json={"email": "alice@x.com", "password": "password123"})
    assert res.status_code == 409


async def test_login_email_case_insensitive(client):
    await client.post("/auth/register", json={"email": "alice@x.com", "password": "password123"})
    res = await client.post("/auth/login", data={"username": "ALICE@X.COM", "password": "password123"})
    assert res.status_code == 200
    assert "access_token" in res.json()
