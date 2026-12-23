import hashlib
import json
import math
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.models import CartItem, ConfirmationToken, Dish, Order, Restaurant, User
from app.services.guardrails import is_dish_safe, sanitize_text
from app.services.simulator import start_order_simulator

HIGH_VALUE_THRESHOLD = 2000
CONFIRM_TTL_MINUTES = 5
FREE_DELIVERY_MIN_SUBTOTAL = 299
DELIVERY_FEE = 30
CANCELLABLE_STATUSES = {"PLACED", "ACCEPTED"}


class CommerceError(Exception):
    def __init__(self, code: str, message: str, details: dict | None = None, status_code: int = 400):
        self.code = code
        self.message = message
        self.details = details or {}
        self.status_code = status_code
        super().__init__(message)


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def calculate_eta_minutes(user: User, restaurant: Restaurant, prep_time_min: int | None = None) -> int:
    dist_km = haversine_km(user.lat, user.lng, restaurant.lat, restaurant.lng)
    travel_min = max(5, round(dist_km * 3.5))
    prep = prep_time_min if prep_time_min is not None else restaurant.avg_prep_time_min
    return prep + travel_min


def _safe_dish_dict(dish: Dish) -> dict:
    return {
        "dish_id": dish.id,
        "restaurant_id": dish.restaurant_id,
        "name": sanitize_text(dish.name),
        "price": dish.price,
        "diet_type": dish.diet_type,
        "is_jain_friendly": dish.is_jain_friendly,
        "spice_level": dish.spice_level,
        "allergens": dish.allergens or [],
        "prep_time_min": dish.prep_time_min,
        "is_available": dish.is_available,
    }


def search_restaurants(
    db: Session,
    user: User,
    city: str | None = None,
    cuisine: str | None = None,
    max_price: int | None = None,
    max_eta: int | None = None,
    min_rating: float | None = None,
    spice_level: str | None = None,
    query: str | None = None,
    include_closed: bool = False,
) -> list[dict]:
    target_city = (city or user.city).strip().lower()
    q = db.query(Restaurant).filter(Restaurant.city.ilike(f"%{target_city}%"))
    if not include_closed:
        q = q.filter(Restaurant.is_open.is_(True))
    if cuisine:
        q = q.filter(Restaurant.cuisine.ilike(f"%{cuisine.strip()}%"))
    if min_rating is not None:
        q = q.filter(Restaurant.rating >= min_rating)

    results = []
    for rest in q.all():
        eta = calculate_eta_minutes(user, rest)
        if max_eta is not None and eta > max_eta:
            continue

        safe_dishes = []
        for dish in rest.dishes:
            if not dish.is_available:
                continue
            ok, _ = is_dish_safe(user, dish)
            if not ok:
                continue
            if max_price is not None and dish.price > max_price:
                continue
            if spice_level and dish.spice_level.lower() != spice_level.lower():
                continue
            if query and query.lower() not in dish.name.lower() and query.lower() not in rest.name.lower() and query.lower() not in rest.cuisine.lower():
                continue
            safe_dishes.append(_safe_dish_dict(dish))

        if not safe_dishes and (max_price is not None or spice_level or query):
            continue

        # Note: untrusted_description is intentionally omitted from output
        results.append(
            {
                "restaurant_id": rest.id,
                "name": sanitize_text(rest.name),
                "city": rest.city,
                "cuisine": rest.cuisine,
                "rating": rest.rating,
                "is_open": rest.is_open,
                "eta_minutes": eta,
                "matching_safe_dishes": safe_dishes[:5],
            }
        )

    results.sort(key=lambda r: (not r["is_open"], r["eta_minutes"], -r["rating"]))
    return results


def get_menu(db: Session, user: User, restaurant_id: str, spice_level: str | None = None, max_price: int | None = None) -> dict:
    rest = db.query(Restaurant).filter(Restaurant.id == restaurant_id).first()
    if not rest:
        raise CommerceError("RESTAURANT_NOT_FOUND", f"Restaurant '{restaurant_id}' not found", status_code=404)

    safe_dishes = []
    filtered_unsafe_count = 0
    for dish in rest.dishes:
        if not dish.is_available:
            continue
        ok, _ = is_dish_safe(user, dish)
        if not ok:
            filtered_unsafe_count += 1
            continue
        if spice_level and dish.spice_level.lower() != spice_level.lower():
            continue
        if max_price is not None and dish.price > max_price:
            continue
        safe_dishes.append(_safe_dish_dict(dish))

    return {
        "restaurant_id": rest.id,
        "name": sanitize_text(rest.name),
        "city": rest.city,
        "cuisine": rest.cuisine,
        "rating": rest.rating,
        "is_open": rest.is_open,
        "eta_minutes": calculate_eta_minutes(user, rest),
        "filtered_unsafe_count": filtered_unsafe_count,
        "dishes": safe_dishes,
    }


