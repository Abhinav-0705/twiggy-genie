import secrets
from collections import defaultdict

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.database import get_db
from app.models import Dish, GroupOrder, GroupOrderItem, Restaurant, User
from app.services.guardrails import is_dish_safe, sanitize_text

router = APIRouter(prefix="/api/groups", tags=["groups"])


class CreateGroupRequest(BaseModel):
    restaurant_id: str | None = None


class AddGroupItemRequest(BaseModel):
    dish_id: str
    quantity: int = Field(default=1, ge=1, le=20)
    member_name: str | None = None


def _group_summary(db: Session, group: GroupOrder) -> dict:
    rows = db.query(GroupOrderItem).filter(GroupOrderItem.group_code == group.code).all()
    per_member: dict[str, dict] = defaultdict(lambda: {"items": [], "subtotal": 0})
    total = 0
    for r in rows:
        dish = db.query(Dish).filter(Dish.id == r.dish_id).first()
        if not dish:
            continue
        line = dish.price * r.quantity
        total += line
        per_member[r.member_name]["subtotal"] += line
        per_member[r.member_name]["items"].append(
            {"dish_id": dish.id, "name": sanitize_text(dish.name), "quantity": r.quantity, "line_total": line}
        )
    return {
        "code": group.code,
        "city": group.city,
        "restaurant_id": group.restaurant_id,
        "status": group.status,
        "total_amount": total,
        "members": dict(per_member),
    }


@router.post("")
def create_group(req: CreateGroupRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    code = secrets.token_urlsafe(4).upper()
    group = GroupOrder(code=code, host_user_id=user.id, restaurant_id=req.restaurant_id, city=user.city)
    db.add(group)
    db.commit()
    db.refresh(group)
    return _group_summary(db, group)


@router.get("/{code}")
def get_group(code: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    group = db.query(GroupOrder).filter(GroupOrder.code == code.upper()).first()
    if not group:
        raise HTTPException(status_code=404, detail="Group order not found")
    return _group_summary(db, group)


@router.post("/{code}/items")
def add_group_item(code: str, req: AddGroupItemRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    group = db.query(GroupOrder).filter(GroupOrder.code == code.upper()).first()
    if not group or group.status != "OPEN":
        raise HTTPException(status_code=404, detail="Open group order not found")

    dish = db.query(Dish).filter(Dish.id == req.dish_id).first()
    if not dish:
        raise HTTPException(status_code=404, detail="Dish not found")
    rest = db.query(Restaurant).filter(Restaurant.id == dish.restaurant_id).first()
    if not rest or not rest.is_open:
        raise HTTPException(status_code=400, detail="Restaurant is closed")

    safe, reason = is_dish_safe(user, dish)
    if not safe:
        raise HTTPException(status_code=400, detail=f"Blocked by your personal guardrail: {reason}")

    if group.restaurant_id and group.restaurant_id != rest.id:
        raise HTTPException(status_code=400, detail="Group order is locked to another restaurant")
    if not group.restaurant_id:
        group.restaurant_id = rest.id

    item = GroupOrderItem(
        group_code=group.code,
        user_id=user.id,
        member_name=req.member_name or user.name,
        dish_id=dish.id,
        quantity=req.quantity,
    )
    db.add(item)
    db.commit()
    return _group_summary(db, group)

