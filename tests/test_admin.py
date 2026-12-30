import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from flask import g

import app as app_module
from app_factory import create_app


class DashboardQuery:
    def __init__(self, client, table):
        self.client = client
        self.table_name = table
        self.columns = None
        self.options = {}
        self.filters = []
        self.ordering = []
        self.range_value = None

    def select(self, columns, **options):
        self.columns = columns
        self.options = options
        return self

    def gte(self, column, value):
        self.filters.append(("gte", column, value))
        return self

    def lt(self, column, value):
        self.filters.append(("lt", column, value))
        return self

    def neq(self, column, value):
        self.filters.append(("neq", column, value))
        return self

    def eq(self, column, value):
        self.filters.append(("eq", column, value))
        return self

    def in_(self, column, values):
        self.filters.append(("in", column, tuple(values)))
        return self

    def order(self, column, desc=False):
        self.ordering.append((column, desc))
        return self

    def limit(self, value):
        self.limit_value = value
        return self

    def range(self, start, end):
        self.range_value = (start, end)
        return self

    def execute(self):
        self.client.queries.append(self)
        if self.table_name == "profiles" and self.columns == "role":
            return SimpleNamespace(data=[{"role": self.client.role}], count=None)
        if self.table_name == "orders" and self.columns == "id":
            return SimpleNamespace(data=None, count=3)
        if self.table_name == "refunds":
            return SimpleNamespace(data=None, count=2)
        if self.table_name == "profiles" and self.options.get("head"):
            return SimpleNamespace(data=None, count=12)
        if self.table_name == "orders" and self.columns == "total_amount":
            return SimpleNamespace(
                data=[{"total_amount": 12000}, {"total_amount": 8000}],
                count=2,
            )
        if self.table_name == "orders":
            return SimpleNamespace(data=self.client.orders, count=None)
        if self.table_name == "profiles":
            return SimpleNamespace(data=self.client.profiles, count=None)
        raise AssertionError(
            f"Unexpected query: {self.table_name} {self.columns} {self.options}"
        )


class DashboardSupabase:
    def __init__(self):
        self.role = "admin"
        self.queries = []
        self.orders = [
            {
                "order_number": f"ORDER-{index}",
                "profile_id": "customer-1",
                "total_amount": 20000,
                "status": "paid",
                "created_at": f"2026-12-30T0{index}:00:00+00:00",
            }
            for index in range(5)
        ]
        self.profiles = [{"id": "customer-1", "email": "customer@example.com"}]

    def table(self, table_name):
        return DashboardQuery(self, table_name)


class AdminDashboardTests(unittest.TestCase):
    def setUp(self):
        self.app = app_module.app
        self.original_hooks = self.app.before_request_funcs[None]
        self.original_testing = self.app.config.get("TESTING", False)
        self.supabase = DashboardSupabase()
        self.app.config["TESTING"] = True
        self.app.before_request_funcs[None] = [self.set_supabase_client]
        self.client = self.app.test_client()

    def tearDown(self):
        self.app.before_request_funcs[None] = self.original_hooks
        self.app.config["TESTING"] = self.original_testing

    def set_supabase_client(self):
        g.supabase = self.supabase

    def test_app_factory_registers_admin_dashboard_route(self):
        with patch("app_factory.load_dotenv"), patch.dict(os.environ, {}, clear=True):
            factory_app = create_app()

        self.assertIn(
            ("admin.dashboard", "/admin"),
            {(rule.endpoint, rule.rule) for rule in factory_app.url_map.iter_rules()},
        )

    def log_in(self):
        with self.client.session_transaction() as state:
            state["user_id"] = "admin-user"

    def test_dashboard_shows_stats_and_recent_orders(self):
        self.log_in()

        response = self.client.get("/admin")

        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)
        self.assertIn("오늘 신규 주문 수", html)
        self.assertIn("3<span class=\"fs-6 ms-1\">건</span>", html)
        self.assertIn("20,000원", html)
        self.assertIn("처리 대기 환불", html)
        self.assertIn("전체 회원 수", html)
        self.assertIn("ORDER-0", html)
        self.assertIn("customer@example.com", html)
        self.assertIn("2026-12-30", html)

        today_order_query = next(
            query for query in self.supabase.queries
            if query.table_name == "orders" and query.columns == "id"
        )
        self.assertIn(("neq", "status", "cancelled"), today_order_query.filters)
        self.assertEqual(today_order_query.options, {"count": "exact", "head": True})

        revenue_query = next(
            query for query in self.supabase.queries
            if query.table_name == "orders" and query.columns == "total_amount"
        )
        self.assertIn(
            ("in", "status", ("paid", "preparing", "shipped", "delivered")),
            revenue_query.filters,
        )
        self.assertEqual(revenue_query.range_value, (0, 999))

    def test_dashboard_requires_login_and_admin_role(self):
        guest_response = self.client.get("/admin")
        self.assertEqual(guest_response.status_code, 302)
        self.assertEqual(
            guest_response.location, "/auth/login?error=login_required"
        )

        self.log_in()
        self.supabase.role = "customer"
        self.assertEqual(self.client.get("/admin").status_code, 403)


if __name__ == "__main__":
    unittest.main()
