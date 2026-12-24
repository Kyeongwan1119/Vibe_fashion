"""Flask 앱 팩토리."""

import os

from dotenv import load_dotenv
from flask import Flask


def create_app():
    """설정을 읽고 라우트를 연결한 Flask 앱을 만듭니다."""
    load_dotenv()

    app = Flask(__name__)
    app.config["SECRET_KEY"] = os.getenv("SECRET_KEY", "local-development-key")

    # 페이지 주소를 관리하는 블루프린트를 앱에 등록합니다.
    from routes import main

    app.register_blueprint(main)
    return app
