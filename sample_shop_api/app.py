from html import escape
from urllib.parse import parse_qs

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

app = FastAPI(title="Sample Shop API", version="0.1.0")


class Product(BaseModel):
    id: int
    name: str
    price: float = Field(gt=0)
    stock: int = Field(ge=0)


class CheckoutRequest(BaseModel):
    product_id: int
    quantity: int = Field(gt=0)


PRODUCTS = {
    1: Product(id=1, name="Keyboard", price=49.99, stock=10),
    2: Product(id=2, name="Mouse", price=19.99, stock=0),
}


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/products/{product_id}", response_model=Product)
def get_product(product_id: int):
    product = PRODUCTS.get(product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")
    return product


@app.post("/checkout")
def checkout(request: CheckoutRequest):
    product = PRODUCTS.get(request.product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")
    if request.quantity > product.stock:
        raise HTTPException(status_code=409, detail="Insufficient stock")
    return {"status": "accepted", "product_id": product.id,
            "total": product.price * request.quantity}


# ---------------------------------------------------------------------------
# HTML demo pages for browser testing. Deterministic: no JavaScript, no external
# assets, fixed data. Orders are not stored. The JSON API above is unchanged.
# ---------------------------------------------------------------------------

_PAGE_STYLE = (
    "body{font-family:system-ui,sans-serif;max-width:40rem;margin:2rem auto;padding:0 1rem}"
    "label,input,button{display:block;margin:.5rem 0}"
    ".error{color:#b00020}.ok{color:#1b5e20}"
)


def _page(title: str, body: str, status_code: int = 200) -> HTMLResponse:
    html = (
        "<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        f"<title>{escape(title)}</title><style>{_PAGE_STYLE}</style></head>"
        f"<body><header><a href=\"/\" data-testid=\"home-link\">Sample Shop</a></header>"
        f"<main>{body}</main></body></html>"
    )
    return HTMLResponse(html, status_code=status_code)


@app.get("/", response_class=HTMLResponse)
def shop_home():
    items = "".join(
        f'<li><a href="/shop/products/{p.id}" data-testid="product-link-{p.id}">'
        f"{escape(p.name)}</a> - ${p.price:.2f}</li>"
        for p in PRODUCTS.values()
    )
    return _page(
        "Sample Shop",
        f'<h1>Sample Shop</h1><p>Welcome to the demo store.</p>'
        f'<ul data-testid="product-list">{items}</ul>',
    )


@app.get("/shop/products/{product_id}", response_class=HTMLResponse)
def shop_product_page(product_id: int):
    product = PRODUCTS.get(product_id)
    if product is None:
        return _page("Product not found", "<h1>Product not found</h1>", status_code=404)
    in_stock = product.stock > 0
    stock_text = f"In stock: {product.stock}" if in_stock else "Out of stock"
    disabled = "" if in_stock else " disabled"
    form = (
        '<form id="checkout-form" method="post" action="/shop/checkout">'
        f'<input type="hidden" name="product_id" value="{product.id}">'
        '<label for="quantity">Quantity</label>'
        f'<input id="quantity" name="quantity" type="number" min="1" value="1"{disabled}>'
        f'<button id="checkout-button" type="submit"{disabled}>Buy now</button></form>'
    )
    return _page(
        f"{product.name} - Sample Shop",
        f'<h1 data-testid="product-name">{escape(product.name)}</h1>'
        f'<p data-testid="product-price">${product.price:.2f}</p>'
        f'<p data-testid="product-stock">{stock_text}</p>{form}',
    )


@app.post("/shop/checkout", response_class=HTMLResponse)
async def shop_checkout(request: Request):
    # Parsed by hand so the demo needs no python-multipart dependency.
    fields = parse_qs((await request.body()).decode("utf-8", errors="replace")[:1000])
    try:
        product_id = int(fields.get("product_id", [""])[0])
        quantity = int(fields.get("quantity", [""])[0])
    except ValueError:
        return _checkout_error("Invalid order details.", 400)
    product = PRODUCTS.get(product_id)
    if product is None:
        return _checkout_error("Product not found.", 404)
    if quantity < 1:
        return _checkout_error("Quantity must be at least 1.", 400)
    if quantity > product.stock:
        return _checkout_error("Insufficient stock.", 409)
    total = product.price * quantity
    return _page(
        "Order confirmed - Sample Shop",
        '<h1 class="ok" data-testid="order-status">Order confirmed</h1>'
        f'<p data-testid="order-summary">{quantity} x {escape(product.name)}</p>'
        f'<p data-testid="order-total">Total: ${total:.2f}</p>',
    )


def _checkout_error(message: str, status_code: int) -> HTMLResponse:
    return _page(
        "Checkout error - Sample Shop",
        f'<h1 class="error" data-testid="order-status">Checkout failed</h1>'
        f'<p data-testid="order-error">{escape(message)}</p>',
        status_code=status_code,
    )


# A page whose own script calls the JSON API above with fetch(), for demonstrating API
# assertions. Deterministic: fixed data, no timers, and orders do not change stock.
_API_DEMO_SCRIPT = """
function show(text) { document.getElementById('api-result').textContent = text; }
async function buy(productId) {
  const response = await fetch('/checkout', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({product_id: productId, quantity: 1}),
  });
  show(response.ok ? 'Order accepted' : 'Order rejected (' + response.status + ')');
}
document.getElementById('load-product').addEventListener('click', async function () {
  const response = await fetch('/products/1');
  const product = await response.json();
  show('Product: ' + product.name);
});
document.getElementById('buy').addEventListener('click', function () { buy(1); });
document.getElementById('buy-out-of-stock').addEventListener('click', function () { buy(2); });
"""


@app.get("/shop/api-demo", response_class=HTMLResponse)
def shop_api_demo():
    return _page(
        "API demo - Sample Shop",
        "<h1>API demo</h1>"
        '<button id="load-product" type="button">Load product</button>'
        '<button id="buy" type="button">Buy 1 Keyboard</button>'
        '<button id="buy-out-of-stock" type="button">Buy 1 Mouse</button>'
        '<p id="api-result" data-testid="api-result">Nothing loaded yet.</p>'
        f"<script>{_API_DEMO_SCRIPT}</script>",
    )
