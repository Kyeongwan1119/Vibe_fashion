"""쇼핑몰 메인 페이지 라우트."""

from flask import Blueprint, render_template

from database import get_db

main = Blueprint("main", __name__)


@main.route("/")
def home():
    """로컬 데이터베이스의 상품을 메인 페이지에 보여줍니다."""
    rows = get_db().execute(
        "SELECT name, price, image FROM products ORDER BY id LIMIT 4"
    ).fetchall()
    products = [
        {
            "name": row["name"],
            "price": "{:,}원".format(row["price"]),
            "thumbnail_url": row["image"],
        }
        for row in rows
    ]

    return render_template("index.html", products=products)
