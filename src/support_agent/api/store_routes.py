"""Read-only `/store` routes. No business logic here; all of it lives in `StoreService`."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from sqlalchemy.orm import Session

from support_agent.api.deps import get_db_session, require_admin
from support_agent.store.errors import OrderNotFound, ProductNotFound
from support_agent.store.schemas import OrderOut, ProductOut
from support_agent.store.service import MAX_PAGE_SIZE, ORDER_NUMBER_PATTERN, StoreService

router = APIRouter(prefix="/store", tags=["store"], dependencies=[Depends(require_admin)])

DbSession = Annotated[Session, Depends(get_db_session)]
# Reject malformed ids with 422 before they reach the database (matches the DB column limits).
Sku = Annotated[str, Path(min_length=1, max_length=64)]
OrderNumber = Annotated[str, Path(pattern=ORDER_NUMBER_PATTERN)]


@router.get("/products")
def list_products(
    db: DbSession,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[ProductOut]:
    return StoreService(db).list_products(limit=limit, offset=offset)


@router.get("/products/{sku}")
def get_product(sku: Sku, db: DbSession) -> ProductOut:
    try:
        return StoreService(db).get_product(sku)
    except ProductNotFound:
        raise HTTPException(status_code=404, detail="Product not found") from None


@router.get("/orders/{order_number}")
def get_order(order_number: OrderNumber, db: DbSession) -> OrderOut:
    try:
        return StoreService(db).get_order(order_number)
    except OrderNotFound:
        raise HTTPException(status_code=404, detail="Order not found") from None
