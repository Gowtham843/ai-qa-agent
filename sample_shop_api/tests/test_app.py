import pytest
from fastapi.testclient import TestClient

from sample_shop_api.app import app

client = TestClient(app)


def test_health_check():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_get_existing_product():
    response = client.get("/products/1")
    assert response.status_code == 200
    assert response.json()["name"] == "Keyboard"


def test_unknown_product_returns_404():
    assert client.get("/products/999").status_code == 404


def test_checkout_with_available_stock():
    response = client.post("/checkout", json={"product_id": 1, "quantity": 2})
    assert response.status_code == 200
    assert response.json()["total"] == 99.98


def test_checkout_rejects_insufficient_stock():
    response = client.post("/checkout", json={"product_id": 2, "quantity": 1})
    assert response.status_code == 409


def test_shop_home_page_lists_products():
    response = client.get("/")
    assert response.status_code == 200
    assert "<title>Sample Shop</title>" in response.text
    assert 'data-testid="product-link-1"' in response.text


def test_product_page_has_checkout_form():
    response = client.get("/shop/products/1")
    assert response.status_code == 200
    assert 'id="checkout-form"' in response.text
    assert "In stock: 10" in response.text


def test_out_of_stock_product_page_disables_checkout():
    response = client.get("/shop/products/2")
    assert "Out of stock" in response.text
    assert 'id="checkout-button" type="submit" disabled' in response.text


def test_unknown_product_page_returns_404():
    assert client.get("/shop/products/999").status_code == 404


@pytest.mark.parametrize(
    ("form", "status", "text"),
    [
        ({"product_id": "1", "quantity": "2"}, 200, "Total: $99.98"),
        ({"product_id": "2", "quantity": "1"}, 409, "Insufficient stock."),
        ({"product_id": "1", "quantity": "0"}, 400, "Quantity must be at least 1."),
        ({"product_id": "9", "quantity": "1"}, 404, "Product not found."),
        ({"product_id": "x", "quantity": "1"}, 400, "Invalid order details."),
    ],
)
def test_html_checkout(form, status, text):
    response = client.post("/shop/checkout", data=form)
    assert response.status_code == status
    assert text in response.text
