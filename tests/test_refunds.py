import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from flask import Flask, g, session
from postgrest.exceptions import APIError

from routes.main import main
from routes.auth import auth


class RefundRouteTests(unittest.TestCase):
    def setUp(self):
        app = Flask(__name__, template_folder="../templates")
        app.register_blueprint(main)
        app.register_blueprint(auth)
        app.add_url_rule("/mypage", endpoint="mypage", view_func=lambda: "")
        app.config["TESTING"] = True
        app.config["SECRET_KEY"] = "test-secret"
        self.supabase = Mock()

        @app.before_request
        def attach_authenticated_supabase_client():
            if session.get("user_id"):
                g.supabase = self.supabase

        self.client = app.test_client()
        with self.client.session_transaction() as state:
            state["user_id"] = "user-1"
            state["csrf_token"] = "csrf-test"

    def configure_refund_request(self, order_status="delivered", existing_refund=None):
        order_query = Mock()
        order_query.select.return_value = order_query
        order_query.eq.return_value = order_query
        order_query.limit.return_value = order_query
        order_query.execute.return_value = SimpleNamespace(
            data=[{
                "id": "order-1",
                "profile_id": "user-1",
                "status": order_status,
            }]
        )

        refunds_query = Mock()
        refunds_query.select.return_value = refunds_query
        refunds_query.eq.return_value = refunds_query
        refunds_query.limit.return_value = refunds_query
        refunds_query.insert.return_value = refunds_query
        responses = [
            SimpleNamespace(data=[existing_refund] if existing_refund else [])
        ]
        if existing_refund is None:
            responses.append(SimpleNamespace(data=[]))
        refunds_query.execute.side_effect = responses
        self.supabase.table.side_effect = {
            "orders": order_query,
            "refunds": refunds_query,
        }.get
        return order_query, refunds_query

    @staticmethod
    def successful_service_client():
        service_client = Mock()
        service_client.rpc.return_value.execute.return_value = SimpleNamespace(
            data=[{"refund_id": "refund-1", "amount": "22000"}]
        )
        return service_client

    def test_refund_insert_uses_only_user_fields_then_calls_server_rpc(self):
        _, refunds_query = self.configure_refund_request()
        service_client = self.successful_service_client()

        with (
            patch.dict(
                os.environ,
                {
                    "SUPABASE_URL": "https://example.supabase.co",
                    "SUPABASE_SECRET_KEY": "server-only-test-key",
                },
            ),
            patch("routes.main.create_client", return_value=service_client) as factory,
        ):
            response = self.client.post(
                "/order/order-1/refund",
                data={
                    "csrf_token": "csrf-test",
                    "category": "상품불량",
                    "reason": "봉제선이 풀렸습니다",
                },
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/mypage?success=refund_requested")
        self.assertEqual(
            refunds_query.insert.call_args.args[0],
            {
                "profile_id": "user-1",
                "order_id": "order-1",
                "category": "상품불량",
                "reason": "봉제선이 풀렸습니다",
            },
        )
        factory.assert_called_once_with(
            "https://example.supabase.co", "server-only-test-key"
        )
        service_client.rpc.assert_called_once_with(
            "process_order_refund",
            {
                "p_profile_id": "user-1",
                "p_order_id": "order-1",
                "p_category": "상품불량",
                "p_reason": "봉제선이 풀렸습니다",
            },
        )

    def test_existing_same_requested_application_is_retried_without_insert(self):
        _, refunds_query = self.configure_refund_request(
            order_status="refund_requested",
            existing_refund={
                "id": "refund-1",
                "category": "기타",
                "reason": "주문 실수",
            },
        )
        service_client = self.successful_service_client()

        with (
            patch.dict(
                os.environ,
                {
                    "SUPABASE_URL": "https://example.supabase.co",
                    "SUPABASE_SECRET_KEY": "server-only-test-key",
                },
            ),
            patch("routes.main.create_client", return_value=service_client),
        ):
            response = self.client.post(
                "/order/order-1/refund",
                data={
                    "csrf_token": "csrf-test",
                    "category": "기타",
                    "reason": "주문 실수",
                },
            )

        self.assertEqual(response.status_code, 302)
        refunds_query.insert.assert_not_called()
        service_client.rpc.assert_called_once()

    def test_different_existing_request_is_rejected_without_server_processing(self):
        _, refunds_query = self.configure_refund_request(
            existing_refund={
                "id": "refund-1",
                "category": "기타",
                "reason": "주문 실수",
            }
        )

        with (
            patch.dict(
                os.environ,
                {
                    "SUPABASE_URL": "https://example.supabase.co",
                    "SUPABASE_SECRET_KEY": "server-only-test-key",
                },
            ),
            patch("routes.main.create_client") as factory,
        ):
            response = self.client.post(
                "/order/order-1/refund",
                data={
                    "csrf_token": "csrf-test",
                    "category": "상품불량",
                    "reason": "봉제선이 풀렸습니다",
                },
            )

        self.assertEqual(response.status_code, 409)
        self.assertIn("이미 처리 중인 환불 신청".encode(), response.data)
        refunds_query.insert.assert_not_called()
        factory.assert_not_called()

    def test_server_rpc_failure_is_not_reported_as_success_and_can_be_retried(self):
        self.configure_refund_request()
        service_client = self.successful_service_client()
        service_client.rpc.return_value.execute.side_effect = APIError(
            {"code": "57014"}
        )

        with (
            patch.dict(
                os.environ,
                {
                    "SUPABASE_URL": "https://example.supabase.co",
                    "SUPABASE_SECRET_KEY": "server-only-test-key",
                },
            ),
            patch("routes.main.create_client", return_value=service_client),
        ):
            response = self.client.post(
                "/order/order-1/refund",
                data={
                    "csrf_token": "csrf-test",
                    "category": "배송오류",
                    "reason": "다른 주소로 배송되었습니다",
                },
            )

        self.assertEqual(response.status_code, 503)
        self.assertIn("같은 내용으로 다시 시도".encode(), response.data)
        self.assertIn('name="category"'.encode(), response.data)
        self.assertNotIn("/mypage?success=refund_requested".encode(), response.data)

    def test_non_delivered_order_is_rejected_before_refund_query(self):
        order_query, _ = self.configure_refund_request(order_status="paid")

        with patch("routes.main.create_client") as factory:
            response = self.client.post(
                "/order/order-1/refund",
                data={
                    "csrf_token": "csrf-test",
                    "category": "기타",
                    "reason": "주문 실수",
                },
            )

        self.assertEqual(response.status_code, 409)
        self.assertIn("배송 완료된 주문만".encode(), response.data)
        self.assertEqual(
            [call.args[0] for call in self.supabase.table.call_args_list],
            ["orders"],
        )
        order_query.execute.assert_called_once()
        factory.assert_not_called()

    def test_order_not_owned_by_user_is_rejected_before_refund_lookup(self):
        order_query, _ = self.configure_refund_request()
        order_query.execute.return_value = SimpleNamespace(data=[])

        with patch("routes.main.create_client") as factory:
            response = self.client.post(
                "/order/order-other/refund",
                data={
                    "csrf_token": "csrf-test",
                    "category": "기타",
                    "reason": "주문 실수",
                },
            )

        self.assertEqual(response.status_code, 404)
        self.assertIn("본인 주문을 찾을 수 없습니다.".encode(), response.data)
        self.assertEqual(
            [call.args[0] for call in self.supabase.table.call_args_list],
            ["orders"],
        )
        factory.assert_not_called()
