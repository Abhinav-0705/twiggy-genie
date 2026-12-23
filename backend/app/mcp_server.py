import json
from contextvars import ContextVar

from jose import JWTError, jwt
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.config import settings
from app.database import SessionLocal
from app.models import User
from app.services import commerce
from app.services.commerce import CommerceError

_current_user_id: ContextVar[str | None] = ContextVar("mcp_current_user_id", default=None)

mcp = MCPServer(
    name="Twiggy Genie MCP",
    instructions=(
        "Twiggy food delivery MCP server. Always search restaurants/menus first, "
        "respect user diet and allergen guardrails, call preview_order before place_order, "
        "and obtain explicit user confirmation before placing an order (and second confirmation above ₹2,000)."
    ),
)


def _decode_bearer_token(auth_header: str | None) -> str | None:
    if not auth_header or not auth_header.lower().startswith("bearer "):
        return None
    token = auth_header.split(" ", 1)[1].strip()
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
        return payload.get("sub")
    except JWTError:
        return None


def _resolve_user(ctx: Context | None, db) -> User:
    user_id = _current_user_id.get()
    if not user_id and ctx is not None:
        headers = ctx.headers or {}
        auth_val = headers.get("authorization") or headers.get("Authorization")
        user_id = _decode_bearer_token(auth_val)
    if not user_id:
        raise CommerceError("UNAUTHORIZED", "Missing or invalid Bearer token", status_code=401)
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise CommerceError("UNAUTHORIZED", "User not found", status_code=401)
    return user


def _err_payload(exc: CommerceError) -> dict:
    return {"error": True, "code": exc.code, "message": exc.message, "details": exc.details}


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def search_restaurants(
    city: str | None = None,
    cuisine: str | None = None,
    max_price: int | None = None,
    max_eta: int | None = None,
    min_rating: float | None = None,
    spice_level: str | None = None,
    query: str | None = None,
    ctx: Context | None = None,
) -> dict:
    """Search open restaurants and safe dishes matching the user's diet and allergen profile."""
    db = SessionLocal()
    try:
        user = _resolve_user(ctx, db)
        results = commerce.search_restaurants(
            db, user, city=city, cuisine=cuisine, max_price=max_price,
            max_eta=max_eta, min_rating=min_rating, spice_level=spice_level, query=query,
        )
        return {"restaurants": results, "count": len(results)}
    except CommerceError as exc:
        return _err_payload(exc)
    finally:
        db.close()


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def get_menu(
    restaurant_id: str,
    spice_level: str | None = None,
    max_price: int | None = None,
    ctx: Context | None = None,
) -> dict:
    """Get a restaurant's menu filtered safely for the user's diet and allergens."""
    db = SessionLocal()
    try:
        user = _resolve_user(ctx, db)
        return commerce.get_menu(db, user, restaurant_id, spice_level=spice_level, max_price=max_price)
    except CommerceError as exc:
        return _err_payload(exc)
    finally:
        db.close()


@mcp.tool()
def add_to_cart(
    dish_id: str,
    quantity: int = 1,
    replace_cart: bool = False,
    ctx: Context | None = None,
) -> dict:
    """Add a dish to the user's cart. Enforces diet, allergen, and open-restaurant guardrails in code."""
    db = SessionLocal()
    try:
        user = _resolve_user(ctx, db)
        return commerce.add_to_cart(db, user, dish_id, quantity=quantity, replace_cart=replace_cart)
    except CommerceError as exc:
        return _err_payload(exc)
    finally:
        db.close()


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def view_cart(ctx: Context | None = None) -> dict:
    """View the user's current cart, subtotal, delivery fee, ETA, and budget flags."""
    db = SessionLocal()
    try:
        user = _resolve_user(ctx, db)
        return commerce.view_cart(db, user)
    except CommerceError as exc:
        return _err_payload(exc)
    finally:
        db.close()


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def preview_order(ctx: Context | None = None) -> dict:
    """Preview the order, run all safety checks, and return a single-use confirmation_id + safety_receipt."""
    db = SessionLocal()
    try:
        user = _resolve_user(ctx, db)
        return commerce.preview_order(db, user)
    except CommerceError as exc:
        return _err_payload(exc)
    finally:
        db.close()


@mcp.tool(annotations=ToolAnnotations(destructiveHint=True))
def place_order(
    confirmation_id: str,
    confirm_high_value: bool = False,
    ctx: Context | None = None,
) -> dict:
    """Place the order using a valid, unexpired confirmation_id from preview_order."""
    db = SessionLocal()
    try:
        user = _resolve_user(ctx, db)
        return commerce.place_order(db, user, confirmation_id, confirm_high_value=confirm_high_value)
    except CommerceError as exc:
        return _err_payload(exc)
    finally:
        db.close()


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def track_order(order_id: str, ctx: Context | None = None) -> dict:
    """Track the current lifecycle status and ETA of an order belonging to the user."""
    db = SessionLocal()
    try:
        user = _resolve_user(ctx, db)
        return commerce.track_order(db, user, order_id)
    except CommerceError as exc:
        return _err_payload(exc)
    finally:
        db.close()


@mcp.tool(annotations=ToolAnnotations(destructiveHint=True))
def cancel_order(order_id: str, ctx: Context | None = None) -> dict:
    """Cancel an order if it is still in PLACED or ACCEPTED status."""
    db = SessionLocal()
    try:
        user = _resolve_user(ctx, db)
        return commerce.cancel_order(db, user, order_id)
    except CommerceError as exc:
        return _err_payload(exc)
    finally:
        db.close()


class MCPBearerAuthMiddleware:
    """Enforce per-user Bearer token authentication at the /mcp transport boundary."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = {k.decode("latin1").lower(): v.decode("latin1") for k, v in scope.get("headers", [])}
        user_id = _decode_bearer_token(headers.get("authorization"))
        if not user_id:
            resp = JSONResponse({"error": "Unauthorized: valid Bearer token required"}, status_code=401)
            await resp(scope, receive, send)
            return

        token = _current_user_id.set(user_id)
        try:
            await self.app(scope, receive, send)
        finally:
            _current_user_id.reset(token)


def build_mcp_asgi_app() -> ASGIApp:
    starlette_app = mcp.streamable_http_app(
        streamable_http_path="/",
        json_response=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    return MCPBearerAuthMiddleware(starlette_app)

