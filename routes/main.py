"""쇼핑몰 메인 페이지 라우트."""

import os

import httpx
from flask import Blueprint, current_app, render_template
from postgrest.exceptions import APIError
from supabase import create_client

main = Blueprint("main", __name__)

LOOKBOOK_PRODUCTS = (
    ("Moss Camper", "올리브 그린", "images/moss-camper.svg"),
    ("Cherry Fuzz", "체리 레드", "images/cherry-fuzz.svg"),
    ("Denim Patchwork", "데님 블루", "images/denim-patchwork.svg"),
    ("Midnight Gloss", "블랙", "images/midnight-gloss.svg"),
)


@main.route("/")
def home():
    """Supabase의 활성 추천 상품을 메인 페이지에 보여줍니다."""
    products = []
    products_unavailable = False
    supabase_url = os.getenv("SUPABASE_URL")
    supabase_key = os.getenv("SUPABASE_PUBLISHABLE_KEY")
    missing_settings = [
        name
        for name, value in (
            ("SUPABASE_URL", supabase_url),
            ("SUPABASE_PUBLISHABLE_KEY", supabase_key),
        )
        if not value
    ]

    if missing_settings:
        current_app.logger.error(
            "Supabase 환경 변수가 설정되지 않았습니다: %s",
            ", ".join(missing_settings),
        )
        products_unavailable = True
    else:
        try:
            response = (
                create_client(supabase_url, supabase_key)
                .table("products")
                .select("price")
                .eq("is_active", True)
                .eq("is_featured", True)
                .limit(4)
                .execute()
            )
            products = [
                {
                    "name": name,
                    "shade": shade,
                    "price": "{:,}원".format(int(product["price"])),
                    "image": image,
                }
                for product, (name, shade, image) in zip(
                    response.data,
                    LOOKBOOK_PRODUCTS,
                )
            ]
        except APIError as error:
            current_app.logger.error(
                "Supabase 상품 조회 API 오류 (코드: %s).",
                error.code or "unknown",
            )
            products_unavailable = True
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as error:
            current_app.logger.error(
                "Supabase 상품 조회에 실패했습니다 (%s).",
                type(error).__name__,
            )
            products_unavailable = True

    return render_template(
        "index.html",
        products=products,
        products_unavailable=products_unavailable,
    )
