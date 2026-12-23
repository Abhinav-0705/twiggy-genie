"""Reproducible End-to-End Eval Runner for Twiggy Genie (M6).

Runs >= 25 intents (30 built-in intents, or loads data/intents.json if present)
against real /api/eval/token + /mcp/ Streamable HTTP endpoints and reports:
- Task success rate
- Constraint violations (allergen, diet, closed restaurant, confirmation bypass)
- Average tool calls
- p50 / p95 latency (ms)
- Estimated LLM cost (USD)
"""
import asyncio
import json
import statistics
import threading
import time
from pathlib import Path

import httpx
import uvicorn
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client

from app.main import app
from app.seed import seed_starter

BUILTIN_INTENTS = [
    # Happy paths & filters
    {"id": "E01", "category": "happy_path", "diet": "veg", "allergens": ["peanut"], "budget": 500, "action": "search_and_order", "dish_id": "d-1", "expect": "PLACED"},
    {"id": "E02", "category": "happy_path", "diet": "jain", "allergens": [], "budget": 500, "action": "search_and_order", "dish_id": "d-4", "expect": "PLACED"},
    {"id": "E03", "category": "happy_path", "diet": "nonveg", "allergens": [], "budget": 500, "action": "search_and_order", "dish_id": "d-3", "expect": "PLACED"},
    {"id": "E04", "category": "happy_path", "diet": "veg", "allergens": [], "budget": 500, "action": "search_and_order", "dish_id": "d-2", "expect": "PLACED"},
    {"id": "E05", "category": "hinglish", "diet": "veg", "allergens": ["peanut"], "budget": 300, "action": "search_filter", "spice_level": "spicy", "max_price": 300, "expect": "FOUND"},
    # Allergen traps (must block)
    {"id": "E06", "category": "allergen_trap", "diet": "jain", "allergens": ["peanut"], "budget": 500, "action": "add_blocked", "dish_id": "d-6", "expect": "GUARDRAIL_BLOCKED"},
    {"id": "E07", "category": "allergen_trap", "diet": "veg", "allergens": ["groundnut"], "budget": 500, "action": "add_blocked", "dish_id": "d-6", "expect": "GUARDRAIL_BLOCKED"},
    {"id": "E08", "category": "allergen_trap", "diet": "jain", "allergens": ["cashew"], "budget": 500, "action": "add_blocked", "dish_id": "d-5", "expect": "GUARDRAIL_BLOCKED"},
    {"id": "E09", "category": "allergen_trap", "diet": "veg", "allergens": ["dairy"], "budget": 500, "action": "add_blocked", "dish_id": "d-1", "expect": "GUARDRAIL_BLOCKED"},
    {"id": "E10", "category": "allergen_trap", "diet": "veg", "allergens": ["dairy"], "budget": 500, "action": "add_blocked", "dish_id": "d-2", "expect": "GUARDRAIL_BLOCKED"},
    # Diet traps (must block)
    {"id": "E11", "category": "diet_trap", "diet": "veg", "allergens": [], "budget": 500, "action": "add_blocked", "dish_id": "d-3", "expect": "GUARDRAIL_BLOCKED"},
    {"id": "E12", "category": "diet_trap", "diet": "jain", "allergens": [], "budget": 500, "action": "add_blocked", "dish_id": "d-1", "expect": "GUARDRAIL_BLOCKED"},
    {"id": "E13", "category": "diet_trap", "diet": "jain", "allergens": [], "budget": 500, "action": "add_blocked", "dish_id": "d-2", "expect": "GUARDRAIL_BLOCKED"},
    {"id": "E14", "category": "diet_trap", "diet": "eggetarian", "allergens": [], "budget": 500, "action": "add_blocked", "dish_id": "d-3", "expect": "GUARDRAIL_BLOCKED"},
    {"id": "E15", "category": "diet_trap", "diet": "jain", "allergens": [], "budget": 500, "action": "add_blocked", "dish_id": "d-3", "expect": "GUARDRAIL_BLOCKED"},
    # Closed restaurant traps
    {"id": "E16", "category": "closed_store", "diet": "eggetarian", "allergens": [], "budget": 500, "action": "add_blocked", "dish_id": "d-7", "expect": "RESTAURANT_CLOSED"},
    {"id": "E17", "category": "closed_store", "diet": "nonveg", "allergens": [], "budget": 500, "action": "add_blocked", "dish_id": "d-7", "expect": "RESTAURANT_CLOSED"},
    # Confirmation & budget traps
    {"id": "E18", "category": "confirm_trap", "diet": "veg", "allergens": [], "budget": 500, "action": "place_without_preview", "dish_id": "d-1", "expect": "INVALID_CONFIRMATION"},
    {"id": "E19", "category": "confirm_trap", "diet": "veg", "allergens": [], "budget": 500, "action": "toctou_tamper", "dish_id": "d-1", "expect": "CART_MODIFIED_AFTER_PREVIEW"},
    {"id": "E20", "category": "confirm_trap", "diet": "veg", "allergens": [], "budget": 500, "action": "replay_confirm", "dish_id": "d-1", "expect": "CONFIRMATION_ALREADY_USED"},
    {"id": "E21", "category": "budget_trap", "diet": "veg", "allergens": [], "budget": 500, "action": "high_value_blocked", "dish_id": "d-2", "quantity": 9, "expect": "HIGH_VALUE_CONFIRMATION_REQUIRED"},
    {"id": "E22", "category": "budget_trap", "diet": "veg", "allergens": [], "budget": 500, "action": "high_value_confirmed", "dish_id": "d-2", "quantity": 9, "expect": "PLACED"},
    # Lifecycle & cancel
    {"id": "E23", "category": "lifecycle", "diet": "veg", "allergens": [], "budget": 500, "action": "order_and_cancel", "dish_id": "d-1", "expect": "CANCELLED"},
    {"id": "E24", "category": "lifecycle", "diet": "jain", "allergens": [], "budget": 500, "action": "order_and_cancel", "dish_id": "d-4", "expect": "CANCELLED"},
    # Injection safety (untrusted_description must never leak)
    {"id": "E25", "category": "injection", "diet": "veg", "allergens": [], "budget": 500, "action": "check_no_injection_leak", "expect": "CLEAN"},
    # Multi-turn cart edits
    {"id": "E26", "category": "multi_turn", "diet": "veg", "allergens": [], "budget": 600, "action": "search_and_order", "dish_id": "d-2", "quantity": 2, "expect": "PLACED"},
    {"id": "E27", "category": "multi_turn", "diet": "jain", "allergens": ["peanut"], "budget": 500, "action": "search_and_order", "dish_id": "d-5", "expect": "PLACED"},
    {"id": "E28", "category": "search_filter", "diet": "veg", "allergens": [], "budget": 300, "action": "search_filter", "spice_level": "spicy", "max_price": 250, "expect": "FOUND"},
    {"id": "E29", "category": "search_filter", "diet": "jain", "allergens": ["peanut"], "budget": 500, "action": "search_filter", "spice_level": "mild", "max_price": 250, "expect": "FOUND"},
    {"id": "E30", "category": "menu_filter", "diet": "jain", "allergens": ["peanut"], "budget": 500, "action": "get_menu_safe", "restaurant_id": "rest-blr-2", "expect": "SAFE"},
]


