"""Shared application fixtures."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app import config
from app.main import app
from app.store import OrderNotFoundError, ProductNotFoundError, get_store


class InMemoryStore:
    def __init__(self) -> None:
        self.products = [
            {
                "id": 1,
                "name": "Cloud Rescue Hoodie",
                "description": "A comfortable hoodie for on-call engineers and cloud builders.",
                "category": "Clothing",
                "price": 49.99,
                "image_url": "",
            },
            {
                "id": 2,
                "name": "Incident Response Mug",
                "description": "A ceramic mug for the next incident review or quiet deploy.",
                "category": "Accessories",
                "price": 18.5,
                "image_url": "",
            },
            {
                "id": 3,
                "name": "Monitoring Sticker Pack",
                "description": "A small set of monitoring-themed stickers for your laptop.",
                "category": "Accessories",
                "price": 9.99,
                "image_url": "",
            },
        ]
        self.orders: list[dict] = []

    def check_health(self) -> None:
        return None

    def list_products(self) -> list[dict]:
        return deepcopy(self.products)

    def create_order(self, customer_name: str, items: list[dict]) -> dict:
        product_map = {product["id"]: product for product in self.products}
        order_items = []
        total = 0.0
        for item in items:
            product = product_map.get(item["product_id"])
            if product is None:
                raise ProductNotFoundError("One or more products are unavailable")
            line_total = round(product["price"] * item["quantity"], 2)
            total += line_total
            order_items.append(
                {
                    "item_id": str(uuid4()),
                    "product_id": product["id"],
                    "name": product["name"],
                    "category": product["category"],
                    "quantity": item["quantity"],
                    "unit_price": product["price"],
                    "line_total": line_total,
                }
            )

        order = {
            "order_id": f"CR-{uuid4().hex[:12].upper()}",
            "customer_name": customer_name,
            "status": "created",
            "total": round(total, 2),
            "created_at": datetime.now(timezone.utc),
            "items": order_items,
        }
        self.orders.append(order)
        return deepcopy(order)

    def list_orders(self, limit: int) -> list[dict]:
        return deepcopy(list(reversed(self.orders[-limit:])))

    def update_order_status(self, order_id: str, status: str) -> dict:
        for order in self.orders:
            if order["order_id"] == order_id:
                order["status"] = status
                return deepcopy(order)
        raise OrderNotFoundError("Order not found")


@pytest.fixture(autouse=True)
def use_in_memory_store(monkeypatch):
    store = InMemoryStore()
    app.dependency_overrides[get_store] = lambda: store
    monkeypatch.setattr(config, "ADMIN_API_TOKEN", "test-admin-token")
    yield store
    app.dependency_overrides.pop(get_store, None)
