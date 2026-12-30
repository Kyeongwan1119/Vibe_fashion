import base64
import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from flask import Flask, g, session
from postgrest.exceptions import APIError
import requests

from routes.main import main
from routes.auth import auth


class PaymentSuccessRouteTests(unittest.TestCase):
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
                "order_number": "20261230-ORDER",
                "status": "pending",
                "total_amount": "22000",
                "payment_key": None,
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

    @staticmethod
    def approved_response(status_code=200):
        response = Mock(status_code=status_code)
        response.json.return_value = {
            "status": "DONE",
            "paymentKey": "payment-key-1",
            "orderId": "order-1",
            "totalAmount": 22000,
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

    def request_success(self, amount="22000"):
        return self.client.get(
            "/payment/success",
            query_string={
                "paymentKey": "payment-key-1",
                "orderId": "order-1",
                "amount": amount,
            },
        )

    def test_confirms_payment_with_stable_idempotency_and_calls_completion_rpc(self):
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
                return_value=self.approved_response(),
            ) as toss_post,
        ):
            response = self.request_success()

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/order/complete/order-1")
        self.assertEqual(
            toss_post.call_args.kwargs["headers"]["Authorization"],
            "Basic {}".format(
                base64.b64encode(b"test_sk_secret:").decode("ascii")
            ),
        )
        self.assertEqual(
            toss_post.call_args.kwargs["headers"]["Idempotency-Key"],
            "payment-confirm-payment-key-1",
        )
        service_client.rpc.assert_called_once_with(
            "complete_payment",
            {
                "p_order_id": "order-1",
                "p_profile_id": "user-1",
                "p_payment_key": "payment-key-1",
                "p_amount": 22000,
            },
        )

    def test_rejects_fractional_krw_before_order_or_toss_requests(self):
        with (
            patch("routes.main.create_client") as service_factory,
            patch("routes.main.requests.post") as toss_post,
        ):
            response = self.request_success("22000.5")

        self.assertEqual(response.status_code, 400)
        self.assertIn("결제 금액 정보가 올바르지 않습니다.".encode(), response.data)
        self.supabase.table.assert_not_called()
        service_factory.assert_not_called()
        toss_post.assert_not_called()

    def test_rejects_amount_mismatch_before_creating_privileged_client(self):
        with (
            patch("routes.main.create_client") as service_factory,
            patch("routes.main.requests.post") as toss_post,
        ):
            response = self.request_success("22001")

        self.assertEqual(response.status_code, 409)
        self.assertIn("결제 금액이 현재 주문 금액과 일치하지 않습니다.".encode(), response.data)
        service_factory.assert_not_called()
        toss_post.assert_not_called()

    def test_recovers_ambiguous_approval_by_querying_toss_payment(self):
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
                side_effect=requests.Timeout("approval timed out"),
            ),
            patch(
                "routes.main.requests.get",
                return_value=self.approved_response(),
            ) as toss_get,
        ):
            response = self.request_success()

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            toss_get.call_args.args[0],
            "https://api.tosspayments.com/v1/payments/payment-key-1",
        )
        service_client.rpc.assert_called_once()

    def test_rpc_failure_records_recovery_required_without_success_redirect(self):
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
                return_value=self.approved_response(),
            ),
        ):
            response = self.request_success()

        self.assertEqual(response.status_code, 503)
        self.assertIn("결제 상태 확인 및 복구가 필요합니다.".encode(), response.data)
        recovery_query.update.assert_called_once_with(
            {
                "payment_recovery_required": True,
                "payment_recovery_reason": "completion_rpc_failed",
            }
        )

    def test_duplicate_paid_callback_skips_toss_and_returns_already_applied(self):
        service_client = Mock()
        self.configure_service_client(service_client, rpc_result="already_applied")
        self.order_query.execute.return_value = SimpleNamespace(
            data=[{
                "id": "order-1",
                "profile_id": "user-1",
                "order_number": "20261230-ORDER",
                "status": "paid",
                "total_amount": "22000",
                "payment_key": "payment-key-1",
            }]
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
            patch("routes.main.requests.post") as toss_post,
        ):
            response = self.request_success()

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/order/complete/order-1")
        toss_post.assert_not_called()
        service_client.rpc.assert_called_once()


if __name__ == "__main__":
    unittest.main()
