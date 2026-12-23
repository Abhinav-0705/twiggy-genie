import httpx


def test_health_and_eval_token(base_url: str):
    with httpx.Client(base_url=base_url) as client:
        res = client.get("/health")
        assert res.status_code == 200
        assert res.json()["status"] == "ok"

        eval_res = client.post(
            "/api/eval/token",
            json={"diet": "jain", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500},
        )
        assert eval_res.status_code == 200
        token = eval_res.json()["token"]
        assert isinstance(token, str) and len(token) > 20

        me_res = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert me_res.status_code == 200
        data = me_res.json()
        assert data["diet"] == "jain"
        assert data["allergens"] == ["peanut"]
        assert data["default_budget"] == 500
