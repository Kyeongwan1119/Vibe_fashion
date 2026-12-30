"""Flask 앱 팩토리."""

import os
import secrets
from urllib.parse import urlsplit

from dotenv import load_dotenv
from flask import Flask
from flask_session import Session


def create_app():
    """설정을 읽고 라우트를 연결한 Flask 앱을 만듭니다."""
    load_dotenv()

    app = Flask(__name__)
    app.config["DUMMY_PAYMENT_ENABLED"] = os.getenv("DUMMY_PAYMENT_ENABLED") == "true"
    toss_client_key = os.getenv("TOSSPAYMENTS_CLIENT_KEY")
    toss_secret_key = os.getenv("TOSSPAYMENTS_SECRET_KEY")
    if toss_client_key and toss_secret_key:
        client_environment = (
            "test" if toss_client_key.startswith("test_ck_")
            else "live" if toss_client_key.startswith("live_ck_")
            else None
        )
        secret_environment = (
            "test" if toss_secret_key.startswith("test_sk_")
            else "live" if toss_secret_key.startswith("live_sk_")
            else None
        )
        if not client_environment or client_environment != secret_environment:
            raise RuntimeError(
                "토스페이먼츠 API 개별 연동 키의 형식 또는 테스트/라이브 환경이 올바르지 않습니다."
            )
        app.config["TOSSPAYMENTS_CLIENT_KEY"] = toss_client_key
        app.config["TOSSPAYMENTS_SECRET_KEY"] = toss_secret_key
        app.config["TOSS_PAYMENTS_ENABLED"] = True
    else:
        app.config["TOSS_PAYMENTS_ENABLED"] = False
        if toss_client_key or toss_secret_key:
            app.logger.warning(
                "토스페이먼츠 결제가 비활성화되었습니다. 클라이언트 키와 시크릿 키를 모두 설정하세요."
            )
    if (
        app.config["DUMMY_PAYMENT_ENABLED"]
        and not app.config["TOSS_PAYMENTS_ENABLED"]
    ):
        app.logger.warning(
            "더미 결제가 활성화되어 있습니다. 실제 결제 없이 주문과 재고가 변경됩니다."
        )
    secret_key = os.getenv("SECRET_KEY") or os.getenv("FLASK_SECRET_KEY")
    app.config["SECRET_KEY"] = secret_key or "local-development-key"
    is_azure_app_service = bool(
        os.getenv("WEBSITE_SITE_NAME") or os.getenv("WEBSITE_INSTANCE_ID")
    )
    supabase_url = os.getenv("SUPABASE_URL")
    supabase_key = os.getenv("SUPABASE_PUBLISHABLE_KEY")
    missing_settings = []
    if not secret_key or secret_key == "local-development-key":
        missing_settings.append("SECRET_KEY 또는 FLASK_SECRET_KEY")
    if not supabase_url:
        missing_settings.append("SUPABASE_URL")
    if not supabase_key:
        missing_settings.append("SUPABASE_PUBLISHABLE_KEY")

    if not missing_settings:
        session_config = {
            "SESSION_PERMANENT": False,
            "SESSION_COOKIE_HTTPONLY": True,
            "SESSION_COOKIE_SAMESITE": "Lax",
            "SESSION_COOKIE_SECURE": (
                is_azure_app_service
                or urlsplit(os.getenv("SITE_URL") or "").scheme.lower() == "https"
            ),
            "SESSION_TYPE": "filesystem",
        }
        app.config.update(session_config)
        Session(app)
        if is_azure_app_service:
            session_cache = app.session_interface.cache
            probe_key = f"session-storage-startup-check:{secrets.token_hex(16)}"
            if not session_cache.set(probe_key, "ok", timeout=10):
                raise RuntimeError("Azure 서버 세션 저장소에 쓸 수 없습니다.")
            if session_cache.get(probe_key) != "ok":
                session_cache.delete(probe_key)
                raise RuntimeError("Azure 서버 세션 저장소에서 읽을 수 없습니다.")
            session_cache.delete(probe_key)
        app.config["AUTH_ENABLED"] = True
    else:
        app.config["AUTH_ENABLED"] = False
        app.logger.warning(
            "인증이 비활성화되었습니다. 필요한 설정: %s",
            ", ".join(missing_settings),
        )

    # 페이지 주소를 관리하는 블루프린트를 앱에 등록합니다.
    from routes import admin, main
    from routes.auth import auth, change_password, load_authenticated_user, mypage

    app.before_request(load_authenticated_user)
    app.register_blueprint(admin.admin)
    app.register_blueprint(main)
    app.register_blueprint(auth)
    app.add_url_rule("/mypage", view_func=mypage)
    app.add_url_rule("/mypage/change-password", view_func=change_password, methods=["POST"])
    return app
