"""Protected order management endpoint tests."""

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)
ADMIN_HEADERS = {"Authorization": "Bearer test-admin-token"}


def test_admin_order_endpoints_require_bearer_token():
    response = client.get("/admin/orders")

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_admin_can_list_and_update_orders():
    created = client.post(
        "/orders",
        json={
            "items": [{"product_id": 1, "quantity": 1}],
            "customer_name": "Alex",
        },
    )
    order_id = created.json()["order_id"]

    listed = client.get("/admin/orders", headers=ADMIN_HEADERS)
    assert listed.status_code == 200
    assert listed.json()["count"] == 1
    assert listed.json()["orders"][0]["customer_name"] == "Alex"

    updated = client.patch(
        f"/admin/orders/{order_id}/status",
        headers=ADMIN_HEADERS,
        json={"status": "processing"},
    )
    assert updated.status_code == 200
    assert updated.json()["status"] == "processing"


def test_admin_rejects_unknown_order():
    response = client.patch(
        "/admin/orders/CR-missing/status",
        headers=ADMIN_HEADERS,
        json={"status": "completed"},
    )

    assert response.status_code == 404


def test_admin_rejects_invalid_status():
    response = client.patch(
        "/admin/orders/CR-missing/status",
        headers=ADMIN_HEADERS,
        json={"status": "unknown"},
    )

    assert response.status_code == 422
