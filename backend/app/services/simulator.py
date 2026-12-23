import asyncio
from collections import defaultdict
from datetime import datetime, timezone

from app.database import SessionLocal
from app.models import Order

ORDER_LIFECYCLE = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]

_subscribers: dict[str, list[asyncio.Queue]] = defaultdict(list)
_running_tasks: dict[str, asyncio.Task] = {}


def subscribe_order(order_id: str) -> asyncio.Queue:
    q: asyncio.Queue = asyncio.Queue()
    _subscribers[order_id].append(q)
    return q


def unsubscribe_order(order_id: str, q: asyncio.Queue) -> None:
    if order_id in _subscribers and q in _subscribers[order_id]:
        _subscribers[order_id].remove(q)


def _publish(order_id: str, payload: dict) -> None:
    for q in list(_subscribers.get(order_id, [])):
        q.put_nowait(payload)


async def _simulate_order(order_id: str, step_delay_sec: float = 8.0) -> None:
    try:
        for next_status in ORDER_LIFECYCLE[1:]:
            await asyncio.sleep(step_delay_sec)
            db = SessionLocal()
            try:
                order = db.query(Order).filter(Order.id == order_id).first()
                if not order or order.status == "CANCELLED":
                    return
                order.status = next_status
                order.updated_at = datetime.now(timezone.utc)
                db.commit()
                _publish(
                    order_id,
                    {
                        "order_id": order_id,
                        "status": next_status,
                        "eta_minutes": order.eta_minutes,
                        "updated_at": order.updated_at.isoformat(),
                    },
                )
            finally:
                db.close()
    except asyncio.CancelledError:
        return
    finally:
        _running_tasks.pop(order_id, None)


def start_order_simulator(order_id: str, step_delay_sec: float = 8.0) -> None:
    """Launch background lifecycle simulator if an event loop is active."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    if order_id not in _running_tasks:
        _running_tasks[order_id] = loop.create_task(_simulate_order(order_id, step_delay_sec))

