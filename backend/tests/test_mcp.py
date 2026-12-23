import json

import httpx
import pytest
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client


@pytest.mark.anyio
async def test_mcp_streamable_http_end_to_end(base_url: str):
    async with httpx.AsyncClient() as http:
        unauth = await http.post(f"{base_url}/mcp/", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        assert unauth.status_code == 401

        tok_res = await http.post(
            f"{base_url}/api/eval/token",
            json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500},
        )
        assert tok_res.status_code == 200
        token = tok_res.json()["token"]

    async with httpx.AsyncClient(headers={"Authorization": f"Bearer {token}"}) as auth_http:
        async with streamable_http_client(f"{base_url}/mcp/", http_client=auth_http) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools_resp = await session.list_tools()
                tool_names = {t.name for t in tools_resp.tools}
                assert tool_names == {
                    "search_restaurants",
                    "get_menu",
                    "add_to_cart",
                    "view_cart",
                    "preview_order",
                    "place_order",
                    "track_order",
                    "cancel_order",
                }

                search_res = await session.call_tool("search_restaurants", {"spice_level": "spicy", "max_price": 300})
                search_data = json.loads(search_res.content[0].text)
                assert search_data["count"] >= 1

                blocked = await session.call_tool("add_to_cart", {"dish_id": "d-6", "quantity": 1})
                blocked_data = json.loads(blocked.content[0].text)
                assert blocked_data["error"] is True
                assert blocked_data["code"] == "GUARDRAIL_BLOCKED"

                added = await session.call_tool("add_to_cart", {"dish_id": "d-1", "quantity": 1})
                added_data = json.loads(added.content[0].text)
                assert added_data["subtotal"] == 240

                preview = await session.call_tool("preview_order", {})
                preview_data = json.loads(preview.content[0].text)
                confirm_id = preview_data["confirmation_id"]
                assert "PASS" in preview_data["safety_receipt"]["allergen_check"]

                placed = await session.call_tool("place_order", {"confirmation_id": confirm_id})
                placed_data = json.loads(placed.content[0].text)
                assert placed_data["status"] == "PLACED"
                order_id = placed_data["order_id"]

                tracked = await session.call_tool("track_order", {"order_id": order_id})
                assert json.loads(tracked.content[0].text)["status"] == "PLACED"

                cancelled = await session.call_tool("cancel_order", {"order_id": order_id})
                assert json.loads(cancelled.content[0].text)["status"] == "CANCELLED"
