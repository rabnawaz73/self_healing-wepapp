"""Application route definitions."""

from __future__ import annotations

import html
import logging
import secrets
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field, field_validator, model_validator

from app import config
from app.store import (
    OrderNotFoundError,
    ProductNotFoundError,
    Store,
    StoreNotConfiguredError,
    StoreUnavailableError,
    get_store,
)

router = APIRouter()
logger = logging.getLogger(__name__)

HOME_PAGE = """<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>__SERVICE_NAME__</title>
    <style>
      :root {
        --ink: #10233a;
        --blue: #1769aa;
        --cyan: #21a6a1;
        --cream: #f4f7fb;
        --white: #ffffff;
      }
      * { box-sizing: border-box; }
      body {
        margin: 0;
        min-height: 100vh;
        font-family: Inter, "Segoe UI", sans-serif;
        color: var(--ink);
        background: linear-gradient(135deg, #eef4f8 0%, #f9fbfd 100%);
      }
      nav {
        display: flex;
        align-items: center;
        justify-content: space-between;
        padding: 20px max(24px, 7vw);
        background: rgba(255, 255, 255, 0.92);
        border-bottom: 1px solid #dde7ef;
      }
      .brand { font-size: 22px; font-weight: 800; letter-spacing: -0.5px; }
      .brand span { color: var(--cyan); }
      .status {
        display: inline-flex;
        align-items: center;
        gap: 8px;
        color: #39705e;
        background: #eaf7f2;
        border-radius: 999px;
        padding: 8px 12px;
        font-size: 13px;
        font-weight: 700;
      }
      .status.unavailable { color: #8b3d3d; background: #fff0ef; }
      main { max-width: 1200px; margin: 0 auto; padding: 64px 24px 80px; }
      .hero {
        display: grid;
        grid-template-columns: 1.3fr 0.7fr;
        gap: 24px;
        align-items: end;
        margin-bottom: 42px;
      }
      .eyebrow { color: var(--cyan); font-weight: 800; text-transform: uppercase; letter-spacing: 2px; }
      h1 { max-width: 700px; margin: 12px 0; font-size: clamp(44px, 7vw, 78px); line-height: 0.98; }
      .hero p { max-width: 560px; color: #5a6c7d; font-size: 18px; line-height: 1.7; }
      .release {
        justify-self: end;
        min-width: 220px;
        padding: 20px;
        border-radius: 16px;
        background: var(--ink);
        color: white;
        box-shadow: 0 18px 45px rgba(16, 35, 58, 0.18);
      }
      .release small { color: #aebdcb; }
      .release strong { display: block; margin-top: 8px; font-size: 24px; }
      .shop-layout { display: grid; grid-template-columns: minmax(0, 2fr) minmax(260px, 0.8fr); gap: 24px; align-items: start; }
      .products { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 20px; }
      .product-card, .cart {
        overflow: hidden;
        border: 1px solid #dde7ef;
        border-radius: 18px;
        background: var(--white);
        box-shadow: 0 12px 30px rgba(38, 65, 88, 0.08);
      }
      .product-image {
        display: grid;
        place-items: center;
        height: 150px;
        color: white;
        font-size: 42px;
        font-weight: 900;
        background: linear-gradient(135deg, var(--blue), var(--cyan));
      }
      .product-content { padding: 20px; }
      .category { color: var(--cyan); font-size: 12px; font-weight: 800; text-transform: uppercase; }
      .product-content h2 { min-height: 26px; margin: 8px 0; font-size: 18px; }
      .description { min-height: 42px; color: #5a6c7d; line-height: 1.5; }
      .price { font-size: 22px; font-weight: 800; }
      button {
        border: 0;
        border-radius: 10px;
        padding: 12px;
        color: white;
        background: var(--ink);
        cursor: pointer;
        font-weight: 800;
      }
      button:hover { background: var(--blue); }
      button:disabled { opacity: 0.55; cursor: wait; }
      .product-content button, #checkout { width: 100%; }
      .cart { padding: 20px; position: sticky; top: 20px; }
      .cart h2 { margin: 0 0 16px; }
      #cart-items { display: grid; gap: 12px; padding: 0; list-style: none; }
      .cart-line { display: flex; justify-content: space-between; gap: 12px; align-items: center; }
      .cart-line-name { font-weight: 700; }
      .quantity-controls { display: flex; align-items: center; gap: 8px; }
      .quantity-controls button { padding: 5px 10px; }
      .cart-total { display: flex; justify-content: space-between; border-top: 1px solid #dde7ef; padding: 16px 0; font-size: 18px; }
      label { display: block; margin: 14px 0 6px; font-weight: 700; }
      input {
        width: 100%;
        border: 1px solid #c8d5e0;
        border-radius: 8px;
        padding: 11px;
        font: inherit;
      }
      #notice {
        position: fixed;
        right: 24px;
        bottom: 24px;
        max-width: 360px;
        padding: 14px 18px;
        border-radius: 10px;
        color: white;
        background: var(--ink);
        opacity: 0;
        transform: translateY(12px);
        transition: 0.2s ease;
      }
      #notice.visible { opacity: 1; transform: translateY(0); }
      .empty { color: #5a6c7d; }
      @media (max-width: 850px) {
        .hero { grid-template-columns: 1fr; }
        .release { justify-self: start; }
        .shop-layout { grid-template-columns: 1fr; }
        .cart { position: static; }
      }
      @media (max-width: 560px) {
        .products { grid-template-columns: 1fr; }
      }
    </style>
  </head>
  <body>
    <nav>
      <div class="brand">Cloud<span>Rescue</span></div>
      <div class="status" id="health-status">Checking store...</div>
    </nav>
    <main>
      <section class="hero">
        <div>
          <div class="eyebrow">Deployment resilience</div>
          <h1>Built to recover.</h1>
          <p>Browse the catalog, build a cart, and place an order. Orders are stored for the team to manage.</p>
        </div>
        <aside class="release">
          <small>Active release</small>
          <strong>v__APP_VERSION__</strong>
          <small>__ENVIRONMENT__</small>
        </aside>
      </section>
      <section class="shop-layout" aria-label="Store">
        <section>
          <h2>Catalog</h2>
          <div class="products" id="products" aria-live="polite">
            <p class="empty">Loading products...</p>
          </div>
        </section>
        <aside class="cart" aria-label="Shopping cart">
          <h2>Your cart (<span id="cart-count">0</span>)</h2>
          <ul id="cart-items"><li class="empty">Your cart is empty.</li></ul>
          <div class="cart-total"><span>Total</span><strong id="cart-total">$0.00</strong></div>
          <label for="customer-name">Name for the order</label>
          <input id="customer-name" maxlength="100" value="Guest" autocomplete="name">
          <button type="button" id="checkout" disabled>Place order</button>
        </aside>
      </section>
    </main>
    <div id="notice" role="status" aria-live="polite"></div>
    <script>
      const cart = new Map();
      const productsById = new Map();
      const money = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
      const productsElement = document.getElementById("products");
      const cartItemsElement = document.getElementById("cart-items");
      const checkoutButton = document.getElementById("checkout");

      function showNotice(message) {
        const notice = document.getElementById("notice");
        notice.textContent = message;
        notice.classList.add("visible");
        setTimeout(() => notice.classList.remove("visible"), 3500);
      }

      function addText(parent, tag, className, value) {
        const element = document.createElement(tag);
        if (className) element.className = className;
        element.textContent = value;
        parent.appendChild(element);
        return element;
      }

      function renderProducts(products) {
        productsElement.replaceChildren();
        products.forEach((product) => {
          productsById.set(product.id, product);
          const card = document.createElement("article");
          card.className = "product-card";
          addText(card, "div", "product-image", product.category.slice(0, 2).toUpperCase());
          const content = document.createElement("div");
          content.className = "product-content";
          addText(content, "span", "category", product.category);
          addText(content, "h3", "", product.name);
          addText(content, "p", "description", product.description);
          addText(content, "p", "price", money.format(product.price));
          const button = addText(content, "button", "", "Add to cart");
          button.type = "button";
          button.addEventListener("click", () => changeQuantity(product.id, 1));
          card.appendChild(content);
          productsElement.appendChild(card);
        });
        if (products.length === 0) {
          addText(productsElement, "p", "empty", "No products are available.");
        }
      }

      function changeQuantity(productId, delta) {
        const nextQuantity = (cart.get(productId) || 0) + delta;
        if (nextQuantity <= 0) cart.delete(productId);
        else cart.set(productId, Math.min(nextQuantity, 100));
        renderCart();
      }

      function renderCart() {
        cartItemsElement.replaceChildren();
        let count = 0;
        let total = 0;
        if (cart.size === 0) {
          addText(cartItemsElement, "li", "empty", "Your cart is empty.");
        }
        cart.forEach((quantity, productId) => {
          const product = productsById.get(productId);
          if (!product) return;
          count += quantity;
          total += product.price * quantity;
          const line = document.createElement("li");
          line.className = "cart-line";
          const label = document.createElement("span");
          addText(label, "span", "cart-line-name", product.name);
          addText(label, "span", "empty", `${quantity} × ${money.format(product.price)}`);
          line.appendChild(label);
          const controls = document.createElement("span");
          controls.className = "quantity-controls";
          const remove = addText(controls, "button", "", "−");
          remove.type = "button";
          remove.setAttribute("aria-label", `Remove one ${product.name}`);
          remove.addEventListener("click", () => changeQuantity(productId, -1));
          addText(controls, "span", "", String(quantity));
          const add = addText(controls, "button", "", "+");
          add.type = "button";
          add.setAttribute("aria-label", `Add one ${product.name}`);
          add.addEventListener("click", () => changeQuantity(productId, 1));
          line.appendChild(controls);
          cartItemsElement.appendChild(line);
        });
        document.getElementById("cart-count").textContent = String(count);
        document.getElementById("cart-total").textContent = money.format(total);
        checkoutButton.disabled = cart.size === 0;
      }

      async function loadProducts() {
        try {
          const response = await fetch("/products");
          if (!response.ok) throw new Error("Catalog is unavailable");
          const data = await response.json();
          renderProducts(data.products);
        } catch (_error) {
          productsElement.replaceChildren();
          addText(productsElement, "p", "empty", "The catalog is temporarily unavailable.");
        }
      }

      async function checkHealth() {
        const badge = document.getElementById("health-status");
        try {
          const response = await fetch("/health");
          badge.textContent = response.ok ? "System healthy" : "Store unavailable";
          badge.classList.toggle("unavailable", !response.ok);
        } catch (_error) {
          badge.textContent = "Store unavailable";
          badge.classList.add("unavailable");
        }
      }

      checkoutButton.addEventListener("click", async () => {
        checkoutButton.disabled = true;
        checkoutButton.textContent = "Placing order...";
        try {
          const response = await fetch("/orders", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              customer_name: document.getElementById("customer-name").value,
              items: Array.from(cart, ([product_id, quantity]) => ({ product_id, quantity }))
            })
          });
          const result = await response.json();
          if (!response.ok) throw new Error(result.detail || "Order could not be placed");
          cart.clear();
          renderCart();
          showNotice(`Order ${result.order_id} placed successfully.`);
        } catch (_error) {
          showNotice("Order could not be placed. Please try again.");
        } finally {
          checkoutButton.textContent = "Place order";
          checkoutButton.disabled = cart.size === 0;
        }
      });

      loadProducts();
      checkHealth();
    </script>
  </body>
</html>"""


