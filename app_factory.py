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
    if session_dir and secret_key and secret_key != "local-development-key":
        path = Path(session_dir)
        if not path.is_absolute() or not path.is_dir():
            raise RuntimeError("SESSION_FILE_DIR은 존재하는 절대 경로여야 합니다.")
        if path.resolve().is_relative_to(Path(app.root_path).resolve()):
            raise RuntimeError("SESSION_FILE_DIR은 소스 저장소 외부에 있어야 합니다.")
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
            "인증을 사용하려면 SECRET_KEY 또는 FLASK_SECRET_KEY와 "
            "SESSION_FILE_DIR을 설정하세요."
        )

    # 페이지 주소를 관리하는 블루프린트를 앱에 등록합니다.
    from routes import main
    from routes.auth import auth, mypage

    app.register_blueprint(main)
    app.register_blueprint(auth)
    app.add_url_rule("/mypage", view_func=mypage)
    return app
