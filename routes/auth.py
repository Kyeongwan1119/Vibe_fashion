"""이메일 회원 인증 라우트."""

import os
import secrets
from decimal import Decimal
from functools import wraps
from urllib.parse import urlsplit

import httpx
from flask import Blueprint, abort, current_app, g, redirect, render_template, request, session, url_for
from postgrest.exceptions import APIError
from supabase import ClientOptions, create_client
from supabase_auth._sync.storage import SyncSupportedStorage
from supabase_auth.errors import AuthApiError, AuthError, AuthWeakPasswordError

auth = Blueprint("auth", __name__, url_prefix="/auth")

AUTH_STORAGE_KEY = "supabase.auth.token"
CODE_VERIFIER_KEY = f"{AUTH_STORAGE_KEY}-code-verifier"

ORDER_STATUS_PRESENTATION = {
    "pending": ("secondary", "결제대기"),
    "paid": ("primary", "결제완료"),
    "preparing": ("primary", "상품준비중"),
    "shipped": ("info", "배송중"),
    "delivered": ("success", "배송완료"),
    "cancelled": ("secondary", "주문취소"),
    "refund_requested": ("warning", "환불신청됨"),
    "refunded": ("warning", "환불완료"),
}

REFUND_STATUS_PRESENTATION = {
    "requested": ("requested", "검토중"),
    "approved": ("success", "승인됨"),
    "rejected": ("secondary", "반려됨"),
}

MESSAGES = {
    "email_not_confirmed": "이메일 인증을 완료해 주세요.",
    "invalid_credentials": "이메일 또는 비밀번호를 확인해 주세요.",
    "invalid_link": "인증 링크가 유효하지 않거나 만료되었습니다.",
    "invalid_input": "입력한 정보를 확인해 주세요.",
    "password_mismatch": "비밀번호가 일치하지 않습니다.",
    "auth_error": "요청을 처리하지 못했습니다. 잠시 후 다시 시도해 주세요.",
    "email_rate_limited": "이메일 발송 요청이 많아 일시적으로 제한되었습니다. 잠시 후 다시 시도해 주세요.",
    "oauth_failed": "Microsoft 로그인을 시작하지 못했습니다. 잠시 후 다시 시도해 주세요.",
    "kakao_oauth_failed": "카카오 로그인을 시작하지 못했습니다. 잠시 후 다시 시도해 주세요.",
    "callback_failed": "소셜 로그인 인증에 실패했습니다. 다시 로그인해 주세요.",
    "login_required": "로그인이 필요합니다.",
    "session_expired": "로그인 세션이 만료되었습니다. 다시 로그인해 주세요.",
    "reset_required": "비밀번호 재설정 링크를 먼저 확인해 주세요.",
    "reset_sent": (
        "계정이 존재하면 메일을 보냅니다. 링크는 요청을 시작한 같은 브라우저에서 "
        "열어 주세요."
    ),
    "password_changed": "비밀번호가 변경되었습니다. 다시 로그인해 주세요.",
    "logged_out": "로그아웃되었습니다. 다시 이용하려면 로그인해 주세요.",
    "email_confirmed": "이메일 인증이 완료되었습니다. 로그인해 주세요.",
    "logout_partial": "이 기기에서는 로그아웃했지만 인증 서버 로그아웃은 완료되지 않았습니다.",
    "callback_host_mismatch": "인증 링크는 요청을 시작한 주소와 같은 호스트에서 열어 주세요.",
}


@auth.before_request
def ensure_auth_configured():
    if not current_app.config.get("AUTH_ENABLED"):
        current_app.logger.error("서버 측 인증 세션이 설정되지 않았습니다.")
        abort(503, description="인증 서비스를 사용할 수 없습니다.")
    if request.method == "POST":
        token = session.get("csrf_token", "")
        supplied = request.form.get("csrf_token", "")
        if not token or not secrets.compare_digest(token, supplied):
            abort(400, description="요청이 유효하지 않습니다. 페이지를 새로고침해 주세요.")


