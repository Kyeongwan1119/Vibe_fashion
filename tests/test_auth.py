import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import urlparse

from supabase_auth.errors import AuthApiError

from app_factory import create_app


class AuthRouteTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        env = patch.dict(os.environ, {
            "SECRET_KEY": "test-secret-key",
            "SESSION_FILE_DIR": self.directory.name,
            "SUPABASE_URL": "https://example.supabase.co",
            "SUPABASE_PUBLISHABLE_KEY": "test-key",
            "SITE_URL": "https://shop.example.com",
        }, clear=True)
        env.start()
        self.addCleanup(env.stop)
        with patch("app_factory.load_dotenv"):
            self.app = create_app()
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()
        self.supabase = Mock()
        factory = patch("routes.auth.create_client", return_value=self.supabase)
        self.supabase_factory = factory.start()
        self.addCleanup(factory.stop)
        self.result = SimpleNamespace(
            user=SimpleNamespace(id="user-1"),
            session=SimpleNamespace(access_token="access-secret", refresh_token="refresh-secret"),
        )

    def post(self, url, data):
        self.client.get(url)
        with self.client.session_transaction() as state:
            data["csrf_token"] = state["csrf_token"]
        return self.client.post(url, data=data)

    def test_login_stores_tokens_on_server_and_rotates_session(self):
        self.supabase.auth.sign_in_with_password.return_value = self.result
        self.client.get("/auth/login")
        previous_cookie = self.client.get_cookie("session").value
        response = self.post("/auth/login", {"email": "user@example.com", "password": "pw"})
        self.assertEqual(response.location, "/mypage")
        self.assertNotEqual(previous_cookie, self.client.get_cookie("session").value)
        self.assertNotIn("access-secret", response.headers["Set-Cookie"])
        with self.client.session_transaction() as state:
            self.assertEqual(state["user_id"], "user-1")
            self.assertEqual(state["access_token"], "access-secret")
            self.assertEqual(state["refresh_token"], "refresh-secret")
        self.assertEqual(self.client.get("/mypage").status_code, 200)
        old_client = self.app.test_client()
        old_client.set_cookie("session", previous_cookie)
        self.assertIn("error=login_required", old_client.get("/mypage").location)
        options = self.supabase_factory.call_args.kwargs["options"]
        self.assertEqual(options.flow_type, "implicit")
        self.assertFalse(options.auto_refresh_token)
        self.assertFalse(options.persist_session)

    def test_unconfirmed_login_redirects_with_expected_error(self):
        self.supabase.auth.sign_in_with_password.side_effect = AuthApiError(
            "not confirmed", 400, "email_not_confirmed"
        )
        response = self.post("/auth/login", {"email": "user@example.com", "password": "pw"})
        self.assertIn("error=email_not_confirmed", response.location)
        self.assertIn("이메일 인증".encode(), self.client.get(response.location).data)

    def test_signup_sends_redirect_and_shows_completion(self):
        response = self.post("/auth/signup", {
            "email": "user@example.com", "password": "pw", "password_confirm": "pw",
        })
        self.assertEqual(urlparse(response.location).path, "/auth/signup-complete")
        self.supabase.auth.sign_up.assert_called_once_with({
            "email": "user@example.com", "password": "pw",
            "options": {"email_redirect_to": "https://shop.example.com/auth/confirm"},
        })
        self.assertIn("인증 메일을 보냈습니다".encode(), self.client.get(response.location).data)

    def test_password_mismatch_does_not_send_signup(self):
        response = self.post("/auth/signup", {
            "email": "user@example.com", "password": "pw", "password_confirm": "other",
        })
        self.assertIn("error=password_mismatch", response.location)
        self.supabase.auth.sign_up.assert_not_called()

    def test_confirmation_saves_session_and_invalid_link_is_rejected(self):
        self.supabase.auth.verify_otp.return_value = self.result
        response = self.client.get("/auth/confirm?token_hash=hash&type=email")
        self.assertEqual(response.location, "/mypage")
        self.supabase.auth.verify_otp.assert_called_once_with(
            {"token_hash": "hash", "type": "email"}
        )
        with self.client.session_transaction() as state:
            self.assertEqual(state["user_id"], "user-1")
        response = self.client.get("/auth/confirm?token_hash=hash&type=invite")
        self.assertIn("error=invalid_link", response.location)
        self.assertEqual(self.supabase.auth.verify_otp.call_count, 1)

    def test_forgot_password_sends_recovery_link(self):
        response = self.post("/auth/forgot-password", {"email": "user@example.com"})
        self.assertIn("success=reset_sent", response.location)
        self.supabase.auth.reset_password_for_email.assert_called_once_with(
            "user@example.com", {"redirect_to": "https://shop.example.com/auth/confirm"}
        )

    def test_recovery_is_not_login_and_password_update_clears_session(self):
        self.supabase.auth.verify_otp.return_value = self.result
        self.supabase.auth.set_session.return_value = self.result
        response = self.client.get("/auth/confirm?token_hash=hash&type=recovery")
        self.assertEqual(urlparse(response.location).path, "/auth/reset-password")
        self.assertIn("error=login_required", self.client.get("/mypage").location)
        response = self.post("/auth/reset-password", {
            "password": "new-password", "password_confirm": "new-password",
        })
        self.assertIn("success=password_changed", response.location)
        self.supabase.auth.set_session.assert_called_once_with("access-secret", "refresh-secret")
        self.supabase.auth.update_user.assert_called_once_with({"password": "new-password"})
        with self.client.session_transaction() as state:
            self.assertNotIn("access_token", state)
            self.assertNotIn("password_recovery", state)
        self.assertIn("error=reset_required", self.client.get("/auth/reset-password").location)

    def test_failed_password_update_keeps_refreshed_tokens_for_retry(self):
        self.supabase.auth.verify_otp.return_value = self.result
        self.supabase.auth.set_session.return_value = SimpleNamespace(
            session=SimpleNamespace(access_token="new-access", refresh_token="new-refresh")
        )
        self.supabase.auth.update_user.side_effect = AuthApiError("failure", 400, None)
        self.client.get("/auth/confirm?token_hash=hash&type=recovery")
        response = self.post("/auth/reset-password", {
            "password": "new-password", "password_confirm": "new-password",
        })
        self.assertIn("error=auth_error", response.location)
        with self.client.session_transaction() as state:
            self.assertEqual(state["refresh_token"], "new-refresh")
            self.assertTrue(state["password_recovery"])

    def test_expired_confirmation_link_is_rejected(self):
        self.supabase.auth.verify_otp.side_effect = AuthApiError("expired", 403, None)
        response = self.client.get("/auth/confirm?token_hash=expired&type=email")
        self.assertIn("error=invalid_link", response.location)
        with self.client.session_transaction() as state:
            self.assertNotIn("user_id", state)

    def test_posts_require_csrf_and_mypage_requires_login(self):
        response = self.client.post("/auth/login", data={"email": "x", "password": "x"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("error=login_required", self.client.get("/mypage").location)
        self.supabase.auth.sign_in_with_password.assert_not_called()

    def test_missing_server_session_configuration_disables_auth(self):
        with patch.dict(os.environ, {}, clear=True), patch("app_factory.load_dotenv"):
            app = create_app()
        self.assertEqual(app.test_client().get("/auth/login").status_code, 503)


if __name__ == "__main__":
    unittest.main()