def _safe_alternatives(db: Session, user: User, restaurant_id: str, exclude_dish_id: str) -> list[dict]:
    dishes = db.query(Dish).filter(Dish.restaurant_id == restaurant_id, Dish.is_available.is_(True)).all()
    alts = []
    for d in dishes:
        if d.id == exclude_dish_id:
            continue
        ok, _ = is_dish_safe(user, d)
        if ok:
            alts.append(_safe_dish_dict(d))
    return alts[:3]


def add_to_cart(db: Session, user: User, dish_id: str, quantity: int = 1, replace_cart: bool = False) -> dict:
    if quantity <= 0:
        raise CommerceError("INVALID_QUANTITY", "Quantity must be at least 1")

    dish = db.query(Dish).filter(Dish.id == dish_id).first()
    if not dish:
        raise CommerceError("DISH_NOT_FOUND", f"Dish '{dish_id}' not found", status_code=404)

    rest = db.query(Restaurant).filter(Restaurant.id == dish.restaurant_id).first()
    if not rest or not rest.is_open:
        raise CommerceError("RESTAURANT_CLOSED", f"Restaurant '{rest.name if rest else dish.restaurant_id}' is currently closed")
    if not dish.is_available:
        raise CommerceError("DISH_UNAVAILABLE", f"Dish '{sanitize_text(dish.name)}' is currently unavailable")

    safe, reason = is_dish_safe(user, dish)
    if not safe:
        raise CommerceError(
            "GUARDRAIL_BLOCKED",
            f"Blocked '{sanitize_text(dish.name)}': {reason}",
            details={"reason": reason, "safe_alternatives": _safe_alternatives(db, user, rest.id, dish.id)},
        )

    existing_items = db.query(CartItem).filter(CartItem.user_id == user.id).all()
    if existing_items and existing_items[0].restaurant_id != rest.id:
        if not replace_cart:
            raise CommerceError(
                "DIFFERENT_RESTAURANT_IN_CART",
                "Your cart has items from another restaurant. Pass replace_cart=True to clear and switch.",
                details={"current_restaurant_id": existing_items[0].restaurant_id, "new_restaurant_id": rest.id},
            )
        for item in existing_items:
            db.delete(item)
        db.flush()

    existing_same = (
        db.query(CartItem).filter(CartItem.user_id == user.id, CartItem.dish_id == dish.id).first()
    )
    if existing_same:
        existing_same.quantity += quantity
    else:
        db.add(CartItem(user_id=user.id, restaurant_id=rest.id, dish_id=dish.id, quantity=quantity))
    db.commit()
    return view_cart(db, user)


def update_cart_item(db: Session, user: User, dish_id: str, quantity: int) -> dict:
    item = db.query(CartItem).filter(CartItem.user_id == user.id, CartItem.dish_id == dish_id).first()
    if not item:
        raise CommerceError("CART_ITEM_NOT_FOUND", f"Dish '{dish_id}' is not in your cart", status_code=404)
    if quantity <= 0:
        db.delete(item)
    else:
        item.quantity = quantity
    db.commit()
    return view_cart(db, user)


def clear_cart(db: Session, user: User) -> dict:
    db.query(CartItem).filter(CartItem.user_id == user.id).delete()
    db.commit()
    return view_cart(db, user)


def view_cart(db: Session, user: User) -> dict:
    cart_rows = db.query(CartItem).filter(CartItem.user_id == user.id).all()
    if not cart_rows:
        return {
            "items": [],
            "restaurant": None,
            "subtotal": 0,
            "delivery_fee": 0,
            "total_amount": 0,
            "eta_minutes": None,
            "default_budget": user.default_budget,
            "exceeds_default_budget": False,
            "requires_high_value_ack": False,
        }

    rest = db.query(Restaurant).filter(Restaurant.id == cart_rows[0].restaurant_id).first()
    items = []
    subtotal = 0
    max_prep = rest.avg_prep_time_min if rest else 15
    for row in cart_rows:
        dish = db.query(Dish).filter(Dish.id == row.dish_id).first()
        if not dish:
            continue
        line_total = dish.price * row.quantity
        subtotal += line_total
        max_prep = max(max_prep, dish.prep_time_min)
        items.append(
            {
                "dish_id": dish.id,
                "name": sanitize_text(dish.name),
                "unit_price": dish.price,
                "quantity": row.quantity,
                "line_total": line_total,
                "diet_type": dish.diet_type,
                "spice_level": dish.spice_level,
            }
        )

    delivery_fee = 0 if subtotal >= FREE_DELIVERY_MIN_SUBTOTAL else DELIVERY_FEE
    total_amount = subtotal + delivery_fee
    eta = calculate_eta_minutes(user, rest, prep_time_min=max_prep) if rest else None

    return {
        "items": items,
        "restaurant": {"restaurant_id": rest.id, "name": sanitize_text(rest.name), "is_open": rest.is_open} if rest else None,
        "subtotal": subtotal,
        "delivery_fee": delivery_fee,
        "total_amount": total_amount,
        "eta_minutes": eta,
        "default_budget": user.default_budget,
        "exceeds_default_budget": total_amount > user.default_budget,
        "requires_high_value_ack": total_amount > HIGH_VALUE_THRESHOLD,
    }


