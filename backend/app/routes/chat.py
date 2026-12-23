import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.database import get_db
from app.models import User
from app.services import commerce
from app.services.agent import run_agent_stream
from app.services.commerce import CommerceError
from app.services.context_memory import get_time_and_weather_context, get_user_taste_memory

router = APIRouter(prefix="/api", tags=["chat"])


class ChatRequest(BaseModel):
    messages: list[dict[str, Any]]
    pending_confirmation_id: str | None = None


class ApproveOrderRequest(BaseModel):
    confirmation_id: str
    confirm_high_value: bool = False


@router.get("/context")
async def get_context(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    env = await get_time_and_weather_context(user)
    memory = get_user_taste_memory(db, user)
    return {"env": env, "taste_memory": memory}


@router.post("/chat")
async def chat(req: ChatRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    async def event_stream():
        async for event in run_agent_stream(db, user, req.messages, pending_confirmation_id=req.pending_confirmation_id):
            yield f"data: {json.dumps(event)}\n\n"

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@router.post("/chat/approve")
def approve_order(req: ApproveOrderRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Explicit UI approval endpoint — enforces human-in-the-loop before place_order."""
    try:
        return commerce.place_order(db, user, req.confirmation_id, confirm_high_value=req.confirm_high_value)
    except CommerceError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message, "details": exc.details},
        )

