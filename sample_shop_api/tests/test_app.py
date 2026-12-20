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
