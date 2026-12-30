"""VIBE-FASHION 웹 애플리케이션의 실행 진입점입니다."""

from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from functools import wraps

import httpx
from flask import abort, current_app, g, redirect, render_template, session, url_for
from postgrest.exceptions import APIError

from app_factory import create_app
from routes.auth import ORDER_STATUS_PRESENTATION, login_required

app = create_app()

SEOUL_TIMEZONE = timezone(timedelta(hours=9), name="KST")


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
    now = datetime.now(SEOUL_TIMEZONE)
    start_of_today = datetime.combine(now.date(), time.min, tzinfo=SEOUL_TIMEZONE)
    start_of_tomorrow = start_of_today + timedelta(days=1)
    start = start_of_today.isoformat()
    end = start_of_tomorrow.isoformat()

    try:
        today_orders = (
            g.supabase.table("orders")
            .select("id", count="exact", head=True)
            .gte("created_at", start)
            .lt("created_at", end)
            .neq("status", "cancelled")
            .execute()
        )
        pending_refunds = (
            g.supabase.table("refunds")
            .select("id", count="exact", head=True)
            .eq("status", "requested")
            .execute()
        )
        member_count = (
            g.supabase.table("profiles")
            .select("id", count="exact", head=True)
            .execute()
        )
        if (
            today_orders.count is None
            or pending_refunds.count is None
            or member_count.count is None
        ):
            raise ValueError("관리자 대시보드 통계 응답에 count가 없습니다.")

        revenue = Decimal("0")
        offset = 0
        fetched_amount_rows = 0
        expected_amount_rows = None
        page_size = 1000
        while expected_amount_rows is None or fetched_amount_rows < expected_amount_rows:
            amount_page = (
                g.supabase.table("orders")
                .select("total_amount", count="exact")
                .gte("created_at", start)
                .lt("created_at", end)
                .in_("status", ("paid", "preparing", "shipped", "delivered"))
                .order("created_at")
                .order("id")
                .range(offset, offset + page_size - 1)
                .execute()
            )
            if amount_page.count is None:
                raise ValueError("관리자 매출 통계 응답에 count가 없습니다.")
            if expected_amount_rows is None:
                expected_amount_rows = amount_page.count
            rows = amount_page.data or []
            if not rows and fetched_amount_rows < expected_amount_rows:
                raise ValueError("관리자 매출 통계를 끝까지 조회하지 못했습니다.")
            for row in rows:
                revenue += Decimal(str(row["total_amount"]))
            fetched_amount_rows += len(rows)
            offset += len(rows)

        if fetched_amount_rows != expected_amount_rows:
            raise ValueError("관리자 매출 통계 행 수가 일치하지 않습니다.")

        recent_order_rows = (
            g.supabase.table("orders")
            .select("order_number,profile_id,total_amount,status,created_at")
            .order("created_at", desc=True)
            .limit(5)
            .execute()
            .data or []
        )
        profile_ids = list({
            row["profile_id"] for row in recent_order_rows if row.get("profile_id")
        })
        profiles = (
            g.supabase.table("profiles")
            .select("id,email")
            .in_("id", profile_ids)
            .execute()
            .data or []
            if profile_ids
            else []
        )
    except (APIError, httpx.HTTPError, KeyError, TypeError, ValueError) as error:
        current_app.logger.error(
            "관리자 대시보드 정보 조회 실패 (%s).", type(error).__name__
        )
        abort(503, description="관리자 대시보드 정보를 불러오지 못했습니다.")

    emails_by_profile_id = {profile["id"]: profile.get("email") for profile in profiles}
    recent_orders = []
    for row in recent_order_rows:
        status_color, status_label = ORDER_STATUS_PRESENTATION.get(
            row.get("status"), ("secondary", row.get("status") or "상태 확인 중")
        )
        created_at = datetime.fromisoformat(
            row["created_at"].replace("Z", "+00:00")
        )
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=SEOUL_TIMEZONE)
        recent_orders.append({
            "order_number": row["order_number"],
            "customer_email": (
                emails_by_profile_id.get(row.get("profile_id")) or "이메일 확인 불가"
            ),
            "total_display": "{:,}원".format(
                int(Decimal(str(row["total_amount"])))
            ),
            "status_label": status_label,
            "status_color": status_color,
            "created_at": created_at.astimezone(SEOUL_TIMEZONE).strftime(
                "%Y-%m-%d %H:%M"
            ),
            "created_at_iso": row["created_at"],
        })

    return render_template(
        "admin_dashboard.html",
        today_order_count=today_orders.count,
        today_revenue_display="{:,}원".format(int(revenue)),
        pending_refund_count=pending_refunds.count,
        member_count=member_count.count,
        recent_orders=recent_orders,
    )

if __name__ == "__main__":
    # 개발할 때는 python app.py 명령으로 서버를 실행합니다.
    app.run(debug=True)