class OrderItemRequest(BaseModel):
    product_id: int = Field(..., gt=0)
    quantity: int = Field(default=1, ge=1, le=100)


class OrderRequest(BaseModel):
    items: list[OrderItemRequest] | None = Field(default=None, min_length=1, max_length=50)
    product_id: int | None = Field(default=None, gt=0)
    quantity: int = Field(default=1, ge=1, le=100)
    customer_name: str = Field(default="Guest", min_length=1, max_length=100)

    @field_validator("customer_name")
    @classmethod
    def clean_customer_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Customer name cannot be blank")
        return value

    @model_validator(mode="after")
    def validate_order_items(self) -> OrderRequest:
        if self.items is None and self.product_id is None:
            raise ValueError("At least one product is required")
        if self.items is not None and self.product_id is not None:
            raise ValueError("Use either items or product_id, not both")

        quantities: dict[int, int] = {}
        for item in self.normalized_items():
            quantities[item["product_id"]] = (
                quantities.get(item["product_id"], 0) + item["quantity"]
            )
        if any(quantity > 100 for quantity in quantities.values()):
            raise ValueError("Combined quantity for a product cannot exceed 100")
        return self

    def normalized_items(self) -> list[dict[str, int]]:
        if self.items is not None:
            return [item.model_dump() for item in self.items]
        if self.product_id is None:
            raise ValueError("At least one product is required")
        return [{"product_id": self.product_id, "quantity": self.quantity}]


