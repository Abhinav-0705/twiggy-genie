import asyncio
import json

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.database import get_db
from app.models import User
from app.services import commerce
from app.services.commerce import CommerceError
from app.services.simulator import subscribe_order, unsubscribe_order

router = APIRouter(prefix="/api", tags=["commerce"])


def _handle_err(exc: CommerceError):
    raise HTTPException(
        status_code=exc.status_code,
        detail={"code": exc.code, "message": exc.message, "details": exc.details},
    )


class AddToCartRequest(BaseModel):
    dish_id: str
    quantity: int = Field(default=1, ge=1, le=50)
    replace_cart: bool = False


class UpdateCartRequest(BaseModel):
    dish_id: str
    quantity: int = Field(ge=0, le=50)


class PlaceOrderRequest(BaseModel):
    confirmation_id: str
    confirm_high_value: bool = False


@router.get("/restaurants")
def search_restaurants(
    city: str | None = None,
    cuisine: str | None = None,
    max_price: int | None = Query(default=None, ge=1),
    max_eta: int | None = Query(default=None, ge=1),
    min_rating: float | None = Query(default=None, ge=0, le=5),
    spice_level: str | None = None,
    query: str | None = None,
    include_closed: bool = False,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return {
        "restaurants": commerce.search_restaurants(
            db, user, city=city, cuisine=cuisine, max_price=max_price,
            max_eta=max_eta, min_rating=min_rating, spice_level=spice_level,
            query=query, include_closed=include_closed,
        )
    }


@router.get("/restaurants/{restaurant_id}/menu")
def get_menu(
    restaurant_id: str,
    spice_level: str | None = None,
    max_price: int | None = Query(default=None, ge=1),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    try:
        return commerce.get_menu(db, user, restaurant_id, spice_level=spice_level, max_price=max_price)
    except CommerceError as exc:
        _handle_err(exc)


@router.get("/cart")
def view_cart(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return commerce.view_cart(db, user)


@router.post("/cart/items")
def add_to_cart(req: AddToCartRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    try:
        return commerce.add_to_cart(db, user, req.dish_id, req.quantity, replace_cart=req.replace_cart)
    except CommerceError as exc:
        _handle_err(exc)


@router.patch("/cart/items")
def update_cart_item(req: UpdateCartRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    try:
        return commerce.update_cart_item(db, user, req.dish_id, req.quantity)
    except CommerceError as exc:
        _handle_err(exc)


@router.delete("/cart")
def clear_cart(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return commerce.clear_cart(db, user)


@router.post("/orders/preview")
def preview_order(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    try:
        return commerce.preview_order(db, user)
    except CommerceError as exc:
        _handle_err(exc)


@router.post("/orders")
def place_order(req: PlaceOrderRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    try:
        return commerce.place_order(db, user, req.confirmation_id, confirm_high_value=req.confirm_high_value)
    except CommerceError as exc:
        _handle_err(exc)


@router.get("/orders")
def list_orders(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return {"orders": commerce.list_orders(db, user)}


@router.get("/orders/{order_id}")
def track_order(order_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    try:
        return commerce.track_order(db, user, order_id)
    except CommerceError as exc:
        _handle_err(exc)


@router.post("/orders/{order_id}/cancel")
def cancel_order(order_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    try:
        return commerce.cancel_order(db, user, order_id)
    except CommerceError as exc:
        _handle_err(exc)


@router.get("/orders/{order_id}/events")
async def order_events(order_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    try:
        initial = commerce.track_order(db, user, order_id)
    except CommerceError as exc:
        _handle_err(exc)

    async def event_stream():
        q = subscribe_order(order_id)
        try:
            yield f"data: {json.dumps(initial)}\n\n"
            while True:
                try:
                    update = await asyncio.wait_for(q.get(), timeout=20.0)
                    yield f"data: {json.dumps(update)}\n\n"
                    if update.get("status") in {"DELIVERED", "CANCELLED"}:
                        break
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
        finally:
            unsubscribe_order(order_id, q)

    return StreamingResponse(event_stream(), media_type="text/event-stream")

