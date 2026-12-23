import httpx


def test_group_order_per_member_guardrails(base_url: str):
    with httpx.Client(base_url=base_url) as client:
        host_tok = client.post(
            "/api/eval/token",
            json={"diet": "jain", "allergens": [], "city": "Bengaluru", "budget": 500},
        ).json()["token"]
        friend_tok = client.post(
            "/api/eval/token",
            json={"diet": "jain", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500},
        ).json()["token"]

        group = client.post(
            "/api/groups",
            json={},
            headers={"Authorization": f"Bearer {host_tok}"},
        )
        assert group.status_code == 200
        code = group.json()["code"]

        # Host adds Jain Dal Tadka (d-4, ₹190)
        r1 = client.post(
            f"/api/groups/{code}/items",
            json={"dish_id": "d-4", "quantity": 1, "member_name": "Abhinav"},
            headers={"Authorization": f"Bearer {host_tok}"},
        )
        assert r1.status_code == 200
        assert r1.json()["total_amount"] == 190

        # Peanut-allergic friend is blocked from adding peanut chaat (d-6)
        r2 = client.post(
            f"/api/groups/{code}/items",
            json={"dish_id": "d-6", "quantity": 1, "member_name": "Priya"},
            headers={"Authorization": f"Bearer {friend_tok}"},
        )
        assert r2.status_code == 400
        assert "guardrail" in r2.json()["detail"].lower()

        # Friend adds safe Jain Paneer Tikka Masala (d-5, ₹280)
        r3 = client.post(
            f"/api/groups/{code}/items",
            json={"dish_id": "d-5", "quantity": 1, "member_name": "Priya"},
            headers={"Authorization": f"Bearer {friend_tok}"},
        )
        assert r3.status_code == 200
        assert r3.json()["total_amount"] == 470
        assert r3.json()["members"]["Abhinav"]["subtotal"] == 190
        assert r3.json()["members"]["Priya"]["subtotal"] == 280

