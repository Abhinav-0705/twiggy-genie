from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.auth import router as auth_router
from app.config import settings
from app.database import Base, engine
from app.mcp_server import build_mcp_asgi_app, mcp as mcp_server
from app.routes.chat import router as chat_router
from app.routes.commerce import router as commerce_router
from app.routes.groups import router as groups_router
from app.seed import seed_starter


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    seed_starter()
    async with mcp_server.session_manager.run():
        yield


app = FastAPI(title="Twiggy Genie API", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_url, "http://localhost:3000"],
    allow_origin_regex=r"https://.*\.vercel\.app",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router)
app.include_router(commerce_router)
app.include_router(chat_router)
app.include_router(groups_router)
app.mount("/mcp", build_mcp_asgi_app())


@app.get("/health")
def health():
    return {"status": "ok", "service": "twiggy-genie"}

