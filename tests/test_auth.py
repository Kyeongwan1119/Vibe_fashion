import os
import json
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlparse

import httpx
from flask import g, request, session
from supabase import create_client
from supabase_auth.errors import AuthApiError, AuthWeakPasswordError

from app_factory import create_app
from routes.auth import AUTH_STORAGE_KEY, CODE_VERIFIER_KEY, FlaskSessionStorage


def auth_result(user_id="user-1", email=None):
    stored = {
        "access_token": "access-secret",
        "refresh_token": "refresh-secret",
        "expires_at": int(time.time()) + 3600,
    }
    user = SimpleNamespace(id=user_id, email=email)
    return SimpleNamespace(
        user=user,
        session=SimpleNamespace(**stored, user=user, model_dump_json=lambda: json.dumps(stored)),
    )


class AuthRouteTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        env = patch.dict(os.environ, {
            "SECRET_KEY": "test-secret-key",
            "SUPABASE_URL": "https://example.supabase.co",
            "SUPABASE_PUBLISHABLE_KEY": "test-key",
            "SITE_URL": "http://localhost",
        }, clear=True)
        env.start()
        self.addCleanup(env.stop)
        with patch("app_factory.load_dotenv"), patch(
            "flask_session.defaults.Defaults.SESSION_FILE_DIR", self.directory.name
        ):
            self.app = create_app()
        self.app.config["TESTING"] = True

        def auth_storage_probe():
            storage = FlaskSessionStorage()
            action = request.args.get("action")
            if action == "write":
                storage.set_item(CODE_VERIFIER_KEY, "pkce-verifier")
                storage.set_item(
                    AUTH_STORAGE_KEY,
                    '{"access_token":"access-secret","refresh_token":"refresh-secret"}',
                )
            elif action == "remove":
                storage.remove_item(CODE_VERIFIER_KEY)
            return "|".join((
                storage.get_item(CODE_VERIFIER_KEY) or "",
                str(AUTH_STORAGE_KEY in session),
                storage.get_item(AUTH_STORAGE_KEY) or "",
            ))

        self.app.add_url_rule(
            "/_test-auth-storage", view_func=auth_storage_probe
        )
        self.client = self.app.test_client()
        self.supabase = Mock()
        factory = patch("routes.auth.create_client", return_value=self.supabase)
        self.supabase_factory = factory.start()
        self.addCleanup(factory.stop)
        self.result = auth_result()
        self.supabase.auth.get_session.return_value = self.result.session
        self.supabase.auth.get_user.return_value = SimpleNamespace(user=SimpleNamespace(
            id="user-1", email="user@example.com",
            identities=[SimpleNamespace(provider="email")],
        ))
        self.supabase.table.return_value.select.return_value.eq.return_value.execute.return_value.data = []
        self.supabase.table.return_value.select.return_value.eq.return_value.order.return_value.execute.return_value.data = []

    def post(self, url, data):
        self.client.get(url)
        with self.client.session_transaction() as state:
            data["csrf_token"] = state["csrf_token"]
        return self.client.post(url, data=data)

    def test_login_keeps_tokens_out_of_flask_session_and_rotates_session(self):
        stored_session = self.result.session.model_dump_json()
        self.supabase.auth.sign_in_with_password.return_value = self.result
        self.client.get("/auth/login")
        previous_cookie = self.client.get_cookie("session").value
        response = self.post("/auth/login", {"email": "user@example.com", "password": "pw"})
        self.assertEqual(response.location, "/mypage")
        self.assertNotEqual(previous_cookie, self.client.get_cookie("session").value)
        self.assertNotIn("access-secret", response.headers["Set-Cookie"])
        with self.client.session_transaction() as state:
            self.assertEqual(state["user_id"], "user-1")
            self.assertNotIn("access_token", state)
            self.assertNotIn("refresh_token", state)
            self.assertNotIn("supabase.auth.token", state)
        response = self.client.get("/_test-auth-storage")
        self.assertIn(stored_session, response.get_data(as_text=True))
        self.assertEqual(self.client.get("/mypage").status_code, 200)
        old_client = self.app.test_client()
        old_client.set_cookie("session", previous_cookie)
        self.assertIn("error=login_required", old_client.get("/mypage").location)
        options = self.supabase_factory.call_args.kwargs["options"]
        self.assertEqual(options.flow_type, "pkce")
        self.assertFalse(options.auto_refresh_token)
        self.assertTrue(options.persist_session)
        self.assertTrue(hasattr(options.storage, "get_item"))
        self.assertTrue(hasattr(options.storage, "set_item"))
        self.assertTrue(hasattr(options.storage, "remove_item"))

    def test_navigation_reflects_login_across_pages(self):
        response = self.client.get("/auth/login")
        self.assertNotIn("로그아웃".encode(), response.data)
        self.supabase.auth.sign_in_with_password.return_value = self.result
        self.post("/auth/login", {"email": "user@example.com", "password": "pw"})
        with patch("routes.main.create_client") as factory:
            factory.return_value.table.return_value.select.return_value.eq.return_value.eq.return_value.limit.return_value.execute.return_value.data = []
            home = self.client.get("/")
        self.assertIn('action="/auth/logout"'.encode(), home.data)
        self.assertIn("로그아웃".encode(), home.data)
        self.assertIn("로그아웃".encode(), self.client.get("/mypage").data)
        self.assertEqual(self.client.get("/mypage").status_code, 200)

    def test_mypage_displays_profile_and_three_tabs(self):
        self.supabase.auth.sign_in_with_password.return_value = self.result
        self.post("/auth/login", {"email": "user@example.com", "password": "pw"})
        query = self.supabase.table.return_value.select.return_value.eq.return_value
        query.execute.return_value.data = [{
            "full_name": "홍길동", "email": "user@example.com", "phone": "010-1234-5678"
        }]

        response = self.client.get("/mypage")
        html = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.supabase.table.assert_any_call("profiles")
        self.supabase.table.return_value.select.assert_any_call("full_name,email,phone")
        self.supabase.table.return_value.select.return_value.eq.assert_any_call("id", "user-1")
        for text in ("홍길동", "user@example.com", "010-1234-5678",
                     "내 정보", "주문 내역", "환불 내역",
                     "아직 주문 내역이 없습니다", "아직 환불 내역이 없습니다"):
            self.assertIn(text, html)
        self.assertEqual(html.count('data-bs-toggle="tab"'), 3)
        self.assertIn('name="full_name" value="홍길동"', html)
        self.assertIn('name="phone" type="tel" value="010-1234-5678"', html)
        self.assertIn('class="btn btn-dark" disabled', html)
        self.assertIn("정보 수정 기능은 준비 중입니다.", html)
        self.assertNotIn("이 페이지는 실습이 진행되며 내용이 채워집니다", html)

    def test_mypage_displays_user_orders_and_only_offers_refund_for_delivered(self):
        self.supabase.auth.sign_in_with_password.return_value = self.result
        self.post("/auth/login", {"email": "user@example.com", "password": "pw"})

        profile_query = Mock()
        profile_query.select.return_value = profile_query
        profile_query.eq.return_value = profile_query
        profile_query.execute.return_value = SimpleNamespace(data=[{
            "full_name": "사용자", "email": "user@example.com", "phone": None,
        }])
        orders_query = Mock()
        orders_query.select.return_value = orders_query
        orders_query.eq.return_value = orders_query
        orders_query.order.return_value = orders_query
        orders_query.execute.return_value = SimpleNamespace(data=[
            {
                "id": "order-new", "order_number": "20261230-NEW",
                "created_at": "2026-12-30T00:00:00+00:00",
                "total_amount": 28000, "shipping_fee": 3000, "status": "delivered",
            },
            {
                "id": "order-old", "order_number": "20261229-OLD",
                "created_at": "2026-12-29T00:00:00+00:00",
                "total_amount": 12000, "shipping_fee": 3000, "status": "shipped",
            },
        ])
        items_query = Mock()
        items_query.select.return_value = items_query
        items_query.in_.return_value = items_query
        items_query.execute.return_value = SimpleNamespace(data=[{
            "order_id": "order-new", "product_name": "린넨 셔츠",
            "color": "아이보리", "size": "M", "quantity": 2, "price": 12500,
        }])
        refunds_query = Mock()
        refunds_query.select.return_value = refunds_query
        refunds_query.eq.return_value = refunds_query
        refunds_query.order.return_value = refunds_query
        refunds_query.execute.return_value = SimpleNamespace(data=[])
        self.supabase.table.side_effect = {
            "profiles": profile_query,
            "orders": orders_query,
            "order_items": items_query,
            "refunds": refunds_query,
        }.get

        response = self.client.get("/mypage")
        html = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200)
        self.assertLess(html.index("20261230-NEW"), html.index("20261229-OLD"))
        self.assertIn("2026-12-30T00:00:00+00:00", html)
        self.assertIn("28,000원", html)
        self.assertIn("12,000원", html)
        self.assertIn("text-bg-success", html)
        self.assertIn("text-bg-info", html)
        self.assertIn("린넨 셔츠", html)
        self.assertIn("아이보리 / M · 2개", html)
        self.assertIn("개당 12,500원", html)
        self.assertEqual(html.count("환불 신청"), 1)
        self.assertIn('data-bs-target="#refundModal"', html)
        self.assertIn('data-product-total="25000"', html)
        self.assertIn('data-shipping-fee="3000"', html)
        self.assertIn('id="refund-estimate"', html)
        self.assertIn('name="category"', html)
        self.assertIn('name="reason"', html)
        self.assertIn('refundCategory.addEventListener("change", updateRefundEstimate)', html)
        orders_query.eq.assert_called_once_with("profile_id", "user-1")
        orders_query.order.assert_called_once_with("created_at", desc=True)
        items_query.in_.assert_called_once_with("order_id", ["order-new", "order-old"])

    def test_mypage_displays_refund_history_and_statuses(self):
        self.supabase.auth.sign_in_with_password.return_value = self.result
        self.post("/auth/login", {"email": "user@example.com", "password": "pw"})
        refunds_query = Mock()
        refunds_query.select.return_value = refunds_query
        refunds_query.eq.return_value = refunds_query
        refunds_query.order.return_value = refunds_query
        refunds_query.execute.return_value = SimpleNamespace(data=[
            {"created_at": "2026-12-30", "amount": 25000, "status": "requested",
             "orders": {"order_number": "ORDER-NEW"}},
            {"created_at": "2026-12-29", "amount": 12000, "status": "approved",
             "orders": {"order_number": "ORDER-MID"}},
            {"created_at": "2026-12-28", "amount": 1000, "status": "rejected",
             "orders": None},
        ])
        self.supabase.table.side_effect = lambda name: (
            refunds_query if name == "refunds" else self.supabase.table.return_value
        )

        response = self.client.get("/mypage")
        html = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200)
        self.assertLess(html.index("2026-12-30"), html.index("2026-12-29"))
        self.assertLess(html.index("2026-12-29"), html.index("2026-12-28"))
        for value in ("ORDER-NEW", "ORDER-MID", "25,000원", "12,000원", "1,000원",
                      "주문 정보를 확인할 수 없습니다"):
            self.assertIn(value, html)
        self.assertIn('style="background-color: var(--bs-orange);">검토중', html)
        self.assertIn('class="badge text-bg-success">승인됨', html)
        self.assertIn('class="badge text-bg-secondary">반려됨', html)
        self.assertNotIn("아직 환불 내역이 없습니다", html)
        refunds_query.select.assert_called_once_with(
            "created_at,amount,status,orders(order_number)"
        )
        refunds_query.eq.assert_called_once_with("profile_id", "user-1")
        refunds_query.order.assert_called_once_with("created_at", desc=True)

    def test_mypage_reports_refund_query_errors(self):
        self.supabase.auth.sign_in_with_password.return_value = self.result
        self.post("/auth/login", {"email": "user@example.com", "password": "pw"})
        refunds_query = Mock()
        refunds_query.select.return_value.eq.return_value.order.return_value.execute.side_effect = (
            httpx.ConnectError("unavailable")
        )
        self.supabase.table.side_effect = lambda name: (
            refunds_query if name == "refunds" else self.supabase.table.return_value
        )
        with self.assertLogs(self.app.logger, level="WARNING"):
            response = self.client.get("/mypage")
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("아직 환불 내역이 없습니다", response.get_data(as_text=True))

    def test_mypage_reports_missing_profile_and_query_errors(self):
        self.supabase.auth.sign_in_with_password.return_value = self.result
        self.post("/auth/login", {"email": "user@example.com", "password": "pw"})
        response = self.client.get("/mypage")
        self.assertIn("프로필 정보를 찾을 수 없습니다.", response.get_data(as_text=True))
        query = self.supabase.table.return_value.select.return_value.eq.return_value
        query.execute.side_effect = httpx.ConnectError("unavailable")
        with self.assertLogs(self.app.logger, level="WARNING"):
            response = self.client.get("/mypage")
        self.assertEqual(response.status_code, 503)
        self.assertIn("내 정보를 불러오지 못했습니다", response.get_data(as_text=True))

    def test_password_change_visibility_follows_email_identity(self):
        self.supabase.auth.sign_in_with_password.return_value = self.result
        self.post("/auth/login", {"email": "user@example.com", "password": "pw"})
        self.supabase.table.return_value.select.return_value.eq.return_value.execute.return_value.data = [{
            "full_name": "사용자", "email": "user@example.com", "phone": None,
        }]
        user = self.supabase.auth.get_user.return_value.user
        for providers, visible in ((["email"], True), (["azure"], False),
                                   (["kakao"], False), (["kakao", "email"], True),
                                   ([], False)):
            with self.subTest(providers=providers):
                user.identities = [SimpleNamespace(provider=value) for value in providers]
                html = self.client.get("/mypage").get_data(as_text=True)
                self.assertEqual('action="/mypage/change-password"' in html, visible)
                if visible:
                    profile_tab = html.split('id="profile" role="tabpanel"', 1)[1].split(
                        '<section class="tab-pane fade" id="orders"', 1
                    )[0]
                    self.assertLess(profile_tab.index("내 정보 수정"), profile_tab.index("비밀번호 변경"))
                    for field in ("current_password", "new_password", "password_confirm"):
                        self.assertIn(f'name="{field}"', profile_tab)

    def test_password_change_verifies_user_and_keeps_authenticated_session(self):
        self.supabase.auth.sign_in_with_password.return_value = self.result
        self.post("/auth/login", {"email": "user@example.com", "password": "pw"})
        verifier = Mock()
        verifier.auth.sign_in_with_password.return_value = self.result
        self.supabase_factory.side_effect = lambda url, key, options: (
            self.supabase if options.persist_session else verifier
        )
        response = self.post("/mypage/change-password", {
            "current_password": "pw", "new_password": "new-password",
            "password_confirm": "new-password",
        })
        self.assertEqual(response.location, "/mypage?success=password_changed")
        verifier.auth.sign_in_with_password.assert_called_once_with({
            "email": "user@example.com", "password": "pw",
        })
        verifier.auth.sign_out.assert_called_once_with({"scope": "local"})
        self.supabase.auth.update_user.assert_called_once_with({"password": "new-password"})
        self.assertIn("비밀번호가 변경되었습니다", self.client.get(response.location).get_data(as_text=True))
        with self.client.session_transaction() as state:
            self.assertEqual(state["user_id"], "user-1")

    def test_password_change_rejects_bad_input_and_credentials(self):
        self.supabase.auth.sign_in_with_password.return_value = self.result
        self.post("/auth/login", {"email": "user@example.com", "password": "pw"})
        verifier = Mock()
        verifier.auth.sign_in_with_password.return_value = self.result
        self.supabase_factory.side_effect = lambda url, key, options: (
            self.supabase if options.persist_session else verifier
        )
        for data, error in (
            ({"current_password": "", "new_password": "new", "password_confirm": "new"}, "invalid_input"),
            ({"current_password": "pw", "new_password": "new", "password_confirm": "other"}, "password_mismatch"),
            ({"current_password": "pw", "new_password": "pw", "password_confirm": "pw"}, "same_password"),
        ):
            with self.subTest(error=error):
                response = self.post("/mypage/change-password", data)
                self.assertIn(f"error={error}", response.location)
                if error == "same_password":
                    self.assertIn(
                        "새로운 비밀번호가 현재 비밀번호와 동일합니다",
                        self.client.get(response.location).get_data(as_text=True),
                    )
                self.supabase.auth.update_user.assert_not_called()
        verifier.auth.sign_in_with_password.side_effect = AuthApiError(
            "invalid login", 400, "invalid_credentials"
        )
        response = self.post("/mypage/change-password", {
            "current_password": "bad", "new_password": "new", "password_confirm": "new",
        })
        self.assertIn("현재 비밀번호가 일치하지 않습니다", self.client.get(response.location).get_data(as_text=True))
        self.supabase.auth.update_user.assert_not_called()

    def test_password_change_rejects_social_csrf_and_mismatched_identity(self):
        self.assertIn("error=login_required", self.client.post("/mypage/change-password").location)
        self.supabase.auth.sign_in_with_password.return_value = self.result
        self.post("/auth/login", {"email": "user@example.com", "password": "pw"})
        self.assertEqual(self.client.get("/mypage/change-password").status_code, 405)
        data = {"current_password": "pw", "new_password": "new", "password_confirm": "new"}
        self.assertEqual(self.client.post("/mypage/change-password", data=data).status_code, 400)
        self.supabase.auth.get_user.return_value.user.identities = [SimpleNamespace(provider="kakao")]
        self.assertIn("error=unavailable", self.post("/mypage/change-password", data.copy()).location)
        self.supabase.auth.get_user.return_value.user.identities = [SimpleNamespace(provider="email")]
        verifier = Mock()
        verifier.auth.sign_in_with_password.return_value = auth_result(user_id="other-user")
        self.supabase_factory.side_effect = lambda url, key, options: (
            self.supabase if options.persist_session else verifier
        )
        self.assertIn("error=auth_error", self.post("/mypage/change-password", data.copy()).location)
        verifier.auth.sign_out.assert_called_once_with({"scope": "local"})
        self.supabase.auth.update_user.assert_not_called()

    def test_password_change_reports_supabase_policy_errors(self):
        self.supabase.auth.sign_in_with_password.return_value = self.result
        self.post("/auth/login", {"email": "user@example.com", "password": "pw"})
        verifier = Mock()
        verifier.auth.sign_in_with_password.return_value = self.result
        self.supabase_factory.side_effect = lambda url, key, options: (
            self.supabase if options.persist_session else verifier
        )
        self.supabase.auth.update_user.side_effect = AuthWeakPasswordError("weak", 422, ["length"])
        response = self.post("/mypage/change-password", {
            "current_password": "pw", "new_password": "x", "password_confirm": "x",
        })
        self.assertIn("Supabase 비밀번호 정책", self.client.get(response.location).get_data(as_text=True))

    def test_password_change_reports_verification_service_failure(self):
        self.supabase.auth.sign_in_with_password.return_value = self.result
        self.post("/auth/login", {"email": "user@example.com", "password": "pw"})
        verifier = Mock()
        verifier.auth.sign_in_with_password.side_effect = httpx.ConnectError("unavailable")
        self.supabase_factory.side_effect = lambda url, key, options: (
            self.supabase if options.persist_session else verifier
        )
        response = self.post("/mypage/change-password", {
            "current_password": "pw", "new_password": "new", "password_confirm": "new",
        })
        self.assertIn("error=auth_error", response.location)
        self.assertIn("요청을 처리하지 못했습니다", self.client.get(response.location).get_data(as_text=True))
        self.supabase.auth.update_user.assert_not_called()

    def test_logout_revokes_current_session_and_clears_server_state(self):
        self.supabase.auth.sign_in_with_password.return_value = self.result
        self.supabase.auth.set_session.return_value = self.result
        self.post("/auth/login", {"email": "user@example.com", "password": "pw"})
        previous_cookie = self.client.get_cookie("session").value
        response = self.post("/auth/logout", {})
        self.assertIn("success=logged_out", response.location)
        self.supabase.auth.sign_out.assert_called_once_with({"scope": "local"})
        self.assertIn("error=login_required", self.client.get("/mypage").location)
        old_client = self.app.test_client()
        old_client.set_cookie("session", previous_cookie)
        self.assertIn("error=login_required", old_client.get("/mypage").location)

    def test_logout_requires_csrf_and_post(self):
        self.supabase.auth.sign_in_with_password.return_value = self.result
        self.post("/auth/login", {"email": "user@example.com", "password": "pw"})
        self.assertEqual(self.client.get("/auth/logout").status_code, 405)
        self.assertEqual(self.client.post("/auth/logout").status_code, 400)
        self.assertEqual(self.client.get("/mypage").status_code, 200)
        self.supabase.auth.sign_out.assert_not_called()

    def test_logout_clears_local_session_when_supabase_fails(self):
        self.supabase.auth.sign_in_with_password.return_value = self.result
        self.supabase.auth.sign_out.side_effect = AuthApiError("failure", 500, None)
        self.post("/auth/login", {"email": "user@example.com", "password": "pw"})
        response = self.post("/auth/logout", {})
        self.assertIn("error=logout_partial", response.location)
        self.assertIn("error=login_required", self.client.get("/mypage").location)
        self.assertIn("인증 서버 로그아웃은 완료되지 않았습니다".encode(), self.client.get(response.location).data)

    def test_auth_storage_keeps_verifier_in_session_and_tokens_in_server_cache(self):
        stored = self.client.get("/_test-auth-storage?action=write")
        self.assertEqual(
            stored.get_data(as_text=True),
            'pkce-verifier|False|{"access_token":"access-secret","refresh_token":"refresh-secret"}',
        )
        resumed = self.client.get("/_test-auth-storage")
        self.assertEqual(resumed.get_data(as_text=True), stored.get_data(as_text=True))
        removed = self.client.get("/_test-auth-storage?action=remove")
        self.assertEqual(
            removed.get_data(as_text=True),
            '{"access_token":"access-secret","refresh_token":"refresh-secret"}'.join(
                ("|False|", "")
            ),
        )

    def test_unconfirmed_login_redirects_with_expected_error(self):
        self.supabase.auth.sign_in_with_password.side_effect = AuthApiError(
            "not confirmed", 400, "email_not_confirmed"
        )
        response = self.post("/auth/login", {"email": "user@example.com", "password": "pw"})
        self.assertIn("error=email_not_confirmed", response.location)
        self.assertIn("이메일 인증".encode(), self.client.get(response.location).data)

    def test_microsoft_route_starts_azure_oauth_with_pkce_storage(self):
        oauth_url = "https://example.supabase.co/auth/v1/authorize?provider=azure"

        def start_oauth(credentials):
            self.assertEqual(credentials["provider"], "azure")
            options = self.supabase_factory.call_args.kwargs["options"]
            options.storage.set_item(CODE_VERIFIER_KEY, "oauth-verifier")
            return SimpleNamespace(url=oauth_url)

        self.supabase.auth.sign_in_with_oauth.side_effect = start_oauth

        response = self.client.get("/auth/microsoft")

        self.assertEqual(response.location, oauth_url)
        self.supabase.auth.sign_in_with_oauth.assert_called_once_with({
            "provider": "azure",
            "options": {
                "redirect_to": "http://localhost/auth/callback",
                "scopes": "email",
            },
        })
        with self.client.session_transaction() as state:
            self.assertEqual(state[CODE_VERIFIER_KEY], "oauth-verifier")

    def test_kakao_route_starts_oauth_and_uses_shared_callback(self):
        oauth_url = "https://example.supabase.co/auth/v1/authorize?provider=kakao"

        def start_oauth(credentials):
            options = self.supabase_factory.call_args.kwargs["options"]
            options.storage.set_item(CODE_VERIFIER_KEY, "oauth-verifier")
            return SimpleNamespace(url=oauth_url)

        self.supabase.auth.sign_in_with_oauth.side_effect = start_oauth
        self.supabase.auth.exchange_code_for_session.return_value = auth_result(
            "kakao-user", "user@example.com"
        )

        response = self.client.get("/auth/kakao")

        self.assertEqual(response.location, oauth_url)
        self.supabase.auth.sign_in_with_oauth.assert_called_once_with({
            "provider": "kakao",
            "options": {
                "redirect_to": "http://localhost/auth/callback",
                "query_params": {"prompt": "login"},
            },
        })
        callback = self.client.get("/auth/callback?code=fake-code")
        self.assertEqual(callback.location, "/mypage")
        with self.client.session_transaction() as state:
            self.assertEqual(state["user_id"], "kakao-user")
            self.assertNotIn(CODE_VERIFIER_KEY, state)

    def test_kakao_authorization_url_requests_reauthentication(self):
        def unexpected_request(request):
            self.fail(f"예상하지 못한 HTTP 요청: {request.method}")

        with httpx.Client(transport=httpx.MockTransport(unexpected_request)) as http_client:
            def create_real_client(url, key, options):
                options.httpx_client = http_client
                return create_client(url, key, options=options)

            with patch("routes.auth.create_client", side_effect=create_real_client):
                response = self.client.get("/auth/kakao")

        parsed = urlparse(response.location)
        params = parse_qs(parsed.query)
        self.assertEqual(parsed.path, "/auth/v1/authorize")
        self.assertEqual(params.get("provider"), ["kakao"])
        self.assertEqual(params.get("prompt"), ["login"])
        self.assertEqual(params.get("redirect_to"), ["http://localhost/auth/callback"])
        self.assertEqual(params.get("code_challenge_method"), ["s256"])
        with self.client.session_transaction() as state:
            self.assertIn(CODE_VERIFIER_KEY, state)
            self.assertNotIn("user_id", state)

    def test_kakao_route_reports_oauth_failure(self):
        for result in (SimpleNamespace(url=None), AuthApiError("failure", 500, None)):
            with self.subTest(result=result):
                self.supabase.auth.sign_in_with_oauth.reset_mock()
                if isinstance(result, Exception):
                    self.supabase.auth.sign_in_with_oauth.side_effect = result
                else:
                    self.supabase.auth.sign_in_with_oauth.side_effect = None
                    self.supabase.auth.sign_in_with_oauth.return_value = result
                response = self.client.get("/auth/kakao")
                self.assertEqual(response.location, "/auth/login?error=kakao_oauth_failed")
                self.assertIn("카카오 로그인을 시작하지 못했습니다".encode(), self.client.get(response.location).data)

    def test_oauth_callback_exchanges_code_and_saves_user_identity(self):
        self.supabase.auth.exchange_code_for_session.return_value = auth_result(
            "microsoft-user", "user@example.com"
        )
        self.supabase.auth.get_session.return_value = (
            self.supabase.auth.exchange_code_for_session.return_value.session
        )
        self.supabase.auth.get_user.return_value.user.id = "microsoft-user"
        self.supabase.auth.get_user.return_value.user.identities = [
            SimpleNamespace(provider="azure")
        ]
        with self.client.session_transaction() as state:
            state[CODE_VERIFIER_KEY] = "oauth-verifier"

        response = self.client.get("/auth/callback?code=fake-code")

        self.assertEqual(response.location, "/mypage")
        self.supabase.auth.exchange_code_for_session.assert_called_once_with(
            {"auth_code": "fake-code"}
        )
        with self.client.session_transaction() as state:
            self.assertEqual(state["user_id"], "microsoft-user")
            self.assertEqual(state["email"], "user@example.com")
            self.assertNotIn(CODE_VERIFIER_KEY, state)
            self.assertNotIn("access_token", state)
            self.assertNotIn("refresh_token", state)
            stored = self.app.session_interface.cache.get(f"supabase-auth-session:{state.sid}")
            self.assertEqual(json.loads(stored)["refresh_token"], "refresh-secret")
        self.assertEqual(self.client.get("/mypage").status_code, 200)

    def test_oauth_callback_requires_code_and_matching_pkce_verifier(self):
        missing_code = self.client.get("/auth/callback")
        self.assertEqual(missing_code.location, "/auth/login?error=callback_failed")
        self.supabase.auth.exchange_code_for_session.assert_not_called()

        missing_verifier = self.client.get("/auth/callback?code=fake-code")
        self.assertEqual(
            missing_verifier.location, "/auth/login?error=callback_failed"
        )
        self.supabase.auth.exchange_code_for_session.assert_not_called()

        with self.client.session_transaction() as state:
            state[CODE_VERIFIER_KEY] = "oauth-verifier"
        failed_exchange = AuthApiError("sensitive provider detail", 400, None)
        self.supabase.auth.exchange_code_for_session.side_effect = failed_exchange
        with self.assertLogs(self.app.logger, level="WARNING") as captured:
            response = self.client.get("/auth/callback?code=fake-code")

        self.assertEqual(response.location, "/auth/login?error=callback_failed")
        self.assertNotIn("fake-code", captured.output[0])
        self.assertNotIn("sensitive provider detail", captured.output[0])
        with self.client.session_transaction() as state:
            self.assertNotIn(CODE_VERIFIER_KEY, state)

    def test_login_page_has_microsoft_oauth_link(self):
        response = self.client.get("/auth/login")
        self.assertIn(b'href="/auth/microsoft"', response.data)

    def test_login_page_has_kakao_oauth_link_and_icon(self):
        response = self.client.get("/auth/login")
        self.assertIn(b'href="/auth/kakao"', response.data)
        self.assertIn("카카오로 로그인".encode(), response.data)
        self.assertIn(b"bi-chat-fill", response.data)
        self.assertIn(b"bootstrap-icons", response.data)
        self.assertIn(b'class="btn w-100 mb-3"', response.data)
        self.assertIn(b"--bs-btn-color: #000; --bs-btn-bg: #FEE500", response.data)

    def test_signup_sends_redirect_and_shows_completion(self):
        response = self.post("/auth/signup", {
            "email": "user@example.com", "password": "pw", "password_confirm": "pw",
        })
        self.assertEqual(urlparse(response.location).path, "/auth/signup-complete")
        self.supabase.auth.sign_up.assert_called_once_with({
            "email": "user@example.com", "password": "pw",
            "options": {"email_redirect_to": "http://localhost/auth/confirm"},
        })
        self.assertIn("인증 메일을 보냈습니다".encode(), self.client.get(response.location).data)

    def test_signup_rejects_redirect_hostname_mismatch(self):
        with patch.dict(os.environ, {"SITE_URL": "https://different.example"}):
            response = self.post("/auth/signup", {
                "email": "user@example.com",
                "password": "pw",
                "password_confirm": "pw",
            })

        self.assertEqual(response.status_code, 503)
        self.assertIn("같은 호스트".encode(), response.data)
        self.supabase.auth.sign_up.assert_not_called()

    def test_signup_pkce_verifier_survives_until_code_exchange(self):
        def signup_with_verifier(_):
            options = self.supabase_factory.call_args.kwargs["options"]
            options.storage.set_item(
                "supabase.auth.token-code-verifier", "signup-verifier"
            )

        self.supabase.auth.sign_up.side_effect = signup_with_verifier
        self.supabase.auth.exchange_code_for_session.return_value = self.result
        signup = self.post("/auth/signup", {
            "email": "user@example.com", "password": "pw", "password_confirm": "pw",
        })
        self.assertEqual(urlparse(signup.location).path, "/auth/signup-complete")
        with self.client.session_transaction() as state:
            self.assertEqual(
                state["supabase.auth.token-code-verifier"], "signup-verifier"
            )

        response = self.client.get("/auth/confirm?code=fake-code")

        self.assertEqual(response.location, "/mypage")
        self.supabase.auth.exchange_code_for_session.assert_called_once_with(
            {"auth_code": "fake-code"}
        )
        with self.client.session_transaction() as state:
            self.assertEqual(state["user_id"], "user-1")
            self.assertNotIn("supabase.auth.token-code-verifier", state)
            self.assertNotIn("access_token", state)
            self.assertNotIn("refresh_token", state)

    def test_pkce_confirmation_requires_verifier_and_rejects_mixed_link(self):
        response = self.client.get("/auth/confirm?code=fake-code")
        self.assertIn("error=invalid_link", response.location)

        with self.client.session_transaction() as state:
            state["supabase.auth.token-code-verifier"] = "signup-verifier"
        response = self.client.get(
            "/auth/confirm?code=fake-code&token_hash=hash&type=email"
        )
        self.assertIn("error=invalid_link", response.location)
        self.supabase.auth.exchange_code_for_session.assert_not_called()

    def test_signup_failure_logs_auth_code_without_error_message(self):
        self.supabase.auth.sign_up.side_effect = AuthApiError(
            "sensitive error details", 422, "email_address_invalid"
        )
        with self.assertLogs(self.app.logger, level="WARNING") as captured:
            response = self.post("/auth/signup", {
                "email": "user@example.com",
                "password": "pw",
                "password_confirm": "pw",
            })

        self.assertIn("error=auth_error", response.location)
        self.assertIn("status=422", captured.output[0])
        self.assertIn("code=email_address_invalid", captured.output[0])
        self.assertNotIn("sensitive error details", captured.output[0])
        self.assertNotIn("user@example.com", captured.output[0])

    def test_signup_reports_email_send_rate_limit(self):
        self.supabase.auth.sign_up.side_effect = AuthApiError(
            "sensitive error details", 429, "over_email_send_rate_limit"
        )
        with self.assertLogs(self.app.logger, level="WARNING") as captured:
            response = self.post("/auth/signup", {
                "email": "user@example.com",
                "password": "pw",
                "password_confirm": "pw",
            })

        self.assertEqual(response.location, "/auth/signup?error=email_rate_limited")
        self.assertIn("이메일 발송 요청이 많아".encode(), self.client.get(response.location).data)
        self.assertIn("code=over_email_send_rate_limit", captured.output[0])
        self.assertNotIn("sensitive error details", captured.output[0])
        self.supabase.auth.sign_up.assert_called_once()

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

    def test_confirmation_fragment_token_requires_manual_login(self):
        response = self.client.get("/auth/confirm")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.supabase.auth.get_user.return_value = SimpleNamespace(
            user=SimpleNamespace(email_confirmed_at="2026-01-01")
        )
        response = self.post("/auth/confirm", {"access_token": "access-secret"})
        self.assertIn("success=email_confirmed", response.location)
        self.supabase.auth.get_user.assert_called_once_with("access-secret")
        with self.client.session_transaction() as state:
            self.assertNotIn("user_id", state)
            self.assertNotIn("access_token", state)
            self.assertNotIn("refresh_token", state)
        self.assertIn("error=login_required", self.client.get("/mypage").location)
        self.assertIn("이메일 인증이 완료되었습니다".encode(), self.client.get(response.location).data)

    def test_confirmation_rejects_unconfirmed_user(self):
        self.supabase.auth.get_user.return_value = SimpleNamespace(
            user=SimpleNamespace(email_confirmed_at=None)
        )
        response = self.post("/auth/confirm", {"access_token": "access-secret"})
        self.assertIn("error=invalid_link", response.location)
        with self.client.session_transaction() as state:
            self.assertNotIn("user_id", state)

    def test_confirmation_rejects_invalid_access_token(self):
        self.supabase.auth.get_user.side_effect = AuthApiError("invalid", 401, None)
        response = self.post("/auth/confirm", {"access_token": "invalid"})
        self.assertIn("error=invalid_link", response.location)
        with self.client.session_transaction() as state:
            self.assertNotIn("user_id", state)

    def test_confirmation_requires_token_and_csrf(self):
        response = self.client.post("/auth/confirm", data={"access_token": "access-secret"})
        self.assertEqual(response.status_code, 400)
        response = self.post("/auth/confirm", {})
        self.assertIn("error=invalid_link", response.location)
        self.supabase.auth.get_user.assert_not_called()

    def test_forgot_password_sends_recovery_link(self):
        response = self.post("/auth/forgot-password", {"email": "user@example.com"})
        self.assertIn("success=reset_sent", response.location)
        self.supabase.auth.reset_password_for_email.assert_called_once_with(
            "user@example.com", {"redirect_to": "http://localhost/auth/reset-password"}
        )

    def test_password_recovery_pkce_verifier_is_consumed_before_reset_form(self):
        with self.client.session_transaction() as state:
            state["supabase.auth.token-code-verifier"] = (
                "recovery-verifier/PASSWORD_RECOVERY"
            )
        self.supabase.auth.exchange_code_for_session.return_value = self.result

        response = self.client.get("/auth/reset-password?code=fake-recovery-code")

        self.assertEqual(response.location, "/auth/reset-password")
        self.supabase.auth.exchange_code_for_session.assert_called_once_with(
            {"auth_code": "fake-recovery-code"}
        )
        with self.client.session_transaction() as state:
            self.assertTrue(state["password_recovery"])
            self.assertNotIn("supabase.auth.token-code-verifier", state)
            self.assertNotIn("user_id", state)
            self.assertNotIn("access_token", state)
            self.assertNotIn("refresh_token", state)

    def test_recovery_is_not_login_and_password_update_clears_session(self):
        self.supabase.auth.verify_otp.return_value = self.result
        response = self.client.get("/auth/confirm?token_hash=hash&type=recovery")
        self.assertEqual(urlparse(response.location).path, "/auth/reset-password")
        self.assertIn("error=login_required", self.client.get("/mypage").location)
        response = self.post("/auth/reset-password", {
            "password": "new-password", "password_confirm": "new-password",
        })
        self.assertIn("success=password_changed", response.location)
        self.supabase.auth.update_user.assert_called_once_with({"password": "new-password"})
        with self.client.session_transaction() as state:
            self.assertNotIn("access_token", state)
            self.assertNotIn("password_recovery", state)
        self.assertIn("error=reset_required", self.client.get("/auth/reset-password").location)

    def test_failed_password_update_keeps_recovery_session_for_retry(self):
        self.supabase.auth.verify_otp.return_value = self.result
        self.supabase.auth.update_user.side_effect = AuthApiError("failure", 400, None)
        self.client.get("/auth/confirm?token_hash=hash&type=recovery")
        response = self.post("/auth/reset-password", {
            "password": "new-password", "password_confirm": "new-password",
        })
        self.assertIn("error=auth_error", response.location)
        with self.client.session_transaction() as state:
            self.assertTrue(state["password_recovery"])
            self.assertNotIn("access_token", state)
            self.assertNotIn("refresh_token", state)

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

    def test_missing_auth_configuration_disables_auth(self):
        with patch.dict(os.environ, {}, clear=True), patch("app_factory.load_dotenv"):
            app = create_app()
        self.assertEqual(app.test_client().get("/auth/login").status_code, 503)
        client = app.test_client()
        with client.session_transaction() as state:
            state["user_id"] = "user-1"
        self.assertEqual(client.get("/mypage").status_code, 503)

    def test_flask_secret_key_enables_auth_with_default_session_storage(self):
        with patch.dict(os.environ, {
            "FLASK_SECRET_KEY": "test-flask-secret-key",
            "SUPABASE_URL": "https://example.supabase.co",
            "SUPABASE_PUBLISHABLE_KEY": "test-key",
        }, clear=True), patch("app_factory.load_dotenv"), patch(
            "flask_session.defaults.Defaults.SESSION_FILE_DIR", self.directory.name
        ):
            app = create_app()
        self.assertEqual(app.test_client().get("/auth/login").status_code, 200)

    def test_auth_uses_flask_session_default_directory_without_env_setting(self):
        with patch.dict(os.environ, {
            "SECRET_KEY": "test-secret-key",
            "HOME": self.directory.name,
            "WEBSITE_SITE_NAME": "vibe-fashion-test",
            "SUPABASE_URL": "https://example.supabase.co",
            "SUPABASE_PUBLISHABLE_KEY": "test-key",
        }, clear=True), patch("app_factory.load_dotenv"), patch(
            "flask_session.defaults.Defaults.SESSION_FILE_DIR", self.directory.name
        ):
            app = create_app()

        self.assertTrue(app.config["AUTH_ENABLED"])
        self.assertNotIn("SESSION_FILE_DIR", app.config)
        self.assertEqual(app.session_interface.cache._path, self.directory.name)
        self.assertEqual(app.config["SESSION_TYPE"], "filesystem")
        client = app.test_client()
        self.assertEqual(
            client.get(
                "/auth/login", base_url="https://vibe-fashion-test.azurewebsites.net"
            ).status_code,
            200,
        )
        self.assertTrue(app.config["SESSION_COOKIE_SECURE"])

    def test_local_session_cookie_does_not_require_site_url(self):
        with patch.dict(os.environ, {
            "SECRET_KEY": "test-secret-key",
            "SUPABASE_URL": "https://example.supabase.co",
            "SUPABASE_PUBLISHABLE_KEY": "test-key",
        }, clear=True), patch("app_factory.load_dotenv"), patch(
            "flask_session.defaults.Defaults.SESSION_FILE_DIR", self.directory.name
        ):
            app = create_app()

        self.assertFalse(app.config["SESSION_COOKIE_SECURE"])

    def test_https_site_url_sets_secure_cookie(self):
        with patch.dict(os.environ, {"SITE_URL": "https://localhost"}), patch(
            "app_factory.load_dotenv"
        ), patch("flask_session.defaults.Defaults.SESSION_FILE_DIR", self.directory.name):
            app = create_app()
        response = app.test_client().get("/auth/login", base_url="https://localhost")
        cookie = response.headers["Set-Cookie"]
        self.assertIn("Secure", cookie)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Lax", cookie)

    def test_azure_without_secret_key_keeps_auth_disabled(self):
        with patch.dict(os.environ, {
            "HOME": self.directory.name,
            "WEBSITE_INSTANCE_ID": "instance-test",
            "SUPABASE_URL": "https://example.supabase.co",
            "SUPABASE_PUBLISHABLE_KEY": "test-key",
        }, clear=True), patch("app_factory.load_dotenv"):
            app = create_app()

        self.assertFalse(app.config["AUTH_ENABLED"])
        self.assertEqual(app.test_client().get("/auth/login").status_code, 503)

    def test_auth_is_disabled_when_supabase_environment_is_missing(self):
        with patch.dict(os.environ, {
            "SECRET_KEY": "test-secret-key",
        }, clear=True), patch("app_factory.load_dotenv"):
            app = create_app()

        self.assertFalse(app.config["AUTH_ENABLED"])
        self.assertEqual(app.test_client().get("/auth/login").status_code, 503)

    def test_flask_secret_key_without_session_directory_uses_default(self):
        with patch.dict(os.environ, {
            "FLASK_SECRET_KEY": "test-flask-secret-key",
            "SUPABASE_URL": "https://example.supabase.co",
            "SUPABASE_PUBLISHABLE_KEY": "test-key",
        }, clear=True), patch("app_factory.load_dotenv"), patch(
            "flask_session.defaults.Defaults.SESSION_FILE_DIR", self.directory.name
        ):
            app = create_app()
        self.assertTrue(app.config["AUTH_ENABLED"])
        self.assertEqual(app.test_client().get("/auth/login").status_code, 200)

    def test_secret_key_takes_precedence_over_flask_secret_key(self):
        with patch.dict(os.environ, {
            "SECRET_KEY": "primary-secret",
            "FLASK_SECRET_KEY": "alternate-secret",
            "SUPABASE_URL": "https://example.supabase.co",
            "SUPABASE_PUBLISHABLE_KEY": "test-key",
        }, clear=True), patch("app_factory.load_dotenv"), patch(
            "flask_session.defaults.Defaults.SESSION_FILE_DIR", self.directory.name
        ):
            app = create_app()
        self.assertEqual(app.config["SECRET_KEY"], "primary-secret")


class SupabaseSessionIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        env = patch.dict(os.environ, {
            "SECRET_KEY": "test-secret",
            "SUPABASE_URL": "https://example.supabase.co",
            "SUPABASE_PUBLISHABLE_KEY": "publishable-key",
            "SITE_URL": "http://localhost",
        }, clear=True)
        env.start()
        self.addCleanup(env.stop)
        with patch("app_factory.load_dotenv"), patch(
            "flask_session.defaults.Defaults.SESSION_FILE_DIR", self.directory.name
        ):
            self.app = create_app()
        self.app.config["TESTING"] = True
        self.requests = []
        self.fail_refresh = False
        self.profiles = {}

        def supabase_request(req):
            self.requests.append(req)
            if req.url.path == "/auth/v1/token":
                body = json.loads(req.content)
                if req.url.params["grant_type"] == "refresh_token":
                    if self.fail_refresh:
                        return httpx.Response(400, json={
                            "code": "refresh_token_not_found", "msg": "invalid refresh token"
                        })
                    user_id = body["refresh_token"].removeprefix("refresh-")
                    return httpx.Response(200, json=self.token_response(user_id, refreshed=True))
                user_id = body["email"].split("@")[0]
                token = self.token_response(user_id)
                if body["password"] == "current":
                    token["access_token"] = f"reauth-{user_id}"
                    token["refresh_token"] = f"reauth-refresh-{user_id}"
                return httpx.Response(200, json=token)
            if req.url.path.startswith("/rest/v1/"):
                if req.url.path == "/rest/v1/profiles" and "id" in req.url.params:
                    user_id = req.url.params["id"].removeprefix("eq.")
                    profile = self.profiles.get(user_id)
                    return httpx.Response(200, json=[profile] if profile else [])
                return httpx.Response(200, json=[])
            if req.url.path == "/auth/v1/logout":
                return httpx.Response(204)
            if req.url.path == "/auth/v1/user":
                user_id = req.headers["authorization"].removeprefix("Bearer access-").removesuffix("-new")
                user = self.token_response(user_id)["user"]
                user["identities"] = [{
                    "id": user_id, "identity_id": user_id,
                    "user_id": user_id, "identity_data": {},
                    "provider": "email", "created_at": "2026-01-01T00:00:00Z",
                    "updated_at": "2026-01-01T00:00:00Z",
                }]
                return httpx.Response(200, json=user)
            return httpx.Response(404, json={"message": "unexpected request"})

        transport = httpx.MockTransport(supabase_request)
        http_client = httpx.Client(transport=transport)
        self.addCleanup(http_client.close)

        def client_factory(url, key, options):
            options.httpx_client = http_client
            return create_client(url, key, options=options)

        factory = patch("routes.auth.create_client", side_effect=client_factory)
        factory.start()
        self.addCleanup(factory.stop)

        def private_data(table):
            g.supabase.table(table).select("*").execute()
            return "ok"

        self.app.add_url_rule("/_test-private/<table>", view_func=private_data)

    @staticmethod
    def token_response(user_id, refreshed=False):
        return {
            "access_token": f"access-{user_id}" + ("-new" if refreshed else ""),
            "refresh_token": f"refresh-{user_id}" + ("-new" if refreshed else ""),
            "expires_in": 3600,
            "expires_at": int(time.time()) + (3600 if refreshed or user_id != "expired" else -10),
            "token_type": "bearer",
            "user": {
                "id": user_id,
                "email": f"{user_id}@example.com",
                "app_metadata": {},
                "user_metadata": {},
                "aud": "authenticated",
                "created_at": "2026-01-01T00:00:00Z",
                "identities": [],
            },
        }

    def login(self, client, user_id):
        client.get("/auth/login")
        with client.session_transaction() as state:
            csrf_token = state["csrf_token"]
        return client.post("/auth/login", data={
            "email": f"{user_id}@example.com", "password": "pw", "csrf_token": csrf_token
        })

    def test_user_clients_send_isolated_jwts_to_private_tables(self):
        first = self.app.test_client()
        second = self.app.test_client()
        self.login(first, "one")
        self.login(second, "two")
        for table in ("profiles", "carts", "orders", "refunds"):
            self.assertEqual(first.get(f"/_test-private/{table}").status_code, 200)
            self.assertEqual(second.get(f"/_test-private/{table}").status_code, 200)
        requests = [req for req in self.requests if req.url.path.startswith("/rest/v1/")]
        self.assertEqual(len(requests), 8)
        for index, req in enumerate(requests):
            self.assertEqual(req.headers["apikey"], "publishable-key")
            self.assertEqual(req.headers["authorization"], f"Bearer access-{'one' if index % 2 == 0 else 'two'}")

    def test_mypage_queries_each_users_profile_with_their_jwt(self):
        self.profiles = {
            "one": {"full_name": "첫 사용자", "email": "one@example.com", "phone": None},
            "two": {"full_name": "둘째 사용자", "email": "two@example.com", "phone": "010-2222-2222"},
        }
        for user_id, other in (("one", "two"), ("two", "one")):
            client = self.app.test_client()
            self.login(client, user_id)
            response = client.get("/mypage")
            html = response.get_data(as_text=True)
            self.assertEqual(response.status_code, 200)
            self.assertIn(self.profiles[user_id]["full_name"], html)
            self.assertNotIn(self.profiles[other]["full_name"], html)
        requests = [req for req in self.requests if req.url.path == "/rest/v1/profiles"]
        self.assertEqual(len(requests), 2)
        for req, user_id in zip(requests, ("one", "two")):
            self.assertEqual(req.headers["apikey"], "publishable-key")
            self.assertEqual(req.headers["authorization"], f"Bearer access-{user_id}")
            self.assertEqual(req.url.params["id"], f"eq.{user_id}")

    def test_mypage_queries_refunds_with_each_users_jwt(self):
        for user_id in ("one", "two"):
            client = self.app.test_client()
            self.login(client, user_id)
            self.assertEqual(client.get("/mypage").status_code, 200)
        requests = [req for req in self.requests if req.url.path == "/rest/v1/refunds"]
        self.assertEqual(len(requests), 2)
        for req, user_id in zip(requests, ("one", "two")):
            self.assertEqual(req.headers["apikey"], "publishable-key")
            self.assertEqual(req.headers["authorization"], f"Bearer access-{user_id}")
            self.assertEqual(req.url.params["profile_id"], f"eq.{user_id}")
            self.assertEqual(req.url.params["order"], "created_at.desc")
            self.assertEqual(
                req.url.params["select"], "created_at,amount,status,orders(order_number)"
            )

    def test_password_change_uses_isolated_reauthentication_and_original_jwt(self):
        client = self.app.test_client()
        self.login(client, "one")
        with client.session_transaction() as state:
            csrf_token = state["csrf_token"]
            cache_key = f"supabase-auth-session:{state.sid}"
        response = client.post("/mypage/change-password", data={
            "csrf_token": csrf_token, "current_password": "current",
            "new_password": "new-password", "password_confirm": "new-password",
        })
        self.assertEqual(response.location, "/mypage?success=password_changed")
        logout = [req for req in self.requests if req.url.path == "/auth/v1/logout"]
        self.assertEqual(len(logout), 1)
        self.assertEqual(logout[0].headers["authorization"], "Bearer reauth-one")
        updates = [req for req in self.requests if req.url.path == "/auth/v1/user" and req.method == "PUT"]
        self.assertEqual(len(updates), 1)
        self.assertEqual(updates[0].headers["authorization"], "Bearer access-one")
        self.assertEqual(json.loads(updates[0].content), {"password": "new-password"})
        stored = json.loads(self.app.session_interface.cache.get(cache_key))
        self.assertEqual(stored["access_token"], "access-one")
        self.assertEqual(stored["refresh_token"], "refresh-one")
        self.assertEqual(client.get("/mypage").status_code, 200)

    def test_expired_session_refreshes_and_persists_both_tokens(self):
        client = self.app.test_client()
        login = self.login(client, "expired")
        self.assertNotIn("access-expired", login.headers["Set-Cookie"])
        self.assertNotIn("refresh-expired", login.headers["Set-Cookie"])
        self.assertEqual(client.get("/_test-private/profiles").status_code, 200)
        self.assertEqual(client.get("/_test-private/carts").status_code, 200)
        refreshes = [req for req in self.requests if req.url.params.get("grant_type") == "refresh_token"]
        self.assertEqual(len(refreshes), 1)
        self.assertEqual(json.loads(refreshes[0].content)["refresh_token"], "refresh-expired")
        requests = [req for req in self.requests if req.url.path.startswith("/rest/v1/")]
        self.assertTrue(all(req.headers["authorization"] == "Bearer access-expired-new" for req in requests))
        with client.session_transaction() as state:
            stored = self.app.session_interface.cache.get(f"supabase-auth-session:{state.sid}")
            self.assertNotIn("access_token", state)
            self.assertNotIn("refresh_token", state)
        self.assertEqual(json.loads(stored)["refresh_token"], "refresh-expired-new")

    def test_failed_refresh_clears_session_and_requires_login(self):
        client = self.app.test_client()
        self.login(client, "expired")
        old_cookie = client.get_cookie("session").value
        with client.session_transaction() as state:
            cache_key = f"supabase-auth-session:{state.sid}"
        self.fail_refresh = True
        with self.assertLogs(self.app.logger, level="WARNING") as logs:
            response = client.get("/_test-private/profiles")
        self.assertIn("error=session_expired", response.location)
        self.assertNotIn("refresh-expired", " ".join(logs.output))
        self.assertIsNone(self.app.session_interface.cache.get(cache_key))
        self.assertFalse(any(req.url.path.startswith("/rest/v1/") for req in self.requests))
        old_client = self.app.test_client()
        old_client.set_cookie("session", old_cookie)
        self.assertIn("error=login_required", old_client.get("/mypage").location)

    def test_missing_or_mismatched_auth_session_is_rejected(self):
        for action in ("missing", "mismatched"):
            with self.subTest(action=action):
                client = self.app.test_client()
                self.login(client, "one")
                with client.session_transaction() as state:
                    if action == "missing":
                        self.app.session_interface.cache.delete(
                            f"supabase-auth-session:{state.sid}"
                        )
                    else:
                        state["user_id"] = "another-user"
                response = client.get("/_test-private/profiles")
                self.assertIn("error=session_expired", response.location)
                self.assertIn("error=login_required", client.get("/mypage").location)
        self.assertFalse(any(req.url.path.startswith("/rest/v1/") for req in self.requests))

    def test_logout_revokes_sdk_session_and_removes_server_tokens(self):
        client = self.app.test_client()
        self.login(client, "one")
        previous_cookie = client.get_cookie("session").value
        with client.session_transaction() as state:
            csrf_token = state["csrf_token"]
            cache_key = f"supabase-auth-session:{state.sid}"
        response = client.post("/auth/logout", data={"csrf_token": csrf_token})
        self.assertIn("success=logged_out", response.location)
        logout_requests = [req for req in self.requests if req.url.path == "/auth/v1/logout"]
        self.assertEqual(len(logout_requests), 1)
        self.assertEqual(logout_requests[0].headers["authorization"], "Bearer access-one")
        self.assertIsNone(self.app.session_interface.cache.get(cache_key))
        old_client = self.app.test_client()
        old_client.set_cookie("session", previous_cookie)
        self.assertIn("error=login_required", old_client.get("/mypage").location)


if __name__ == "__main__":
    unittest.main()
