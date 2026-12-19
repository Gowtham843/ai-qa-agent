from fastapi import FastAPI, HTTPException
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