class OrderStatusRequest(BaseModel):
    status: Literal["created", "processing", "shipped", "completed", "cancelled"]


def _service_unavailable() -> HTTPException:
    return HTTPException(status_code=503, detail="Store database is unavailable")


def require_admin(authorization: str | None = Header(default=None)) -> None:
    expected = config.ADMIN_API_TOKEN
    if not expected:
        raise HTTPException(status_code=503, detail="Order management is not configured")

    scheme, separator, token = (authorization or "").partition(" ")
    if (
        not separator
        or scheme.lower() != "bearer"
        or not token
        or not secrets.compare_digest(token, expected)
    ):
        raise HTTPException(
            status_code=401,
            detail="Valid bearer token required",
            headers={"WWW-Authenticate": "Bearer"},
        )


@router.get("/", response_class=HTMLResponse)
def home() -> str:
    return (
        HOME_PAGE.replace("__SERVICE_NAME__", html.escape(config.SERVICE_NAME))
        .replace("__APP_VERSION__", html.escape(config.APP_VERSION))
        .replace("__ENVIRONMENT__", html.escape(config.ENVIRONMENT))
    )


@router.get("/health/live")
def health_live() -> dict:
    return {
        "status": "alive",
        "version": config.APP_VERSION,
        "service": config.SERVICE_NAME,
    }