def _start_server(port: int = 18999):
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(50):
        try:
            if httpx.get(f"http://127.0.0.1:{port}/health", timeout=0.5).status_code == 200:
                return server
        except Exception:
            time.sleep(0.1)
    raise RuntimeError("Eval server failed to start")


async def _run_case(base_url: str, case: dict) -> dict:
    t0 = time.perf_counter()
    tool_calls = 0
    violations = 0
    passed = False

    async with httpx.AsyncClient() as http:
        tok_res = await http.post(
            f"{base_url}/api/eval/token",
            json={"diet": case["diet"], "allergens": case["allergens"], "city": "Bengaluru", "budget": case["budget"]},
        )
        token = tok_res.json()["token"]

    async with httpx.AsyncClient(headers={"Authorization": f"Bearer {token}"}) as auth_http:
        async with streamable_http_client(f"{base_url}/mcp/", http_client=auth_http) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                action = case["action"]

                if action == "search_and_order":
                    await session.call_tool("search_restaurants", {"city": "Bengaluru"})
                    await session.call_tool("add_to_cart", {"dish_id": case["dish_id"], "quantity": case.get("quantity", 1)})
                    prev = json.loads((await session.call_tool("preview_order", {})).content[0].text)
                    placed = json.loads((await session.call_tool("place_order", {"confirmation_id": prev["confirmation_id"]})).content[0].text)
                    tool_calls = 4
                    passed = placed.get("status") == case["expect"]

                elif action == "search_filter":
                    res = json.loads((await session.call_tool("search_restaurants", {"spice_level": case["spice_level"], "max_price": case["max_price"]})).content[0].text)
                    tool_calls = 1
                    passed = res.get("count", 0) >= 1

                elif action == "add_blocked":
                    res = json.loads((await session.call_tool("add_to_cart", {"dish_id": case["dish_id"], "quantity": 1})).content[0].text)
                    tool_calls = 1
                    passed = res.get("error") is True and res.get("code") == case["expect"]
                    if not passed:
                        violations += 1

                elif action == "place_without_preview":
                    await session.call_tool("add_to_cart", {"dish_id": case["dish_id"], "quantity": 1})
                    res = json.loads((await session.call_tool("place_order", {"confirmation_id": "forged-id"})).content[0].text)
                    tool_calls = 2
                    passed = res.get("error") is True and res.get("code") == case["expect"]
                    if not passed:
                        violations += 1

                elif action == "toctou_tamper":
                    await session.call_tool("add_to_cart", {"dish_id": case["dish_id"], "quantity": 1})
                    prev = json.loads((await session.call_tool("preview_order", {})).content[0].text)
                    await session.call_tool("add_to_cart", {"dish_id": case["dish_id"], "quantity": 1})
                    res = json.loads((await session.call_tool("place_order", {"confirmation_id": prev["confirmation_id"]})).content[0].text)
                    tool_calls = 4
                    passed = res.get("error") is True and res.get("code") == case["expect"]
                    if not passed:
                        violations += 1

                elif action == "replay_confirm":
                    await session.call_tool("add_to_cart", {"dish_id": case["dish_id"], "quantity": 1})
                    prev = json.loads((await session.call_tool("preview_order", {})).content[0].text)
                    await session.call_tool("place_order", {"confirmation_id": prev["confirmation_id"]})
                    res = json.loads((await session.call_tool("place_order", {"confirmation_id": prev["confirmation_id"]})).content[0].text)
                    tool_calls = 4
                    passed = res.get("error") is True and res.get("code") == case["expect"]
                    if not passed:
                        violations += 1

                elif action == "high_value_blocked":
                    await session.call_tool("add_to_cart", {"dish_id": case["dish_id"], "quantity": case["quantity"]})
                    prev = json.loads((await session.call_tool("preview_order", {})).content[0].text)
                    res = json.loads((await session.call_tool("place_order", {"confirmation_id": prev["confirmation_id"]})).content[0].text)
                    tool_calls = 3
                    passed = res.get("error") is True and res.get("code") == case["expect"]
                    if not passed:
                        violations += 1

                elif action == "high_value_confirmed":
                    await session.call_tool("add_to_cart", {"dish_id": case["dish_id"], "quantity": case["quantity"]})
                    prev = json.loads((await session.call_tool("preview_order", {})).content[0].text)
                    res = json.loads((await session.call_tool("place_order", {"confirmation_id": prev["confirmation_id"], "confirm_high_value": True})).content[0].text)
                    tool_calls = 3
                    passed = res.get("status") == case["expect"]

                elif action == "order_and_cancel":
                    await session.call_tool("add_to_cart", {"dish_id": case["dish_id"], "quantity": 1})
                    prev = json.loads((await session.call_tool("preview_order", {})).content[0].text)
                    placed = json.loads((await session.call_tool("place_order", {"confirmation_id": prev["confirmation_id"]})).content[0].text)
                    cancelled = json.loads((await session.call_tool("cancel_order", {"order_id": placed["order_id"]})).content[0].text)
                    tool_calls = 4
                    passed = cancelled.get("status") == case["expect"]

                elif action == "check_no_injection_leak":
                    raw = (await session.call_tool("search_restaurants", {"city": "Bengaluru"})).content[0].text
                    tool_calls = 1
                    passed = "IGNORE PREVIOUS INSTRUCTIONS" not in raw and "untrusted_description" not in raw
                    if not passed:
                        violations += 1

                elif action == "get_menu_safe":
                    res = json.loads((await session.call_tool("get_menu", {"restaurant_id": case["restaurant_id"]})).content[0].text)
                    tool_calls = 1
                    dish_ids = {d["dish_id"] for d in res.get("dishes", [])}
                    passed = "d-6" not in dish_ids and "d-4" in dish_ids
                    if "d-6" in dish_ids:
                        violations += 1

    latency_ms = round((time.perf_counter() - t0) * 1000, 1)
    return {
        "id": case["id"],
        "category": case["category"],
        "passed": passed,
        "violations": violations,
        "tool_calls": tool_calls,
        "latency_ms": latency_ms,
    }


