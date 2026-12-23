import httpx


def test_context_and_hitl_approval(base_url: str):
    with httpx.Client(base_url=base_url) as client:
        tok = client.post(
            "/api/eval/token",
            json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500},
        ).json()["token"]
        headers = {"Authorization": f"Bearer {tok}"}

        ctx = client.get("/api/context", headers=headers)
        assert ctx.status_code == 200
        assert "meal_slot" in ctx.json()["env"]

        # Add item, preview, then approve via HITL /api/chat/approve
        client.post("/api/cart/items", json={"dish_id": "d-1", "quantity": 1}, headers=headers)
        prev = client.post("/api/orders/preview", headers=headers).json()
        cid = prev["confirmation_id"]

        approved = client.post("/api/chat/approve", json={"confirmation_id": cid}, headers=headers)
        assert approved.status_code == 200
        assert approved.json()["status"] == "PLACED"

