"""Flask 앱 팩토리."""

import os
import secrets
from pathlib import Path

from cachelib import FileSystemCache
from dotenv import load_dotenv
from flask import Flask
from flask_session import Session


def create_app():
    """설정을 읽고 라우트를 연결한 Flask 앱을 만듭니다."""
    load_dotenv()

    app = Flask(__name__)
    secret_key = os.getenv("SECRET_KEY") or os.getenv("FLASK_SECRET_KEY")
    app.config["SECRET_KEY"] = secret_key or "local-development-key"
    is_azure_app_service = bool(
        os.getenv("WEBSITE_SITE_NAME") or os.getenv("WEBSITE_INSTANCE_ID")
    )
    azure_home = os.getenv("HOME")

    supabase_url = os.getenv("SUPABASE_URL")
    supabase_key = os.getenv("SUPABASE_PUBLISHABLE_KEY")
    missing_settings = []
    if not secret_key or secret_key == "local-development-key":
        missing_settings.append("SECRET_KEY 또는 FLASK_SECRET_KEY")
    if is_azure_app_service and not azure_home:
        missing_settings.append("HOME")
    if not supabase_url:
        missing_settings.append("SUPABASE_URL")
    if not supabase_key:
        missing_settings.append("SUPABASE_PUBLISHABLE_KEY")

    if not missing_settings:
        session_config = {
            "SESSION_PERMANENT": False,
            "SESSION_COOKIE_HTTPONLY": True,
            "SESSION_COOKIE_SAMESITE": "Lax",
            "SESSION_COOKIE_SECURE": is_azure_app_service,
        }
        if is_azure_app_service:
            session_dir = Path(azure_home) / "data" / "vibe-fashion" / "sessions"
            session_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            if not session_dir.is_dir():
                raise RuntimeError("Azure 서버 세션 저장소 경로가 디렉터리가 아닙니다.")
            if os.name != "nt":
                session_dir.chmod(0o700)
                if session_dir.stat().st_mode & 0o077:
                    raise RuntimeError("Azure 서버 세션 저장소 권한이 안전하지 않습니다.")
            session_cache = FileSystemCache(
                str(session_dir),
                mode=0o600 if os.name != "nt" else None,
            )
            probe_key = f"session-storage-startup-check:{secrets.token_hex(16)}"
            if not session_cache.set(probe_key, "ok", timeout=10):
                raise RuntimeError("Azure 서버 세션 저장소에 쓸 수 없습니다.")
            if session_cache.get(probe_key) != "ok":
                session_cache.delete(probe_key)
                raise RuntimeError("Azure 서버 세션 저장소에서 읽을 수 없습니다.")
            session_cache.delete(probe_key)
            session_config.update(
                SESSION_TYPE="cachelib",
                SESSION_CACHELIB=session_cache,
            )
        else:
            session_config["SESSION_TYPE"] = "filesystem"
        app.config.update(session_config)
        Session(app)
        app.config["AUTH_ENABLED"] = True
    else:
        app.config["AUTH_ENABLED"] = False
        app.logger.warning(
            "인증이 비활성화되었습니다. 필요한 설정: %s",
            ", ".join(missing_settings),
        )

    # 페이지 주소를 관리하는 블루프린트를 앱에 등록합니다.
    from routes import main
    from routes.auth import auth, mypage

    app.register_blueprint(main)
    app.register_blueprint(auth)
    app.add_url_rule("/mypage", view_func=mypage)
    return app
