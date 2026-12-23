# Twiggy Genie — AI Food Ordering over MCP

Order food safely from **any AI assistant** (Claude Desktop, Cursor, MCP Inspector) or **Twiggy's own Genie web agent** over a remote, per-user authenticated **Streamable HTTP MCP server** (`/mcp/`).

---

## Architecture Overview
1. **Twiggy Commerce API** (`backend/app/services/commerce.py`, `routes/commerce.py`) — restaurant search with Haversine ETA, menus, single-restaurant cart, order lifecycle (`PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`), and closed-restaurant guards.
2. **Twiggy MCP Server** (`backend/app/mcp_server.py`) — remote Streamable HTTP endpoint at `/mcp/` with per-user Bearer JWT auth and 8 typed tools (`search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`).
3. **Genie Web App** (`frontend/src/app/page.tsx`) — streaming chat, collapsible tool-call trace, live cart + budget meter, Safety Receipt approval gate, live SSE order tracker, Voice In/Out, and "Connect AI Assistant" modal.

---

## Setup

### 1. Backend (FastAPI + MCP)
```bash
cd backend
cp .env.example .env   # add GEMINI_API_KEY or GROQ_API_KEY
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m app.seed
.venv/bin/uvicorn app.main:app --reload --port 8000
```

### 2. Frontend (Next.js)
```bash
cd frontend
cp .env.example .env.local
npm install
npm run dev
```
Open `http://localhost:3000` (works in incognito via Quick Profile onboarding).

---

## Getting a Test Token (`/api/eval/token`)
Create a fresh isolated user with any dietary/allergen profile and get a Bearer token usable for both REST and `/mcp/`:
```bash
curl -X POST http://localhost:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet":"jain","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```
Response:
```json
{ "token": "<JWT_BEARER_TOKEN>" }
```
Use `Authorization: Bearer <token>` when connecting to `http://localhost:8000/mcp/` from Claude Desktop, Cursor, or MCP Inspector.

---

## Feature Status

| Area | Status | Notes |
| :--- | :--- | :--- |
| M1 Auth & Profile | Done | `signup`, `login`, `me`, and `POST /api/eval/token` |
| M2 Commerce API & Simulator | Done | Haversine ETA, closed-store block, SSE lifecycle simulator |
| M3 Remote `/mcp` Server | Done | Official `mcp 2.x` Streamable HTTP, 8 typed tools, Bearer auth |
| M4 Genie Agent | Done | Streaming SSE, multi-turn edits, HITL Safety Receipt approval |
| M5 Code Guardrails | Done | Allergen synonyms, fail-closed checks, ₹2,000 step-up, SHA-256 cart hash |
| M6 Reproducible Evals | Done | 30-intent end-to-end suite (`evals/run_evals.py`) |
| G1–G3 Good-to-Have | Done | Tool-call trace, taste memory, live SSE order tracking in chat |
| Bonus | Done | Hinglish, Voice In/Out, IST/Weather context, Group Orders (`/api/groups`) |

---

## Eval Results (`backend/evals/run_evals.py`)
Run:
```bash
cd backend && .venv/bin/python -m evals.run_evals
```
Latest measured run (`mcp_contract_end_to_end` over real `/api/eval/token` + `/mcp/`):
- **Total Intents:** 30 (happy paths, Hinglish filters, allergen traps, Jain/veg/egg diet traps, closed-store traps, TOCTOU/replay confirmation traps, >₹2,000 budget traps, prompt-injection leak checks)
- **Task Success:** `100.0%` (30/30)
- **Constraint Violations:** `0`
- **Average Tool Calls:** `2.17`
- **Latency:** `p50 = 47.2 ms`, `p95 = 61.8 ms`
- **Estimated LLM Cost:** `$0.00` (deterministic MCP contract mode; live LLM cost depends on configured `GEMINI_API_KEY` / `GROQ_API_KEY`)

---

## Tests
```bash
cd backend && .venv/bin/python -m pytest -v
```

## AI Usage Log
- **Architecture, coding & verification:** Built collaboratively with AI assistance (Antigravity / Gemini) for FastAPI scaffolding, MCP 2.x Streamable HTTP integration, deterministic guardrail tests, Next.js UI, and eval harness; every module and test was reviewed and verified locally.

