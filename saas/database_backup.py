from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
import tempfile

from django.conf import settings
from django.db import connection


class DatabaseBackupError(RuntimeError):
    pass


def _sqlite_backup(output):
    connection.ensure_connection()
    temporary_path = ""
    try:
        with tempfile.NamedTemporaryFile(prefix="iranfixit-db-", suffix=".sqlite3", delete=False) as temporary:
            temporary_path = temporary.name
        destination = sqlite3.connect(temporary_path)
        try:
            connection.connection.backup(destination)
        finally:
            destination.close()
        with open(temporary_path, "rb") as source:
            shutil.copyfileobj(source, output, length=1024 * 1024)
    finally:
        if temporary_path:
            try:
                os.unlink(temporary_path)
            except OSError:
                pass


def _postgresql_backup(output):
    database = settings.DATABASES["default"]
    environment = os.environ.copy()
    environment["PGPASSWORD"] = str(database.get("PASSWORD") or "")
    command = [
        "pg_dump",
        "--format=custom",
        "--compress=6",
        "--no-owner",
        "--no-privileges",
        "--host", str(database.get("HOST") or "localhost"),
        "--port", str(database.get("PORT") or "5432"),
        "--username", str(database.get("USER") or "postgres"),
        "--dbname", str(database.get("NAME") or "postgres"),
    ]
    try:
        completed = subprocess.run(
            command,
            stdout=output,
            stderr=subprocess.PIPE,
            env=environment,
            timeout=900,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise DatabaseBackupError("ابزار بکاپ دیتابیس اجرا نشد یا زمان آن به پایان رسید.") from exc
    if completed.returncode:
        raise DatabaseBackupError("pg_dump نتوانست نسخه پشتیبان سازگار ایجاد کند.")


def create_database_backup():
    """Create a transactionally consistent backup in a self-cleaning spool."""
    output = tempfile.SpooledTemporaryFile(max_size=32 * 1024 * 1024, mode="w+b")
    try:
        if connection.vendor == "sqlite":
            _sqlite_backup(output)
            extension = "sqlite3"
            content_type = "application/vnd.sqlite3"
        elif connection.vendor == "postgresql":
            _postgresql_backup(output)
            extension = "dump"
            content_type = "application/octet-stream"
        else:
            raise DatabaseBackupError("موتور دیتابیس فعلی برای دانلود بکاپ پشتیبانی نمی‌شود.")
        if output.tell() <= 0:
            raise DatabaseBackupError("فایل بکاپ خالی ایجاد شد.")
        output.seek(0)
        return output, extension, content_type
    except Exception:
        output.close()
        raise
