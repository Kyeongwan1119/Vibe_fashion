"""SQLite 데이터베이스 연결과 초기 데이터를 관리합니다."""

import sqlite3

from flask import current_app, g


def get_db():
    """현재 요청에서 사용할 데이터베이스 연결을 가져옵니다."""
    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DATABASE"])
        g.db.row_factory = sqlite3.Row
    return g.db


def close_db(error=None):
    """요청이 끝나면 데이터베이스 연결을 닫습니다."""
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    """상품 테이블을 만들고 비어 있을 때 데모 상품을 추가합니다."""
    db = get_db()
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            category TEXT NOT NULL,
            price INTEGER NOT NULL,
            image TEXT NOT NULL,
            label TEXT NOT NULL DEFAULT ''
        )
        """
    )

    product_count = db.execute("SELECT COUNT(*) FROM products").fetchone()[0]
    if product_count == 0:
        db.executemany(
            """
            INSERT INTO products (name, category, price, image, label)
            VALUES (?, ?, ?, ?, ?)
            """,
            [
                (
                    "클래식 오버핏 셔츠",
                    "상의",
                    49000,
                    "https://picsum.photos/seed/vibe-shirt/700/850",
                    "BEST",
                ),
                (
                    "데일리 와이드 데님",
                    "하의",
                    59000,
                    "https://picsum.photos/seed/vibe-denim/700/850",
                    "NEW",
                ),
                (
                    "소프트 니트 가디건",
                    "아우터",
                    72000,
                    "https://picsum.photos/seed/vibe-knit/700/850",
                    "",
                ),
                (
                    "미니멀 레더 숄더백",
                    "액세서리",
                    68000,
                    "https://picsum.photos/seed/vibe-bag/700/850",
                    "SALE",
                ),
            ],
        )

    db.commit()


def init_app(app):
    """앱 종료 시 연결을 정리하고 데이터베이스를 초기화합니다."""
    app.teardown_appcontext(close_db)
    with app.app_context():
        init_db()
