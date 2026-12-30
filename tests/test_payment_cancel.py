import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from flask import Flask, g, session
from postgrest.exceptions import APIError

from routes.main import main
from routes.auth import auth


class PaymentCancelRouteTests(unittest.TestCase):
    def setUp(self):
        app = Flask(__name__, template_folder="../templates")
        app.register_blueprint(main)
        app.register_blueprint(auth)
        app.config.update(
            TESTING=True,
            SECRET_KEY="test-secret",
            TOSS_PAYMENTS_ENABLED=True,
            TOSSPAYMENTS_SECRET_KEY="test_sk_secret",
        )
        app.add_url_rule("/mypage", endpoint="mypage", view_func=lambda: "")
        self.supabase = Mock()
        self.order_query = Mock()
        self.order_query.select.return_value = self.order_query
        self.order_query.eq.return_value = self.order_query
        self.order_query.limit.return_value = self.order_query
        self.order_query.execute.return_value = SimpleNamespace(
            data=[{
                "id": "order-1",
                "profile_id": "user-1",
                "status": "paid",
                "total_amount": "22000",
                "payment_key": "payment-key-1",
            }]
        )
        self.supabase.table.return_value = self.order_query

        @app.before_request
        def attach_authenticated_supabase_client():
            if session.get("user_id"):
                g.supabase = self.supabase

        self.client = app.test_client()
        with self.client.session_transaction() as state:
            state["user_id"] = "user-1"
            state["csrf_token"] = "csrf-test"

    @staticmethod
    def full_cancel_response(status_code=200):
        response = Mock(status_code=status_code)
        response.json.return_value = {
            "status": "CANCELED",
            "paymentKey": "payment-key-1",
            "orderId": "order-1",
            "totalAmount": 22000,
            "balanceAmount": 0,
            "cancels": [{"cancelStatus": "DONE", "cancelAmount": 22000}],
        }
        return response

    @staticmethod
    def configure_service_client(service_client, rpc_result="applied"):
        service_client.rpc.return_value.execute.return_value = SimpleNamespace(
            data=rpc_result
        )
        recovery_query = Mock()
        recovery_query.update.return_value = recovery_query
        recovery_query.eq.return_value = recovery_query
        recovery_query.select.return_value = recovery_query
        recovery_query.execute.return_value = SimpleNamespace(data=[{"id": "order-1"}])
        service_client.table.return_value = recovery_query
        return recovery_query

    def cancel_request(self):
        return self.client.post(
            "/payment/cancel/order-1",
            data={"csrf_token": "csrf-test"},
        )

    def test_failure_page_displays_provider_message_safely(self):
        response = self.client.get(
            "/payment/fail",
            query_string={"message": "<script>alert(1)</script>"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"&lt;script&gt;alert(1)&lt;/script&gt;", response.data)
        self.assertNotIn(b"<script>alert(1)</script>", response.data)

    def test_full_toss_cancellation_calls_cancel_rpc_and_redirects(self):
        service_client = Mock()
        self.configure_service_client(service_client)

        with (
            patch.dict(
                os.environ,
                {
                    "SUPABASE_URL": "https://example.supabase.co",
                    "SUPABASE_SECRET_KEY": "server-only-test-key",
                },
            ),
            patch("routes.main.create_client", return_value=service_client),
            patch(
                "routes.main.requests.post",
                return_value=self.full_cancel_response(),
            ) as toss_post,
        ):
            response = self.cancel_request()

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/mypage?success=payment_canceled")
        self.assertEqual(
            toss_post.call_args.args[0],
            "https://api.tosspayments.com/v1/payments/payment-key-1/cancel",
        )
        self.assertEqual(
            toss_post.call_args.kwargs["json"],
            {"cancelReason": "주문 전체 취소 요청"},
        )
        service_client.rpc.assert_called_once_with(
            "cancel_payment",
            {
                "p_order_id": "order-1",
                "p_profile_id": "user-1",
                "p_payment_key": "payment-key-1",
            },
        )

    def test_partial_or_ambiguous_toss_result_records_recovery_without_rpc(self):
        service_client = Mock()
        recovery_query = self.configure_service_client(service_client)
        response_data = self.full_cancel_response()
        response_data.json.return_value["balanceAmount"] = 100

        with (
            patch.dict(
                os.environ,
                {
                    "SUPABASE_URL": "https://example.supabase.co",
                    "SUPABASE_SECRET_KEY": "server-only-test-key",
                },
            ),
            patch("routes.main.create_client", return_value=service_client),
            patch("routes.main.requests.post", return_value=response_data),
        ):
            response = self.cancel_request()

        self.assertEqual(response.status_code, 503)
        self.assertIn("결제 상태 확인 및 복구가 필요합니다.".encode(), response.data)
        service_client.rpc.assert_not_called()
        recovery_query.update.assert_called_once_with(
            {
                "payment_recovery_required": True,
                "payment_recovery_reason": "cancellation_result_unknown",
            }
        )

    def test_toss_api_error_records_recovery_without_rpc(self):
        service_client = Mock()
        recovery_query = self.configure_service_client(service_client)
        toss_response = Mock(status_code=500)

        with (
            patch.dict(
                os.environ,
                {
                    "SUPABASE_URL": "https://example.supabase.co",
                    "SUPABASE_SECRET_KEY": "server-only-test-key",
                },
            ),
            patch("routes.main.create_client", return_value=service_client),
            patch("routes.main.requests.post", return_value=toss_response),
        ):
            response = self.cancel_request()

        self.assertEqual(response.status_code, 503)
        self.assertIn("결제 상태 확인 및 복구가 필요합니다.".encode(), response.data)
        service_client.rpc.assert_not_called()
        recovery_query.update.assert_called_once_with(
            {
                "payment_recovery_required": True,
                "payment_recovery_reason": "cancellation_api_error",
            }
        )

    def test_rpc_failure_records_recovery_and_does_not_report_success(self):
        service_client = Mock()
        recovery_query = self.configure_service_client(service_client)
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
            patch(
                "routes.main.requests.post",
                return_value=self.full_cancel_response(),
            ),
        ):
            response = self.cancel_request()

        self.assertEqual(response.status_code, 503)
        self.assertIn("결제 상태 확인 및 복구가 필요합니다.".encode(), response.data)
        self.assertNotIn("success=payment_canceled".encode(), response.data)
        recovery_query.update.assert_called_once_with(
            {
                "payment_recovery_required": True,
                "payment_recovery_reason": "cancellation_rpc_failed",
            }
        )

    def test_already_applied_cancel_rpc_is_successful(self):
        service_client = Mock()
        self.configure_service_client(service_client, rpc_result="already_applied")

        with (
            patch.dict(
                os.environ,
                {
                    "SUPABASE_URL": "https://example.supabase.co",
                    "SUPABASE_SECRET_KEY": "server-only-test-key",
                },
            ),
            patch("routes.main.create_client", return_value=service_client),
            patch(
                "routes.main.requests.post",
                return_value=self.full_cancel_response(),
            ),
        ):
            response = self.cancel_request()

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/mypage?success=payment_canceled")

    def test_non_paid_order_is_rejected_before_toss_or_service_call(self):
        self.order_query.execute.return_value = SimpleNamespace(
            data=[{
                "id": "order-1",
                "profile_id": "user-1",
                "status": "pending",
                "total_amount": "22000",
                "payment_key": None,
            }]
        )

        with (
            patch("routes.main.create_client") as service_factory,
            patch("routes.main.requests.post") as toss_post,
        ):
            response = self.cancel_request()

        self.assertEqual(response.status_code, 409)
        self.assertIn("결제 완료 상태의 주문만".encode(), response.data)
        service_factory.assert_not_called()
        toss_post.assert_not_called()


if __name__ == "__main__":
    unittest.main()