@auth.after_request
def protect_auth_response(response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("user_id"):
            return redirect(url_for("auth.login", error="login_required"))
        return view(*args, **kwargs)

    return wrapped


class FlaskSessionStorage(SyncSupportedStorage):
    """PKCE verifier는 Flask 세션에, 인증 세션은 별도 서버 캐시에 저장합니다."""

    def _cache(self):
        cache = getattr(current_app.session_interface, "cache", None)
        if cache is None:
            raise RuntimeError("인증 세션을 저장할 서버 캐시가 없습니다.")
        return cache

    @staticmethod
    def _token_cache_key(sid):
        if not sid:
            raise RuntimeError("인증 세션 식별자가 없습니다.")
        return f"supabase-auth-session:{sid}"

    def get_item(self, key):
        if key.endswith("-code-verifier"):
            return session.get(key)
        if key == AUTH_STORAGE_KEY:
            sid = getattr(session, "sid", None)
            return self._cache().get(self._token_cache_key(sid))
        return None

    def set_item(self, key, value):
        if key.endswith("-code-verifier"):
            session[key] = value
            return
        if key == AUTH_STORAGE_KEY:
            sid = getattr(session, "sid", None)
            if not self._cache().set(
                self._token_cache_key(sid),
                value,
                timeout=current_app.permanent_session_lifetime,
            ):
                raise RuntimeError("인증 세션을 서버 캐시에 저장하지 못했습니다.")

    def remove_item(self, key):
        if key.endswith("-code-verifier"):
            session.pop(key, None)
        elif key == AUTH_STORAGE_KEY:
            sid = getattr(session, "sid", None)
            self._cache().delete(self._token_cache_key(sid))

    def move_auth_session(self, old_sid, new_sid):
        if old_sid == new_sid:
            return
        cache = self._cache()
        old_key = self._token_cache_key(old_sid)
        auth_session = cache.get(old_key)
        if auth_session is not None:
            if not cache.set(
                self._token_cache_key(new_sid),
                auth_session,
                timeout=current_app.permanent_session_lifetime,
            ):
                raise RuntimeError("인증 세션을 서버 캐시에 저장하지 못했습니다.")
            cache.delete(old_key)


def get_client(persist_session=True):
    url = os.getenv("SUPABASE_URL")
    key = os.getenv("SUPABASE_PUBLISHABLE_KEY")
    if not url or not key:
        current_app.logger.error("Supabase 인증 환경 변수가 설정되지 않았습니다.")
        abort(503, description="인증 서비스를 사용할 수 없습니다.")
    options = ClientOptions(
        flow_type="pkce",
        auto_refresh_token=False,
        persist_session=persist_session,
    )
    if persist_session:
        options.storage = FlaskSessionStorage()
    return create_client(url, key, options=options)


def clear_auth_session():
    FlaskSessionStorage().remove_item(AUTH_STORAGE_KEY)
    session.clear()


def authenticated_client():
    client = get_client()
    auth_session = client.auth.get_session()
    if not auth_session or not auth_session.access_token or not auth_session.refresh_token:
        raise ValueError("유효한 인증 세션이 없습니다.")
    if session.get("user_id") and str(auth_session.user.id) != session["user_id"]:
        raise ValueError("인증 세션의 사용자가 일치하지 않습니다.")
    client.postgrest.auth(auth_session.access_token)
    return client


def load_authenticated_user():
    if not session.get("user_id") or request.endpoint == "static":
        return None
    if not current_app.config.get("AUTH_ENABLED"):
        abort(503, description="인증 서비스를 사용할 수 없습니다.")
    try:
        g.supabase = authenticated_client()
    except (AuthError, httpx.HTTPError, ValueError) as error:
        current_app.logger.warning("인증 세션 갱신 또는 조회 실패 (%s).", type(error).__name__)
        clear_auth_session()
        return redirect(url_for("auth.login", error="session_expired"))
    return None


def render_form(template):
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe(32)
    return render_template(
        template,
        csrf_token=session["csrf_token"],
        error=MESSAGES.get(request.args.get("error")),
        success=MESSAGES.get(request.args.get("success")),
    )


def site_url():
    configured_url = os.getenv("SITE_URL")
    base_url = configured_url or request.url_root
    try:
        parsed_url = urlsplit(base_url)
        parsed_url.port
        request_hostname = urlsplit(request.url_root).hostname
    except ValueError:
        current_app.logger.error("SITE_URL은 현재 요청과 같은 hostname의 올바른 origin이어야 합니다.")
        abort(503, description=MESSAGES["callback_host_mismatch"])
    if (
        parsed_url.scheme not in ("http", "https")
        or not parsed_url.hostname
        or parsed_url.username is not None
        or parsed_url.password is not None
        or parsed_url.path not in ("", "/")
        or parsed_url.query
        or parsed_url.fragment
        or parsed_url.hostname.lower() != (request_hostname or "").lower()
    ):
        current_app.logger.error("SITE_URL은 현재 요청과 같은 hostname의 올바른 origin이어야 합니다.")
        abort(503, description=MESSAGES["callback_host_mismatch"])
    return f"{parsed_url.scheme}://{parsed_url.netloc}"


def save_session(result, recovery=False):
    if (
        not result.user
        or not result.session
        or not result.session.access_token
        or not result.session.refresh_token
        or not result.session.expires_at
    ):
        raise ValueError("Supabase 인증 응답에 세션이 없습니다.")
    FlaskSessionStorage().set_item(AUTH_STORAGE_KEY, result.session.model_dump_json())
    old_sid = getattr(session, "sid", None)
    session.clear()
    session["csrf_token"] = secrets.token_urlsafe(32)
    if recovery:
        session["password_recovery"] = True
    else:
        session["user_id"] = str(result.user.id)
        email = getattr(result.user, "email", None)
        if email:
            session["email"] = email
    current_app.session_interface.regenerate(session)
    FlaskSessionStorage().move_auth_session(old_sid, getattr(session, "sid", None))


def is_valid_auth_code(code):
    return bool(code) and len(code) <= 2048 and code == code.strip() and code.isprintable()


def exchange_auth_code(code, recovery=False):
    storage = FlaskSessionStorage()
    verifier = storage.get_item(CODE_VERIFIER_KEY)
    is_recovery_verifier = bool(verifier and verifier.endswith("/PASSWORD_RECOVERY"))
    if not verifier or is_recovery_verifier != recovery:
        raise ValueError("요청에 대응하는 PKCE verifier가 없습니다.")
    try:
        return get_client().auth.exchange_code_for_session({"auth_code": code})
    finally:
        storage.remove_item(CODE_VERIFIER_KEY)


def auth_error(error):
    if isinstance(error, AuthApiError):
        current_app.logger.warning(
            "Supabase 인증 요청 실패 (type=%s, status=%s, code=%s).",
            type(error).__name__,
            error.status,
            error.code or "unknown",
        )
        if error.code == "email_not_confirmed":
            return "email_not_confirmed"
        if error.code == "invalid_credentials":
            return "invalid_credentials"
    else:
        current_app.logger.warning(
            "Supabase 인증 요청 실패 (type=%s).", type(error).__name__
        )
    return "auth_error"


@auth.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip()
        password = request.form.get("password", "")
        if not email or not password:
            return redirect(url_for("auth.login", error="invalid_input"))
        try:
            result = get_client().auth.sign_in_with_password(
                {"email": email, "password": password}
            )
            save_session(result)
        except (AuthError, httpx.HTTPError, ValueError) as error:
            return redirect(url_for("auth.login", error=auth_error(error)))
        return redirect("/mypage")
    return render_form("auth/login.html")


@auth.get("/microsoft")
def microsoft_login():
    try:
        response = get_client().auth.sign_in_with_oauth({
            "provider": "azure",
            "options": {
                "redirect_to": site_url() + "/auth/callback",
                "scopes": "email",
            },
        })
        if not response.url:
            raise ValueError("Supabase OAuth 응답에 URL이 없습니다.")
    except (AuthError, httpx.HTTPError, ValueError) as error:
        current_app.logger.warning(
            "Microsoft OAuth 시작 실패 (%s).", type(error).__name__
        )
        return redirect(url_for("auth.login", error="oauth_failed"))
    return redirect(response.url)


@auth.get("/kakao")
def kakao_login():
    try:
        response = get_client().auth.sign_in_with_oauth({
            "provider": "kakao",
            "options": {
                "redirect_to": site_url() + "/auth/callback",
                "query_params": {"prompt": "login"},
            },
        })
        if not response.url:
            raise ValueError("Supabase OAuth 응답에 URL이 없습니다.")
    except (AuthError, httpx.HTTPError, ValueError) as error:
        current_app.logger.warning(
            "카카오 OAuth 시작 실패 (%s).", type(error).__name__
        )
        return redirect(url_for("auth.login", error="kakao_oauth_failed"))
    return redirect(response.url)


@auth.get("/callback")
def callback():
    code = request.args.get("code", "")
    if (
        not is_valid_auth_code(code)
        or len(request.args.getlist("code")) != 1
        or request.args.get("error")
    ):
        return redirect(url_for("auth.login", error="callback_failed"))
    try:
        result = exchange_auth_code(code)
        if not result.user or not getattr(result.user, "email", None):
            raise ValueError("Supabase OAuth 응답에 이메일이 없습니다.")
        save_session(result)
    except (AuthError, httpx.HTTPError, ValueError) as error:
        current_app.logger.warning(
            "소셜 로그인 콜백 실패 (%s).", type(error).__name__
        )
        return redirect(url_for("auth.login", error="callback_failed"))
    return redirect("/mypage")


@auth.post("/logout")
@login_required
def logout():
    try:
        client = g.supabase
        client.auth.sign_out({"scope": "local"})
    except (AuthError, httpx.HTTPError, ValueError) as error:
        current_app.logger.warning("Supabase 로그아웃 실패 (%s).", type(error).__name__)
        clear_auth_session()
        return redirect(url_for("auth.login", error="logout_partial"))
    clear_auth_session()
    return redirect(url_for("auth.login", success="logged_out"))


@auth.route("/signup", methods=["GET", "POST"])
def signup():
    if request.method == "POST":
        email = request.form.get("email", "").strip()
        password = request.form.get("password", "")
        if not email or not password:
            return redirect(url_for("auth.signup", error="invalid_input"))
        if password != request.form.get("password_confirm", ""):
            return redirect(url_for("auth.signup", error="password_mismatch"))
        try:
            redirect_to = site_url() + "/auth/confirm"
            get_client().auth.sign_up({
                "email": email,
                "password": password,
                "options": {"email_redirect_to": redirect_to},
            })
        except (AuthError, httpx.HTTPError, ValueError) as error:
            error_code = auth_error(error)
            if isinstance(error, AuthApiError) and error.code == "over_email_send_rate_limit":
                error_code = "email_rate_limited"
            return redirect(url_for("auth.signup", error=error_code))
        return redirect(url_for("auth.signup_complete"))
    return render_form("auth/signup.html")


@auth.get("/signup-complete")
def signup_complete():
    return render_template("auth/signup_complete.html")


@auth.route("/confirm", methods=["GET", "POST"])
def confirm():
    if request.method == "POST":
        access_token = request.form.get("access_token", "")
        if not access_token:
            return redirect(url_for("auth.login", error="invalid_link"))
        try:
            result = get_client().auth.get_user(access_token)
            if not result or not result.user or not result.user.email_confirmed_at:
                raise ValueError("이메일 인증이 완료되지 않았습니다.")
        except (AuthError, httpx.HTTPError, ValueError) as error:
            current_app.logger.warning("이메일 링크 인증 실패 (%s).", type(error).__name__)
            return redirect(url_for("auth.login", error="invalid_link"))
        return redirect(url_for("auth.login", success="email_confirmed"))

    code = request.args.get("code", "")
    token_hash = request.args.get("token_hash", "")
    token_type = request.args.get("type", "")
    if "code" in request.args:
        if (
            not is_valid_auth_code(code)
            or len(request.args.getlist("code")) != 1
            or token_hash
            or token_type
        ):
            return redirect(url_for("auth.login", error="invalid_link"))
        verifier = FlaskSessionStorage().get_item(CODE_VERIFIER_KEY)
        if not verifier or verifier.endswith("/PASSWORD_RECOVERY"):
            return redirect(url_for("auth.login", error="invalid_link"))
        try:
            result = exchange_auth_code(code)
            save_session(result)
        except (AuthError, httpx.HTTPError, ValueError) as error:
            current_app.logger.warning(
                "PKCE 이메일 인증 실패 (%s).", type(error).__name__
            )
            return redirect(url_for("auth.login", error="invalid_link"))
        return redirect("/mypage")
    if not request.args:
        if "csrf_token" not in session:
            session["csrf_token"] = secrets.token_urlsafe(32)
        response = current_app.make_response(render_template(
            "auth/confirm.html", csrf_token=session["csrf_token"]
        ))
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; script-src 'unsafe-inline'; "
            "style-src https://cdn.jsdelivr.net; form-action 'self'; "
            "base-uri 'none'; frame-ancestors 'none'"
        )
        return response
    if (
        not token_hash
        or len(request.args.getlist("token_hash")) != 1
        or len(token_hash) > 2048
        or token_type not in ("email", "recovery")
    ):
        return redirect(url_for("auth.login", error="invalid_link"))
    try:
        result = get_client().auth.verify_otp(
            {"token_hash": token_hash, "type": token_type}
        )
        save_session(result, recovery=token_type == "recovery")
    except (AuthError, httpx.HTTPError, ValueError) as error:
        current_app.logger.warning("이메일 링크 인증 실패 (%s).", type(error).__name__)
        return redirect(url_for("auth.login", error="invalid_link"))
    if token_type == "recovery":
        return redirect(url_for("auth.reset_password"))
    return redirect("/mypage")


