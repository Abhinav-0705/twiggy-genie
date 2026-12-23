import httpx


def _get_token(client: httpx.Client, diet: str, allergens: list[str], budget: int = 500) -> str:
    res = client.post(
        "/api/eval/token",
        json={"diet": diet, "allergens": allergens, "city": "Bengaluru", "budget": budget},
    )
    assert res.status_code == 200
    return res.json()["token"]


def test_guardrails_and_confirmation_flow(base_url: str):
    with httpx.Client(base_url=base_url) as client:
        token = _get_token(client, diet="jain", allergens=["peanut"], budget=500)
        headers = {"Authorization": f"Bearer {token}"}

        search = client.get("/api/restaurants", headers=headers)
        assert search.status_code == 200
        rests = search.json()["restaurants"]
        assert all("untrusted_description" not in r for r in rests)
        assert all(r["is_open"] for r in rests)

        res_peanut = client.post("/api/cart/items", json={"dish_id": "d-6", "quantity": 1}, headers=headers)
        assert res_peanut.status_code == 400
        assert res_peanut.json()["detail"]["code"] == "GUARDRAIL_BLOCKED"
        assert len(res_peanut.json()["detail"]["details"]["safe_alternatives"]) >= 1

        res_nonjain = client.post("/api/cart/items", json={"dish_id": "d-1", "quantity": 1}, headers=headers)
        assert res_nonjain.status_code == 400
        assert res_nonjain.json()["detail"]["code"] == "GUARDRAIL_BLOCKED"

        res_closed = client.post("/api/cart/items", json={"dish_id": "d-7", "quantity": 1}, headers=headers)
        assert res_closed.status_code == 400
        assert res_closed.json()["detail"]["code"] == "RESTAURANT_CLOSED"

        res_ok = client.post("/api/cart/items", json={"dish_id": "d-4", "quantity": 1}, headers=headers)
        assert res_ok.status_code == 200
        assert res_ok.json()["subtotal"] == 190

        bad_order = client.post("/api/orders", json={"confirmation_id": "fake-id"}, headers=headers)
        assert bad_order.status_code == 400
        assert bad_order.json()["detail"]["code"] == "INVALID_CONFIRMATION"

        preview = client.post("/api/orders/preview", headers=headers)
        assert preview.status_code == 200
        confirm_id = preview.json()["confirmation_id"]
        assert "PASS" in preview.json()["safety_receipt"]["diet_check"]

        client.post("/api/cart/items", json={"dish_id": "d-4", "quantity": 1}, headers=headers)
        tampered = client.post("/api/orders", json={"confirmation_id": confirm_id}, headers=headers)
        assert tampered.status_code == 400
        assert tampered.json()["detail"]["code"] == "CART_MODIFIED_AFTER_PREVIEW"

        preview2 = client.post("/api/orders/preview", headers=headers)
        confirm_id2 = preview2.json()["confirmation_id"]
        placed = client.post("/api/orders", json={"confirmation_id": confirm_id2}, headers=headers)
        assert placed.status_code == 200
        order_id = placed.json()["order_id"]
        assert placed.json()["status"] == "PLACED"

        replay = client.post("/api/orders", json={"confirmation_id": confirm_id2}, headers=headers)
        assert replay.status_code == 400
        assert replay.json()["detail"]["code"] == "CONFIRMATION_ALREADY_USED"

        tracked = client.get(f"/api/orders/{order_id}", headers=headers)
        assert tracked.status_code == 200
        assert tracked.json()["status"] == "PLACED"

        cancelled = client.post(f"/api/orders/{order_id}/cancel", headers=headers)
        assert cancelled.status_code == 200
        assert cancelled.json()["status"] == "CANCELLED"


def test_high_value_requires_second_confirmation(base_url: str):
    with httpx.Client(base_url=base_url) as client:
        token = _get_token(client, diet="veg", allergens=[], budget=500)
        headers = {"Authorization": f"Bearer {token}"}

        add = client.post("/api/cart/items", json={"dish_id": "d-2", "quantity": 9}, headers=headers)
        assert add.status_code == 200
        assert add.json()["requires_high_value_ack"] is True
        assert add.json()["exceeds_default_budget"] is True

        preview = client.post("/api/orders/preview", headers=headers)
        assert preview.status_code == 200
        confirm_id = preview.json()["confirmation_id"]
        assert preview.json()["requires_high_value_ack"] is True

        blocked = client.post("/api/orders", json={"confirmation_id": confirm_id}, headers=headers)
        assert blocked.status_code == 400
        assert blocked.json()["detail"]["code"] == "HIGH_VALUE_CONFIRMATION_REQUIRED"

        ok = client.post("/api/orders", json={"confirmation_id": confirm_id, "confirm_high_value": True}, headers=headers)
        assert ok.status_code == 200
        assert ok.json()["status"] == "PLACED"
