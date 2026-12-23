from collections import Counter
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy.orm import Session

from app.models import Order, Restaurant, User

IST = timezone(timedelta(hours=5, minutes=30))


def get_user_taste_memory(db: Session, user: User) -> str:
    """Summarize past delivered/placed orders for G2 preference memory."""
    orders = (
        db.query(Order)
        .filter(Order.user_id == user.id, Order.status != "CANCELLED")
        .order_by(Order.created_at.desc())
        .limit(10)
        .all()
    )
    if not orders:
        return "No past orders yet."

    dish_counts: Counter[str] = Counter()
    rest_counts: Counter[str] = Counter()
    for o in orders:
        rest = db.query(Restaurant).filter(Restaurant.id == o.restaurant_id).first()
        r_name = rest.name if rest else o.restaurant_id
        rest_counts[r_name] += 1
        for item in o.items_snapshot:
            dish_counts[f"{item['name']} (from {r_name})"] += item.get("quantity", 1)

    top_dishes = ", ".join(f"{name} x{cnt}" for name, cnt in dish_counts.most_common(3))
    top_rest = rest_counts.most_common(1)[0][0]
    return f"Favorite restaurant: {top_rest}. Usual dishes: {top_dishes}."


async def get_time_and_weather_context(user: User) -> dict:
    """Return IST time-of-day mood + best-effort city weather (Open-Meteo, 1.5s timeout)."""
    now_ist = datetime.now(IST)
    hour = now_ist.hour
    if 5 <= hour < 11:
        meal_slot = "breakfast"
    elif 11 <= hour < 16:
        meal_slot = "lunch"
    elif 16 <= hour < 19:
        meal_slot = "evening snacks"
    elif 19 <= hour < 23:
        meal_slot = "dinner"
    else:
        meal_slot = "late-night cravings"

    weather_desc = "pleasant"
    temp_c = None
    try:
        url = (
            f"https://api.open-meteo.com/v1/forecast"
            f"?latitude={user.lat}&longitude={user.lng}&current=temperature_2m,precipitation"
        )
        async with httpx.AsyncClient(timeout=1.5) as client:
            res = await client.get(url)
            if res.status_code == 200:
                curr = res.json().get("current", {})
                temp_c = curr.get("temperature_2m")
                precip = curr.get("precipitation", 0) or 0
                if precip > 0.2:
                    weather_desc = "rainy"
                elif temp_c is not None and temp_c >= 33:
                    weather_desc = "hot"
                elif temp_c is not None and temp_c <= 18:
                    weather_desc = "cool"
    except Exception:
        pass

    return {
        "ist_time": now_ist.strftime("%I:%M %p IST"),
        "meal_slot": meal_slot,
        "weather": weather_desc,
        "temp_c": temp_c,
    }