@auth.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if request.method == "POST":
        email = request.form.get("email", "").strip()
        if not email:
            return redirect(url_for("auth.forgot_password", error="invalid_input"))
        try:
            redirect_to = site_url() + "/auth/reset-password"
            get_client().auth.reset_password_for_email(
                email, {"redirect_to": redirect_to}
            )
        except (AuthError, httpx.HTTPError, ValueError) as error:
            return redirect(url_for("auth.forgot_password", error=auth_error(error)))
        return redirect(url_for("auth.forgot_password", success="reset_sent"))
    return render_form("auth/forgot_password.html")


@auth.route("/reset-password", methods=["GET", "POST"])
def reset_password():
    if request.method == "GET" and "code" in request.args:
        code = request.args.get("code", "")
        verifier = FlaskSessionStorage().get_item(CODE_VERIFIER_KEY)
        if (
            not is_valid_auth_code(code)
            or len(request.args.getlist("code")) != 1
            or request.args.get("token_hash")
            or request.args.get("type")
            or not verifier
            or not verifier.endswith("/PASSWORD_RECOVERY")
        ):
            return redirect(url_for("auth.forgot_password", error="invalid_link"))
        try:
            result = exchange_auth_code(code, recovery=True)
            save_session(result, recovery=True)
        except (AuthError, httpx.HTTPError, ValueError) as error:
            current_app.logger.warning(
                "PKCE 비밀번호 재설정 인증 실패 (%s).", type(error).__name__
            )
            return redirect(url_for("auth.forgot_password", error="invalid_link"))
        return redirect(url_for("auth.reset_password"))
    if not session.get("password_recovery"):
        return redirect(url_for("auth.forgot_password", error="reset_required"))
    if request.method == "POST":
        password = request.form.get("password", "")
        if not password:
            return redirect(url_for("auth.reset_password", error="invalid_input"))
        if password != request.form.get("password_confirm", ""):
            return redirect(url_for("auth.reset_password", error="password_mismatch"))
        try:
            client = authenticated_client()
        except (AuthError, httpx.HTTPError, ValueError) as error:
            current_app.logger.warning("복구 세션 갱신 또는 조회 실패 (%s).", type(error).__name__)
            clear_auth_session()
            return redirect(url_for("auth.login", error="session_expired"))
        try:
            client.auth.update_user({"password": password})
        except (AuthError, httpx.HTTPError, ValueError) as error:
            return redirect(url_for("auth.reset_password", error=auth_error(error)))
        clear_auth_session()
        return redirect(url_for("auth.login", success="password_changed"))
    return render_form("auth/reset_password.html")


