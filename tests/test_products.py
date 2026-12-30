import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx
from flask import Flask, g, session
from postgrest.exceptions import APIError

from app_factory import create_app
from routes import main
from routes.auth import auth


class ProductRouteTests(unittest.TestCase):
    def setUp(self):
        app = Flask(__name__, template_folder="../templates")
        app.register_blueprint(main)
        app.register_blueprint(auth)
        app.add_url_rule("/mypage", endpoint="mypage", view_func=lambda: "")
        app.config["TESTING"] = True
        app.config["SECRET_KEY"] = "test-secret"
        self.supabase = Mock()
        self.app = app

        @app.before_request
        def attach_authenticated_supabase_client():
            if session.get("user_id"):
                g.supabase = self.supabase

        self.client = app.test_client()

    def configure_cart_queries(self, option_data, existing_cart_data):
        option_query = Mock()
        option_query.select.return_value = option_query
        option_query.eq.return_value = option_query
        option_query.limit.return_value = option_query
        option_query.execute.return_value = SimpleNamespace(data=option_data)

        cart_query = Mock()
        cart_query.select.return_value = cart_query
        cart_query.eq.return_value = cart_query
        cart_query.limit.return_value = cart_query
        cart_query.upsert.return_value = cart_query
        cart_query.execute.return_value = SimpleNamespace(data=existing_cart_data)

        self.supabase.table.side_effect = {
            "product_options": option_query,
            "carts": cart_query,
        }.get
        return option_query, cart_query

    def configure_cart_update_queries(
        self, cart_data, option_data, product_data, updated_cart_data=None
    ):
        cart_query = Mock()
        cart_query.select.return_value = cart_query
        cart_query.eq.return_value = cart_query
        cart_query.limit.return_value = cart_query
        cart_query.update.return_value = cart_query
        cart_query.execute.side_effect = [
            SimpleNamespace(data=cart_data),
            SimpleNamespace(data=updated_cart_data or [{"id": "cart-1"}]),
        ]

        option_query = Mock()
        option_query.select.return_value = option_query
        option_query.eq.return_value = option_query
        option_query.limit.return_value = option_query
        option_query.execute.return_value = SimpleNamespace(data=option_data)

        product_query = Mock()
        product_query.select.return_value = product_query
        product_query.eq.return_value = product_query
        product_query.limit.return_value = product_query
        product_query.execute.return_value = SimpleNamespace(data=product_data)

        self.supabase.table.side_effect = {
            "carts": cart_query,
            "product_options": option_query,
            "products": product_query,
        }.get
        return cart_query, option_query, product_query

    def configure_cart_page_queries(self, cart_data):
        cart_query = Mock()
        cart_query.select.return_value = cart_query
        cart_query.eq.return_value = cart_query
        cart_query.execute.return_value = SimpleNamespace(data=cart_data)
        cart_query.select.return_value = cart_query
        self.supabase.table.return_value = cart_query
        return cart_query

    def configure_order_queries(self, cart_data):
        cart_query = Mock()
        cart_query.select.return_value = cart_query
        cart_query.eq.return_value = cart_query
        cart_query.execute.return_value = SimpleNamespace(data=cart_data)

        order_total = sum(
            (
                int(
                    item["product"]["price"]
                    if item["product"].get("sale_price") is None
                    else item["product"]["sale_price"]
                )
                + int(item["option"].get("additional_price") or 0)
            )
            * int(item["quantity"])
            for item in cart_data
        )
        order_shipping = 0 if order_total >= 50000 else 3000
        order_query = Mock()
        order_query.insert.return_value = order_query
        order_query.update.return_value = order_query
        order_query.select.return_value = order_query
        order_query.eq.return_value = order_query
        order_query.limit.return_value = order_query
        order_query.execute.side_effect = [
            SimpleNamespace(
                data=[{
                    "id": "order-1",
                    "profile_id": "user-1",
                    "status": "pending",
                }]
            ),
            SimpleNamespace(
                data=[{
                    "id": "order-1",
                    "profile_id": "user-1",
                    "status": "pending",
                }]
            ),
            SimpleNamespace(
                data=[{
                    "id": "order-1",
                    "profile_id": "user-1",
                    "order_number": "20261230-ABCDEF0123456789",
                    "status": "pending",
                    "total_amount": order_total + order_shipping,
                    "shipping_fee": order_shipping,
                }]
            ),
        ]
        amount_rpc = Mock()
        amount_rpc.execute.return_value = SimpleNamespace(
            data=[{
                "shipping_fee": order_shipping,
                "total_amount": order_total + order_shipping,
            }]
        )
        self.supabase.rpc.return_value = amount_rpc

        order_items_query = Mock()
        order_items_query.insert.return_value = order_items_query
        order_items_query.select.return_value = order_items_query
        order_items_query.eq.return_value = order_items_query
        current_order_items = []
        for item in cart_data:
            current_order_items.append(
                {
                    "product_id": item["product_id"],
                    "option_id": item["option_id"],
                    "product_name": item["product"]["name"],
                    "color": item["option"]["color"],
                    "size": item["option"]["size"],
                    "quantity": item["quantity"],
                    "price": str(
                        int(
                            item["product"]["price"]
                            if item["product"].get("sale_price") is None
                            else item["product"]["sale_price"]
                        )
                        + int(item["option"].get("additional_price") or 0)
                    ),
                    "product": {
                        **item["product"],
                        "id": item["product_id"],
                        "is_active": True,
                    },
                    "option": {
                        **item["option"],
                        "id": item["option_id"],
                        "product_id": item["product_id"],
                    },
                }
            )
        order_items_query.execute.side_effect = [
            SimpleNamespace(data=[{"id": "order-item-1"}]),
            SimpleNamespace(data=current_order_items),
            SimpleNamespace(data=current_order_items),
        ]

        self.supabase.table.side_effect = {
            "carts": cart_query,
            "orders": order_query,
            "order_items": order_items_query,
        }.get
        return cart_query, order_query, order_items_query

    def configure_order_confirmation_queries(
        self, order_data, item_data, stock_data=None
    ):
        order_query = Mock()
        order_query.select.return_value = order_query
        order_query.eq.return_value = order_query
        order_query.limit.return_value = order_query
        order_query.execute.return_value = SimpleNamespace(data=order_data)

        items_query = Mock()
        items_query.select.return_value = items_query
        items_query.eq.return_value = items_query
        items_query.execute.return_value = SimpleNamespace(data=item_data)
        self.supabase.table.side_effect = {
            "orders": order_query,
            "order_items": items_query,
        }.get

        self.service_client = Mock()
        self.stock_query = Mock()
        self.stock_query.update.return_value = self.stock_query
        self.stock_query.eq.return_value = self.stock_query
        self.stock_query.gte.return_value = self.stock_query
        self.stock_query.select.return_value = self.stock_query
        self.stock_query.execute.return_value = SimpleNamespace(
            data=[{"id": "option-1"}] if stock_data is None else stock_data
        )

        self.paid_order_query = Mock()
        self.paid_order_query.update.return_value = self.paid_order_query
        self.paid_order_query.eq.return_value = self.paid_order_query
        self.paid_order_query.select.return_value = self.paid_order_query
        self.paid_order_query.execute.return_value = SimpleNamespace(
            data=[{"id": "order-1", "status": "paid", "paid_at": "now"}]
        )

        self.cart_delete_query = Mock()
        self.cart_delete_query.delete.return_value = self.cart_delete_query
        self.cart_delete_query.eq.return_value = self.cart_delete_query
        self.cart_delete_query.select.return_value = self.cart_delete_query
        self.cart_delete_query.execute.return_value = SimpleNamespace(
            data=[{"id": "cart-1"}]
        )

        service_queries = {
            "product_options": [self.stock_query],
            "orders": [self.paid_order_query],
            "carts": [self.cart_delete_query],
        }

        def service_table(table_name):
            return service_queries[table_name].pop(0)

        self.service_client.table.side_effect = service_table
        return order_query, items_query

    def configure_cart_delete_query(self, owned_data, deleted_data=None):
        cart_query = Mock()
        cart_query.select.return_value = cart_query
        cart_query.eq.return_value = cart_query
        cart_query.limit.return_value = cart_query
        cart_query.delete.return_value = cart_query
        cart_query.execute.side_effect = [
            SimpleNamespace(data=owned_data),
            SimpleNamespace(data=deleted_data or [{"id": "cart-1"}]),
        ]
        self.supabase.table.return_value = cart_query
        return cart_query

    def log_in_test_user(self):
        with self.client.session_transaction() as state:
            state["user_id"] = "user-1"

    @staticmethod
    def make_supabase_client(products):
        client = Mock()
        query = Mock()
        client.table.return_value = query
        query.select.return_value = query
        query.eq.return_value = query
        query.limit.return_value = query
        query.execute.return_value = SimpleNamespace(data=products)
        return client

    def test_app_factory_does_not_configure_or_initialize_local_database(self):
        with patch("app_factory.load_dotenv"):
            app = create_app()

        self.assertNotIn("DATABASE", app.config)

    def test_dummy_payment_requires_explicit_environment_setting_on_azure(self):
        for value, expected in ((None, False), ("false", False), ("true", True)):
            with self.subTest(value=value):
                env = {"WEBSITE_SITE_NAME": "test-app"}
                if value is not None:
                    env["DUMMY_PAYMENT_ENABLED"] = value
                with patch.dict(os.environ, env, clear=True), patch("app_factory.load_dotenv"):
                    app = create_app()
                self.assertEqual(app.config["DUMMY_PAYMENT_ENABLED"], expected)

    def test_app_factory_enables_matching_individual_toss_payment_keys(self):
        with (
            patch.dict(
                os.environ,
                {
                    "TOSSPAYMENTS_CLIENT_KEY": "test_ck_client",
                    "TOSSPAYMENTS_SECRET_KEY": "test_sk_secret",
                },
                clear=True,
            ),
            patch("app_factory.load_dotenv"),
        ):
            app = create_app()

        self.assertTrue(app.config["TOSS_PAYMENTS_ENABLED"])
        self.assertEqual(app.config["TOSSPAYMENTS_CLIENT_KEY"], "test_ck_client")
        self.assertEqual(app.config["TOSSPAYMENTS_SECRET_KEY"], "test_sk_secret")

    def test_app_factory_rejects_mixed_toss_key_environments(self):
        with (
            patch.dict(
                os.environ,
                {
                    "TOSSPAYMENTS_CLIENT_KEY": "test_ck_client",
                    "TOSSPAYMENTS_SECRET_KEY": "live_sk_secret",
                },
                clear=True,
            ),
            patch("app_factory.load_dotenv"),
            self.assertRaises(RuntimeError),
        ):
            create_app()

    def test_missing_supabase_settings_shows_service_error(self):
        with patch.dict(os.environ, {}, clear=True):
            response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertIn("상품을 불러오지 못했습니다.".encode(), response.data)

    def test_supabase_api_error_shows_service_error(self):
        with (
            patch.dict(
                os.environ,
                {
                    "SUPABASE_URL": "https://example.supabase.co",
                    "SUPABASE_PUBLISHABLE_KEY": "test-key",
                },
                clear=True,
            ),
            patch("routes.main.create_client", side_effect=APIError({"code": "PGRST"})),
        ):
            response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertIn("상품을 불러오지 못했습니다.".encode(), response.data)

    def test_connection_error_shows_service_error(self):
        request = httpx.Request("GET", "https://example.supabase.co/rest/v1/products")
        error = httpx.ConnectError("connection failed", request=request)
        with (
            patch.dict(
                os.environ,
                {
                    "SUPABASE_URL": "https://example.supabase.co",
                    "SUPABASE_PUBLISHABLE_KEY": "test-key",
                },
                clear=True,
            ),
            patch("routes.main.create_client", side_effect=error),
        ):
            response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertIn("상품을 불러오지 못했습니다.".encode(), response.data)

    def test_empty_successful_response_shows_empty_state(self):
        with (
            patch.dict(
                os.environ,
                {
                    "SUPABASE_URL": "https://example.supabase.co",
                    "SUPABASE_PUBLISHABLE_KEY": "test-key",
                },
                clear=True,
            ),
            patch(
                "routes.main.create_client",
                return_value=self.make_supabase_client([]),
            ),
        ):
            response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertIn("현재 표시할 상품이 없습니다.".encode(), response.data)

    def test_successful_response_renders_supabase_products_and_their_options(self):
        products = [
            {
                "id": "product-1", "name": "티셔츠", "price": 49000,
                "sale_price": 39000, "thumbnail_url": "https://example.com/1.jpg",
                "product_options": [{"color": "블랙"}, {"color": "블랙"}, {"color": "화이트"}],
            },
            {
                "id": "product-2", "name": "데님 팬츠", "price": 52000,
                "sale_price": None, "thumbnail_url": None, "product_options": [],
            },
            {
                "id": "product-3", "name": "모자", "price": 30000,
                "sale_price": None, "thumbnail_url": "/static/images/moss-camper.svg",
                "product_options": [{"color": "올리브"}],
            },
        ]
        supabase = self.make_supabase_client(products)
        with (
            patch.dict(
                os.environ,
                {
                    "SUPABASE_URL": "https://example.supabase.co",
                    "SUPABASE_PUBLISHABLE_KEY": "test-key",
                },
                clear=True,
            ),
            patch(
                "routes.main.create_client",
                return_value=supabase,
            ),
        ):
            response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        supabase.table.return_value.select.assert_called_once_with(
            "id,name,price,sale_price,thumbnail_url,product_options(color)"
        )
        cards = response.get_data(as_text=True).split('<article class="card product-card border-0">')[1:]
        self.assertEqual(len(cards), 3)
        first, second, third = cards
        self.assertIn('href="/products/product-1"', first)
        self.assertIn("티셔츠", first)
        self.assertIn("https://example.com/1.jpg", first)
        self.assertIn("49,000원", first)
        self.assertIn("39,000원", first)
        self.assertEqual(first.count("블랙"), 1)
        self.assertIn("화이트", first)
        self.assertIn('href="/products/product-2"', second)
        self.assertIn("데님 팬츠", second)
        self.assertIn("<span>판매가 52,000원</span>", second)
        self.assertIn("이미지 없음", second)
        self.assertIn('href="/products/product-3"', third)
        self.assertIn('src="/static/images/moss-camper.svg"', third)
        self.assertIn("올리브", third)
        self.assertNotIn("Moss Camper", response.get_data(as_text=True))

    def test_product_list_uses_zero_sale_price_instead_of_falling_back_to_price(self):
        products = [
            {
                "id": "product-1", "name": "상품 1", "price": 49000,
                "sale_price": 0, "thumbnail_url": None, "product_options": [],
            },
            {
                "id": "product-2", "name": "상품 2", "price": 52000,
                "sale_price": None, "thumbnail_url": None, "product_options": [],
            },
        ]
        with (
            patch.dict(
                os.environ,
                {
                    "SUPABASE_URL": "https://example.supabase.co",
                    "SUPABASE_PUBLISHABLE_KEY": "test-key",
                },
                clear=True,
            ),
            patch(
                "routes.main.create_client",
                return_value=self.make_supabase_client(products),
            ),
        ):
            response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertIn("49,000원".encode(), response.data)
        self.assertIn('<span class="text-danger">할인가 0원</span>'.encode(), response.data)

    def test_product_detail_renders_prices_and_distinct_colors(self):
        product = {
            "id": "product-1",
            "name": "테스트 상품",
            "description": "상품 설명",
            "price": 49000,
            "sale_price": 0,
            "thumbnail_url": "https://example.com/product.jpg",
        }
        product_query = Mock()
        product_query.select.return_value = product_query
        product_query.eq.return_value = product_query
        product_query.limit.return_value = product_query
        product_query.execute.return_value = SimpleNamespace(data=[product])

        options_query = Mock()
        options_query.select.return_value = options_query
        options_query.eq.return_value = options_query
        options_query.execute.return_value = SimpleNamespace(
            data=[
                {"color": "블랙"},
                {"color": "화이트"},
                {"color": "블랙"},
            ]
        )
        client = Mock()
        client.table.side_effect = {
            "products": product_query,
            "product_options": options_query,
        }.get

        with (
            patch.dict(
                os.environ,
                {
                    "SUPABASE_URL": "https://example.supabase.co",
                    "SUPABASE_PUBLISHABLE_KEY": "test-key",
                },
                clear=True,
            ),
            patch("routes.main.create_client", return_value=client),
        ):
            response = self.client.get("/products/product-1")

        self.assertEqual(response.status_code, 200)
        self.assertIn("테스트 상품".encode(), response.data)
        self.assertIn("49,000원".encode(), response.data)
        self.assertIn("0원".encode(), response.data)
        self.assertIn("https://example.com/product.jpg".encode(), response.data)
        self.assertIn(b'data-options-url="/api/products/product-1/sizes"', response.data)
        self.assertEqual(response.data.count('<option value="블랙">'.encode()), 1)
        self.assertIn("화이트".encode(), response.data)

    def test_product_detail_without_image_shows_placeholder(self):
        product = {
            "id": "product-1", "name": "이미지 없는 상품", "description": None,
            "price": 49000, "sale_price": None, "thumbnail_url": None,
        }
        product_query = Mock()
        product_query.select.return_value = product_query
        product_query.eq.return_value = product_query
        product_query.limit.return_value = product_query
        product_query.execute.return_value = SimpleNamespace(data=[product])
        options_query = Mock()
        options_query.select.return_value = options_query
        options_query.eq.return_value = options_query
        options_query.execute.return_value = SimpleNamespace(data=[])
        client = Mock()
        client.table.side_effect = {
            "products": product_query,
            "product_options": options_query,
        }.get

        with (
            patch.dict(
                os.environ,
                {
                    "SUPABASE_URL": "https://example.supabase.co",
                    "SUPABASE_PUBLISHABLE_KEY": "test-key",
                },
                clear=True,
            ),
            patch("routes.main.create_client", return_value=client),
        ):
            response = self.client.get("/products/product-1")

        self.assertEqual(response.status_code, 200)
        self.assertIn("상품 이미지 없음".encode(), response.data)
        self.assertNotIn(b"hero-bucket-hat.svg", response.data)
        self.assertIn(
            '판매가 <span id="product-current-price" data-base-price="49000">49,000원</span>'.encode(),
            response.data,
        )

    def test_product_sizes_returns_stock_and_additional_price_for_each_size(self):
        options_query = Mock()
        options_query.select.return_value = options_query
        options_query.eq.return_value = options_query
        options_query.order.return_value = options_query
        options_query.execute.return_value = SimpleNamespace(
            data=[
                {"id": "option-s", "size": "S", "stock": 0, "additional_price": 0},
                {"id": "option-m", "size": "M", "stock": 4, "additional_price": 2500},
            ]
        )
        client = Mock()
        client.table.return_value = options_query

        with (
            patch.dict(
                os.environ,
                {
                    "SUPABASE_URL": "https://example.supabase.co",
                    "SUPABASE_PUBLISHABLE_KEY": "test-key",
                },
                clear=True,
            ),
            patch("routes.main.create_client", return_value=client),
        ):
            response = self.client.get("/api/products/product-1/sizes?color=블랙")

        self.assertEqual(response.status_code, 200)
        options_query.select.assert_called_once_with(
            "id,size,stock,additional_price"
        )
        self.assertEqual(
            options_query.eq.call_args_list[0].args,
            ("product_id", "product-1"),
        )
        self.assertEqual(
            options_query.eq.call_args_list[1].args,
            ("color", "블랙"),
        )
        self.assertEqual(
            response.get_json(),
            [
                {
                    "id": "option-s",
                    "size": "S",
                    "stock": 0,
                    "additional_price": 0,
                },
                {
                    "id": "option-m",
                    "size": "M",
                    "stock": 4,
                    "additional_price": 2500,
                },
            ],
        )

    def test_cart_add_redirects_unauthenticated_user_to_login(self):
        response = self.client.post(
            "/cart/add",
            json={"option_id": "option-1", "quantity": 1},
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location, "/auth/login?error=login_required")
        self.supabase.table.assert_not_called()

    def test_cart_add_rejects_quantity_above_stock_without_writing(self):
        self.log_in_test_user()
        _, cart_query = self.configure_cart_queries(
            [{"id": "option-1", "product_id": "product-1", "stock": 2}],
            [],
        )

        response = self.client.post(
            "/cart/add",
            json={"option_id": "option-1", "quantity": 3},
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.get_json(),
            {"success": False, "message": "재고가 부족합니다(현재 2개)"},
        )
        self.assertEqual(self.supabase.table.call_args_list, [unittest.mock.call("product_options")])
        cart_query.upsert.assert_not_called()

    def test_cart_add_rejects_cumulative_quantity_above_stock_without_writing(self):
        self.log_in_test_user()
        _, cart_query = self.configure_cart_queries(
            [{"id": "option-1", "product_id": "product-1", "stock": 4}],
            [{"quantity": 3}],
        )

        response = self.client.post(
            "/cart/add",
            json={"option_id": "option-1", "quantity": 2},
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.get_json(),
            {"success": False, "message": "재고가 부족합니다(현재 4개)"},
        )
        cart_query.upsert.assert_not_called()

    def test_cart_add_accumulates_quantity_and_uses_option_product_id(self):
        self.log_in_test_user()
        _, cart_query = self.configure_cart_queries(
            [{"id": "option-1", "product_id": "product-from-option", "stock": 5}],
            [{"quantity": 2}],
        )

        response = self.client.post(
            "/cart/add",
            json={"option_id": "option-1", "quantity": 3},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.get_json(),
            {"success": True, "message": "장바구니에 담겼습니다"},
        )
        cart_query.upsert.assert_called_once_with(
            {
                "profile_id": "user-1",
                "product_id": "product-from-option",
                "option_id": "option-1",
                "quantity": 5,
            },
            on_conflict="profile_id,option_id",
        )

    def test_cart_update_rejects_quantity_below_one_without_database_access(self):
        self.log_in_test_user()

        response = self.client.patch("/cart/cart-1", json={"quantity": 0})

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.get_json(),
            {"success": False, "message": "수량은 1개 이상이어야 합니다."},
        )
        self.supabase.table.assert_not_called()

    def test_cart_update_does_not_expose_another_users_cart_item(self):
        self.log_in_test_user()
        cart_query, _, _ = self.configure_cart_update_queries(
            [], [], [],
        )

        response = self.client.patch("/cart/cart-other", json={"quantity": 1})

        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            response.get_json(),
            {"success": False, "message": "장바구니 상품을 찾을 수 없습니다."},
        )
        self.assertEqual(
            cart_query.eq.call_args_list[:2],
            [unittest.mock.call("id", "cart-other"), unittest.mock.call("profile_id", "user-1")],
        )
        cart_query.update.assert_not_called()

    def test_cart_update_rejects_quantity_above_stock_without_updating(self):
        self.log_in_test_user()
        cart_query, _, _ = self.configure_cart_update_queries(
            [{"id": "cart-1", "product_id": "product-1", "option_id": "option-1"}],
            [{"stock": 2, "additional_price": 0}],
            [],
        )

        response = self.client.patch("/cart/cart-1", json={"quantity": 3})

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.get_json(),
            {"success": False, "message": "재고가 부족합니다(현재 2개)"},
        )
        cart_query.update.assert_not_called()

    def test_cart_update_changes_quantity_and_returns_sale_price_subtotal(self):
        self.log_in_test_user()
        cart_query, _, _ = self.configure_cart_update_queries(
            [{"id": "cart-1", "product_id": "product-1", "option_id": "option-1"}],
            [{"stock": 5, "additional_price": 500}],
            [{"price": 10000, "sale_price": 8000}],
        )

        response = self.client.patch("/cart/cart-1", json={"quantity": 3})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"success": True, "subtotal": 25500})
        cart_query.update.assert_called_once_with({"quantity": 3})

    def test_cart_page_shows_empty_state_and_delete_confirmation_modal(self):
        self.log_in_test_user()
        self.configure_cart_page_queries([])

        response = self.client.get("/cart")
        html = response.get_data(as_text=True)

        self.assertEqual(response.status_code, 200)
        self.assertIn("장바구니가 비어 있습니다", html)
        self.assertIn("쇼핑 계속하기", html)
        self.assertIn("이 상품을 장바구니에서 삭제하시겠습니까?", html)
        self.assertIn('id="deleteCartItemModal"', html)

    def test_cart_page_renders_owned_items_with_delete_controls(self):
        self.log_in_test_user()
        cart_query = self.configure_cart_page_queries(
            [{
                "id": "cart-1",
                "quantity": 2,
                "product": {
                    "name": "테스트 상품",
                    "price": 10000,
                    "sale_price": 8000,
                    "thumbnail_url": "https://example.com/product.jpg",
                },
                "option": {
                    "color": "블랙",
                    "size": "M",
                    "stock": 5,
                    "additional_price": 500,
                },
            }],
        )

        response = self.client.get("/cart")
        html = response.get_data(as_text=True)

        self.assertEqual(response.status_code, 200)
        self.assertIn("테스트 상품", html)
        self.assertIn("블랙 / M</p>", html)
        self.assertIn('data-cart-quantity>2</span>', html)
        self.assertIn("17,000원", html)
        self.assertIn("3,000원", html)
        self.assertIn("20,000원", html)
        self.assertIn('data-cart-id="cart-1"', html)
        self.assertIn('requestCartItem(cartId, "DELETE")', html)
        self.assertIn('"PATCH"', html)
        self.assertIn("배송비", html)
        self.assertIn('href="/order/checkout"', html)
        cart_query.eq.assert_called_once_with("profile_id", "user-1")
        cart_query.select.assert_called_once_with(
            "id,quantity,product_id,option_id,"
            "product:products(id,name,price,sale_price,thumbnail_url),"
            "option:product_options!cart_option_product_fk("
            "id,product_id,color,size,stock,additional_price)"
        )

    def test_cart_page_disables_order_for_out_of_stock_items(self):
        self.log_in_test_user()
        self.configure_cart_page_queries(
            [{
                "id": "cart-oos",
                "quantity": 1,
                "product": {
                    "name": "품절 상품",
                    "price": 20000,
                    "sale_price": None,
                    "thumbnail_url": None,
                },
                "option": {
                    "color": "블랙",
                    "size": "M",
                    "stock": 0,
                    "additional_price": 0,
                },
            }]
        )

        response = self.client.get("/cart")
        html = response.get_data(as_text=True)

        self.assertEqual(response.status_code, 200)
        self.assertIn("품절됨", html)
        self.assertIn("품절된 상품이 있어 주문할 수 없습니다.", html)
        self.assertIn('<button id="checkout-disabled" class="btn btn-dark" type="button" disabled>', html)
        self.assertRegex(
            html,
            r'data-delta="-1"\s+aria-label="수량 줄이기"\s+disabled',
        )
        self.assertRegex(
            html,
            r'data-delta="1"\s+aria-label="수량 늘리기"\s+disabled',
        )

    def test_cart_page_applies_free_shipping_at_fifty_thousand_won(self):
        self.log_in_test_user()
        self.configure_cart_page_queries(
            [{
                "id": "cart-threshold",
                "quantity": 1,
                "product": {
                    "name": "무료 배송 상품",
                    "price": 50000,
                    "sale_price": None,
                    "thumbnail_url": None,
                },
                "option": {
                    "color": "블랙",
                    "size": "M",
                    "stock": 1,
                    "additional_price": 0,
                },
            }]
        )

        response = self.client.get("/cart")
        html = response.get_data(as_text=True)

        self.assertEqual(response.status_code, 200)
        self.assertIn("무료 배송 상품", html)
        self.assertIn("무료", html)
        self.assertIn("50,000원", html)

    def test_checkout_requires_login(self):
        response = self.client.get("/order/checkout")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location, "/auth/login?error=login_required")
        self.supabase.table.assert_not_called()

    def test_checkout_redirects_empty_cart_to_cart_page(self):
        self.log_in_test_user()
        self.configure_cart_page_queries([])

        response = self.client.get("/order/checkout")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location, "/cart")

    def test_checkout_redirects_out_of_stock_cart_and_flashes_notice(self):
        self.log_in_test_user()
        self.configure_cart_page_queries(
            [{
                "id": "cart-oos",
                "quantity": 1,
                "product": {
                    "name": "품절 상품",
                    "price": 20000,
                    "sale_price": None,
                    "thumbnail_url": None,
                },
                "option": {
                    "color": "블랙",
                    "size": "M",
                    "stock": 0,
                    "additional_price": 0,
                },
            }]
        )

        response = self.client.get("/order/checkout")
        cart_page = self.client.get("/cart")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location, "/cart")
        self.assertIn("품절된 상품이 있어 주문할 수 없습니다", cart_page.get_data(as_text=True))

    def test_checkout_shows_readonly_items_and_address_validation_markup(self):
        self.log_in_test_user()
        self.configure_cart_page_queries(
            [{
                "id": "cart-1",
                "quantity": 2,
                "product": {
                    "name": "주문 상품",
                    "price": 10000,
                    "sale_price": 9000,
                    "thumbnail_url": None,
                },
                "option": {
                    "color": "네이비",
                    "size": "L",
                    "stock": 4,
                    "additional_price": 500,
                },
            }]
        )

        response = self.client.get("/order/checkout")
        html = response.get_data(as_text=True)

        self.assertEqual(response.status_code, 200)
        self.assertIn("주문 상품", html)
        self.assertIn("네이비 / L", html)
        self.assertIn("010-[0-9]{4}-[0-9]{4}", html)
        self.assertIn('minlength="5"', html)
        self.assertIn('name="memo"', html)
        self.assertIn("19,000원", html)
        self.assertIn("3,000원", html)
        self.assertIn("22,000원", html)
        self.assertIn("주문하기를 눌러도 주문만 접수되며", html)
        self.assertNotIn("data-change-cart-quantity", html)
        self.assertIn("id=\"checkout-payment-button\"", html)

    def test_checkout_form_posts_to_order_creation(self):
        self.log_in_test_user()
        self.configure_cart_page_queries(
            [{
                "id": "cart-1",
                "quantity": 1,
                "product": {
                    "name": "주문 상품",
                    "price": 10000,
                    "sale_price": None,
                    "thumbnail_url": None,
                },
                "option": {
                    "color": "네이비",
                    "size": "L",
                    "stock": 4,
                    "additional_price": 0,
                },
            }]
        )
        response = self.client.get("/order/checkout")

        self.assertEqual(response.status_code, 200)
        self.assertIn('action="/order/create"', response.get_data(as_text=True))
        self.assertNotIn("테스트 결제가 완료되었습니다.", response.get_data(as_text=True))

    def test_checkout_does_not_confirm_order_before_order_creation(self):
        self.log_in_test_user()
        self.configure_cart_page_queries(
            [{
                "id": "cart-1",
                "quantity": 1,
                "product": {
                    "name": "주문 상품",
                    "price": 10000,
                    "sale_price": None,
                    "thumbnail_url": None,
                },
                "option": {
                    "color": "네이비",
                    "size": "L",
                    "stock": 4,
                    "additional_price": 0,
                },
            }]
        )
        self.client.get("/order/checkout")
        with self.client.session_transaction() as state:
            csrf_token = state["csrf_token"]
        response = self.client.post(
            "/order/checkout", data={"csrf_token": csrf_token}
        )

        self.assertEqual(response.status_code, 405)
        self.assertNotIn("orders", [call.args[0] for call in self.supabase.table.call_args_list])

    def test_order_confirm_dummy_payment_is_disabled_outside_testing_mode(self):
        self.log_in_test_user()
        self.configure_cart_page_queries(
            [{
                "id": "cart-1",
                "quantity": 1,
                "product": {
                    "name": "주문 상품",
                    "price": 10000,
                    "sale_price": None,
                    "thumbnail_url": None,
                },
                "option": {
                    "color": "네이비",
                    "size": "L",
                    "stock": 4,
                    "additional_price": 0,
                },
            }]
        )
        self.app.config["TESTING"] = False
        self.client.get("/order/checkout")
        with self.client.session_transaction() as state:
            csrf_token = state["csrf_token"]

        response = self.client.post(
            "/order/confirm/order-1",
            data={
                "csrf_token": csrf_token,
            },
        )

        self.assertEqual(response.status_code, 403)
        self.assertIn("더미 결제가 활성화되지 않았습니다.", response.get_data(as_text=True))

    def test_order_confirm_rechecks_saved_amounts_before_confirming_in_required_order(self):
        self.log_in_test_user()
        self.app.config["TESTING"] = False
        self.app.config["DUMMY_PAYMENT_ENABLED"] = True
        with self.client.session_transaction() as state:
            state["csrf_token"] = "csrf-test"
        self.configure_order_confirmation_queries(
            [{
                "id": "order-1", "profile_id": "user-1", "status": "pending",
                "total_amount": 22000, "shipping_fee": 3000,
            }],
            [{
                "id": "item-1", "product_id": "product-1", "option_id": "option-1",
                "product_name": "주문 상품", "color": "네이비", "size": "L",
                "quantity": 2, "price": "9500",
                "product": {
                    "id": "product-1", "name": "주문 상품", "price": 10000,
                    "sale_price": 9000, "is_active": True,
                },
                "option": {
                    "id": "option-1", "product_id": "product-1",
                    "color": "네이비", "size": "L",
                    "additional_price": 500, "stock": 4,
                },
            }],
        )

        with (
            patch.dict(
                os.environ,
                {
                    "SUPABASE_URL": "https://example.supabase.co",
                    "SUPABASE_SECRET_KEY": "server-only-test-key",
                },
            ),
            patch("routes.main.create_client", return_value=self.service_client) as factory,
        ):
            response = self.client.post(
                "/order/confirm/order-1", data={"csrf_token": "csrf-test"}
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/order/complete/order-1")
        factory.assert_called_once_with(
            "https://example.supabase.co", "server-only-test-key"
        )
        self.assertEqual(
            [call.args[0] for call in self.service_client.table.call_args_list],
            ["product_options", "carts", "orders"],
        )
        self.assertEqual(self.stock_query.update.call_args.args[0], {"stock": 2})
        self.assertEqual(
            self.paid_order_query.update.call_args.args[0]["status"], "paid"
        )

    def test_order_confirm_approves_toss_payment_and_saves_payment_key(self):
        self.log_in_test_user()
        self.app.config.update(
            TESTING=False,
            TOSS_PAYMENTS_ENABLED=True,
            TOSSPAYMENTS_SECRET_KEY="test_sk_secret",
        )
        self.configure_order_confirmation_queries(
            [{
                "id": "order-1", "profile_id": "user-1", "status": "pending",
                "total_amount": 22000, "shipping_fee": 3000,
            }],
            [{
                "id": "item-1", "product_id": "product-1", "option_id": "option-1",
                "product_name": "주문 상품", "color": "네이비", "size": "L",
                "quantity": 2, "price": "9500",
                "product": {
                    "id": "product-1", "name": "주문 상품", "price": 10000,
                    "sale_price": 9000, "is_active": True,
                },
                "option": {
                    "id": "option-1", "product_id": "product-1",
                    "color": "네이비", "size": "L",
                    "additional_price": 500, "stock": 4,
                },
            }],
        )
        self.service_client.rpc.return_value.execute.return_value = SimpleNamespace(
            data="applied"
        )
        payment_response = Mock(status_code=200)
        payment_response.json.return_value = {
            "status": "DONE",
            "paymentKey": "payment-key-1",
            "orderId": "order-1",
            "totalAmount": 22000,
        }

        with (
            patch.dict(
                os.environ,
                {
                    "SUPABASE_URL": "https://example.supabase.co",
                    "SUPABASE_SECRET_KEY": "server-only-test-key",
                },
            ),
            patch("routes.main.create_client", return_value=self.service_client),
            patch("routes.main.requests.post", return_value=payment_response) as toss_post,
        ):
            response = self.client.get(
                "/payment/success",
                query_string={
                    "paymentKey": "payment-key-1",
                    "orderId": "order-1",
                    "amount": "22000",
                },
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/order/complete/order-1")
        self.assertEqual(
            toss_post.call_args.args[0],
            "https://api.tosspayments.com/v1/payments/confirm",
        )
        self.assertEqual(
            toss_post.call_args.kwargs["json"],
            {
                "paymentKey": "payment-key-1",
                "orderId": "order-1",
                "amount": 22000,
            },
        )
        self.assertEqual(
            toss_post.call_args.kwargs["headers"]["Idempotency-Key"],
            "payment-confirm-payment-key-1",
        )
        self.assertEqual(
            self.service_client.rpc.call_args,
            unittest.mock.call(
                "complete_payment",
                {
                    "p_order_id": "order-1",
                    "p_profile_id": "user-1",
                    "p_payment_key": "payment-key-1",
                    "p_amount": 22000,
                },
            ),
        )

    def test_order_confirm_rejects_toss_amount_mismatch_before_approval(self):
        self.log_in_test_user()
        self.app.config.update(
            TESTING=False,
            TOSS_PAYMENTS_ENABLED=True,
            TOSSPAYMENTS_SECRET_KEY="test_sk_secret",
        )
        self.configure_order_confirmation_queries(
            [{
                "id": "order-1", "profile_id": "user-1", "status": "pending",
                "total_amount": 22000, "shipping_fee": 3000,
            }],
            [{
                "id": "item-1", "product_id": "product-1", "option_id": "option-1",
                "product_name": "주문 상품", "color": "네이비", "size": "L",
                "quantity": 2, "price": "9500",
                "product": {
                    "id": "product-1", "name": "주문 상품", "price": 10000,
                    "sale_price": 9000, "is_active": True,
                },
                "option": {
                    "id": "option-1", "product_id": "product-1",
                    "color": "네이비", "size": "L",
                    "additional_price": 500, "stock": 4,
                },
            }],
        )

        with patch("routes.main.requests.post") as toss_post:
            response = self.client.get(
                "/payment/success",
                query_string={
                    "paymentKey": "payment-key-1",
                    "orderId": "order-1",
                    "amount": "22001",
                },
            )

        self.assertEqual(response.status_code, 409)
        self.assertIn("결제 금액이 현재 주문 금액과 일치하지 않습니다.".encode(), response.data)
        toss_post.assert_not_called()

    def test_order_confirm_rejects_saved_amount_mismatch_before_privileged_actions(self):
        self.log_in_test_user()
        self.app.config.update(
            TESTING=False,
            TOSS_PAYMENTS_ENABLED=True,
            TOSSPAYMENTS_SECRET_KEY="test_sk_secret",
        )
        self.configure_order_confirmation_queries(
            [{
                "id": "order-1", "profile_id": "user-1", "status": "pending",
                "total_amount": 22001, "shipping_fee": 3000,
            }],
            [{
                "id": "item-1", "product_id": "product-1", "option_id": "option-1",
                "product_name": "주문 상품", "color": "네이비", "size": "L",
                "quantity": 2, "price": "9500",
                "product": {
                    "id": "product-1", "name": "주문 상품", "price": 10000,
                    "sale_price": 9000, "is_active": True,
                },
                "option": {
                    "id": "option-1", "product_id": "product-1",
                    "color": "네이비", "size": "L",
                    "additional_price": 500, "stock": 4,
                },
            }],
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
            patch("routes.main.requests.post") as toss_post,
        ):
            response = self.client.get(
                "/payment/success",
                query_string={
                    "paymentKey": "payment-key-1",
                    "orderId": "order-1",
                    "amount": "22000",
                },
            )

        self.assertEqual(response.status_code, 409)
        self.assertIn("결제 금액이 현재 주문 금액과 일치하지 않습니다.".encode(), response.data)
        factory.assert_not_called()
        toss_post.assert_not_called()

    def test_order_confirm_rejects_order_before_creating_privileged_client(self):
        self.log_in_test_user()
        with self.client.session_transaction() as state:
            state["csrf_token"] = "csrf-test"
        order_query = Mock()
        order_query.select.return_value = order_query
        order_query.eq.return_value = order_query
        order_query.limit.return_value = order_query
        order_query.execute.return_value = SimpleNamespace(data=[])
        self.supabase.table.side_effect = {"orders": order_query}.get

        with patch("routes.main.create_client") as factory:
            response = self.client.post(
                "/order/confirm/order-other", data={"csrf_token": "csrf-test"}
            )

        self.assertEqual(response.status_code, 404)
        self.assertIn("본인 소유의 미결제 주문을 찾을 수 없습니다.".encode(), response.data)
        factory.assert_not_called()
        self.assertEqual(self.supabase.table.call_args_list[0].args[0], "orders")

    def test_order_complete_shows_only_owned_paid_order(self):
        self.log_in_test_user()
        order_query = Mock()
        order_query.select.return_value = order_query
        order_query.eq.return_value = order_query
        order_query.limit.return_value = order_query
        order_query.execute.return_value = SimpleNamespace(
            data=[{
                "id": "order-1",
                "order_number": "20261229-TEST",
                "recipient_name": "홍길동",
                "recipient_phone": "010-1234-5678",
                "shipping_address": "서울시 강남구 테스트로 1",
                "total_amount": "22000",
                "shipping_fee": "3000",
                "paid_at": "2026-12-29T07:00:00+00:00",
                "status": "paid",
            }]
        )
        items_query = Mock()
        items_query.select.return_value = items_query
        items_query.eq.return_value = items_query
        items_query.execute.return_value = SimpleNamespace(
            data=[{
                "product_name": "테스트 버킷햇",
                "color": "네이비",
                "size": "L",
                "quantity": 2,
                "price": "9500",
            }]
        )
        self.supabase.table.side_effect = {
            "orders": order_query,
            "order_items": items_query,
        }.get

        response = self.client.get("/order/complete/order-1")

        self.assertEqual(response.status_code, 200)
        self.assertIn("20261229-TEST".encode(), response.data)
        self.assertIn("더미 결제 모드입니다. 실제 결제는 처리되지 않습니다.".encode(), response.data)
        self.assertIn("22,000원".encode(), response.data)
        self.assertIn("서울시 강남구 테스트로 1".encode(), response.data)
        self.assertIn("홍길동".encode(), response.data)
        self.assertIn("테스트 버킷햇".encode(), response.data)
        self.assertIn("네이비 / L · 2개".encode(), response.data)
        self.assertIn("마이페이지로".encode(), response.data)
        self.assertIn("쇼핑 계속하기".encode(), response.data)
        self.assertIn('<span class="badge text-bg-primary">결제완료'.encode(), response.data)
        self.assertIn(
            "상품 준비가 시작되면 마이페이지에서 배송 상태를 확인하실 수 있습니다".encode(),
            response.data,
        )
        self.assertEqual(
            order_query.eq.call_args_list,
            [
                unittest.mock.call("id", "order-1"),
                unittest.mock.call("profile_id", "user-1"),
            ],
        )
        items_query.eq.assert_called_once_with("order_id", "order-1")

    def test_order_complete_does_not_load_items_for_another_users_order(self):
        self.log_in_test_user()
        order_query = Mock()
        order_query.select.return_value = order_query
        order_query.eq.return_value = order_query
        order_query.limit.return_value = order_query
        order_query.execute.return_value = SimpleNamespace(data=[])
        self.supabase.table.return_value = order_query

        response = self.client.get("/order/complete/order-other")

        self.assertEqual(response.status_code, 404)
        self.assertIn("본인 주문을 찾을 수 없습니다.".encode(), response.data)
        self.assertEqual(
            order_query.eq.call_args_list,
            [
                unittest.mock.call("id", "order-other"),
                unittest.mock.call("profile_id", "user-1"),
            ],
        )
        self.assertEqual(
            [call.args[0] for call in self.supabase.table.call_args_list],
            ["orders"],
        )

    def test_order_confirm_stops_after_conditional_stock_update_failure(self):
        self.log_in_test_user()
        with self.client.session_transaction() as state:
            state["csrf_token"] = "csrf-test"
        self.configure_order_confirmation_queries(
            [{
                "id": "order-1", "profile_id": "user-1", "status": "pending",
                "total_amount": 22000, "shipping_fee": 3000,
            }],
            [{
                "id": "item-1", "product_id": "product-1", "option_id": "option-1",
                "product_name": "주문 상품", "color": "네이비", "size": "L",
                "quantity": 2, "price": "9500",
                "product": {
                    "id": "product-1", "name": "주문 상품", "price": 10000,
                    "sale_price": 9000, "is_active": True,
                },
                "option": {
                    "id": "option-1", "product_id": "product-1",
                    "color": "네이비", "size": "L",
                    "additional_price": 500, "stock": 2,
                },
            }],
            stock_data=[],
        )

        with (
            patch.dict(
                os.environ,
                {
                    "SUPABASE_URL": "https://example.supabase.co",
                    "SUPABASE_SECRET_KEY": "server-only-test-key",
                },
            ),
            patch("routes.main.create_client", return_value=self.service_client),
        ):
            response = self.client.post(
                "/order/confirm/order-1", data={"csrf_token": "csrf-test"}
            )

        self.assertEqual(response.status_code, 409)
        self.assertIn("재고 차감에 실패했습니다.".encode(), response.data)
        self.assertIn("자동으로 되돌려지지 않습니다.".encode(), response.data)
        self.cart_delete_query.delete.assert_not_called()
        self.paid_order_query.update.assert_not_called()

    def test_order_confirm_stops_when_cart_items_were_not_deleted(self):
        self.log_in_test_user()
        with self.client.session_transaction() as state:
            state["csrf_token"] = "csrf-test"
        self.configure_order_confirmation_queries(
            [{
                "id": "order-1", "profile_id": "user-1", "status": "pending",
                "total_amount": 22000, "shipping_fee": 3000,
            }],
            [{
                "id": "item-1", "product_id": "product-1", "option_id": "option-1",
                "product_name": "주문 상품", "color": "네이비", "size": "L",
                "quantity": 2, "price": "9500",
                "product": {
                    "id": "product-1", "name": "주문 상품", "price": 10000,
                    "sale_price": 9000, "is_active": True,
                },
                "option": {
                    "id": "option-1", "product_id": "product-1",
                    "color": "네이비", "size": "L",
                    "additional_price": 500, "stock": 4,
                },
            }],
        )
        self.cart_delete_query.execute.return_value = SimpleNamespace(data=[])

        with (
            patch.dict(
                os.environ,
                {
                    "SUPABASE_URL": "https://example.supabase.co",
                    "SUPABASE_SECRET_KEY": "server-only-test-key",
                },
            ),
            patch("routes.main.create_client", return_value=self.service_client),
        ):
            response = self.client.post(
                "/order/confirm/order-1", data={"csrf_token": "csrf-test"}
            )

        self.assertEqual(response.status_code, 409)
        self.assertIn("주문 장바구니 항목 삭제에 실패했습니다.".encode(), response.data)
        self.assertIn("자동으로 되돌려지지 않습니다.".encode(), response.data)
        self.paid_order_query.update.assert_not_called()

    def test_order_create_inserts_header_then_current_cart_snapshots(self):
        self.log_in_test_user()
        self.app.config["TESTING"] = False
        with self.client.session_transaction() as state:
            state["csrf_token"] = "csrf-test"
        cart_query, order_query, order_items_query = self.configure_order_queries(
            [{
                "id": "cart-1",
                "product_id": "product-1",
                "option_id": "option-1",
                "quantity": 2,
                "product": {
                    "id": "product-1",
                    "name": "주문 상품",
                    "price": 10000,
                    "sale_price": 9000,
                    "thumbnail_url": None,
                },
                "option": {
                    "id": "option-1",
                    "product_id": "product-1",
                    "color": "네이비",
                    "size": "L",
                    "stock": 4,
                    "additional_price": 500,
                },
            }]
        )

        response = self.client.post(
            "/order/create",
            data={
                "csrf_token": "csrf-test",
                "recipient_name": "홍길동",
                "recipient_phone": "010-1234-5678",
                "shipping_address": "서울시 주소 123",
                "memo": "주문 테이블에 저장하지 않을 값",
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location, "/payment/checkout/order-1")
        self.assertEqual(
            [call.args[0] for call in self.supabase.table.call_args_list],
            ["carts", "orders", "order_items", "orders", "order_items"],
        )
        self.supabase.rpc.assert_called_once_with(
            "set_pending_order_amount",
            {"p_order_id": "order-1"},
        )
        cart_query.eq.assert_called_once_with("profile_id", "user-1")
        order_payload = order_query.insert.call_args.args[0]
        self.assertEqual(
            set(order_payload),
            {
                "profile_id", "order_number", "shipping_address",
                "recipient_name", "recipient_phone", "status",
                "shipping_fee", "total_amount",
            },
        )
        self.assertEqual(order_payload["profile_id"], "user-1")
        self.assertEqual(order_payload["status"], "pending")
        self.assertEqual(order_payload["shipping_fee"], 0)
        self.assertEqual(order_payload["total_amount"], 0)
        self.assertRegex(order_payload["order_number"], r"^[0-9]{8}-[0-9A-F]{16}$")
        self.assertEqual(
            order_items_query.insert.call_args.args[0],
            [{
                "order_id": "order-1",
                "product_id": "product-1",
                "option_id": "option-1",
                "product_name": "주문 상품",
                "color": "네이비",
                "size": "L",
                "quantity": 2,
                "price": "9500",
            }],
        )

    def test_order_create_exposes_only_client_key_for_real_toss_checkout(self):
        self.log_in_test_user()
        self.app.config.update(
            TESTING=False,
            DUMMY_PAYMENT_ENABLED=True,
            TOSS_PAYMENTS_ENABLED=True,
            TOSSPAYMENTS_CLIENT_KEY="test_ck_public",
            TOSSPAYMENTS_SECRET_KEY="test_sk_private",
        )
        with self.client.session_transaction() as state:
            state["csrf_token"] = "csrf-test"
        _, order_query, _ = self.configure_order_queries(
            [{
                "id": "cart-1",
                "product_id": "product-1",
                "option_id": "option-1",
                "quantity": 2,
                "product": {
                    "id": "product-1",
                    "name": "주문 상품",
                    "price": 10000,
                    "sale_price": 9000,
                    "thumbnail_url": None,
                },
                "option": {
                    "id": "option-1",
                    "product_id": "product-1",
                    "color": "네이비",
                    "size": "L",
                    "stock": 4,
                    "additional_price": 500,
                },
            }]
        )

        response = self.client.post(
            "/order/create",
            data={
                "csrf_token": "csrf-test",
                "recipient_name": "홍길동",
                "recipient_phone": "010-1234-5678",
                "shipping_address": "서울시 주소 123",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location, "/payment/checkout/order-1")
        self.assertEqual(
            self.supabase.rpc.call_args.args,
            (
                "set_pending_order_amount",
                {"p_order_id": "order-1"},
            ),
        )
        order_query.update.assert_not_called()
        checkout_response = self.client.get("/payment/checkout/order-1")
        html = checkout_response.get_data(as_text=True)
        self.assertEqual(checkout_response.status_code, 200)
        self.assertIn("test_ck_public", html)
        self.assertIn("toss_payment.js", html)
        self.assertIn('data-amount="22000"', html)
        self.assertIn('data-order-id="order-1"', html)
        self.assertIn('data-order-name="주문 상품"', html)
        self.assertIn('data-success-url="/payment/success"', html)
        self.assertIn('data-fail-url="/order/payment/fail"', html)
        self.assertNotIn("test_sk_private", html)

    def test_payment_checkout_rejects_an_order_not_owned_by_the_user(self):
        self.log_in_test_user()
        order_query = Mock()
        order_query.select.return_value = order_query
        order_query.eq.return_value = order_query
        order_query.limit.return_value = order_query
        order_query.execute.return_value = SimpleNamespace(data=[])
        self.supabase.table.side_effect = {"orders": order_query}.get

        response = self.client.get("/payment/checkout/order-other")

        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            order_query.eq.call_args_list,
            [
                unittest.mock.call("id", "order-other"),
                unittest.mock.call("profile_id", "user-1"),
            ],
        )
        self.assertEqual(self.supabase.table.call_args.args[0], "orders")

    def test_payment_checkout_rejects_orders_that_are_not_pending(self):
        self.log_in_test_user()
        order_query = Mock()
        order_query.select.return_value = order_query
        order_query.eq.return_value = order_query
        order_query.limit.return_value = order_query
        order_query.execute.return_value = SimpleNamespace(
            data=[{
                "id": "order-1",
                "profile_id": "user-1",
                "status": "paid",
                "order_number": "order-number",
                "total_amount": 20000,
                "shipping_fee": 3000,
            }]
        )
        self.supabase.table.side_effect = {"orders": order_query}.get

        response = self.client.get("/payment/checkout/order-1")

        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.supabase.table.call_count, 1)

    def test_order_create_with_dummy_payment_enabled_requires_explicit_confirmation(self):
        self.log_in_test_user()
        self.app.config["TESTING"] = False
        self.app.config["DUMMY_PAYMENT_ENABLED"] = True
        with self.client.session_transaction() as state:
            state["csrf_token"] = "csrf-test"
        self.configure_order_queries(
            [{
                "id": "cart-1",
                "product_id": "product-1",
                "option_id": "option-1",
                "quantity": 1,
                "product": {
                    "id": "product-1", "name": "주문 상품", "price": 10000,
                    "sale_price": None, "thumbnail_url": None,
                },
                "option": {
                    "id": "option-1", "product_id": "product-1",
                    "color": "네이비", "size": "L", "stock": 2,
                    "additional_price": 0,
                },
            }]
        )

        response = self.client.post(
            "/order/create",
            data={
                "csrf_token": "csrf-test",
                "recipient_name": "홍길동",
                "recipient_phone": "010-1234-5678",
                "shipping_address": "서울시 주소 123",
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location, "/payment/checkout/order-1")
        self.assertEqual(
            [call.args[0] for call in self.supabase.table.call_args_list],
            ["carts", "orders", "order_items", "orders", "order_items"],
        )

    def test_order_create_does_not_render_success_when_item_insert_returns_no_rows(self):
        self.log_in_test_user()
        with self.client.session_transaction() as state:
            state["csrf_token"] = "csrf-test"
        _, _, order_items_query = self.configure_order_queries(
            [{
                "id": "cart-1",
                "product_id": "product-1",
                "option_id": "option-1",
                "quantity": 1,
                "product": {
                    "id": "product-1", "name": "주문 상품", "price": 10000,
                    "sale_price": None, "thumbnail_url": None,
                },
                "option": {
                    "id": "option-1", "product_id": "product-1",
                    "color": "네이비", "size": "L", "stock": 2,
                    "additional_price": 0,
                },
            }]
        )
        order_items_query.execute.side_effect = [SimpleNamespace(data=[])]

        response = self.client.post(
            "/order/create",
            data={
                "csrf_token": "csrf-test",
                "recipient_name": "홍길동",
                "recipient_phone": "010-1234-5678",
                "shipping_address": "서울시 주소 123",
            },
        )

        self.assertEqual(response.status_code, 503)
        self.assertIn("주문은 생성되었으나 상품 정보를 저장하지 못했습니다.".encode(), response.data)
        self.assertNotIn("주문이 접수되었습니다.".encode(), response.data)

    def test_order_create_rejects_bad_address_and_overstock_before_inserting(self):
        self.log_in_test_user()
        with self.client.session_transaction() as state:
            state["csrf_token"] = "csrf-test"
        self.configure_order_queries(
            [{
                "id": "cart-1",
                "product_id": "product-1",
                "option_id": "option-1",
                "quantity": 3,
                "product": {
                    "id": "product-1", "name": "상품", "price": 10000,
                    "sale_price": None, "thumbnail_url": None,
                },
                "option": {
                    "id": "option-1", "product_id": "product-1",
                    "color": "블랙", "size": "M", "stock": 2,
                    "additional_price": 0,
                },
            }]
        )

        response = self.client.post(
            "/order/create",
            data={
                "csrf_token": "csrf-test",
                "recipient_name": "홍길동",
                "recipient_phone": "01012345678",
                "shipping_address": "주소",
            },
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("휴대폰 번호는 010-0000-0000 형식으로 입력해 주세요.".encode(), response.data)
        self.assertIn("배송 주소는 5자 이상 입력해 주세요.".encode(), response.data)
        self.assertIn("재고가 부족한 상품이 있어 주문할 수 없습니다.".encode(), response.data)
        self.assertNotIn("orders", [call.args[0] for call in self.supabase.table.call_args_list])

    def test_cart_delete_only_deletes_the_current_users_item(self):
        self.log_in_test_user()
        cart_query = self.configure_cart_delete_query([{"id": "cart-1"}])

        response = self.client.delete("/cart/cart-1")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"success": True})
        self.assertEqual(
            cart_query.eq.call_args_list,
            [
                unittest.mock.call("id", "cart-1"),
                unittest.mock.call("profile_id", "user-1"),
                unittest.mock.call("id", "cart-1"),
                unittest.mock.call("profile_id", "user-1"),
            ],
        )
        cart_query.delete.assert_called_once_with()

    def test_cart_delete_rejects_another_users_item_without_deleting(self):
        self.log_in_test_user()
        cart_query = self.configure_cart_delete_query([])

        response = self.client.delete("/cart/cart-other")

        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            response.get_json(),
            {"success": False, "message": "장바구니 상품을 찾을 수 없습니다."},
        )
        cart_query.delete.assert_not_called()


if __name__ == "__main__":
    unittest.main()
