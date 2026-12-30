"""VIBE-FASHION 웹 애플리케이션의 실행 진입점입니다."""

from app_factory import create_app

app = create_app()


if __name__ == "__main__":
    # 개발할 때는 python app.py 명령으로 서버를 실행합니다.
    app.run(debug=True)