PASSWORD_CHANGE_ERRORS = {
    "invalid_input": MESSAGES["invalid_input"],
    "password_mismatch": MESSAGES["password_mismatch"],
    "current_password_mismatch": "현재 비밀번호가 일치하지 않습니다",
    "same_password": "새로운 비밀번호가 현재 비밀번호와 동일합니다",
    "weak_password": "Supabase 비밀번호 정책에 맞는 비밀번호를 입력해 주세요.",
    "unavailable": "이 계정은 비밀번호를 변경할 수 없습니다.",
    "auth_error": MESSAGES["auth_error"],
}


def current_email_user():
    response = g.supabase.auth.get_user()
    user = response.user if response else None
    if not user or str(user.id) != session["user_id"]:
        raise ValueError("인증된 사용자 정보가 일치하지 않습니다.")
    return user


def has_email_identity(user):
    return bool(user.email and any(
        identity.provider == "email" for identity in (user.identities or [])
    ))


@login_required
def mypage():
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe(32)
    try:
        user = current_email_user()
        profile_result = (
            g.supabase.table("profiles")
            .select("full_name,email,phone")
            .eq("id", session["user_id"])
            .execute()
        )
        orders_result = (
            g.supabase.table("orders")
            .select("id,order_number,created_at,total_amount,shipping_fee,status")
            .eq("profile_id", session["user_id"])
            .order("created_at", desc=True)
            .execute()
        )
        order_rows = orders_result.data or []
        order_ids = [order["id"] for order in order_rows]
        item_rows = (
            g.supabase.table("order_items")
            .select("order_id,product_name,color,size,quantity,price")
            .in_("order_id", order_ids)
            .execute()
            .data or []
            if order_ids
            else []
        )
        refunds_result = (
            g.supabase.table("refunds")
            .select("created_at,amount,status,orders(order_number)")
            .eq("profile_id", session["user_id"])
            .order("created_at", desc=True)
            .execute()
        )
    except (APIError, AuthError, httpx.HTTPError, ValueError) as error:
        current_app.logger.warning("마이페이지 정보 조회 실패 (%s).", type(error).__name__)
        abort(503, description="내 정보를 불러오지 못했습니다. 잠시 후 다시 시도해 주세요.")
    profile = profile_result.data[0] if profile_result.data else None
    items_by_order_id = {}
    product_total_by_order_id = {}
    for item in item_rows:
        quantity = int(item["quantity"])
        unit_price = Decimal(str(item["price"]))
        items_by_order_id.setdefault(item["order_id"], []).append({
            "name": item["product_name"],
            "color": item["color"],
            "size": item["size"],
            "quantity": quantity,
            "price_display": "{:,}원".format(int(unit_price)),
        })
        product_total_by_order_id[item["order_id"]] = (
            product_total_by_order_id.get(item["order_id"], Decimal("0"))
            + unit_price * quantity
        )
    orders = []
    for order in order_rows:
        badge_color, status_label = ORDER_STATUS_PRESENTATION.get(
            order.get("status"), ("secondary", order.get("status") or "상태 확인 중")
        )
        orders.append({
            "id": order["id"],
            "order_number": order["order_number"],
            "created_at": order["created_at"],
            "refund_product_total": format(
                product_total_by_order_id.get(order["id"], Decimal("0")), "f"
            ),
            "refund_shipping_fee": format(
                Decimal(str(order["shipping_fee"])), "f"
            ),
            "total_display": "{:,}원".format(
                int(Decimal(str(order["total_amount"])))
            ),
            "status_label": status_label,
            "badge_color": badge_color,
            "status": order.get("status"),
            "items": items_by_order_id.get(order["id"], []),
        })
    refunds = []
    for refund in refunds_result.data or []:
        badge_color, status_label = REFUND_STATUS_PRESENTATION.get(
            refund.get("status"), ("secondary", refund.get("status") or "상태 확인 중")
        )
        order = refund.get("orders")
        refunds.append({
            "created_at": refund["created_at"],
            "order_number": order["order_number"] if order else None,
            "amount_display": "{:,}원".format(int(Decimal(str(refund["amount"])))),
            "badge_color": badge_color,
            "status_label": status_label,
        })
    response = current_app.make_response(render_template(
        "auth/mypage.html",
        profile=profile,
        orders=orders,
        refunds=refunds,
        can_change_password=has_email_identity(user),
        error=PASSWORD_CHANGE_ERRORS.get(request.args.get("error")),
        success={
            "password_changed": "비밀번호가 변경되었습니다",
            "refund_requested": (
                "환불이 신청되었습니다. 영업일 기준 3~5일 내 처리됩니다."
            ),
            "payment_canceled": "결제가 전체 취소되었습니다.",
        }.get(request.args.get("success")),
    ))
    response.headers["Cache-Control"] = "no-store"
    return response


