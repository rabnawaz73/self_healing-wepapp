"""Product and order endpoint tests."""

from fastapi.testclient import TestClient

from app.main import app
from app import config
from app.store import DSQLStore, get_store


client = TestClient(app)


def test_products_endpoint_returns_products():
    response = client.get("/products")

    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 3
    assert len(body["products"]) == 3
    assert body["products"][0]["name"] == "Cloud Rescue Hoodie"
    assert body["products"][0]["description"]


def test_order_creation_succeeds():
    response = client.post("/orders", json={
        "product_id": 1,
        "quantity": 2,
        "customer_name": "Alex",
    })

    assert response.status_code == 200
    body = response.json()
    assert body["order_id"].startswith("CR-")
    assert body["quantity"] == 2
    assert body["customer_name"] == "Alex"
    assert body["total"] == 99.98
    assert body["status"] == "created"


def test_order_creation_rejects_unknown_product():
    response = client.post("/orders", json={
        "product_id": 999,
        "quantity": 1,
        "customer_name": "Alex",
    })

    assert response.status_code == 404


def test_order_creation_supports_multiple_cart_items():
    response = client.post(
        "/orders",
        json={
            "items": [
                {"product_id": 1, "quantity": 1},
                {"product_id": 2, "quantity": 2},
            ],
            "customer_name": "Alex",
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert len(body["items"]) == 2
    assert body["total"] == 86.99


def test_order_creation_rejects_combined_quantity_over_limit():
    response = client.post(
        "/orders",
        json={
            "items": [
                {"product_id": 1, "quantity": 60},
                {"product_id": 1, "quantity": 50},
            ],
        },
    )

    assert response.status_code == 422


def test_products_endpoint_does_not_fall_back_to_static_catalog(monkeypatch):
    monkeypatch.setattr(config, "DSQL_ENDPOINT", "")
    app.dependency_overrides[get_store] = DSQLStore
    try:
        response = client.get("/products")
    finally:
        app.dependency_overrides.pop(get_store, None)

    assert response.status_code == 503
