"""Aurora DSQL repository unit tests."""

from decimal import Decimal

import pytest

from app import config
from app.store import DSQLStore, ProductNotFoundError, StoreNotConfiguredError


class FakeCursor:
    def __init__(self, statements, catalog_rows):
        self.statements = statements
        self.catalog_rows = catalog_rows
        self.rows = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def execute(self, query, parameters=()):
        self.statements.append((query, parameters))
        if "SELECT id, name, category, price" in query:
            self.rows = self.catalog_rows
        else:
            self.rows = []

    def fetchall(self):
        return self.rows


class FakeConnection:
    def __init__(self, statements, catalog_rows):
        self.statements = statements
        self.catalog_rows = catalog_rows

    def cursor(self):
        return FakeCursor(self.statements, self.catalog_rows)


class FakePool:
    def __init__(self, catalog_rows=None):
        self.statements = []
        self.catalog_rows = (
            [(7, "Example item", "Accessories", Decimal("12.34"))]
            if catalog_rows is None
            else catalog_rows
        )

    def connection(self):
        return FakeConnectionContext(
            FakeConnection(self.statements, self.catalog_rows)
        )

    def run_transaction(self, callback):
        return callback(FakeConnection(self.statements, self.catalog_rows))


class FakeConnectionContext:
    def __init__(self, connection):
        self.connection = connection

    def __enter__(self):
        return self.connection

    def __exit__(self, exc_type, exc_value, traceback):
        return False


def test_dsql_store_requires_an_endpoint(monkeypatch):
    monkeypatch.setattr(config, "DSQL_ENDPOINT", "")

    with pytest.raises(StoreNotConfiguredError):
        DSQLStore().list_products()


def test_order_is_written_transactionally_with_database_prices(monkeypatch):
    monkeypatch.setattr(config, "DSQL_ENDPOINT", "cluster.dsql.us-east-1.on.aws")
    store = DSQLStore()
    pool = FakePool()
    store._pool = pool

    order = store.create_order("Alex", [{"product_id": 7, "quantity": 3}])

    assert order["total"] == 37.02
    assert order["items"][0]["unit_price"] == 12.34
    assert len(pool.statements) == 3
    assert "IN (%s)" in pool.statements[0][0]
    assert pool.statements[0][1] == (7,)
    assert pool.statements[1][1][0] == order["order_id"]
    assert pool.statements[2][1][1] == order["order_id"]


def test_order_rejects_products_missing_from_catalog(monkeypatch):
    monkeypatch.setattr(config, "DSQL_ENDPOINT", "cluster.dsql.us-east-1.on.aws")
    store = DSQLStore()

    store._pool = FakePool(catalog_rows=[])

    with pytest.raises(ProductNotFoundError):
        store.create_order("Alex", [{"product_id": 999, "quantity": 1}])
