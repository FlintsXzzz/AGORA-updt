"""Tests for the AGORA AI Engine HTTP API."""

import uuid


class TestHealth:
    def test_root(self, client):
        resp = client.get("/")
        assert resp.status_code == 200
        body = resp.json()
        assert "running" in body["message"].lower()
        assert body["version"] == "1.0.0"


class TestWebhookVerification:
    def test_success_returns_challenge(self, client):
        resp = client.get(
            "/webhook",
            params={
                "hub.mode": "subscribe",
                "hub.verify_token": "agora_verify_token",
                "hub.challenge": 12345,
            },
        )
        assert resp.status_code == 200
        assert resp.text == "12345"

    def test_failure_on_wrong_token(self, client):
        resp = client.get(
            "/webhook",
            params={
                "hub.mode": "subscribe",
                "hub.verify_token": "wrong-token",
                "hub.challenge": 12345,
            },
        )
        assert resp.status_code == 403

    def test_post_webhook_always_ok(self, client):
        # Meta requires a 200 even for payloads we can't parse.
        resp = client.post("/webhook", json={})
        assert resp.status_code == 200
        assert resp.json() == {"status": "ok"}


class TestWebhookSignature:
    """X-Hub-Signature-256 verification when META_APP_SECRET is set."""

    SECRET = "test-app-secret"

    def _signed(self, secret):
        import hashlib
        import hmac
        import json

        raw = json.dumps({"entry": []}).encode()
        sig = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
        return raw, sig

    def test_valid_signature_accepted(self, client, monkeypatch):
        import Engine

        monkeypatch.setattr(Engine, "META_APP_SECRET", self.SECRET)
        raw, sig = self._signed(self.SECRET)
        resp = client.post(
            "/webhook",
            content=raw,
            headers={
                "Content-Type": "application/json",
                "X-Hub-Signature-256": sig,
            },
        )
        assert resp.status_code == 200

    def test_invalid_signature_rejected(self, client, monkeypatch):
        import Engine

        monkeypatch.setattr(Engine, "META_APP_SECRET", self.SECRET)
        raw, _ = self._signed(self.SECRET)
        resp = client.post(
            "/webhook",
            content=raw,
            headers={
                "Content-Type": "application/json",
                "X-Hub-Signature-256": "sha256=" + "0" * 64,
            },
        )
        assert resp.status_code == 401

    def test_missing_signature_rejected_when_secret_set(self, client, monkeypatch):
        import Engine

        monkeypatch.setattr(Engine, "META_APP_SECRET", self.SECRET)
        resp = client.post("/webhook", json={"entry": []})
        assert resp.status_code == 401


class TestTransactions:
    def _payload(self, **overrides):
        payload = {
            "items": [
                {"item": "Kopi Susu", "quantity": 2, "price": 15000},
            ],
            "type": "income",
            "category": "Penjualan Produk",
        }
        payload.update(overrides)
        return payload

    def test_save_and_list(self, client):
        resp = client.post("/transactions", json=self._payload())
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "success"
        transaction_id = body["transaction_id"]

        listing = client.get("/transactions").json()
        ids = [t["id"] for t in listing["transactions"]]
        assert transaction_id in ids

    def test_total_computed_from_items(self, client):
        resp = client.post("/transactions", json=self._payload())
        tid = resp.json()["transaction_id"]
        listing = client.get("/transactions").json()
        txn = next(t for t in listing["transactions"] if t["id"] == tid)
        assert txn["total_amount"] == 30000

    def test_rejects_missing_items(self, client):
        resp = client.post("/transactions", json={"notes": "no items"})
        assert resp.status_code == 400

    def test_rejects_invalid_quantity(self, client):
        resp = client.post(
            "/transactions",
            json=self._payload(items=[{"item": "X", "quantity": 0, "price": 5}]),
        )
        assert resp.status_code == 422


class TestDashboardSummary:
    def test_summary_totals(self, client):
        tenant = f"tenant-{uuid.uuid4().hex[:8]}"
        client.post(
            "/transactions",
            json={
                "tenant_id": tenant,
                "items": [{"item": "Sale", "quantity": 1, "price": 100000}],
                "type": "income",
                "category": "Penjualan",
            },
        )
        client.post(
            "/transactions",
            json={
                "tenant_id": tenant,
                "items": [{"item": "Bahan", "quantity": 3, "price": 10000}],
                "type": "expense",
                "category": "Bahan Baku",
            },
        )

        summary = client.get("/dashboard/summary", params={"tenant_id": tenant}).json()[
            "summary"
        ]
        assert summary["total_income"] == 100000
        assert summary["total_expense"] == 30000
        assert summary["net_profit"] == 70000
        assert summary["transaction_count"] == 2


class TestDashboardTransactions:
    def _seed(self, client, tenant, type_, price):
        return client.post(
            "/transactions",
            json={
                "tenant_id": tenant,
                "items": [{"item": f"{type_}-{price}", "quantity": 1, "price": price}],
                "type": type_,
            },
        )

    def test_pagination_and_total_count(self, client):
        tenant = f"tenant-{uuid.uuid4().hex[:8]}"
        for price in (1000, 2000, 3000):
            resp = self._seed(client, tenant, "income", price)
            assert resp.status_code == 200

        body = client.get(
            "/dashboard/transactions",
            params={"tenant_id": tenant, "page": 1, "page_size": 2},
        ).json()
        assert body["pagination"]["total_count"] == 3
        assert body["pagination"]["total_pages"] == 2
        assert len(body["transactions"]) == 2

    def test_type_filter(self, client):
        tenant = f"tenant-{uuid.uuid4().hex[:8]}"
        self._seed(client, tenant, "income", 1000)
        self._seed(client, tenant, "expense", 500)

        body = client.get(
            "/dashboard/transactions",
            params={"tenant_id": tenant, "type": "expense"},
        ).json()
        assert body["pagination"]["total_count"] == 1
        assert body["transactions"][0]["type"] == "expense"