@login_required
def change_password():
    ensure_auth_configured()

    def result(**kwargs):
        response = redirect(url_for("mypage", **kwargs))
        response.headers["Cache-Control"] = "no-store"
        return response

    current_password = request.form.get("current_password", "")
    new_password = request.form.get("new_password", "")
    if not current_password or not new_password:
        return result(error="invalid_input")
    if new_password != request.form.get("password_confirm", ""):
        return result(error="password_mismatch")
    try:
        user = current_email_user()
        if not has_email_identity(user):
            return result(error="unavailable")
        verifier = get_client(persist_session=False)
        try:
            verified = verifier.auth.sign_in_with_password({
                "email": user.email,
                "password": current_password,
            })
        except AuthApiError as error:
            if error.code == "invalid_credentials":
                auth_error(error)
                return result(error="current_password_mismatch")
            raise
        if not verified.user or not verified.session:
            raise ValueError("비밀번호 재인증 응답에 세션이 없습니다.")
        verified_user_id = str(verified.user.id)
        verifier.auth.sign_out({"scope": "local"})
        if verified_user_id != session["user_id"]:
            raise ValueError("비밀번호 재인증 사용자가 일치하지 않습니다.")
        if new_password == current_password:
            return result(error="same_password")
        g.supabase.auth.update_user({"password": new_password})
    except (AuthError, httpx.HTTPError, ValueError) as error:
        error_code = auth_error(error)
        if isinstance(error, AuthWeakPasswordError):
            error_code = "weak_password"
        elif isinstance(error, AuthApiError):
            if error.code == "weak_password":
                error_code = "weak_password"
            elif error.code == "same_password":
                error_code = "same_password"
        return result(error=error_code if error_code in PASSWORD_CHANGE_ERRORS else "auth_error")
    return result(success="password_changed")