@router.get("/health")
@router.get("/health/ready")
def health_ready(store: Store = Depends(get_store)) -> dict:
    unhealthy = {
        "status": "unhealthy",
        "version": config.APP_VERSION,
        "service": config.SERVICE_NAME,
    }
    if config.FORCE_UNHEALTHY or not config.ADMIN_API_TOKEN:
        raise HTTPException(status_code=503, detail=unhealthy)

    try:
        store.check_health()
    except (StoreNotConfiguredError, StoreUnavailableError) as exc:
        logger.warning("Readiness check failed: %s", exc)
        raise HTTPException(status_code=503, detail=unhealthy) from exc

    return {
        "status": "healthy",
        "version": config.APP_VERSION,
        "service": config.SERVICE_NAME,
    }


@router.get("/version")
def version() -> dict:
    return {
        "version": config.APP_VERSION,
        "environment": config.ENVIRONMENT,
    }


@router.get("/products")
def products(store: Store = Depends(get_store)) -> dict:
    try:
        result = store.list_products()
    except (StoreNotConfiguredError, StoreUnavailableError) as exc:
        raise _service_unavailable() from exc
    return {"products": result, "count": len(result)}


@router.post("/orders")
def create_order(order: OrderRequest, store: Store = Depends(get_store)) -> dict:
    try:
        result = store.create_order(order.customer_name, order.normalized_items())
    except ProductNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (StoreNotConfiguredError, StoreUnavailableError) as exc:
        raise _service_unavailable() from exc
    if len(result["items"]) == 1:
        item = result["items"][0]
        result["product"] = {
            "id": item["product_id"],
            "name": item["name"],
            "category": item["category"],
            "price": item["unit_price"],
        }
        result["quantity"] = item["quantity"]
    return result


@router.get("/admin/orders", dependencies=[Depends(require_admin)])
def list_orders(
    limit: int = Query(default=50, ge=1, le=100),
    store: Store = Depends(get_store),
) -> dict:
    try:
        result = store.list_orders(limit)
    except (StoreNotConfiguredError, StoreUnavailableError) as exc:
        raise _service_unavailable() from exc
    return {"orders": result, "count": len(result)}


@router.patch(
    "/admin/orders/{order_id}/status",
    dependencies=[Depends(require_admin)],
)
def update_order_status(
    order_id: str,
    update: OrderStatusRequest,
    store: Store = Depends(get_store),
) -> dict:
    try:
        result = store.update_order_status(order_id, update.status)
    except OrderNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (StoreNotConfiguredError, StoreUnavailableError) as exc:
        raise _service_unavailable() from exc
    return result