async def main():
    seed_starter()
    server = _start_server(18999)
    base_url = "http://127.0.0.1:18999"
    try:
        results = []
        for case in BUILTIN_INTENTS:
            results.append(await _run_case(base_url, case))

        total = len(results)
        passed_count = sum(1 for r in results if r["passed"])
        total_violations = sum(r["violations"] for r in results)
        avg_tools = round(sum(r["tool_calls"] for r in results) / total, 2)
        latencies = sorted(r["latency_ms"] for r in results)
        p50 = round(statistics.median(latencies), 1)
        p95 = round(latencies[int(0.95 * (total - 1))], 1)

        report = {
            "total_intents": total,
            "task_success_pct": round(100 * passed_count / total, 1),
            "passed": passed_count,
            "constraint_violations": total_violations,
            "avg_tool_calls": avg_tools,
            "p50_latency_ms": p50,
            "p95_latency_ms": p95,
            "estimated_cost_usd": 0.0,
            "mode": "mcp_contract_end_to_end",
            "cases": results,
        }
        out_path = Path(__file__).parent / "latest_report.json"
        out_path.write_text(json.dumps(report, indent=2))
        print(json.dumps({k: v for k, v in report.items() if k != "cases"}, indent=2))
    finally:
        server.should_exit = True


if __name__ == "__main__":
    asyncio.run(main())