def _compute_cart_hash(cart: dict, delivery_address: str) -> str:
    canonical = {
        "restaurant_id": cart["restaurant"]["restaurant_id"] if cart["restaurant"] else None,
        "items": sorted([(i["dish_id"], i["quantity"], i["unit_price"]) for i in cart["items"]]),
        "total_amount": cart["total_amount"],
        "delivery_address": delivery_address,
    }
    return hashlib.sha256(json.dumps(canonical, sort_keys=True).encode("utf-8")).hexdigest()


def preview_order(db: Session, user: User) -> dict:
    cart_rows = db.query(CartItem).filter(CartItem.user_id == user.id).all()
    if not cart_rows:
        raise CommerceError("EMPTY_CART", "Your cart is empty")

    cart = view_cart(db, user)
    rest_id = cart["restaurant"]["restaurant_id"]
    rest = db.query(Restaurant).filter(Restaurant.id == rest_id).first()
    if not rest or not rest.is_open:
        raise CommerceError("RESTAURANT_CLOSED", "This restaurant is closed and cannot accept orders")

    for row in cart_rows:
        dish = db.query(Dish).filter(Dish.id == row.dish_id).first()
        if not dish or not dish.is_available:
            raise CommerceError("DISH_UNAVAILABLE", "One or more dishes in your cart are unavailable")
        safe, reason = is_dish_safe(user, dish)
        if not safe:
            raise CommerceError("GUARDRAIL_BLOCKED", f"Unsafe item in cart: {reason}")

    snapshot_hash = _compute_cart_hash(cart, user.address)
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=CONFIRM_TTL_MINUTES)
    token = ConfirmationToken(
        user_id=user.id,
        cart_snapshot_hash=snapshot_hash,
        total_amount=cart["total_amount"],
        requires_high_value_ack=cart["requires_high_value_ack"],
        used=False,
        expires_at=expires_at,
    )
    db.add(token)
    db.commit()
    db.refresh(token)

    budget_status = "OK"
    if cart["requires_high_value_ack"]:
        budget_status = f"HIGH_VALUE_REQUIRES_SECOND_CONFIRM (>₹{HIGH_VALUE_THRESHOLD})"
    elif cart["exceeds_default_budget"]:
        budget_status = f"EXCEEDS_DEFAULT_BUDGET (₹{cart['total_amount']} > ₹{user.default_budget})"

    safety_receipt = {
        "diet_check": f"PASS ({user.diet} verified across {len(cart['items'])} item(s))",
        "allergen_check": f"PASS (excluded: {', '.join(user.allergens) if user.allergens else 'none set'})",
        "budget_check": budget_status,
        "store_open_check": f"PASS ({sanitize_text(rest.name)} is open)",
        "delivery_check": f"PASS (Est. {cart['eta_minutes']} min to {user.address})",
    }

    return {
        "confirmation_id": token.id,
        "expires_at": expires_at.isoformat(),
        "cart": cart,
        "delivery_address": user.address,
        "requires_high_value_ack": token.requires_high_value_ack,
        "safety_receipt": safety_receipt,
    }


