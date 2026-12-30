"""쇼핑몰 메인 페이지 라우트."""

import base64
import os
import re
import secrets
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

import httpx
import requests
from flask import (
    Blueprint,
    current_app,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from postgrest.exceptions import APIError
from supabase import create_client

main = Blueprint("main", __name__)

REFUND_CATEGORIES = {
    "단순변심",
    "상품불량",
    "배송오류",
    "사이즈불일치",
    "기타",
}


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
                .select("id,name,price,sale_price,thumbnail_url,product_options(color)")
                .eq("is_active", True)
                .eq("is_featured", True)
                .limit(4)
                .execute()
            )
            products = [
                {
                    "name": product["name"],
                    "colors": sorted(
                        {option["color"] for option in product["product_options"]}
                    ),
                    "id": product["id"],
                    "price": "{:,}원".format(int(product["price"])),
                    "sale_price": "{:,}원".format(
                        int(
                            product["price"]
                            if product.get("sale_price") is None
                            else product["sale_price"]
                        )
                    ),
                    "has_sale": product.get("sale_price") is not None,
                    "image": product["thumbnail_url"],
                }
                for product in response.data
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


def _public_supabase_client():
    supabase_url = os.getenv("SUPABASE_URL")
    supabase_key = os.getenv("SUPABASE_PUBLISHABLE_KEY")
    if not supabase_url or not supabase_key:
        current_app.logger.error(
            "상품 조회에 필요한 Supabase 환경 변수가 설정되지 않았습니다."
        )
        return None
    try:
        return create_client(supabase_url, supabase_key)
    except (httpx.HTTPError, ValueError) as error:
        current_app.logger.error(
            "Supabase 상품 조회 클라이언트를 만들지 못했습니다 (%s).",
            type(error).__name__,
        )
        return None


def _product_error(status_code, message):
    return (
        render_template(
            "product_detail.html",
            product=None,
            colors=[],
            unavailable=status_code == 503,
            error_message=message,
        ),
        status_code,
    )


@main.get("/products/<product_id>")
def product_detail(product_id):
    """상품과 색상 옵션을 조회해 상세 화면을 표시합니다."""
    client = _public_supabase_client()
    if client is None:
        return _product_error(503, "상품 정보를 불러오지 못했습니다. 잠시 후 다시 시도해 주세요.")

    try:
        product_response = (
            client.table("products")
            .select("id,name,description,price,sale_price,thumbnail_url")
            .eq("id", product_id)
            .eq("is_active", True)
            .limit(1)
            .execute()
        )
        if not product_response.data:
            return _product_error(404, "상품을 찾을 수 없습니다.")

        product = product_response.data[0]
        options_response = (
            client.table("product_options")
            .select("color")
            .eq("product_id", product_id)
            .execute()
        )
        colors = sorted(
            {
                option["color"]
                for option in options_response.data
                if option.get("color")
            }
        )
        regular_price = int(product["price"])
        sale_price = product.get("sale_price")
        product["regular_price_display"] = "{:,}원".format(regular_price)
        product["sale_price_display"] = "{:,}원".format(
            regular_price if sale_price is None else int(sale_price)
        )
        product["has_sale"] = sale_price is not None
        product["effective_price"] = int(
            regular_price if sale_price is None else sale_price
        )
    except APIError as error:
        current_app.logger.error(
            "Supabase 상품 상세 조회 API 오류 (코드: %s).",
            error.code or "unknown",
        )
        return _product_error(
            503, "상품 정보를 불러오지 못했습니다. 잠시 후 다시 시도해 주세요."
        )
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as error:
        current_app.logger.error(
            "Supabase 상품 상세 조회에 실패했습니다 (%s).",
            type(error).__name__,
        )
        return _product_error(
            503, "상품 정보를 불러오지 못했습니다. 잠시 후 다시 시도해 주세요."
        )

    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe(32)
    return render_template(
        "product_detail.html",
        product=product,
        colors=colors,
        options_url=url_for("main.product_options", product_id=product_id),
        csrf_token=session["csrf_token"],
        unavailable=False,
        error_message=None,
    )


@main.get("/api/products/<product_id>/sizes")
def product_options(product_id):
    """선택한 색상의 사이즈별 옵션 ID, 재고와 추가 금액을 반환합니다."""
    color = request.args.get("color", "").strip()
    if not color:
        return jsonify(error="색상을 선택해 주세요."), 400

    client = _public_supabase_client()
    if client is None:
        return jsonify(error="옵션 정보를 불러오지 못했습니다."), 503

    try:
        response = (
            client.table("product_options")
            .select("id,size,stock,additional_price")
            .eq("product_id", product_id)
            .eq("color", color)
            .order("size")
            .execute()
        )
    except APIError as error:
        current_app.logger.error(
            "Supabase 상품 옵션 조회 API 오류 (코드: %s).",
            error.code or "unknown",
        )
        return jsonify(error="옵션 정보를 불러오지 못했습니다."), 503
    except (httpx.HTTPError, TypeError, ValueError) as error:
        current_app.logger.error(
            "Supabase 상품 옵션 조회에 실패했습니다 (%s).",
            type(error).__name__,
        )
        return jsonify(error="옵션 정보를 불러오지 못했습니다."), 503

    return jsonify(
        [
            {
                "id": option["id"],
                "size": option["size"],
                "stock": int(option["stock"]),
                "additional_price": int(option.get("additional_price") or 0),
            }
            for option in response.data
        ]
    )


@main.post("/products/<product_id>/cart")
def add_to_cart(product_id):
    """선택한 상품 옵션과 수량을 로그인 사용자의 장바구니에 저장합니다."""
    csrf_token = session.get("csrf_token", "")
    supplied_token = request.form.get("csrf_token", "")
    if not csrf_token or not secrets.compare_digest(csrf_token, supplied_token):
        return _product_error(400, "요청이 유효하지 않습니다. 페이지를 새로고침해 주세요.")

    user_id = session.get("user_id")
    if not user_id:
        return redirect(url_for("auth.login", error="login_required"))

    option_id = request.form.get("option_id", "")
    try:
        quantity = int(request.form.get("quantity", ""))
    except ValueError:
        flash("수량을 다시 선택해 주세요.", "danger")
        return redirect(url_for("main.product_detail", product_id=product_id))
    if not option_id or not 1 <= quantity <= 10:
        flash("색상, 사이즈와 수량을 확인해 주세요.", "danger")
        return redirect(url_for("main.product_detail", product_id=product_id))

    try:
        option_response = (
            g.supabase.table("product_options")
            .select("id,stock")
            .eq("id", option_id)
            .eq("product_id", product_id)
            .limit(1)
            .execute()
        )
        if not option_response.data:
            flash("선택한 옵션을 찾을 수 없습니다.", "danger")
            return redirect(url_for("main.product_detail", product_id=product_id))

        option = option_response.data[0]
        stock = int(option["stock"])
        existing_response = (
            g.supabase.table("carts")
            .select("quantity")
            .eq("profile_id", user_id)
            .eq("option_id", option_id)
            .limit(1)
            .execute()
        )
        existing_quantity = (
            int(existing_response.data[0]["quantity"])
            if existing_response.data
            else 0
        )
        total_quantity = existing_quantity + quantity
        if stock < 1 or total_quantity > stock:
            flash("선택한 옵션의 재고가 부족합니다.", "danger")
            return redirect(url_for("main.product_detail", product_id=product_id))

        (
            g.supabase.table("carts")
            .upsert(
                {
                    "profile_id": user_id,
                    "product_id": product_id,
                    "option_id": option_id,
                    "quantity": total_quantity,
                },
                on_conflict="profile_id,option_id",
            )
            .execute()
        )
    except APIError as error:
        current_app.logger.error(
            "Supabase 장바구니 저장 API 오류 (코드: %s).",
            error.code or "unknown",
        )
        flash("장바구니에 담지 못했습니다. 잠시 후 다시 시도해 주세요.", "danger")
        return redirect(url_for("main.product_detail", product_id=product_id))
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as error:
        current_app.logger.error(
            "장바구니 저장에 실패했습니다 (%s).",
            type(error).__name__,
        )
        flash("장바구니에 담지 못했습니다. 잠시 후 다시 시도해 주세요.", "danger")
        return redirect(url_for("main.product_detail", product_id=product_id))

    flash("장바구니에 담았습니다.", "success")
    return redirect(url_for("main.product_detail", product_id=product_id))


@main.post("/cart/add")
def add_cart_item():
    """로그인 사용자의 장바구니에 상품 옵션과 수량을 추가합니다."""
    user_id = session.get("user_id")
    if not user_id:
        return redirect(url_for("auth.login", error="login_required"))

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(success=False, message="요청 정보를 확인해 주세요."), 400

    option_id = data.get("option_id")
    quantity = data.get("quantity")
    if (
        not isinstance(option_id, str)
        or not option_id.strip()
        or isinstance(quantity, bool)
        or not isinstance(quantity, int)
        or quantity < 1
    ):
        return jsonify(success=False, message="옵션과 수량을 확인해 주세요."), 400
    option_id = option_id.strip()

    try:
        option_response = (
            g.supabase.table("product_options")
            .select("id,product_id,stock")
            .eq("id", option_id)
            .limit(1)
            .execute()
        )
        if not option_response.data:
            return jsonify(success=False, message="선택한 옵션을 찾을 수 없습니다."), 404

        option = option_response.data[0]
        product_id = option["product_id"]
        stock = int(option["stock"])
        if quantity > stock:
            return (
                jsonify(
                    success=False,
                    message="재고가 부족합니다(현재 {}개)".format(stock),
                ),
                400,
            )

        existing_response = (
            g.supabase.table("carts")
            .select("quantity")
            .eq("profile_id", user_id)
            .eq("option_id", option_id)
            .limit(1)
            .execute()
        )
        existing_quantity = (
            int(existing_response.data[0]["quantity"])
            if existing_response.data
            else 0
        )
        total_quantity = existing_quantity + quantity
        if total_quantity > stock:
            return (
                jsonify(
                    success=False,
                    message="재고가 부족합니다(현재 {}개)".format(stock),
                ),
                400,
            )

        (
            g.supabase.table("carts")
            .upsert(
                {
                    "profile_id": user_id,
                    "product_id": product_id,
                    "option_id": option_id,
                    "quantity": total_quantity,
                },
                on_conflict="profile_id,option_id",
            )
            .execute()
        )
    except APIError as error:
        current_app.logger.error(
            "Supabase 장바구니 저장 API 오류 (코드: %s).",
            error.code or "unknown",
        )
        return jsonify(success=False, message="장바구니에 담지 못했습니다."), 503
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as error:
        current_app.logger.error(
            "장바구니 저장에 실패했습니다 (%s).",
            type(error).__name__,
        )
        return jsonify(success=False, message="장바구니에 담지 못했습니다."), 503

    return jsonify(success=True, message="장바구니에 담겼습니다")


@main.patch("/cart/<cart_id>")
def update_cart_item(cart_id):
    """본인 장바구니 상품의 수량을 변경하고 변경된 소계를 반환합니다."""
    user_id = session.get("user_id")
    if not user_id:
        return redirect(url_for("auth.login", error="login_required"))

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(success=False, message="요청 정보를 확인해 주세요."), 400

    quantity = data.get("quantity")
    if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity < 1:
        return jsonify(success=False, message="수량은 1개 이상이어야 합니다."), 400

    try:
        cart_response = (
            g.supabase.table("carts")
            .select("id,product_id,option_id")
            .eq("id", cart_id)
            .eq("profile_id", user_id)
            .limit(1)
            .execute()
        )
        if not cart_response.data:
            return jsonify(success=False, message="장바구니 상품을 찾을 수 없습니다."), 404

        cart_item = cart_response.data[0]
        option_response = (
            g.supabase.table("product_options")
            .select("stock,additional_price")
            .eq("id", cart_item["option_id"])
            .eq("product_id", cart_item["product_id"])
            .limit(1)
            .execute()
        )
        if not option_response.data:
            return jsonify(success=False, message="상품 옵션을 찾을 수 없습니다."), 404

        option = option_response.data[0]
        stock = int(option["stock"])
        if quantity > stock:
            return (
                jsonify(
                    success=False,
                    message="재고가 부족합니다(현재 {}개)".format(stock),
                ),
                400,
            )

        product_response = (
            g.supabase.table("products")
            .select("price,sale_price")
            .eq("id", cart_item["product_id"])
            .limit(1)
            .execute()
        )
        if not product_response.data:
            return jsonify(success=False, message="상품을 찾을 수 없습니다."), 404

        product = product_response.data[0]
        unit_price = (
            product["price"]
            if product.get("sale_price") is None
            else product["sale_price"]
        )
        subtotal = quantity * (
            int(unit_price) + int(option.get("additional_price") or 0)
        )
        update_response = (
            g.supabase.table("carts")
            .update({"quantity": quantity})
            .eq("id", cart_id)
            .eq("profile_id", user_id)
            .select("id")
            .execute()
        )
        if not update_response.data:
            return jsonify(success=False, message="장바구니 상품을 찾을 수 없습니다."), 404
    except APIError as error:
        current_app.logger.error(
            "Supabase 장바구니 수량 변경 API 오류 (코드: %s).",
            error.code or "unknown",
        )
        return jsonify(success=False, message="장바구니 수량을 변경하지 못했습니다."), 503
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as error:
        current_app.logger.error(
            "장바구니 수량 변경에 실패했습니다 (%s).",
            type(error).__name__,
        )
        return jsonify(success=False, message="장바구니 수량을 변경하지 못했습니다."), 503

    return jsonify(success=True, subtotal=subtotal)


def _cart_snapshot(user_id):
    """로그인 사용자의 장바구니와 JOIN 상품 데이터를 계산합니다."""
    cart_response = (
        g.supabase.table("carts")
        .select(
            "id,quantity,"
            "product_id,option_id,"
            "product:products(id,name,price,sale_price,thumbnail_url),"
            "option:product_options!cart_option_product_fk("
                "id,product_id,color,size,stock,additional_price)"
        )
        .eq("profile_id", user_id)
        .execute()
    )
    items = []
    subtotal_total = 0
    has_out_of_stock = False
    for cart_item in cart_response.data:
        product = cart_item["product"]
        option = cart_item["option"]
        if product is None or option is None:
            raise ValueError("장바구니 상품 정보를 찾을 수 없습니다.")
        base_price = (
            product["price"]
            if product.get("sale_price") is None
            else product["sale_price"]
        )
        price_snapshot = Decimal(str(base_price)) + Decimal(
            str(option.get("additional_price") or 0)
        )
        unit_price = int(price_snapshot)
        quantity = int(cart_item["quantity"])
        subtotal = unit_price * quantity
        stock = int(option["stock"])
        subtotal_total += subtotal
        has_out_of_stock = has_out_of_stock or stock == 0
        items.append(
            {
                "id": cart_item["id"],
                "product_id": cart_item.get("product_id"),
                "option_id": cart_item.get("option_id"),
                "name": product["name"],
                "image": product.get("thumbnail_url"),
                "color": option["color"],
                "size": option["size"],
                "quantity": quantity,
                "stock": stock,
                "out_of_stock": stock == 0,
                "unit_price": unit_price,
                "price_snapshot": price_snapshot,
                "unit_price_display": "{:,}원".format(unit_price),
                "subtotal": subtotal,
                "subtotal_display": "{:,}원".format(subtotal),
            }
        )
    shipping_fee = 0 if subtotal_total >= 50000 else 3000
    return {
        "items": items,
        "subtotal": subtotal_total,
        "shipping_fee": shipping_fee,
        "total": subtotal_total + shipping_fee,
        "has_out_of_stock": has_out_of_stock,
    }


def _calculate_order_amounts(items):
    if not items:
        raise ValueError("주문 상품 상세를 찾을 수 없습니다.")

    subtotal = Decimal("0")
    quantities_by_option = {}
    stock_by_option = {}
    for item in items:
        product = item.get("product")
        option = item.get("option")
        if (
            not isinstance(product, dict)
            or not isinstance(option, dict)
            or not product.get("is_active")
            or not item.get("product_id")
            or item.get("product_id") != product.get("id")
            or not item.get("option_id")
            or item.get("option_id") != option.get("id")
            or option.get("product_id") != product.get("id")
            or item.get("product_name") != product.get("name")
            or item.get("color") != option.get("color")
            or item.get("size") != option.get("size")
        ):
            raise ValueError(
                "주문 상품 정보가 현재 상품 또는 옵션 정보와 일치하지 않습니다."
            )

        quantity = int(item["quantity"])
        stock = int(option["stock"])
        if quantity < 1:
            raise ValueError("주문 수량이 올바르지 않습니다.")
        if stock < quantity:
            raise ValueError("재고가 부족하여 주문을 확정할 수 없습니다.")

        base_price = (
            product["price"]
            if product.get("sale_price") is None
            else product["sale_price"]
        )
        unit_price = Decimal(str(base_price)) + Decimal(
            str(option.get("additional_price") or 0)
        )
        if unit_price != Decimal(str(item["price"])):
            raise ValueError(
                "주문 후 상품 가격이 변경되었습니다. 새 주문을 생성해 주세요."
            )
        subtotal += unit_price * quantity
        option_id = item["option_id"]
        quantities_by_option[option_id] = (
            quantities_by_option.get(option_id, 0) + quantity
        )
        stock_by_option[option_id] = stock

    shipping_fee = Decimal("0") if subtotal >= 50000 else Decimal("3000")
    total_amount = subtotal + shipping_fee
    if total_amount != total_amount.to_integral_value():
        raise ValueError("결제 금액은 1원 단위로 계산해야 합니다.")
    return (
        subtotal,
        shipping_fee,
        total_amount,
        quantities_by_option,
        stock_by_option,
    )


def _render_cart_page(snapshot, unavailable=False):
    return render_template(
        "cart.html",
        items=snapshot["items"],
        subtotal_display="{:,}원".format(snapshot["subtotal"]),
        shipping_display="무료" if snapshot["shipping_fee"] == 0 else "3,000원",
        total_display="{:,}원".format(snapshot["total"]),
        has_out_of_stock=snapshot["has_out_of_stock"],
        unavailable=unavailable,
    )


def _dummy_payment_enabled():
    return current_app.testing or (
        current_app.config.get("DUMMY_PAYMENT_ENABLED", False)
        and not _toss_payment_enabled()
    )


def _toss_payment_enabled():
    return current_app.config.get("TOSS_PAYMENTS_ENABLED", False)


def _render_checkout_page(
    snapshot,
    form_values=None,
    errors=None,
    order_created=False,
    order_number=None,
    order_id=None,
    order_status=None,
    payment_amount=None,
    payment_order_name=None,
    payment_customer_name=None,
    payment_customer_phone=None,
):
    return render_template(
        "order_checkout.html",
        items=snapshot["items"],
        subtotal_display="{:,}원".format(snapshot["subtotal"]),
        shipping_display="무료" if snapshot["shipping_fee"] == 0 else "3,000원",
        total_display="{:,}원".format(snapshot["total"]),
        form_values=form_values or {},
        errors=errors or [],
        test_mode=_dummy_payment_enabled(),
        order_created=order_created,
        order_number=order_number,
        order_id=order_id,
        order_status=order_status,
        payment_enabled=_toss_payment_enabled(),
        toss_client_key=current_app.config.get("TOSSPAYMENTS_CLIENT_KEY"),
        payment_amount=payment_amount,
        payment_order_name=payment_order_name,
        payment_customer_name=payment_customer_name,
        payment_customer_phone=payment_customer_phone,
    )


def _cancel_toss_payment(payment_key):
    secret_key = current_app.config.get("TOSSPAYMENTS_SECRET_KEY")
    if not secret_key:
        current_app.logger.error("토스페이먼츠 결제 취소 키가 설정되지 않았습니다.")
        return False
    try:
        response = requests.post(
            "https://api.tosspayments.com/v1/payments/{}/cancel".format(
                payment_key
            ),
            auth=(secret_key, ""),
            json={"cancelReason": "주문 처리 실패"},
            timeout=10,
        )
        if response.status_code != 200:
            current_app.logger.error(
                "주문 처리 실패 후 토스페이먼츠 자동 취소에 실패했습니다 (HTTP %s).",
                response.status_code,
            )
            return False
        return True
    except requests.RequestException as error:
        current_app.logger.error(
            "주문 처리 실패 후 토스페이먼츠 자동 취소 요청에 실패했습니다 (%s).",
            type(error).__name__,
        )
        return False


def _render_order_confirmation_error(
    order_id,
    message,
    status,
    partial_failure=False,
    payment_key=None,
    recovery_required=False,
):
    if payment_key:
        if _cancel_toss_payment(payment_key):
            message = "{} 결제는 자동으로 취소되었습니다. 새 주문을 시도해 주세요.".format(
                message
            )
        else:
            message = (
                "{} 결제가 승인되었을 수 있으므로 결제 내역을 확인하고 "
                "고객센터에 문의해 주세요.".format(message)
            )
    return render_template(
        "order_confirmation_error.html",
        order_id=order_id,
        message=message,
        partial_failure=partial_failure,
        recovery_required=recovery_required,
    ), status


def _parse_payment_amount(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,32}(?:\.[0-9]{1,8})?", value):
        raise ValueError("invalid_payment_amount")
    try:
        amount = Decimal(value)
    except InvalidOperation as error:
        raise ValueError("invalid_payment_amount") from error
    if not amount.is_finite() or amount < 0 or amount != amount.to_integral_value():
        raise ValueError("invalid_payment_amount")
    return amount


def _toss_payment_is_approved(payment_data, payment_key, order_id, amount):
    if not isinstance(payment_data, dict):
        return False
    try:
        approved_amount = Decimal(str(payment_data.get("totalAmount")))
    except (InvalidOperation, TypeError, ValueError):
        return False
    return (
        payment_data.get("status") == "DONE"
        and payment_data.get("paymentKey") == payment_key
        and payment_data.get("orderId") == order_id
        and approved_amount.is_finite()
        and approved_amount == approved_amount.to_integral_value()
        and approved_amount == amount
    )


def _lookup_toss_payment(payment_key, authorization):
    try:
        response = requests.get(
            "https://api.tosspayments.com/v1/payments/{}".format(payment_key),
            headers={"Authorization": authorization},
            timeout=10,
        )
    except requests.RequestException as error:
        current_app.logger.error(
            "승인 결과 확인을 위한 토스페이먼츠 결제 조회에 실패했습니다 (%s).",
            type(error).__name__,
        )
        return None
    if response.status_code != 200:
        current_app.logger.error(
            "승인 결과 확인을 위한 토스페이먼츠 결제 조회가 실패했습니다 (HTTP %s).",
            response.status_code,
        )
        return None
    try:
        payment_data = response.json()
    except (ValueError, AttributeError):
        return None
    return payment_data if isinstance(payment_data, dict) else None


def _record_payment_recovery(service_client, order_id, profile_id, reason):
    try:
        response = (
            service_client.table("orders")
            .update(
                {
                    "payment_recovery_required": True,
                    "payment_recovery_reason": reason,
                }
            )
            .eq("id", order_id)
            .eq("profile_id", profile_id)
            .select("id")
            .execute()
        )
        if not response.data:
            current_app.logger.error(
                "결제 상태 복구 플래그를 주문에 기록하지 못했습니다."
            )
    except (APIError, httpx.HTTPError, KeyError, TypeError, ValueError) as error:
        current_app.logger.error(
            "결제 상태 복구 플래그 기록에 실패했습니다 (%s).",
            type(error).__name__,
        )


@main.get("/cart")
def cart():
    """로그인 사용자의 장바구니를 표시합니다."""
    user_id = session.get("user_id")
    if not user_id:
        return redirect(url_for("auth.login", error="login_required"))

    try:
        snapshot = _cart_snapshot(user_id)
    except APIError as error:
        current_app.logger.error(
            "Supabase 장바구니 조회 API 오류 (코드: %s).",
            error.code or "unknown",
        )
        return _render_cart_page(
            {
                "items": [],
                "subtotal": 0,
                "shipping_fee": 0,
                "total": 0,
                "has_out_of_stock": False,
            },
            unavailable=True,
        ), 503
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as error:
        current_app.logger.error(
            "장바구니 조회에 실패했습니다 (%s).",
            type(error).__name__,
        )
        return _render_cart_page(
            {
                "items": [],
                "subtotal": 0,
                "shipping_fee": 0,
                "total": 0,
                "has_out_of_stock": False,
            },
            unavailable=True,
        ), 503

    return _render_cart_page(snapshot)


@main.get("/order/checkout")
def checkout():
    """로그인 사용자의 장바구니를 주문서에 표시합니다."""
    user_id = session.get("user_id")
    if not user_id:
        return redirect(url_for("auth.login", error="login_required"))

    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe(32)

    try:
        snapshot = _cart_snapshot(user_id)
    except APIError as error:
        current_app.logger.error(
            "Supabase 주문서 장바구니 조회 API 오류 (코드: %s).",
            error.code or "unknown",
        )
        return "주문 정보를 불러오지 못했습니다. 잠시 후 다시 시도해 주세요.", 503
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as error:
        current_app.logger.error(
            "주문서 장바구니 조회에 실패했습니다 (%s).",
            type(error).__name__,
        )
        return "주문 정보를 불러오지 못했습니다. 잠시 후 다시 시도해 주세요.", 503

    if not snapshot["items"]:
        return redirect(url_for("main.cart"))
    if snapshot["has_out_of_stock"]:
        flash("품절된 상품이 있어 주문할 수 없습니다", "danger")
        return redirect(url_for("main.cart"))

    return _render_checkout_page(snapshot)


@main.post("/order/create")
def create_order():
    """사용자의 장바구니에서 현재 상품 정보를 확인해 미결제 주문을 만듭니다."""
    user_id = session.get("user_id")
    if not user_id:
        return redirect(url_for("auth.login", error="login_required"))

    csrf_token = session.get("csrf_token", "")
    supplied_token = request.form.get("csrf_token", "")
    if not csrf_token or not secrets.compare_digest(csrf_token, supplied_token):
        return "요청이 유효하지 않습니다. 페이지를 새로고침해 주세요.", 400

    try:
        snapshot = _cart_snapshot(user_id)
    except APIError as error:
        current_app.logger.error(
            "Supabase 주문 생성 장바구니 조회 API 오류 (코드: %s).",
            error.code or "unknown",
        )
        return "주문 정보를 불러오지 못했습니다. 잠시 후 다시 시도해 주세요.", 503
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as error:
        current_app.logger.error(
            "주문 생성 장바구니 조회에 실패했습니다 (%s).",
            type(error).__name__,
        )
        return "주문 정보를 불러오지 못했습니다. 잠시 후 다시 시도해 주세요.", 503

    if not snapshot["items"]:
        return redirect(url_for("main.cart"))

    form_values = {
        "recipient_name": request.form.get("recipient_name", "").strip(),
        "recipient_phone": request.form.get("recipient_phone", "").strip(),
        "shipping_address": request.form.get("shipping_address", "").strip(),
    }
    errors = []
    if not form_values["recipient_name"]:
        errors.append("수령인 이름을 입력해 주세요.")
    if not re.fullmatch(r"010-[0-9]{4}-[0-9]{4}", form_values["recipient_phone"]):
        errors.append("휴대폰 번호는 010-0000-0000 형식으로 입력해 주세요.")
    if len(form_values["shipping_address"]) < 5:
        errors.append("배송 주소는 5자 이상 입력해 주세요.")

    for item in snapshot["items"]:
        if item["quantity"] < 1:
            errors.append("상품 수량은 1개 이상이어야 합니다.")
            break
        if item["quantity"] > item["stock"]:
            errors.append("재고가 부족한 상품이 있어 주문할 수 없습니다.")
            break

    if errors:
        return _render_checkout_page(
            snapshot,
            form_values=form_values,
            errors=errors,
        ), 400

    order_number = "{}-{}".format(
        datetime.now(timezone.utc).strftime("%Y%m%d"),
        secrets.token_hex(8).upper(),
    )
    try:
        order_response = (
            g.supabase.table("orders")
            .insert(
                {
                    "profile_id": user_id,
                    "order_number": order_number,
                    "shipping_address": form_values["shipping_address"],
                    "recipient_name": form_values["recipient_name"],
                    "recipient_phone": form_values["recipient_phone"],
                    "status": "pending",
                    "shipping_fee": 0,
                    "total_amount": 0,
                }
            )
            .select("id,profile_id,status,order_number")
            .execute()
        )
        if (
            not order_response.data
            or not order_response.data[0].get("id")
            or order_response.data[0].get("profile_id") != user_id
            or order_response.data[0].get("status") != "pending"
        ):
            current_app.logger.error("주문 INSERT 응답에 주문 ID가 없습니다.")
            return "주문을 생성하지 못했습니다. 잠시 후 다시 시도해 주세요.", 503
        order_id = order_response.data[0]["id"]
    except APIError as error:
        current_app.logger.error(
            "Supabase 주문 INSERT API 오류 (코드: %s).",
            error.code or "unknown",
        )
        return "주문을 생성하지 못했습니다. 입력 정보를 확인한 뒤 다시 시도해 주세요.", 503
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as error:
        current_app.logger.error(
            "주문 INSERT에 실패했습니다 (%s).",
            type(error).__name__,
        )
        return "주문을 생성하지 못했습니다. 잠시 후 다시 시도해 주세요.", 503

    order_items = [
        {
            "order_id": order_id,
            "product_id": item["product_id"],
            "option_id": item["option_id"],
            "product_name": item["name"],
            "color": item["color"],
            "size": item["size"],
            "quantity": item["quantity"],
            "price": format(item["price_snapshot"], "f"),
        }
        for item in snapshot["items"]
    ]
    try:
        order_items_response = (
            g.supabase.table("order_items")
            .insert(order_items)
            .select("id")
            .execute()
        )
        if (
            not order_items_response.data
            or len(order_items_response.data) != len(order_items)
        ):
            current_app.logger.error(
                "주문 상세 INSERT 응답의 상품 수가 주문 항목과 일치하지 않습니다."
            )
            return (
                "주문은 생성되었으나 상품 정보를 저장하지 못했습니다. "
                "중복 주문하지 말고 고객센터에 문의해 주세요.",
                503,
            )
    except APIError as error:
        current_app.logger.error(
            "Supabase 주문 상세 INSERT API 오류 (코드: %s, 주문번호: %s).",
            error.code or "unknown",
            order_number,
        )
        return (
            "주문은 생성되었으나 상품 정보를 저장하지 못했습니다. "
            "중복 주문하지 말고 고객센터에 문의해 주세요.",
            503,
        )
    except (httpx.HTTPError, TypeError, ValueError) as error:
        current_app.logger.error(
            "주문 상세 INSERT에 실패했습니다 (%s, 주문번호: %s).",
            type(error).__name__,
            order_number,
        )
        return (
            "주문은 생성되었으나 상품 정보를 저장하지 못했습니다. "
            "중복 주문하지 말고 고객센터에 문의해 주세요.",
            503,
        )

    try:
        owned_order_response = (
            g.supabase.table("orders")
            .select("id,profile_id,status")
            .eq("id", order_id)
            .eq("profile_id", user_id)
            .eq("status", "pending")
            .limit(1)
            .execute()
        )
        if not owned_order_response.data:
            return "본인 소유의 미결제 주문을 찾을 수 없습니다.", 404

        order_items_response = (
            g.supabase.table("order_items")
            .select(
                "product_id,option_id,product_name,color,size,quantity,price,"
                "product:products(id,name,price,sale_price,is_active),"
                "option:product_options(id,product_id,color,size,additional_price,stock)"
            )
            .eq("order_id", order_id)
            .execute()
        )
        (
            _,
            shipping_fee,
            total_amount,
            _,
            _,
        ) = _calculate_order_amounts(order_items_response.data)
        amount_response = g.supabase.rpc(
            "set_pending_order_amount",
            {"p_order_id": order_id},
        ).execute()
        amount_rows = amount_response.data
        if (
            not isinstance(amount_rows, list)
            or len(amount_rows) != 1
            or not isinstance(amount_rows[0], dict)
        ):
            current_app.logger.error(
                "주문 금액 설정 RPC가 유효한 결과를 반환하지 않았습니다."
            )
            return "주문 금액을 저장하지 못했습니다. 잠시 후 다시 시도해 주세요.", 409
        try:
            saved_shipping_fee = Decimal(str(amount_rows[0]["shipping_fee"]))
            saved_total_amount = Decimal(str(amount_rows[0]["total_amount"]))
        except (KeyError, TypeError, ArithmeticError):
            current_app.logger.error(
                "주문 금액 설정 RPC 응답에 유효한 금액이 없습니다."
            )
            return "주문 금액을 저장하지 못했습니다. 잠시 후 다시 시도해 주세요.", 409
        if (
            saved_shipping_fee != shipping_fee
            or saved_total_amount != total_amount
        ):
            current_app.logger.error(
                "주문 금액 설정 RPC 응답이 서버에서 계산한 금액과 일치하지 않습니다."
            )
            return "주문 금액을 저장하지 못했습니다. 잠시 후 다시 시도해 주세요.", 409
    except ValueError as error:
        return _render_order_confirmation_error(order_id, str(error), 409)
    except APIError as error:
        current_app.logger.error(
            "주문 금액 검증 API 오류 (코드: %s, 주문번호: %s).",
            error.code or "unknown",
            order_number,
        )
        return "주문 금액을 확인하지 못했습니다. 잠시 후 다시 시도해 주세요.", 503
    except (httpx.HTTPError, KeyError, TypeError, ArithmeticError) as error:
        current_app.logger.error(
            "주문 금액 검증에 실패했습니다 (%s, 주문번호: %s).",
            type(error).__name__,
            order_number,
        )
        return "주문 금액을 확인하지 못했습니다. 잠시 후 다시 시도해 주세요.", 503

    return redirect(url_for("main.payment_checkout", order_id=order_id))


@main.get("/payment/checkout/<order_id>")
def payment_checkout(order_id):
    """본인 소유의 미결제 주문 금액을 확인하고 토스 결제창을 엽니다."""
    user_id = session.get("user_id")
    if not user_id:
        return redirect(url_for("auth.login", error="login_required"))

    try:
        order_response = (
            g.supabase.table("orders")
            .select("id,profile_id,order_number,status,total_amount,shipping_fee")
            .eq("id", order_id)
            .eq("profile_id", user_id)
            .limit(1)
            .execute()
        )
        if not order_response.data:
            return _render_order_confirmation_error(
                order_id, "본인 소유의 주문을 찾을 수 없습니다.", 404
            )
        order = order_response.data[0]
        if order.get("profile_id") != user_id:
            return _render_order_confirmation_error(
                order_id, "본인 소유의 주문을 찾을 수 없습니다.", 404
            )
        if order.get("status") != "pending":
            return _render_order_confirmation_error(
                order_id, "결제 대기 상태의 주문이 아닙니다.", 409
            )

        items_response = (
            g.supabase.table("order_items")
            .select(
                "product_id,option_id,product_name,color,size,quantity,price,"
                "product:products(id,name,price,sale_price,is_active),"
                "option:product_options(id,product_id,color,size,additional_price,stock)"
            )
            .eq("order_id", order_id)
            .execute()
        )
        (
            _,
            shipping_fee,
            total_amount,
            _,
            _,
        ) = _calculate_order_amounts(items_response.data)
        if (
            total_amount != Decimal(str(order["total_amount"]))
            or shipping_fee != Decimal(str(order["shipping_fee"]))
            or total_amount != total_amount.to_integral_value()
        ):
            return _render_order_confirmation_error(
                order_id, "주문 금액이 변경되었습니다. 주문 정보를 확인해 주세요.", 409
            )
        if total_amount == 0:
            return render_template(
                "payment_checkout.html",
                order=order,
                items=items_response.data,
                total_amount=0,
                payment_enabled=False,
                toss_client_key=None,
                free_order=True,
                success_url=None,
                fail_url=None,
            )
        if not _toss_payment_enabled():
            return render_template(
                "payment_checkout.html",
                order=order,
                items=items_response.data,
                total_amount=int(total_amount),
                payment_enabled=False,
                toss_client_key=None,
                free_order=False,
                success_url=None,
                fail_url=None,
            )

        order_name = items_response.data[0]["product_name"]
        if len(items_response.data) > 1:
            order_name = "{} 외 {}건".format(order_name, len(items_response.data) - 1)
        return render_template(
            "payment_checkout.html",
            order=order,
            items=items_response.data,
            order_name=order_name[:100],
            total_amount=int(total_amount),
            payment_enabled=True,
            toss_client_key=current_app.config["TOSSPAYMENTS_CLIENT_KEY"],
            free_order=False,
            success_url=url_for("main.payment_success"),
            fail_url=url_for("main.payment_failure"),
        )
    except ValueError as error:
        return _render_order_confirmation_error(order_id, str(error), 409)
    except APIError as error:
        current_app.logger.error(
            "결제 주문 조회 API 오류 (코드: %s).", error.code or "unknown"
        )
        return "결제 주문 정보를 불러오지 못했습니다. 잠시 후 다시 시도해 주세요.", 503
    except (httpx.HTTPError, KeyError, TypeError, ArithmeticError) as error:
        current_app.logger.error(
            "결제 주문 조회에 실패했습니다 (%s).", type(error).__name__
        )
        return "결제 주문 정보를 불러오지 못했습니다. 잠시 후 다시 시도해 주세요.", 503


@main.get("/payment/success")
def payment_success():
    """토스 결제 승인 결과를 검증하고 서버 RPC로 주문을 확정합니다."""
    user_id = session.get("user_id")
    if not user_id:
        return redirect(url_for("auth.login", error="login_required"))

    payment_key = request.args.get("paymentKey", "")
    order_id = request.args.get("orderId", "")
    amount_value = request.args.get("amount", "")
    if (
        not _toss_payment_enabled()
        or not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", payment_key)
        or not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", order_id)
    ):
        return _render_order_confirmation_error(
            order_id, "결제 확인 정보가 올바르지 않습니다.", 400
        )
    try:
        requested_amount = _parse_payment_amount(amount_value)
    except ValueError:
        return _render_order_confirmation_error(
            order_id, "결제 금액 정보가 올바르지 않습니다.", 400
        )

    try:
        order_response = (
            g.supabase.table("orders")
            .select(
                "id,profile_id,order_number,status,total_amount,payment_key"
            )
            .eq("id", order_id)
            .eq("profile_id", user_id)
            .limit(1)
            .execute()
        )
        if not order_response.data:
            return _render_order_confirmation_error(
                order_id, "본인 소유의 주문을 찾을 수 없습니다.", 404
            )
        order = order_response.data[0]
        if order.get("profile_id") != user_id:
            return _render_order_confirmation_error(
                order_id, "본인 소유의 주문을 찾을 수 없습니다.", 404
            )
        try:
            order_amount = Decimal(str(order.get("total_amount")))
        except (InvalidOperation, TypeError, ValueError):
            return _render_order_confirmation_error(
                order_id, "주문 금액을 확인할 수 없습니다.", 409
            )
        if (
            not order_amount.is_finite()
            or order_amount <= 0
            or order_amount != order_amount.to_integral_value()
            or requested_amount != order_amount
        ):
            return _render_order_confirmation_error(
                order_id,
                "결제 금액이 현재 주문 금액과 일치하지 않습니다.",
                409,
            )

        already_paid = (
            order.get("status") == "paid"
            and order.get("payment_key") == payment_key
        )
        if order.get("status") != "pending" and not already_paid:
            return _render_order_confirmation_error(
                order_id,
                "주문 상태가 변경되었거나 이미 다른 결제로 확정되었습니다.",
                409,
            )

        supabase_url = os.getenv("SUPABASE_URL")
        service_key = os.getenv("SUPABASE_SECRET_KEY")
        if not supabase_url or not service_key:
            current_app.logger.error(
                "결제 확정에 필요한 서버 전용 Supabase 설정이 없습니다."
            )
            return _render_order_confirmation_error(
                order_id,
                "결제 확정 서비스를 사용할 수 없습니다. 고객센터에 문의해 주세요.",
                503,
            )
        service_client = create_client(supabase_url, service_key)

        secret_key = current_app.config.get("TOSSPAYMENTS_SECRET_KEY")
        if not secret_key:
            current_app.logger.error("토스페이먼츠 시크릿 키가 설정되지 않았습니다.")
            return _render_order_confirmation_error(
                order_id,
                "결제 승인 서비스를 사용할 수 없습니다. 고객센터에 문의해 주세요.",
                503,
            )
        authorization = "Basic {}".format(
            base64.b64encode("{}:".format(secret_key).encode("utf-8")).decode(
                "ascii"
            )
        )

        if not already_paid:
            payment_data = None
            lookup_required = False
            try:
                payment_response = requests.post(
                    "https://api.tosspayments.com/v1/payments/confirm",
                    headers={
                        "Authorization": authorization,
                        "Content-Type": "application/json",
                        "Idempotency-Key": "payment-confirm-{}".format(payment_key),
                    },
                    json={
                        "paymentKey": payment_key,
                        "orderId": order_id,
                        "amount": int(requested_amount),
                    },
                    timeout=10,
                )
            except requests.RequestException as error:
                current_app.logger.error(
                    "토스페이먼츠 결제 승인 응답을 확인하지 못했습니다 (%s).",
                    type(error).__name__,
                )
                lookup_required = True
            else:
                if payment_response.status_code == 200:
                    try:
                        payment_data = payment_response.json()
                    except (ValueError, AttributeError):
                        lookup_required = True
                else:
                    try:
                        error_data = payment_response.json()
                        error_code = error_data.get("code")
                    except (ValueError, AttributeError):
                        error_code = None
                    current_app.logger.warning(
                        "토스페이먼츠 결제 승인 응답 (HTTP %s, 코드: %s).",
                        payment_response.status_code,
                        error_code or "unknown",
                    )
                    if (
                        payment_response.status_code >= 500
                        or error_code == "ALREADY_PROCESSED_PAYMENT"
                    ):
                        lookup_required = True
                    else:
                        return _render_order_confirmation_error(
                            order_id,
                            "결제 승인이 거절되었습니다. 결제 정보를 확인해 주세요.",
                            402,
                        )

            if lookup_required:
                payment_data = _lookup_toss_payment(payment_key, authorization)

            if not _toss_payment_is_approved(
                payment_data, payment_key, order_id, order_amount
            ):
                _record_payment_recovery(
                    service_client,
                    order_id,
                    user_id,
                    "approval_result_unknown",
                )
                return _render_order_confirmation_error(
                    order_id,
                    "결제 승인 상태를 확인하지 못했습니다. 중복 결제를 방지하기 위해 다시 결제하지 말고 고객센터에 문의해 주세요.",
                    503,
                    recovery_required=True,
                )

        try:
            rpc_response = service_client.rpc(
                "complete_payment",
                {
                    "p_order_id": order_id,
                    "p_profile_id": user_id,
                    "p_payment_key": payment_key,
                    "p_amount": int(order_amount),
                },
            ).execute()
        except (APIError, httpx.HTTPError, KeyError, TypeError, ValueError) as error:
            current_app.logger.error(
                "결제 승인 후 주문 확정 RPC에 실패했습니다 (%s).",
                type(error).__name__,
            )
            _record_payment_recovery(
                service_client, order_id, user_id, "completion_rpc_failed"
            )
            return _render_order_confirmation_error(
                order_id,
                "결제는 승인되었지만 주문 처리를 확인하지 못했습니다. 다시 결제하지 말고 고객센터에 문의해 주세요.",
                503,
                recovery_required=True,
            )

        rpc_result = rpc_response.data
        if not isinstance(rpc_result, str) or rpc_result not in (
            "applied",
            "already_applied",
        ):
            current_app.logger.error(
                "complete_payment RPC가 유효하지 않은 결과를 반환했습니다."
            )
            _record_payment_recovery(
                service_client, order_id, user_id, "completion_rpc_invalid_result"
            )
            return _render_order_confirmation_error(
                order_id,
                "결제는 승인되었지만 주문 처리를 확인하지 못했습니다. 다시 결제하지 말고 고객센터에 문의해 주세요.",
                503,
                recovery_required=True,
            )
    except APIError as error:
        current_app.logger.error(
            "결제 주문 조회 또는 확정 중 Supabase API 오류 (코드: %s).",
            error.code or "unknown",
        )
        return _render_order_confirmation_error(
            order_id, "결제 주문 정보를 처리하지 못했습니다. 잠시 후 다시 시도해 주세요.", 503
        )
    except (httpx.HTTPError, KeyError, TypeError, ValueError, ArithmeticError) as error:
        current_app.logger.error(
            "결제 승인 처리에 실패했습니다 (%s).", type(error).__name__
        )
        return _render_order_confirmation_error(
            order_id, "결제 주문 정보를 처리하지 못했습니다. 잠시 후 다시 시도해 주세요.", 503
        )

    return redirect(url_for("main.order_complete", order_id=order_id))


@main.route("/order/confirm/<order_id>", methods=["GET", "POST"])
def confirm_order(order_id):
    """토스페이먼츠 승인 또는 테스트 결제 후 주문을 확정합니다."""
    user_id = session.get("user_id")
    if not user_id:
        return redirect(url_for("auth.login", error="login_required"))

    if request.method == "GET":
        if request.args.get("orderId", "") != order_id:
            return _render_order_confirmation_error(
                order_id, "결제 확인 정보가 올바르지 않습니다.", 400
            )
        return redirect(
            url_for("main.payment_success", **request.args.to_dict(flat=True))
        )

    payment_key = None
    requested_amount = None
    csrf_token = session.get("csrf_token", "")
    supplied_token = request.form.get("csrf_token", "")
    if not csrf_token or not secrets.compare_digest(csrf_token, supplied_token):
        return "요청이 유효하지 않습니다. 페이지를 새로고침해 주세요.", 400
    if not _dummy_payment_enabled():
        return _render_order_confirmation_error(
            order_id,
            "더미 결제가 활성화되지 않았습니다.",
            403,
        )

    phase = "주문 확인"
    approved_payment_key = None
    try:
        order_response = (
            g.supabase.table("orders")
            .select("id,profile_id,status,total_amount,shipping_fee")
            .eq("id", order_id)
            .eq("profile_id", user_id)
            .eq("status", "pending")
            .limit(1)
            .execute()
        )
        if not order_response.data:
            return _render_order_confirmation_error(
                order_id, "본인 소유의 미결제 주문을 찾을 수 없습니다.", 404
            )
        order = order_response.data[0]
        if (
            order.get("profile_id") != user_id
            or order.get("status") != "pending"
        ):
            return _render_order_confirmation_error(
                order_id,
                "주문 상태가 변경되었거나 이미 확정 처리 중인 주문입니다.",
                409,
            )

        phase = "주문 상품 및 현재 가격·재고 검증"
        items_response = (
            g.supabase.table("order_items")
            .select(
                "id,product_id,option_id,product_name,color,size,quantity,price,"
                "product:products(id,name,price,sale_price,is_active),"
                "option:product_options(id,product_id,color,size,additional_price,stock)"
            )
            .eq("order_id", order_id)
            .execute()
        )
        if not items_response.data:
            return _render_order_confirmation_error(
                order_id, "주문 상품 상세를 찾을 수 없습니다.", 409
            )

        try:
            (
                _,
                shipping_fee,
                total_amount,
                quantities_by_option,
                stock_by_option,
            ) = _calculate_order_amounts(items_response.data)
        except ValueError as error:
            return _render_order_confirmation_error(order_id, str(error), 409)
        if (
            total_amount != Decimal(str(order.get("total_amount")))
            or shipping_fee != Decimal(str(order.get("shipping_fee")))
        ):
            return _render_order_confirmation_error(
                order_id,
                "주문 금액이 현재 주문 금액과 일치하지 않습니다.",
                409,
            )
        if requested_amount is not None:
            if (
                total_amount != Decimal(requested_amount)
                or total_amount != total_amount.to_integral_value()
            ):
                return _render_order_confirmation_error(
                    order_id,
                    "결제 금액이 현재 주문 금액과 일치하지 않습니다.",
                    409,
                )

        supabase_url = os.getenv("SUPABASE_URL")
        service_key = os.getenv("SUPABASE_SECRET_KEY")
        if not supabase_url or not service_key:
            current_app.logger.error("주문 확정에 필요한 서버 전용 Supabase 설정이 없습니다.")
            return _render_order_confirmation_error(
                order_id,
                "주문 확정 서비스를 사용할 수 없습니다. 잠시 후 다시 시도해 주세요.",
                503,
            )
        service_client = create_client(supabase_url, service_key)

        if requested_amount is not None:
            phase = "토스페이먼츠 결제 승인"
            secret_key = current_app.config.get("TOSSPAYMENTS_SECRET_KEY")
            try:
                payment_response = requests.post(
                    "https://api.tosspayments.com/v1/payments/confirm",
                    auth=(secret_key, ""),
                    json={
                        "paymentKey": payment_key,
                        "orderId": order_id,
                        "amount": requested_amount,
                    },
                    timeout=10,
                )
            except requests.RequestException as error:
                current_app.logger.error(
                    "토스페이먼츠 결제 승인 요청에 실패했습니다 (%s).",
                    type(error).__name__,
                )
                return _render_order_confirmation_error(
                    order_id,
                    "결제 승인 응답을 확인하지 못했습니다.",
                    503,
                    payment_key=payment_key,
                )
            if payment_response.status_code != 200:
                try:
                    error_code = payment_response.json().get("code", "unknown")
                except (ValueError, AttributeError):
                    error_code = "unknown"
                current_app.logger.warning(
                    "토스페이먼츠 결제 승인 거절 (HTTP %s, 코드: %s).",
                    payment_response.status_code,
                    error_code,
                )
                return _render_order_confirmation_error(
                    order_id,
                    "결제 승인이 거절되었습니다. 결제 정보를 확인한 뒤 다시 시도해 주세요.",
                    402,
                )
            try:
                payment_data = payment_response.json()
                approved_amount = Decimal(str(payment_data.get("totalAmount")))
            except (ValueError, AttributeError, ArithmeticError):
                payment_data = {}
                approved_amount = Decimal("-1")
            if (
                payment_data.get("status") != "DONE"
                or payment_data.get("paymentKey") != payment_key
                or payment_data.get("orderId") != order_id
                or approved_amount != total_amount
            ):
                current_app.logger.error(
                    "토스페이먼츠 승인 응답의 주문 또는 금액 검증에 실패했습니다."
                )
                return _render_order_confirmation_error(
                    order_id,
                    "결제 승인 결과가 주문 정보와 일치하지 않습니다.",
                    409,
                    payment_key=payment_key,
                )
            approved_payment_key = payment_key

        phase = "조건부 재고 차감"
        for option_id, quantity in sorted(quantities_by_option.items()):
            stock_response = (
                service_client.table("product_options")
                    .update({"stock": stock_by_option[option_id] - quantity})
                .eq("id", option_id)
                    .eq("stock", stock_by_option[option_id])
                .gte("stock", quantity)
                .select("id")
                .execute()
            )
            if not stock_response.data or len(stock_response.data) != 1:
                return _render_order_confirmation_error(
                    order_id,
                    "재고 차감에 실패했습니다. 주문은 확정되지 않았습니다.",
                    409,
                    partial_failure=True,
                    payment_key=approved_payment_key,
                )

        phase = "주문 장바구니 항목 삭제"
        for option_id, quantity in sorted(quantities_by_option.items()):
            cart_response = (
                service_client.table("carts")
                .delete()
                .eq("profile_id", user_id)
                .eq("option_id", option_id)
                .eq("quantity", quantity)
                .select("id")
                .execute()
            )
            if not cart_response.data:
                return _render_order_confirmation_error(
                    order_id,
                    "주문 장바구니 항목 삭제에 실패했습니다. 주문은 확정되지 않았습니다.",
                    409,
                    partial_failure=True,
                    payment_key=approved_payment_key,
                )

        phase = "결제 완료 상태 저장"
        paid_at = datetime.now(timezone.utc).isoformat()
        paid_order_update = {
            "status": "paid",
            "paid_at": paid_at,
            "updated_at": paid_at,
        }
        if approved_payment_key:
            paid_order_update["payment_key"] = approved_payment_key
        paid_order_response = (
            service_client.table("orders")
            .update(paid_order_update)
            .eq("id", order_id)
            .eq("profile_id", user_id)
            .eq("status", "pending")
            .select("id,status,paid_at")
            .execute()
        )
        if (
            not paid_order_response.data
            or len(paid_order_response.data) != 1
            or paid_order_response.data[0].get("status") != "paid"
        ):
            return _render_order_confirmation_error(
                order_id,
                "결제 완료 상태 저장에 실패했습니다. 주문은 확정되지 않았습니다.",
                409,
                partial_failure=True,
                payment_key=approved_payment_key,
            )
    except APIError as error:
        current_app.logger.error(
            "주문 확정 중 Supabase API 오류 (단계: %s, 코드: %s).",
            phase,
            error.code or "unknown",
        )
        return _render_order_confirmation_error(
            order_id,
            "주문 확정 중 {} 단계에서 실패했습니다.".format(phase),
            503,
            partial_failure=phase in {
                "조건부 재고 차감",
                "주문 장바구니 항목 삭제",
                "결제 완료 상태 저장",
            },
            payment_key=approved_payment_key,
        )
    except (httpx.HTTPError, KeyError, TypeError, ValueError, ArithmeticError) as error:
        current_app.logger.error(
            "주문 확정 처리에 실패했습니다 (단계: %s, 오류: %s).",
            phase,
            type(error).__name__,
        )
        return _render_order_confirmation_error(
            order_id,
            "주문 확정 중 {} 단계에서 실패했습니다.".format(phase),
            503,
            partial_failure=phase in {
                "조건부 재고 차감",
                "주문 장바구니 항목 삭제",
                "결제 완료 상태 저장",
            },
            payment_key=approved_payment_key,
        )

    return redirect(url_for("main.order_complete", order_id=order_id))


@main.get("/order/payment/fail")
@main.get("/payment/fail")
def payment_failure():
    """토스페이먼츠 결제 실패 또는 취소 결과를 사용자에게 알립니다."""
    error_code = request.args.get("code", "")
    message = request.args.get("message", "").strip()[:500]
    if not message:
        if error_code == "PAY_PROCESS_CANCELED":
            message = "결제가 취소되었습니다. 주문은 결제 대기 상태로 유지됩니다."
        else:
            message = "결제에 실패했습니다. 결제 정보를 확인한 뒤 다시 시도해 주세요."
    return render_template(
        "payment_failure.html",
        message=message,
    )


def _toss_payment_is_fully_cancelled(payment_data, payment_key, order_id, amount):
    if not isinstance(payment_data, dict):
        return False
    try:
        total_amount = Decimal(str(payment_data.get("totalAmount")))
        balance_amount = Decimal(str(payment_data.get("balanceAmount")))
        canceled_amount = sum(
            Decimal(str(cancel.get("cancelAmount")))
            for cancel in payment_data.get("cancels", [])
            if isinstance(cancel, dict) and cancel.get("cancelStatus") == "DONE"
        )
    except (InvalidOperation, TypeError, ValueError):
        return False
    cancels = payment_data.get("cancels")
    return (
        payment_data.get("status") == "CANCELED"
        and payment_data.get("paymentKey") == payment_key
        and payment_data.get("orderId") == order_id
        and total_amount == amount
        and balance_amount == 0
        and isinstance(cancels, list)
        and canceled_amount == amount
        and all(
            isinstance(cancel, dict) and cancel.get("cancelStatus") == "DONE"
            for cancel in cancels
        )
    )


@main.post("/payment/cancel/<order_id>")
def cancel_payment(order_id):
    """본인 결제 주문을 토스에서 전체 취소하고 서버 RPC로 반영합니다."""
    user_id = session.get("user_id")
    if not user_id:
        return redirect(url_for("auth.login", error="login_required"))

    csrf_token = session.get("csrf_token", "")
    supplied_token = request.form.get("csrf_token", "")
    if not csrf_token or not secrets.compare_digest(csrf_token, supplied_token):
        return render_template(
            "payment_cancel_error.html",
            message="요청이 유효하지 않습니다. 페이지를 새로고침해 주세요.",
            recovery_required=False,
        ), 400

    try:
        order_response = (
            g.supabase.table("orders")
            .select("id,profile_id,status,total_amount,payment_key")
            .eq("id", order_id)
            .eq("profile_id", user_id)
            .limit(1)
            .execute()
        )
        if not order_response.data:
            return render_template(
                "payment_cancel_error.html",
                message="본인 소유의 주문을 찾을 수 없습니다.",
                recovery_required=False,
            ), 404
        order = order_response.data[0]
        if order.get("profile_id") != user_id:
            return render_template(
                "payment_cancel_error.html",
                message="본인 소유의 주문을 찾을 수 없습니다.",
                recovery_required=False,
            ), 404
        if order.get("status") != "paid":
            return render_template(
                "payment_cancel_error.html",
                message="결제 완료 상태의 주문만 전체 취소할 수 있습니다.",
                recovery_required=False,
            ), 409

        payment_key = order.get("payment_key")
        try:
            order_amount = Decimal(str(order.get("total_amount")))
        except (InvalidOperation, TypeError, ValueError):
            order_amount = Decimal("0")
        if (
            not isinstance(payment_key, str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", payment_key)
            or not order_amount.is_finite()
            or order_amount <= 0
            or order_amount != order_amount.to_integral_value()
        ):
            return render_template(
                "payment_cancel_error.html",
                message="결제 취소에 필요한 주문 정보를 확인할 수 없습니다.",
                recovery_required=False,
            ), 409

        supabase_url = os.getenv("SUPABASE_URL")
        service_key = os.getenv("SUPABASE_SECRET_KEY")
        secret_key = current_app.config.get("TOSSPAYMENTS_SECRET_KEY")
        if not supabase_url or not service_key or not secret_key:
            current_app.logger.error("결제 취소에 필요한 서버 설정이 없습니다.")
            return render_template(
                "payment_cancel_error.html",
                message="결제 취소 서비스를 사용할 수 없습니다. 고객센터에 문의해 주세요.",
                recovery_required=False,
            ), 503
        service_client = create_client(supabase_url, service_key)
        authorization = "Basic {}".format(
            base64.b64encode("{}:".format(secret_key).encode("utf-8")).decode(
                "ascii"
            )
        )

        try:
            toss_response = requests.post(
                "https://api.tosspayments.com/v1/payments/{}/cancel".format(
                    payment_key
                ),
                headers={
                    "Authorization": authorization,
                    "Content-Type": "application/json",
                    "Idempotency-Key": "payment-cancel-{}".format(order_id),
                },
                json={"cancelReason": "주문 전체 취소 요청"},
                timeout=10,
            )
        except requests.RequestException as error:
            current_app.logger.error(
                "토스페이먼츠 결제 취소 결과를 확인하지 못했습니다 (%s).",
                type(error).__name__,
            )
            _record_payment_recovery(
                service_client, order_id, user_id, "cancellation_result_unknown"
            )
            return render_template(
                "payment_cancel_error.html",
                message="토스 결제 취소 결과를 확인하지 못했습니다. 결제 상태 확인과 복구가 필요하므로 다시 취소를 요청하지 말고 고객센터에 문의해 주세요.",
                recovery_required=True,
            ), 503

        if toss_response.status_code != 200:
            current_app.logger.error(
                "토스페이먼츠 결제 취소 요청이 실패했습니다 (HTTP %s).",
                toss_response.status_code,
            )
            _record_payment_recovery(
                service_client, order_id, user_id, "cancellation_api_error"
            )
            return render_template(
                "payment_cancel_error.html",
                message="토스 결제 취소 결과를 확인하지 못했습니다. 결제 상태 확인과 복구가 필요하므로 다시 취소를 요청하지 말고 고객센터에 문의해 주세요.",
                recovery_required=True,
            ), 503

        try:
            toss_payment = toss_response.json()
        except (ValueError, AttributeError):
            toss_payment = None
        if not _toss_payment_is_fully_cancelled(
            toss_payment, payment_key, order_id, order_amount
        ):
            current_app.logger.error(
                "토스페이먼츠 결제 취소 응답이 전체 취소를 확인하지 못했습니다."
            )
            _record_payment_recovery(
                service_client, order_id, user_id, "cancellation_result_unknown"
            )
            return render_template(
                "payment_cancel_error.html",
                message="토스 결제의 전체 취소 여부를 확인하지 못했습니다. 결제 상태 확인과 복구가 필요하므로 다시 취소를 요청하지 말고 고객센터에 문의해 주세요.",
                recovery_required=True,
            ), 503

        try:
            rpc_response = service_client.rpc(
                "cancel_payment",
                {
                    "p_order_id": order_id,
                    "p_profile_id": user_id,
                    "p_payment_key": payment_key,
                },
            ).execute()
        except (APIError, httpx.HTTPError, KeyError, TypeError, ValueError) as error:
            current_app.logger.error(
                "토스 결제 취소 후 주문 취소 RPC에 실패했습니다 (%s).",
                type(error).__name__,
            )
            _record_payment_recovery(
                service_client, order_id, user_id, "cancellation_rpc_failed"
            )
            return render_template(
                "payment_cancel_error.html",
                message="토스 결제는 취소되었지만 주문 상태를 확인하지 못했습니다. 결제 상태 확인과 복구가 필요하므로 고객센터에 문의해 주세요.",
                recovery_required=True,
            ), 503

        if rpc_response.data not in ("applied", "already_applied"):
            current_app.logger.error(
                "cancel_payment RPC가 유효하지 않은 결과를 반환했습니다."
            )
            _record_payment_recovery(
                service_client, order_id, user_id, "cancellation_rpc_invalid_result"
            )
            return render_template(
                "payment_cancel_error.html",
                message="토스 결제는 취소되었지만 주문 상태를 확인하지 못했습니다. 결제 상태 확인과 복구가 필요하므로 고객센터에 문의해 주세요.",
                recovery_required=True,
            ), 503
    except APIError as error:
        current_app.logger.error(
            "결제 취소 주문 조회 중 Supabase API 오류 (코드: %s).",
            error.code or "unknown",
        )
        return render_template(
            "payment_cancel_error.html",
            message="주문 정보를 확인하지 못했습니다. 잠시 후 다시 시도해 주세요.",
            recovery_required=False,
        ), 503
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as error:
        current_app.logger.error(
            "결제 취소 처리에 실패했습니다 (%s).", type(error).__name__
        )
        return render_template(
            "payment_cancel_error.html",
            message="주문 정보를 확인하지 못했습니다. 잠시 후 다시 시도해 주세요.",
            recovery_required=False,
        ), 503

    return redirect(url_for("mypage", success="payment_canceled"))


def _render_refund_error(
    order_id,
    message,
    status,
    category="",
    reason="",
    retryable=False,
):
    return render_template(
        "order_refund_error.html",
        order_id=order_id,
        message=message,
        category=category,
        reason=reason,
        retryable=retryable,
        csrf_token=session.get("csrf_token", ""),
        refund_categories=sorted(REFUND_CATEGORIES),
    ), status


@main.post("/order/<order_id>/refund")
def request_refund(order_id):
    """본인 배송 완료 주문의 환불 신청을 접수하고 서버에서 원자적으로 확정합니다."""
    user_id = session.get("user_id")
    if not user_id:
        return redirect(url_for("auth.login", error="login_required"))

    csrf_token = session.get("csrf_token", "")
    supplied_token = request.form.get("csrf_token", "")
    if not csrf_token or not secrets.compare_digest(csrf_token, supplied_token):
        return _render_refund_error(
            order_id, "요청이 유효하지 않습니다. 페이지를 새로고침해 주세요.", 400
        )

    category = request.form.get("category", "")
    reason = request.form.get("reason", "").strip()
    if category not in REFUND_CATEGORIES or not reason or len(reason) > 1000:
        return _render_refund_error(
            order_id,
            "환불 사유를 확인해 주세요. 상세 사유는 1,000자 이내로 입력해야 합니다.",
            400,
            category,
            reason,
        )

    try:
        order_response = (
            g.supabase.table("orders")
            .select("id,profile_id,status")
            .eq("id", order_id)
            .eq("profile_id", user_id)
            .limit(1)
            .execute()
        )
        if not order_response.data:
            return _render_refund_error(
                order_id, "본인 주문을 찾을 수 없습니다.", 404
            )
        order = order_response.data[0]
        if order.get("profile_id") != user_id:
            return _render_refund_error(
                order_id, "본인 주문을 찾을 수 없습니다.", 404
            )
        if order.get("status") not in ("delivered", "refund_requested"):
            return _render_refund_error(
                order_id,
                "배송 완료된 주문만 환불 신청할 수 있습니다.",
                409,
            )

        def find_pending_refund():
            return (
                g.supabase.table("refunds")
                .select("id,category,reason")
                .eq("order_id", order_id)
                .eq("profile_id", user_id)
                .eq("status", "requested")
                .limit(1)
                .execute()
            )

        pending_response = find_pending_refund()
        pending_refunds = pending_response.data or []
        if pending_refunds:
            pending_refund = pending_refunds[0]
            if (
                pending_refund.get("category") != category
                or pending_refund.get("reason") != reason
            ):
                return _render_refund_error(
                    order_id,
                    "이 주문에는 이미 처리 중인 환불 신청이 있습니다.",
                    409,
                )
        elif order.get("status") == "refund_requested":
            return _render_refund_error(
                order_id,
                "처리 중인 환불 신청을 찾을 수 없습니다. 고객센터에 문의해 주세요.",
                409,
            )
        else:
            try:
                g.supabase.table("refunds").insert(
                    {
                        "profile_id": user_id,
                        "order_id": order_id,
                        "category": category,
                        "reason": reason,
                    }
                ).execute()
            except APIError as error:
                if error.code != "23505":
                    raise
                pending_response = find_pending_refund()
                pending_refunds = pending_response.data or []
                if (
                    not pending_refunds
                    or pending_refunds[0].get("category") != category
                    or pending_refunds[0].get("reason") != reason
                ):
                    return _render_refund_error(
                        order_id,
                        "이 주문에는 이미 처리 중인 환불 신청이 있습니다.",
                        409,
                    )

        supabase_url = os.getenv("SUPABASE_URL")
        service_key = os.getenv("SUPABASE_SECRET_KEY")
        if not supabase_url or not service_key:
            current_app.logger.error("환불 처리에 필요한 서버 전용 Supabase 설정이 없습니다.")
            return _render_refund_error(
                order_id,
                "환불 신청을 처리하지 못했습니다. 같은 내용으로 다시 시도해 주세요.",
                503,
                category,
                reason,
                retryable=True,
            )

        service_client = create_client(supabase_url, service_key)
        rpc_response = service_client.rpc(
            "process_order_refund",
            {
                "p_profile_id": user_id,
                "p_order_id": order_id,
                "p_category": category,
                "p_reason": reason,
            },
        ).execute()
        rpc_rows = rpc_response.data
        if (
            not isinstance(rpc_rows, list)
            or len(rpc_rows) != 1
            or not isinstance(rpc_rows[0], dict)
            or not rpc_rows[0].get("refund_id")
        ):
            current_app.logger.error("환불 처리 RPC가 유효한 결과를 반환하지 않았습니다.")
            return _render_refund_error(
                order_id,
                "환불 신청을 처리하지 못했습니다. 같은 내용으로 다시 시도해 주세요.",
                503,
                category,
                reason,
                retryable=True,
            )
    except APIError as error:
        current_app.logger.error(
            "환불 처리 중 Supabase API 오류 (코드: %s).",
            error.code or "unknown",
        )
        if error.code in ("P0001", "P0002"):
            return _render_refund_error(
                order_id,
                "주문 상태 또는 환불 신청 정보가 변경되어 처리하지 못했습니다.",
                409,
            )
        return _render_refund_error(
            order_id,
            "환불 신청을 처리하지 못했습니다. 같은 내용으로 다시 시도해 주세요.",
            503,
            category,
            reason,
            retryable=True,
        )
    except (httpx.HTTPError, KeyError, TypeError, ValueError, ArithmeticError) as error:
        current_app.logger.error(
            "환불 처리에 실패했습니다 (%s).", type(error).__name__
        )
        return _render_refund_error(
            order_id,
            "환불 신청을 처리하지 못했습니다. 같은 내용으로 다시 시도해 주세요.",
            503,
            category,
            reason,
            retryable=True,
        )

    return redirect(url_for("mypage", success="refund_requested"))


@main.get("/order/complete/<order_id>")
def order_complete(order_id):
    """본인 소유 주문의 완료 정보를 표시합니다."""
    user_id = session.get("user_id")
    if not user_id:
        return redirect(url_for("auth.login", error="login_required"))

    try:
        order_response = (
            g.supabase.table("orders")
            .select(
                "id,order_number,recipient_name,recipient_phone,shipping_address,"
                "total_amount,shipping_fee,paid_at,status"
            )
            .eq("id", order_id)
            .eq("profile_id", user_id)
            .limit(1)
            .execute()
        )
        if not order_response.data:
            return _render_order_confirmation_error(
                order_id, "본인 주문을 찾을 수 없습니다.", 404
            )
        order = order_response.data[0]
        items_response = (
            g.supabase.table("order_items")
            .select("product_name,color,size,quantity,price")
            .eq("order_id", order_id)
            .execute()
        )
        if not items_response.data:
            return _render_order_confirmation_error(
                order_id, "주문 상품 상세를 찾을 수 없습니다.", 409
            )
        items = []
        for item in items_response.data:
            quantity = int(item["quantity"])
            unit_price = Decimal(str(item["price"]))
            items.append(
                {
                    "name": item["product_name"],
                    "color": item["color"],
                    "size": item["size"],
                    "quantity": quantity,
                    "unit_price_display": "{:,}원".format(int(unit_price)),
                    "subtotal_display": "{:,}원".format(
                        int(unit_price * quantity)
                    ),
                }
            )
        return render_template(
            "order_complete.html",
            test_mode=_dummy_payment_enabled(),
            order_number=order["order_number"],
            order_status=order["status"],
            recipient_name=order["recipient_name"],
            recipient_phone=order["recipient_phone"],
            shipping_address=order["shipping_address"],
            items=items,
            total_display="{:,}원".format(int(Decimal(str(order["total_amount"])))),
            shipping_display=(
                "무료"
                if Decimal(str(order["shipping_fee"])) == 0
                else "{:,}원".format(int(Decimal(str(order["shipping_fee"]))))
            ),
        )
    except APIError as error:
        current_app.logger.error(
            "주문 완료 조회 API 오류 (코드: %s).", error.code or "unknown"
        )
        return _render_order_confirmation_error(
            order_id, "주문 완료 정보를 불러오지 못했습니다. 잠시 후 다시 시도해 주세요.", 503
        )
    except (httpx.HTTPError, KeyError, TypeError, ValueError, ArithmeticError) as error:
        current_app.logger.error(
            "주문 완료 조회에 실패했습니다 (%s).", type(error).__name__
        )
        return _render_order_confirmation_error(
            order_id, "주문 완료 정보를 불러오지 못했습니다. 잠시 후 다시 시도해 주세요.", 503
        )


@main.delete("/cart/<cart_id>")
def delete_cart_item(cart_id):
    """본인 소유의 장바구니 상품 하나를 삭제합니다."""
    user_id = session.get("user_id")
    if not user_id:
        return redirect(url_for("auth.login", error="login_required"))

    try:
        cart_response = (
            g.supabase.table("carts")
            .select("id")
            .eq("id", cart_id)
            .eq("profile_id", user_id)
            .limit(1)
            .execute()
        )
        if not cart_response.data:
            return jsonify(success=False, message="장바구니 상품을 찾을 수 없습니다."), 404

        delete_response = (
            g.supabase.table("carts")
            .delete()
            .eq("id", cart_id)
            .eq("profile_id", user_id)
            .select("id")
            .execute()
        )
        if not delete_response.data:
            return jsonify(success=False, message="장바구니 상품을 찾을 수 없습니다."), 404
    except APIError as error:
        current_app.logger.error(
            "Supabase 장바구니 삭제 API 오류 (코드: %s).",
            error.code or "unknown",
        )
        return jsonify(success=False, message="장바구니 상품을 삭제하지 못했습니다."), 503
    except (httpx.HTTPError, TypeError, ValueError) as error:
        current_app.logger.error(
            "장바구니 삭제에 실패했습니다 (%s).",
            type(error).__name__,
        )
        return jsonify(success=False, message="장바구니 상품을 삭제하지 못했습니다."), 503

    return jsonify(success=True)
