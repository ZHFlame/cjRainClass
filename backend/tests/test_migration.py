from __future__ import annotations

from sqlalchemy import create_engine, text

from app.db.migrate import migrate_sqlite


def test_migrate_old_single_admin_schema(tmp_path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with engine.begin() as conn:
        conn.exec_driver_sql(
            """
            CREATE TABLE users (
                id INTEGER NOT NULL PRIMARY KEY,
                username VARCHAR(64) NOT NULL UNIQUE,
                password_hash VARCHAR(255) NOT NULL,
                created_at DATETIME NOT NULL,
                updated_at DATETIME NOT NULL
            )
            """
        )
        conn.exec_driver_sql(
            """
            INSERT INTO users (username, password_hash, created_at, updated_at)
            VALUES ('fxdev', 'hash', '2026-01-01', '2026-01-01')
            """
        )

    migrate_sqlite(engine)

    with engine.begin() as conn:
        columns = {
            row[1] for row in conn.exec_driver_sql("PRAGMA table_info(users)")
        }
        assert {"name", "role", "is_active", "last_login_at"} <= columns
        row = conn.exec_driver_sql(
            "SELECT username, name, role, is_active FROM users WHERE id = 1"
        ).one()
        assert row == ("fxdev", "fxdev", "admin", 1)

        # 再次执行不能把后来创建的用户提升成管理员。
        conn.exec_driver_sql(
            """
            INSERT INTO users
                (username, password_hash, name, role, is_active, created_at, updated_at)
            VALUES
                ('20260001', 'hash', '张三', 'user', 1, '2026-01-02', '2026-01-02')
            """
        )

    migrate_sqlite(engine)

    with engine.begin() as conn:
        role = conn.execute(
            text("SELECT role FROM users WHERE username = '20260001'")
        ).scalar_one()
        assert role == "user"


def test_migrate_adds_account_inspection_column(tmp_path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'old-accounts.db'}")
    with engine.begin() as conn:
        conn.exec_driver_sql(
            """
            CREATE TABLE users (
                id INTEGER NOT NULL PRIMARY KEY,
                username VARCHAR(64) NOT NULL UNIQUE,
                password_hash VARCHAR(255) NOT NULL,
                created_at DATETIME NOT NULL,
                updated_at DATETIME NOT NULL
            )
            """
        )
        conn.exec_driver_sql(
            """
            CREATE TABLE accounts (
                id INTEGER NOT NULL PRIMARY KEY,
                user_id INTEGER NOT NULL,
                ykt_uid VARCHAR(64) NOT NULL,
                name VARCHAR(128) NOT NULL,
                cookies_enc TEXT NOT NULL,
                status VARCHAR(16) NOT NULL
            )
            """
        )

    migrate_sqlite(engine)

    with engine.begin() as conn:
        columns = {
            row[1] for row in conn.exec_driver_sql("PRAGMA table_info(accounts)")
        }
        assert "last_inspected_at" in columns
        assert "avatar_url" in columns


def test_migrate_adds_classroom_credentials_to_checkin_records(tmp_path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'old-checkins.db'}")
    with engine.begin() as conn:
        conn.exec_driver_sql(
            """
            CREATE TABLE users (
                id INTEGER NOT NULL PRIMARY KEY,
                username VARCHAR(64) NOT NULL UNIQUE,
                password_hash VARCHAR(255) NOT NULL,
                created_at DATETIME NOT NULL,
                updated_at DATETIME NOT NULL
            )
            """
        )
        conn.exec_driver_sql(
            """
            CREATE TABLE accounts (
                id INTEGER NOT NULL PRIMARY KEY,
                user_id INTEGER NOT NULL,
                ykt_uid VARCHAR(64) NOT NULL,
                name VARCHAR(128) NOT NULL,
                cookies_enc TEXT NOT NULL,
                status VARCHAR(16) NOT NULL
            )
            """
        )
        conn.exec_driver_sql(
            """
            CREATE TABLE checkin_records (
                id INTEGER NOT NULL PRIMARY KEY,
                user_id INTEGER NOT NULL,
                account_id INTEGER NOT NULL,
                lesson_id VARCHAR(128) NOT NULL,
                request_ok BOOLEAN NOT NULL DEFAULT 0
            )
            """
        )

    migrate_sqlite(engine)

    with engine.begin() as conn:
        columns = {
            row[1]
            for row in conn.exec_driver_sql("PRAGMA table_info(checkin_records)")
        }
        assert {
            "source",
            "bearer_token_enc",
            "lesson_token_enc",
            "classroom_entered_at",
            "readback_attempts",
            "next_readback_at",
        } <= columns