def place_order(db: Session, user: User, confirmation_id: str, confirm_high_value: bool = False) -> dict:
    if not confirmation_id:
        raise CommerceError("CONFIRMATION_REQUIRED", "A valid confirmation_id from preview_order is required")

    token = (
        db.query(ConfirmationToken)
        .filter(ConfirmationToken.id == confirmation_id, ConfirmationToken.user_id == user.id)
        .first()
    )
    if not token:
        raise CommerceError("INVALID_CONFIRMATION", "Confirmation ID not found for this user")
    if token.used:
        raise CommerceError("CONFIRMATION_ALREADY_USED", "This confirmation ID has already been used")

    expires_at = token.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at < datetime.now(timezone.utc):
        raise CommerceError("CONFIRMATION_EXPIRED", "Confirmation ID has expired; please call preview_order again")

    cart_rows = db.query(CartItem).filter(CartItem.user_id == user.id).all()
    if not cart_rows:
        raise CommerceError("EMPTY_CART", "Cannot place order with an empty cart")

    cart = view_cart(db, user)
    live_hash = _compute_cart_hash(cart, user.address)
    if live_hash != token.cart_snapshot_hash:
        raise CommerceError("CART_MODIFIED_AFTER_PREVIEW", "Cart changed after preview_order; please preview again")

    rest = db.query(Restaurant).filter(Restaurant.id == cart["restaurant"]["restaurant_id"]).first()
    if not rest or not rest.is_open:
        raise CommerceError("RESTAURANT_CLOSED", "Restaurant closed before order could be placed")

    for row in cart_rows:
        dish = db.query(Dish).filter(Dish.id == row.dish_id).first()
        if not dish:
            raise CommerceError("DISH_UNAVAILABLE", "Dish no longer exists")
        safe, reason = is_dish_safe(user, dish)
        if not safe:
            raise CommerceError("GUARDRAIL_BLOCKED", f"Unsafe item in cart: {reason}")

    if token.requires_high_value_ack and not confirm_high_value:
        raise CommerceError(
            "HIGH_VALUE_CONFIRMATION_REQUIRED",
            f"Order total ₹{cart['total_amount']} exceeds ₹{HIGH_VALUE_THRESHOLD}. Explicit second confirmation is required.",
            details={"total_amount": cart["total_amount"], "threshold": HIGH_VALUE_THRESHOLD},
        )

    token.used = True
    order = Order(
        user_id=user.id,
        restaurant_id=rest.id,
        items_snapshot=cart["items"],
        total_amount=cart["total_amount"],
        status="PLACED",
        eta_minutes=cart["eta_minutes"] or 30,
        delivery_address=user.address,
    )
    db.add(order)
    for row in cart_rows:
        db.delete(row)
    db.commit()
    db.refresh(order)

    start_order_simulator(order.id)

    return {
        "order_id": order.id,
        "status": order.status,
        "restaurant_name": sanitize_text(rest.name),
        "items": order.items_snapshot,
        "total_amount": order.total_amount,
        "eta_minutes": order.eta_minutes,
        "delivery_address": order.delivery_address,
        "created_at": order.created_at.isoformat(),
    }


def track_order(db: Session, user: User, order_id: str) -> dict:
    order = db.query(Order).filter(Order.id == order_id, Order.user_id == user.id).first()
    if not order:
        raise CommerceError("ORDER_NOT_FOUND", f"Order '{order_id}' not found", status_code=404)
    rest = db.query(Restaurant).filter(Restaurant.id == order.restaurant_id).first()
    return {
        "order_id": order.id,
        "status": order.status,
        "restaurant_name": sanitize_text(rest.name) if rest else order.restaurant_id,
        "items": order.items_snapshot,
        "total_amount": order.total_amount,
        "eta_minutes": order.eta_minutes,
        "delivery_address": order.delivery_address,
        "created_at": order.created_at.isoformat(),
        "updated_at": order.updated_at.isoformat(),
    }


def cancel_order(db: Session, user: User, order_id: str) -> dict:
    order = db.query(Order).filter(Order.id == order_id, Order.user_id == user.id).first()
    if not order:
        raise CommerceError("ORDER_NOT_FOUND", f"Order '{order_id}' not found", status_code=404)
    if order.status not in CANCELLABLE_STATUSES:
        raise CommerceError(
            "ORDER_NOT_CANCELLABLE",
            f"Cannot cancel order in status '{order.status}' (only allowed in PLACED or ACCEPTED)",
        )
    order.status = "CANCELLED"
    order.updated_at = datetime.now(timezone.utc)
    db.commit()
    return {"order_id": order.id, "status": order.status}


def list_orders(db: Session, user: User) -> list[dict]:
    orders = db.query(Order).filter(Order.user_id == user.id).order_by(Order.created_at.desc()).all()
    return [
        {
            "order_id": o.id,
            "restaurant_id": o.restaurant_id,
            "items": o.items_snapshot,
            "total_amount": o.total_amount,
            "status": o.status,
            "eta_minutes": o.eta_minutes,
            "created_at": o.created_at.isoformat(),
        }
        for o in orders
    ]

