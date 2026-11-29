"""Aurora DSQL persistence for the product catalog and orders."""

from __future__ import annotations

import logging
import threading
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from functools import lru_cache
from typing import Any, Protocol

from app import config

logger = logging.getLogger(__name__)


class StoreNotConfiguredError(Exception):
    """Raised when the DSQL endpoint has not been configured."""


class StoreUnavailableError(Exception):
    """Raised when the DSQL store cannot complete an operation."""


class ProductNotFoundError(Exception):
    """Raised when an order references an unavailable product."""


class OrderNotFoundError(Exception):
    """Raised when an order does not exist."""


class Store(Protocol):
    def check_health(self) -> None: ...

    def list_products(self) -> list[dict[str, Any]]: ...

    def create_order(
        self, customer_name: str, items: list[dict[str, int]]
    ) -> dict[str, Any]: ...

    def list_orders(self, limit: int) -> list[dict[str, Any]]: ...

    def update_order_status(self, order_id: str, status: str) -> dict[str, Any]: ...


class DSQLStore:
    def __init__(self) -> None:
        self._pool: Any = None
        self._pool_lock = threading.Lock()

    def _get_pool(self) -> Any:
        if not config.DSQL_ENDPOINT:
            raise StoreNotConfiguredError("DSQL_ENDPOINT is not configured")

        if self._pool is None:
            with self._pool_lock:
                if self._pool is None:
                    import aurora_dsql_psycopg as dsql
                    import certifi

                    self._pool = dsql.create_pool(
                        "",
                        kwargs={
                            "host": config.DSQL_ENDPOINT,
                            "user": config.DSQL_USER,
                            "application_name": f"CloudRescue/{config.APP_VERSION}",
                            "sslmode": "verify-full",
                            "sslrootcert": certifi.where(),
                        },
                        min_size=1,
                        max_size=2,
                        max_lifetime=3300,
                        retry=True,
                        open=True,
                    )

        return self._pool

    @staticmethod
    def _run(operation: str, callback: Any) -> Any:
        try:
            return callback()
        except (
            StoreNotConfiguredError,
            ProductNotFoundError,
            OrderNotFoundError,
            StoreUnavailableError,
        ):
            raise
        except Exception as exc:
            logger.exception("Aurora DSQL operation failed: %s", operation)
            raise StoreUnavailableError("Aurora DSQL operation failed") from exc

    @staticmethod
    def _utc_iso(value: datetime) -> str:
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat()

    def check_health(self) -> None:
        def check() -> None:
            pool = self._get_pool()
            with pool.connection() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT COUNT(*) FROM public.products")
                    cur.fetchone()
                    cur.execute(
                        "SELECT COUNT(*) FROM cloudrescue_private.orders"
                    )
                    cur.fetchone()

        self._run("health check", check)

    def list_products(self) -> list[dict[str, Any]]:
        def query() -> list[dict[str, Any]]:
            pool = self._get_pool()
            with pool.connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        SELECT id, name, description, category, price, image_url
                        FROM public.products
                        WHERE is_active = TRUE
                        ORDER BY id
                        """
                    )
                    rows = cur.fetchall()

            return [
                {
                    "id": row[0],
                    "name": row[1],
                    "description": row[2],
                    "category": row[3],
                    "price": float(row[4]),
                    "image_url": row[5],
                }
                for row in rows
            ]

        return self._run("list products", query)

    def create_order(
        self, customer_name: str, items: list[dict[str, int]]
    ) -> dict[str, Any]:
        order_id = f"CR-{uuid.uuid4().hex[:12].upper()}"
        item_ids = [str(uuid.uuid4()) for _ in items]
        product_ids = list(dict.fromkeys(item["product_id"] for item in items))
        placeholders = ", ".join(["%s"] * len(product_ids))

        def insert(conn: Any) -> dict[str, Any]:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT id, name, category, price
                    FROM public.products
                    WHERE is_active = TRUE AND id IN ({placeholders})
                    """,
                    tuple(product_ids),
                )
                products = {
                    row[0]: {
                        "id": row[0],
                        "name": row[1],
                        "category": row[2],
                        "price": Decimal(str(row[3])),
                    }
                    for row in cur.fetchall()
                }

                if len(products) != len(product_ids):
                    raise ProductNotFoundError("One or more products are unavailable")

                order_items = []
                total = Decimal("0.00")
                for index, item in enumerate(items):
                    product = products[item["product_id"]]
                    unit_price = product["price"]
                    line_total = unit_price * item["quantity"]
                    total += line_total
                    order_items.append(
                        {
                            "item_id": item_ids[index],
                            "product_id": product["id"],
                            "name": product["name"],
                            "category": product["category"],
                            "quantity": item["quantity"],
                            "unit_price": float(unit_price),
                            "line_total": float(line_total),
                        }
                    )

                cur.execute(
                    """
                    INSERT INTO cloudrescue_private.orders
                        (order_id, customer_name, status, total, created_at)
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    (
                        order_id,
                        customer_name,
                        "created",
                        total,
                        datetime.now(timezone.utc).replace(tzinfo=None),
                    ),
                )

                for item in order_items:
                    cur.execute(
                        """
                        INSERT INTO cloudrescue_private.order_items
                            (item_id, order_id, product_id, product_name,
                             quantity, unit_price, line_total)
                        VALUES (%s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            item["item_id"],
                            order_id,
                            item["product_id"],
                            item["name"],
                            item["quantity"],
                            Decimal(str(item["unit_price"])),
                            Decimal(str(item["line_total"])),
                        ),
                    )

            return {
                "order_id": order_id,
                "customer_name": customer_name,
                "status": "created",
                "total": float(total),
                "items": order_items,
            }

        return self._run(
            "create order",
            lambda: self._get_pool().run_transaction(insert),
        )

    def list_orders(self, limit: int) -> list[dict[str, Any]]:
        def query() -> list[dict[str, Any]]:
            pool = self._get_pool()
            with pool.connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        SELECT order_id, customer_name, status, total, created_at
                        FROM cloudrescue_private.orders
                        ORDER BY created_at DESC
                        LIMIT %s
                        """,
                        (limit,),
                    )
                    rows = cur.fetchall()

                    order_ids = [row[0] for row in rows]
                    items_by_order: dict[str, list[dict[str, Any]]] = {
                        order_id: [] for order_id in order_ids
                    }
                    if order_ids:
                        placeholders = ", ".join(["%s"] * len(order_ids))
                        cur.execute(
                            f"""
                            SELECT order_id, product_id, product_name,
                                   quantity, unit_price, line_total
                            FROM cloudrescue_private.order_items
                            WHERE order_id IN ({placeholders})
                            ORDER BY order_id
                            """,
                            tuple(order_ids),
                        )
                        for item in cur.fetchall():
                            items_by_order[item[0]].append(
                                {
                                    "product_id": item[1],
                                    "name": item[2],
                                    "quantity": item[3],
                                    "unit_price": float(item[4]),
                                    "line_total": float(item[5]),
                                }
                            )

            return [
                {
                    "order_id": row[0],
                    "customer_name": row[1],
                    "status": row[2],
                    "total": float(row[3]),
                    "created_at": self._utc_iso(row[4]),
                    "items": items_by_order[row[0]],
                }
                for row in rows
            ]

        return self._run("list orders", query)

    def update_order_status(self, order_id: str, status: str) -> dict[str, Any]:
        def update(conn: Any) -> dict[str, Any]:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE cloudrescue_private.orders
                    SET status = %s
                    WHERE order_id = %s
                    """,
                    (status, order_id),
                )
                cur.execute(
                    """
                    SELECT order_id, customer_name, status, total, created_at
                    FROM cloudrescue_private.orders
                    WHERE order_id = %s
                    """,
                    (order_id,),
                )
                row = cur.fetchone()
                if row is None:
                    raise OrderNotFoundError("Order not found")

                return {
                    "order_id": row[0],
                    "customer_name": row[1],
                    "status": row[2],
                    "total": float(row[3]),
                    "created_at": self._utc_iso(row[4]),
                }

        return self._run(
            "update order status",
            lambda: self._get_pool().run_transaction(update),
        )


@lru_cache(maxsize=1)
def get_store() -> Store:
    return DSQLStore()
