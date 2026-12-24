import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx
from flask import Flask
from postgrest.exceptions import APIError

from app_factory import create_app
from routes import main


class ProductRouteTests(unittest.TestCase):
    def setUp(self):
        app = Flask(__name__, template_folder="../templates")
        app.register_blueprint(main)
        app.config["TESTING"] = True
        self.client = app.test_client()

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

    def test_successful_response_renders_bucket_hats_with_original_prices(self):
        products = [
            {"name": "기존 상품 1", "price": 49000, "thumbnail_url": "https://example.com/1.jpg"},
            {"name": "기존 상품 2", "price": 52000, "thumbnail_url": "https://example.com/2.jpg"},
            {"name": "기존 상품 3", "price": 55000, "thumbnail_url": "https://example.com/3.jpg"},
            {"name": "기존 상품 4", "price": 58000, "thumbnail_url": "https://example.com/4.jpg"},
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
        for name, shade, price, image in (
            ("Moss Camper", "올리브 그린", "49,000원", "moss-camper.svg"),
            ("Cherry Fuzz", "체리 레드", "52,000원", "cherry-fuzz.svg"),
            ("Denim Patchwork", "데님 블루", "55,000원", "denim-patchwork.svg"),
            ("Midnight Gloss", "블랙", "58,000원", "midnight-gloss.svg"),
        ):
            self.assertIn(name.encode(), response.data)
            self.assertIn(shade.encode(), response.data)
            self.assertIn(price.encode(), response.data)
            self.assertIn(
                f'/static/images/{image}'.encode(),
                response.data,
            )
        self.assertNotIn("https://example.com".encode(), response.data)


if __name__ == "__main__":
    unittest.main()
