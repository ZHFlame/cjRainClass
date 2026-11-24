from __future__ import annotations

import logging

from sqlalchemy import Engine

log = logging.getLogger("rainclass.db")


def migrate_sqlite(engine: Engine) -> None:
    """把旧的单管理员 users 表平滑升级到多用户字段。

    旧表只有 id/username/password_hash/created_at/updated_at。
    新增 name/role/is_active/last_login_at；已有用户一律视为管理员，
    这样已保存的雨课堂账号仍归原管理员所有。
    """
    if not str(engine.url).startswith("sqlite"):
        return

    with engine.begin() as conn:
        columns = {
            row[1] for row in conn.exec_driver_sql("PRAGMA table_info(users)")
        }
        if not columns:
            return

        added_role = False
        if "name" not in columns:
            conn.exec_driver_sql(
                "ALTER TABLE users ADD COLUMN name VARCHAR(128) NOT NULL DEFAULT ''"
            )
        if "role" not in columns:
            conn.exec_driver_sql(
                "ALTER TABLE users ADD COLUMN role VARCHAR(16) NOT NULL DEFAULT 'user'"
            )
            added_role = True
        if "is_active" not in columns:
            conn.exec_driver_sql(
                "ALTER TABLE users ADD COLUMN is_active BOOLEAN NOT NULL DEFAULT 1"
            )
        if "last_login_at" not in columns:
            conn.exec_driver_sql("ALTER TABLE users ADD COLUMN last_login_at DATETIME")

        conn.exec_driver_sql(
            "UPDATE users SET name = username WHERE name IS NULL OR name = ''"
        )
        if added_role:
            # 旧版本只允许初始化一个管理员，不存在普通用户。
            conn.exec_driver_sql("UPDATE users SET role = 'admin'")

        account_columns = {
            row[1] for row in conn.exec_driver_sql("PRAGMA table_info(accounts)")
        }
        if account_columns and "last_inspected_at" not in account_columns:
            conn.exec_driver_sql(
                "ALTER TABLE accounts ADD COLUMN last_inspected_at DATETIME"
            )
        if account_columns and "avatar_url" not in account_columns:
            conn.exec_driver_sql(
                "ALTER TABLE accounts ADD COLUMN avatar_url VARCHAR(2048)"
            )

        checkin_columns = {
            row[1]
            for row in conn.exec_driver_sql("PRAGMA table_info(checkin_records)")
        }
        if checkin_columns:
            if "source" not in checkin_columns:
                conn.exec_driver_sql(
                    "ALTER TABLE checkin_records ADD COLUMN source INTEGER NOT NULL DEFAULT 21"
                )
            if "bearer_token_enc" not in checkin_columns:
                conn.exec_driver_sql(
                    "ALTER TABLE checkin_records ADD COLUMN bearer_token_enc TEXT"
                )
            if "lesson_token_enc" not in checkin_columns:
                conn.exec_driver_sql(
                    "ALTER TABLE checkin_records ADD COLUMN lesson_token_enc TEXT"
                )
            if "classroom_entered_at" not in checkin_columns:
                conn.exec_driver_sql(
                    "ALTER TABLE checkin_records ADD COLUMN classroom_entered_at DATETIME"
                )
            if "readback_attempts" not in checkin_columns:
                conn.exec_driver_sql(
                    "ALTER TABLE checkin_records ADD COLUMN "
                    "readback_attempts INTEGER NOT NULL DEFAULT 0"
                )
            if "next_readback_at" not in checkin_columns:
                conn.exec_driver_sql(
                    "ALTER TABLE checkin_records ADD COLUMN next_readback_at DATETIME"
                )

    log.info("数据库字段迁移完成")
