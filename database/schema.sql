CREATE SCHEMA IF NOT EXISTS cloudrescue_private;

CREATE TABLE IF NOT EXISTS public.products (
    id INTEGER PRIMARY KEY,
    name VARCHAR(160) NOT NULL,
    description TEXT NOT NULL,
    category VARCHAR(80) NOT NULL,
    price DECIMAL(10, 2) NOT NULL CHECK (price > 0),
    image_url TEXT NOT NULL DEFAULT '',
    is_active BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE IF NOT EXISTS cloudrescue_private.orders (
    order_id VARCHAR(40) PRIMARY KEY,
    customer_name VARCHAR(100) NOT NULL,
    status VARCHAR(16) NOT NULL
        CHECK (status IN ('created', 'processing', 'shipped', 'completed', 'cancelled')),
    total DECIMAL(12, 2) NOT NULL CHECK (total >= 0),
    created_at TIMESTAMP NOT NULL
);

CREATE TABLE IF NOT EXISTS cloudrescue_private.order_items (
    item_id VARCHAR(40) PRIMARY KEY,
    order_id VARCHAR(40) NOT NULL,
    product_id INTEGER NOT NULL,
    product_name VARCHAR(160) NOT NULL,
    quantity INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND 100),
    unit_price DECIMAL(10, 2) NOT NULL CHECK (unit_price > 0),
    line_total DECIMAL(12, 2) NOT NULL CHECK (line_total > 0)
);

CREATE INDEX ASYNC IF NOT EXISTS idx_orders_created_at
    ON cloudrescue_private.orders (created_at);

CREATE INDEX ASYNC IF NOT EXISTS idx_order_items_order_id
    ON cloudrescue_private.order_items (order_id);
