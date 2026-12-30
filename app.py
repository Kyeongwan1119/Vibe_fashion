"""VIBE-FASHION 웹 애플리케이션의 실행 진입점입니다."""

from functools import wraps

from flask import abort, g, redirect, session, url_for

from app_factory import create_app
from routes.auth import login_required

app = create_app()


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("user_id"):
            return redirect(url_for("auth.login", error="login_required"))

        profile = (
            g.supabase.table("profiles")
            .select("role")
            .eq("id", session["user_id"])
            .execute()
        )
        if not profile.data or profile.data[0].get("role") != "admin":
            abort(403)

        return view(*args, **kwargs)

    return wrapped


@app.get("/admin")
@login_required
@admin_required
def admin():
    return "관리자 대시보드 (준비 중)"

if __name__ == "__main__":
    # 개발할 때는 python app.py 명령으로 서버를 실행합니다.
    app.run(debug=True)
