import hashlib
import hmac
import unittest

from services.api.security import (
    REDACTED,
    create_access_token,
    generate_api_key,
    hash_password,
    redact_obj,
    redact_secrets,
    validate_repo_path,
    validate_unified_diff,
    verify_access_token,
    verify_github_signature,
    verify_password,
)


class SecurityTests(unittest.TestCase):
    def test_redact_secrets_strings_and_objects(self):
        raw = (
            "AWS=AKIAIOSFODNN7EXAMPLE gh=ghp_1234567890abcdefghijklmno "
            "openai=sk-proj-abcdefghijklmnopqrstuvwxyz1234 "
            "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.abcdef.ghijkl "
            "db=postgresql://admin:supersecret@db.internal:5432/app "
            "password='my-real-password'"
        )
        cleaned = redact_secrets(raw)
        for leak in (
            "AKIAIOSFODNN7EXAMPLE",
            "ghp_1234567890abcdefghijklmno",
            "sk-proj-abcdefghijklmnopqrstuvwxyz1234",
            "eyJhbGciOiJIUzI1NiJ9.abcdef.ghijkl",
            "supersecret",
            "my-real-password",
        ):
            self.assertNotIn(leak, cleaned)
        self.assertIn(REDACTED, cleaned)

        nested = redact_obj(
            {"authorization": "Bearer abcdefghijklmn", "msg": "token=verysecret123", "ok": 42}
        )
        self.assertEqual(nested["authorization"], REDACTED)
        self.assertNotIn("verysecret123", nested["msg"])
        self.assertEqual(nested["ok"], 42)

    def test_password_hashing(self):
        hashed = hash_password("correct-horse-battery-staple")
        self.assertTrue(verify_password("correct-horse-battery-staple", hashed))
        self.assertFalse(verify_password("wrong-password", hashed))
        self.assertFalse(verify_password("anything", "invalid-format"))

    def test_jwt_create_verify_and_tamper(self):
        secret = "test-secret-key-at-least-32-bytes"
        token = create_access_token(
            secret=secret,
            subject="u1",
            tenant_id="t1",
            role="reviewer",
            email="dev@example.com",
            ttl_s=60,
        )
        payload = verify_access_token(token, secret)
        self.assertEqual(payload["sub"], "u1")
        self.assertEqual(payload["tenant_id"], "t1")
        self.assertEqual(payload["role"], "reviewer")

        with self.assertRaises(ValueError):
            verify_access_token(token, "wrong-secret")
        with self.assertRaises(ValueError):
            verify_access_token(token[:-2] + "xx", secret)
        expired = create_access_token(
            secret=secret, subject="u1", tenant_id="t1", role="viewer", email="a@b.c", ttl_s=-1
        )
        with self.assertRaises(ValueError):
            verify_access_token(expired, secret)

    def test_api_key_and_github_hmac(self):
        plaintext, prefix, digest = generate_api_key()
        self.assertTrue(plaintext.startswith("fl_"))
        self.assertEqual(prefix, plaintext[:12])
        self.assertEqual(len(digest), 64)

        body = b'{"action":"completed"}'
        sig = "sha256=" + hmac.new(b"whsec", body, hashlib.sha256).hexdigest()
        self.assertTrue(verify_github_signature(body, sig, "whsec"))
        self.assertFalse(verify_github_signature(body, sig, "other"))
        self.assertFalse(verify_github_signature(body, "sha256=bad", "whsec"))

    def test_path_and_diff_validation(self):
        self.assertEqual(validate_repo_path("services/api/main.py"), "services/api/main.py")
        for bad in ("../etc/passwd", "/etc/passwd", ".git/config", "a\\b", "a\x00b"):
            with self.assertRaises(ValueError):
                validate_repo_path(bad)

        good_diff = (
            "--- a/src/app.py\n"
            "+++ b/src/app.py\n"
            "@@ -1,1 +1,1 @@\n"
            "-x = 1\n"
            "+x = 2\n"
        )
        self.assertEqual(validate_unified_diff(good_diff, allowed_paths=["src/app.py"]), ["src/app.py"])
        with self.assertRaises(ValueError):
            validate_unified_diff(good_diff, allowed_paths=["other.py"])
        with self.assertRaises(ValueError):
            validate_unified_diff(good_diff, max_bytes=10)
        with self.assertRaises(ValueError):
            validate_unified_diff("not a diff")

