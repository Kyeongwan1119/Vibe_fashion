"""Flask 앱 팩토리."""

import os
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask
from flask_session import Session


def create_app():
    """설정을 읽고 라우트를 연결한 Flask 앱을 만듭니다."""
    load_dotenv()

    app = Flask(__name__)
    secret_key = os.getenv("SECRET_KEY") or os.getenv("FLASK_SECRET_KEY")
    app.config["SECRET_KEY"] = secret_key or "local-development-key"

    session_dir = os.getenv("SESSION_FILE_DIR")
    is_azure_app_service = bool(
        os.getenv("WEBSITE_SITE_NAME") or os.getenv("WEBSITE_INSTANCE_ID")
    )
    azure_home = os.getenv("HOME")
    if not session_dir and is_azure_app_service and azure_home:
        session_dir = str(
            Path(azure_home) / "data" / "vibe-fashion" / "sessions"
        )

    supabase_url = os.getenv("SUPABASE_URL")
    supabase_key = os.getenv("SUPABASE_PUBLISHABLE_KEY")
    missing_settings = []
    if not secret_key or secret_key == "local-development-key":
        missing_settings.append("SECRET_KEY 또는 FLASK_SECRET_KEY")
    if not session_dir:
        setting_name = "SESSION_FILE_DIR"
        if is_azure_app_service:
            setting_name += " 또는 HOME"
        missing_settings.append(setting_name)
    if not supabase_url:
        missing_settings.append("SUPABASE_URL")
    if not supabase_key:
        missing_settings.append("SUPABASE_PUBLISHABLE_KEY")

    if not missing_settings:
        path = Path(session_dir)
        if not path.is_absolute():
            raise RuntimeError("SESSION_FILE_DIR은 절대 경로여야 합니다.")
        path = path.resolve()
        if path.is_relative_to(Path(app.root_path).resolve()):
            raise RuntimeError("SESSION_FILE_DIR은 소스 저장소 외부에 있어야 합니다.")
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
        if not path.is_dir():
            raise RuntimeError("SESSION_FILE_DIR은 디렉터리여야 합니다.")
        if os.name != "nt":
            path.chmod(0o700)
        if os.name != "nt" and path.stat().st_mode & 0o077:
            raise RuntimeError("SESSION_FILE_DIR은 소유자만 접근할 수 있어야 합니다.")
        app.config.update(
            SESSION_TYPE="filesystem",
            SESSION_FILE_DIR=str(path),
            SESSION_PERMANENT=False,
            SESSION_COOKIE_HTTPONLY=True,
            SESSION_COOKIE_SAMESITE="Lax",
            SESSION_COOKIE_SECURE=os.getenv(
                "SITE_URL", "http://localhost:5000"
            ).lower().startswith("https://"),
        )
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
