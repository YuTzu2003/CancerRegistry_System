"""Small key/value email settings stored in dbo.EmailSettings.

The table is created on first use (IF OBJECT_ID ... CREATE), so the
feature works before the matching migration in
``deploy/database/migrations/`` is applied by hand.
"""
from __future__ import annotations

from modules.services.db import get_conn

_CREATE_TABLE_SQL = """
IF OBJECT_ID(N'dbo.EmailSettings', N'U') IS NULL
BEGIN
    CREATE TABLE [dbo].[EmailSettings] (
        [SettingKey] [nvarchar](100) NOT NULL,
        [SettingValue] [nvarchar](500) NULL,
        [UpdatedBy] [uniqueidentifier] NULL,
        [UpdatedAt] [datetime2](7) NOT NULL
            CONSTRAINT [DF_EmailSettings_UpdatedAt] DEFAULT (SYSDATETIME()),
        CONSTRAINT [PK_EmailSettings] PRIMARY KEY CLUSTERED ([SettingKey] ASC)
    );
END;

"""


def _ensure_table(cursor) -> None:
    cursor.execute(_CREATE_TABLE_SQL)


def get_app_setting(key: str, *, connection_factory=get_conn) -> str | None:
    conn = connection_factory()
    try:
        cur = conn.cursor()
        _ensure_table(cur)
        conn.commit()
        cur.execute(
            "SELECT [SettingValue] FROM [dbo].[EmailSettings] WHERE [SettingKey] = ?",
            (str(key),),
        )
        row = cur.fetchone()
        if not row or row[0] is None:
            return None
        value = str(row[0]).strip()
        return value or None
    finally:
        conn.close()


def set_app_setting(key: str, value: str, *, updated_by: str | None = None, connection_factory=get_conn) -> None:
    conn = connection_factory()
    try:
        cur = conn.cursor()
        _ensure_table(cur)
        cur.execute(
            """
            IF EXISTS (SELECT 1 FROM [dbo].[EmailSettings] WHERE [SettingKey] = ?)
                UPDATE [dbo].[EmailSettings]
                SET [SettingValue] = ?, [UpdatedBy] = ?, [UpdatedAt] = SYSDATETIME()
                WHERE [SettingKey] = ?
            ELSE
                INSERT INTO [dbo].[EmailSettings] ([SettingKey], [SettingValue], [UpdatedBy], [UpdatedAt])
                VALUES (?, ?, ?, SYSDATETIME())
            """,
            (str(key), str(value), updated_by, str(key), str(key), str(value), updated_by),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
