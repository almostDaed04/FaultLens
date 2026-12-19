import tempfile
import unittest

from fastapi.testclient import TestClient

from services.api.config import Settings
from services.api.main import create_app


class AuthRbacTenantTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.settings = Settings(
            db_path=temp.name + "/auth.db",
            auth_mode="required",
            jwt_secret="unit-test-jwt-secret-0123456789abcdef",
            loopback_only=True,
            run_embedded_worker=False,
        )
        self.client = self.enterContext(TestClient(create_app(settings=self.settings)))

    def _register(self, email, tenant, role="admin"):
        res = self.client.post(
            "/api/v1/auth/register",
            json={
                "email": email,
                "password": "strong-password-123",
                "tenant_name": tenant,
                "role": role,
            },
        )
        return res

    def test_required_auth_rbac_api_keys_and_tenant_isolation(self):
        # Unauthenticated requests must be rejected.
        self.assertEqual(self.client.get("/api/v1/incidents").status_code, 401)
        self.assertEqual(self.client.get("/api/v1/auth/me").status_code, 401)

        # Bootstrap first admin user.
        r1 = self._register("admin@alpha.test", "Alpha", role="admin")
        self.assertEqual(r1.status_code, 201, r1.text)
        alpha_token = r1.json()["access_token"]
        alpha_headers = {"Authorization": f"Bearer {alpha_token}"}

        # Login works.
        login = self.client.post(
            "/api/v1/auth/login",
            json={"email": "admin@alpha.test", "password": "strong-password-123"},
        )
        self.assertEqual(login.status_code, 200)
        self.assertEqual(login.json()["user"]["role"], "admin")

        # Once a user exists in required mode, anonymous registration is blocked.
        self.assertEqual(self._register("anon@alpha.test", "Beta", role="admin").status_code, 401)

        # Admin creates a viewer in the same tenant.
        rv = self.client.post(
            "/api/v1/auth/register",
            headers=alpha_headers,
            json={
                "email": "viewer@alpha.test",
                "password": "viewer-password-123",
                "tenant_name": "Alpha",
                "role": "viewer",
            },
        )
        self.assertEqual(rv.status_code, 201, rv.text)
        viewer_headers = {"Authorization": f"Bearer {rv.json()['access_token']}"}

        # Viewer can read but cannot trigger incidents, create API keys, or view outbox.
        self.assertEqual(self.client.get("/api/v1/incidents", headers=viewer_headers).status_code, 200)
        self.assertEqual(
            self.client.post(
                "/api/v1/incidents",
                headers={**viewer_headers, "Idempotency-Key": "v1"},
                json={"scenario": "retry", "auto_investigate": False},
            ).status_code,
            403,
        )
        self.assertEqual(self.client.get("/api/v1/outbox", headers=viewer_headers).status_code, 403)

        # Admin creates API key and authenticates with X-API-Key.
        key_res = self.client.post(
            "/api/v1/auth/api-keys",
            headers=alpha_headers,
            json={"name": "ci-key", "role": "reviewer"},
        )
        self.assertEqual(key_res.status_code, 201, key_res.text)
        api_key = key_res.json()["api_key"]
        key_id = key_res.json()["id"]
        key_headers = {"X-API-Key": api_key}

        # Reviewer API key can trigger an incident.
        inc_res = self.client.post(
            "/api/v1/incidents",
            headers={**key_headers, "Idempotency-Key": "k-inc-1"},
            json={"scenario": "retry", "auto_investigate": False},
        )
        self.assertEqual(inc_res.status_code, 201, inc_res.text)
        inc_id = inc_res.json()["id"]

        # Revoking the API key immediately blocks it.
        self.assertEqual(
            self.client.delete(f"/api/v1/auth/api-keys/{key_id}", headers=alpha_headers).status_code,
            200,
        )
        self.assertEqual(self.client.get("/api/v1/incidents", headers=key_headers).status_code, 401)

        # Cross-tenant isolation: tenant B cannot see tenant A's incident.
        other_token = self.client.get("/api/v1/auth/me", headers=alpha_headers).json()
        self.assertEqual(other_token["role"], "admin")
        from services.api.security import create_access_token

        tenant_b_token = create_access_token(
            secret=self.settings.jwt_secret,
            subject="u-beta",
            tenant_id="tenant-beta",
            role="admin",
            email="admin@beta.test",
        )
        beta_headers = {"Authorization": f"Bearer {tenant_b_token}"}
        self.assertEqual(
            self.client.get("/api/v1/incidents", headers=beta_headers).json()["items"],
            [],
        )
        self.assertEqual(
            self.client.get(f"/api/v1/incidents/{inc_id}", headers=beta_headers).status_code,
            404,
        )

    def test_open_registration_creates_isolated_tenants(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = Settings(
                db_path=tmp + "/open.db",
                auth_mode="required",
                jwt_secret="open-reg-jwt-secret-0123456789abcdef",
                open_registration=True,
                run_embedded_worker=False,
            )
            with TestClient(create_app(settings=settings)) as client:
                u1 = client.post(
                    "/api/v1/auth/register",
                    json={
                        "email": "one@a.test",
                        "password": "password-one-123",
                        "tenant_name": "Team A",
                        "role": "admin",
                    },
                )
                u2 = client.post(
                    "/api/v1/auth/register",
                    json={
                        "email": "two@b.test",
                        "password": "password-two-123",
                        "tenant_name": "Team B",
                        "role": "admin",
                    },
                )
                self.assertEqual(u1.status_code, 201)
                self.assertEqual(u2.status_code, 201)
                self.assertEqual(u1.json()["user"]["role"], "admin")
                # Anonymous self-signup after bootstrap receives reviewer scope in its own tenant.
                self.assertEqual(u2.json()["user"]["role"], "reviewer")
                self.assertNotEqual(u1.json()["user"]["tenant_id"], u2.json()["user"]["tenant_id"])

                h1 = {"Authorization": f"Bearer {u1.json()['access_token']}"}
                h2 = {"Authorization": f"Bearer {u2.json()['access_token']}"}
                # Self-registered user cannot call admin-only endpoints.
                self.assertEqual(client.post("/api/v1/admin/retention", headers=h2).status_code, 403)
                self.assertEqual(
                    client.post(
                        "/api/v1/repositories",
                        headers=h2,
                        json={"owner": "x", "name": "y", "local_path": "/tmp", "allowed_paths": []},
                    ).status_code,
                    403,
                )
                inc = client.post(
                    "/api/v1/incidents",
                    headers={**h1, "Idempotency-Key": "open-1"},
                    json={"scenario": "retry", "auto_investigate": False},
                )
                self.assertEqual(inc.status_code, 201)
                self.assertEqual(client.get("/api/v1/incidents", headers=h2).json()["items"], [])

