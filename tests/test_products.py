import os
import tempfile
import unittest

from flask import Flask

from database import get_db, init_app as init_database
from routes import main


class ProductRouteTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        app = Flask(__name__, template_folder="../templates")
        app.register_blueprint(main)
        app.config["TESTING"] = True
        app.config["DATABASE"] = os.path.join(self.temp_dir.name, "shop.db")
        init_database(app)
        self.app = app
        self.client = app.test_client()

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_seeded_products_are_rendered_from_local_database(self):
        response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertIn("클래식 오버핏 셔츠".encode(), response.data)
        self.assertIn("49,000원".encode(), response.data)
        self.assertIn("https://picsum.photos/seed/vibe-shirt/700/850".encode(), response.data)
        self.assertEqual(response.data.count(b'class="card product-card'), 4)

    def test_empty_database_shows_empty_state(self):
        with self.app.app_context():
            get_db().execute("DELETE FROM products")
            get_db().commit()

        response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertIn("현재 표시할 상품이 없습니다.".encode(), response.data)


if __name__ == "__main__":
    unittest.main()
