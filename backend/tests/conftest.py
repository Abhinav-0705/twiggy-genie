import threading
import time

import httpx
import pytest
import uvicorn

from app.main import app
from app.seed import seed_starter


@pytest.fixture(scope="session")
def base_url():
    seed_starter()
    port = 18923
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    url = f"http://127.0.0.1:{port}"
    for _ in range(50):
        try:
            r = httpx.get(f"{url}/health", timeout=0.5)
            if r.status_code == 200:
                break
        except Exception:
            time.sleep(0.1)
    else:
        raise RuntimeError("Test server failed to start")

    yield url
    server.should_exit = True

