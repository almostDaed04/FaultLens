import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from services.api.config import Settings
from services.api.email import build_reset_url, send_password_reset_email
from services.api.main import create_app
from services.api.store import Store


class PasswordResetTests(unittest.TestCase):
    def _make_settings(self, db_path: str, *, expose_token: bool = False, smtp_host: str = "") -> Settings:
        return Settings(
            db_path=db_path,
            auth_mode="required",
            jwt_secret="pw-reset-jwt-secret-0123456789abcdef",
            run_embedded_worker=False,
            expose_reset_token=expose_token,
            frontend_url="https://fault-lens-eight.vercel.app",
            smtp_host=smtp_host,
            smtp_from="noreply@faultlens.test" if smtp_host else "",
            rate_limit_per_min=30,
        )

    def test_forgot_reset_single_use_anti_enumeration_and_change_password(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = tmp + "/pw.db"
            settings = self._make_settings(db_path, expose_token=False)
            with TestClient(create_app(settings=settings)) as client:
                reg = client.post(
                    "/api/v1/auth/register",
                    json={
                        "email": "admin@faultlens.test",
                        "password": "old-password-123",
                        "tenant_name": "Ops",
                        "role": "admin",
                    },
                )
                self.assertEqual(reg.status_code, 201)
                token = reg.json()["access_token"]
                headers = {"Authorization": f"Bearer {token}"}

                # Production mode never returns raw reset_token even for a real email.
                known = client.post(
                    "/api/v1/auth/forgot-password",
                    json={"email": "admin@faultlens.test"},
                )
                unknown = client.post(
                    "/api/v1/auth/forgot-password",
                    json={"email": "nobody@faultlens.test"},
                )
                self.assertEqual(known.status_code, 200)
                self.assertEqual(unknown.status_code, 200)
                self.assertEqual(known.json()["message"], unknown.json()["message"])
                self.assertNotIn("reset_token", known.json())
                self.assertNotIn("reset_token", unknown.json())

                # Authenticated password change verifies current password.
                bad_ch = client.post(
                    "/api/v1/auth/change-password",
                    headers=headers,
                    json={"current_password": "wrong", "new_password": "new-password-456"},
                )
                self.assertEqual(bad_ch.status_code, 401)
                good_ch = client.post(
                    "/api/v1/auth/change-password",
                    headers=headers,
                    json={"current_password": "old-password-123", "new_password": "new-password-456"},
                )
                self.assertEqual(good_ch.status_code, 200)
                self.assertEqual(
                    client.post(
                        "/api/v1/auth/login",
                        json={"email": "admin@faultlens.test", "password": "old-password-123"},
                    ).status_code,
                    401,
                )
                self.assertEqual(
                    client.post(
                        "/api/v1/auth/login",
                        json={"email": "admin@faultlens.test", "password": "new-password-456"},
                    ).status_code,
                    200,
                )

    def test_dev_expose_token_reset_replay_expiry_and_smtp(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = tmp + "/pw2.db"
            settings = self._make_settings(db_path, expose_token=True, smtp_host="smtp.example.test")
            smtp_mock = MagicMock()
            smtp_ctx = MagicMock()
            smtp_ctx.__enter__.return_value = smtp_mock
            with (
                patch("services.api.email.smtplib.SMTP", return_value=smtp_ctx),
                TestClient(create_app(settings=settings)) as client,
            ):
                reg = client.post(
                    "/api/v1/auth/register",
                    json={
                        "email": "user@faultlens.test",
                        "password": "first-password-123",
                        "tenant_name": "Ops",
                        "role": "admin",
                    },
                )
                self.assertEqual(reg.status_code, 201)

                forgot = client.post(
                    "/api/v1/auth/forgot-password",
                    json={"email": "user@faultlens.test"},
                )
                self.assertEqual(forgot.status_code, 200)
                self.assertTrue(forgot.json()["email_sent"])
                reset_tok = forgot.json()["reset_token"]
                self.assertTrue(len(reset_tok) >= 16)
                smtp_mock.send_message.assert_called_once()
                sent_msg = smtp_mock.send_message.call_args.args[0]
                self.assertIn(build_reset_url(settings.frontend_url, reset_tok), sent_msg.get_content())

                # Reset succeeds once.
                reset_ok = client.post(
                    "/api/v1/auth/reset-password",
                    json={"token": reset_tok, "new_password": "recovered-password-789"},
                )
                self.assertEqual(reset_ok.status_code, 200)
                self.assertTrue(reset_ok.json()["reset"])

                # Replay of same token is rejected.
                replay = client.post(
                    "/api/v1/auth/reset-password",
                    json={"token": reset_tok, "new_password": "another-password-999"},
                )
                self.assertEqual(replay.status_code, 400)

                # Old password fails, new password succeeds.
                self.assertEqual(
                    client.post(
                        "/api/v1/auth/login",
                        json={"email": "user@faultlens.test", "password": "first-password-123"},
                    ).status_code,
                    401,
                )
                self.assertEqual(
                    client.post(
                        "/api/v1/auth/login",
                        json={"email": "user@faultlens.test", "password": "recovered-password-789"},
                    ).status_code,
                    200,
                )

                # Expired token is rejected and retention cleans it up.
                store = Store(db_path)
                issued = store.create_password_reset_token(
                    "user@faultlens.test",
                    ttl_s=10,
                    now_epoch=int(time.time()) - 100,
                )
                self.assertIsNotNone(issued)
                _, expired_tok = issued
                self.assertEqual(
                    client.post(
                        "/api/v1/auth/reset-password",
                        json={"token": expired_tok, "new_password": "expired-password-123"},
                    ).status_code,
                    400,
                )
                stats = store.run_retention(days=30)
                self.assertGreaterEqual(stats["password_reset_tokens_deleted"], 2)

            # Helper returns False cleanly when no email provider is configured.
            self.assertFalse(
                send_password_reset_email(self._make_settings(db_path), "user@faultlens.test", "tok")
            )

            # Resend HTTPS delivery path works on port 443 (Render Free friendly).
            resend_settings = Settings(
                db_path=db_path,
                auth_mode="required",
                jwt_secret="pw-reset-jwt-secret-0123456789abcdef",
                frontend_url="https://fault-lens-eight.vercel.app",
                resend_api_key="re_test_fake",
                smtp_from="onboarding@resend.dev",
            )
            ok_reply = MagicMock()
            ok_reply.raise_for_status.return_value = None
            with patch("services.api.email.httpx.post", return_value=ok_reply) as mock_post:
                self.assertTrue(
                    send_password_reset_email(resend_settings, "user@faultlens.test", "tok1234567890123")
                )
                args, kwargs = mock_post.call_args
                self.assertEqual(args[0], "https://api.resend.com/emails")
                self.assertEqual(kwargs["headers"]["Authorization"], "Bearer re_test_fake")
                self.assertEqual(kwargs["json"]["to"], ["user@faultlens.test"])
                self.assertIn("reset_token=tok1234567890123", kwargs["json"]["text"])