class TestDashboardRoles:
    """X-User-Id actor header: employees only ever see their own records."""

    def _seed_tenant(self, client):
        tenant = f"tenant-{uuid.uuid4().hex[:8]}"
        owner = f"628{uuid.uuid4().int % 10**8:08d}"
        employee = f"628{uuid.uuid4().int % 10**8:08d}"
        # First transaction auto-creates the tenant.
        client.post(
            "/transactions",
            json={
                "tenant_id": tenant,
                "user_id": owner,
                "items": [{"item": "Sale", "quantity": 1, "price": 100000}],
                "type": "income",
                "category": "Penjualan",
            },
        )
        for phone, role in ((owner, "owner"), (employee, "employee")):
            resp = client.post(
                "/users",
                json={
                    "phone_number": phone,
                    "name": phone,
                    "role": role,
                    "tenant_id": tenant,
                },
            )
            assert resp.status_code == 200
        client.post(
            "/transactions",
            json={
                "tenant_id": tenant,
                "user_id": employee,
                "items": [{"item": "Beli bahan", "quantity": 1, "price": 5000}],
                "type": "expense",
                "category": "Bahan Baku",
            },
        )
        return tenant, owner, employee

    def test_employee_summary_is_forced_to_own_records(self, client):
        tenant, _owner, employee = self._seed_tenant(client)
        body = client.get(
            "/dashboard/summary",
            params={"tenant_id": tenant},
            headers={"X-User-Id": employee},
        ).json()
        assert body["scope"] == "own"
        assert body["summary"]["total_income"] == 0
        assert body["summary"]["total_expense"] == 5000

    def test_employee_cannot_view_another_users_summary(self, client):
        tenant, owner, employee = self._seed_tenant(client)
        resp = client.get(
            "/dashboard/summary",
            params={"tenant_id": tenant, "user_id": owner},
            headers={"X-User-Id": employee},
        )
        assert resp.status_code == 403

    def test_employee_transactions_list_is_forced_to_own(self, client):
        tenant, _owner, employee = self._seed_tenant(client)
        body = client.get(
            "/dashboard/transactions",
            params={"tenant_id": tenant},
            headers={"X-User-Id": employee},
        ).json()
        assert body["pagination"]["total_count"] == 1
        assert body["transactions"][0]["total_amount"] == 5000

    def test_owner_sees_tenant_wide_summary(self, client):
        tenant, owner, _employee = self._seed_tenant(client)
        body = client.get(
            "/dashboard/summary",
            params={"tenant_id": tenant},
            headers={"X-User-Id": owner},
        ).json()
        assert body["scope"] == "tenant"
        assert body["summary"]["total_income"] == 100000
        assert body["summary"]["transaction_count"] == 2

    def test_unknown_actor_rejected(self, client):
        tenant, _owner, _employee = self._seed_tenant(client)
        resp = client.get(
            "/dashboard/summary",
            params={"tenant_id": tenant},
            headers={"X-User-Id": "628000000000"},
        )
        assert resp.status_code == 403


class TestExtractReceiptValidation:
    def test_requires_file(self, client):
        # No AI keys or network involved — FastAPI rejects the empty upload.
        resp = client.post("/extract-receipt")
        assert resp.status_code == 422


class TestUserManagement:
    def test_register_user_requires_existing_tenant(self, client):
        resp = client.post(
            "/users",
            json={
                "phone_number": "628111111111",
                "tenant_id": "no-such-tenant",
            },
        )
        assert resp.status_code == 404

    def test_register_and_duplicate_user(self, client):
        tenant = f"tenant-{uuid.uuid4().hex[:8]}"
        # Creating a transaction auto-creates the tenant
        client.post(
            "/transactions",
            json={
                "tenant_id": tenant,
                "items": [{"item": "A", "quantity": 1, "price": 1000}],
            },
        )
        resp = client.post(
            "/users",
            json={
                "phone_number": "628222222222",
                "name": "Kasir A",
                "role": "employee",
                "tenant_id": tenant,
            },
        )
        assert resp.status_code == 200

        duplicate = client.post(
            "/users",
            json={
                "phone_number": "628222222222",
                "tenant_id": tenant,
            },
        )
        assert duplicate.status_code == 409

        users = client.get(f"/tenants/{tenant}/users").json()["users"]
        assert any(u["phone_number"] == "628222222222" for u in users)


class TestDashboardInvalidDates:
    def test_summary_invalid_date_from_returns_400(self, client):
        resp = client.get("/dashboard/summary", params={"date_from": "bukan-tanggal"})
        assert resp.status_code == 400
        assert "date_from" in resp.json()["detail"]

    def test_transactions_invalid_date_to_returns_400(self, client):
        resp = client.get("/dashboard/transactions", params={"date_to": "2026-13-40"})
        assert resp.status_code == 400
        assert "date_to" in resp.json()["detail"]
