import os
import sqlite3
import subprocess
import sys
import pytest

from db import (
    add_reminder,
    get_active_reminders,
    get_connection,
    get_user_by_dtmf,
    get_user_by_telegram_id,
    get_user_stats,
    init_db,
    list_users,
    mark_reminder_deleted,
    update_last_notified,
    upsert_user,
    upsert_user_stats,
)

ADDUSER_PATH = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "adduser.py")
)


def test_init_db_and_pragmas(tmp_path):
    db_file = str(tmp_path / "reiko.db")
    init_db(db_file)

    conn = get_connection(db_file)
    cursor = conn.cursor()

    # Check WAL mode
    cursor.execute("PRAGMA journal_mode;")
    journal_mode = cursor.fetchone()[0].lower()
    assert journal_mode in ("wal", "memory")

    # Check foreign keys ON
    cursor.execute("PRAGMA foreign_keys;")
    assert cursor.fetchone()[0] == 1

    # Check tables exist
    cursor.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('users', 'reminders', 'stats');"
    )
    tables = {row[0] for row in cursor.fetchall()}
    assert tables == {"users", "reminders", "stats"}

    # Check indexes exist
    cursor.execute(
        "SELECT name FROM sqlite_master WHERE type='index';"
    )
    indexes = {row[0] for row in cursor.fetchall()}
    assert "idx_users_telegram_id" in indexes
    assert "idx_users_dtmf_code" in indexes
    assert "idx_reminders_user_status" in indexes
    conn.close()


def test_upsert_user_auto_dtmf_and_stats(tmp_path):
    db_file = str(tmp_path / "reiko.db")
    init_db(db_file)
    user = upsert_user(
        name="Анна",
        dial_string="9,89211111111",
        telegram_id=999888777,
        db_path=db_file,
    )
    assert user["name"] == "Анна"
    assert user["dial_string"] == "9,89211111111"
    assert user["telegram_id"] == 999888777
    assert isinstance(user["dtmf_code"], str)
    assert len(user["dtmf_code"]) == 4
    assert user["dtmf_code"].isdigit()

    # Check stats initialized
    stats = get_user_stats(user["id"], db_path=db_file)
    assert stats is not None
    assert stats["summary_text"] == ""


def test_upsert_user_preserves_dtmf(tmp_path):
    db_file = str(tmp_path / "reiko.db")
    init_db(db_file)
    user1 = upsert_user(
        name="Олег",
        dial_string="123",
        telegram_id=111,
        dtmf_code="5678",
        db_path=db_file,
    )
    assert user1["dtmf_code"] == "5678"

    # Upsert with same telegram_id without specifying dtmf_code
    user1_updated = upsert_user(
        name="Олег Новый",
        dial_string="456",
        telegram_id=111,
        db_path=db_file,
    )
    assert user1_updated["name"] == "Олег Новый"
    assert user1_updated["dial_string"] == "456"
    assert user1_updated["dtmf_code"] == "5678"


def test_upsert_user_duplicate_dtmf_error(tmp_path):
    db_file = str(tmp_path / "reiko.db")
    init_db(db_file)
    upsert_user(
        name="Юзер1",
        dial_string="111",
        telegram_id=101,
        dtmf_code="0000",
        db_path=db_file,
    )
    with pytest.raises(sqlite3.IntegrityError):
        upsert_user(
            name="Юзер2",
            dial_string="222",
            telegram_id=102,
            dtmf_code="0000",
            db_path=db_file,
        )


def test_user_search_functions(tmp_path):
    db_file = str(tmp_path / "reiko.db")
    init_db(db_file)
    u1 = upsert_user("Иван", "111", 10, "1111", db_path=db_file)
    u2 = upsert_user("Петр", "222", 20, "2222", db_path=db_file)

    assert get_user_by_telegram_id(10, db_path=db_file)["name"] == "Иван"
    assert get_user_by_telegram_id(999, db_path=db_file) is None

    assert get_user_by_dtmf("2222", db_path=db_file)["name"] == "Петр"
    assert get_user_by_dtmf("9999", db_path=db_file) is None

    users = list_users(db_path=db_file)
    assert len(users) == 2
    assert {u["name"] for u in users} == {"Иван", "Петр"}


def test_reminders_crud_and_filters(tmp_path):
    db_file = str(tmp_path / "reiko.db")
    init_db(db_file)
    user = upsert_user("Тест", "123", 55, "5555", db_path=db_file)
    user_id = user["id"]

    # Add reminders
    r1 = add_reminder(user_id, "meeting", "exact", "2026-12-31", "10:00", "Встреча с клиентом", db_path=db_file)
    r2 = add_reminder(user_id, "call", "weekly", "MO-FR", "14:00", "Планерка", db_path=db_file)
    r3 = add_reminder(user_id, "task", "dateless", None, None, "Купить кофе", db_path=db_file)

    active_all = get_active_reminders(db_path=db_file)
    assert len(active_all) == 3

    active_user = get_active_reminders(user_id=user_id, db_path=db_file)
    assert len(active_user) == 3

    # Update last notified
    update_last_notified(r1, "2026-12-31_pre", db_path=db_file)
    rems = get_active_reminders(user_id=user_id, db_path=db_file)
    found_r1 = next(r for r in rems if r["id"] == r1)
    assert found_r1["last_notified_key"] == "2026-12-31_pre"

    # Soft delete
    assert mark_reminder_deleted(r2, db_path=db_file) is True
    assert mark_reminder_deleted(r2, db_path=db_file) is False

    active_after_delete = get_active_reminders(user_id=user_id, db_path=db_file)
    assert len(active_after_delete) == 2
    assert {r["id"] for r in active_after_delete} == {r1, r3}


def test_reminders_foreign_key_and_check_constraints(tmp_path):
    db_file = str(tmp_path / "reiko.db")
    init_db(db_file)

    # Invalid user_id (FK constraint)
    with pytest.raises(sqlite3.IntegrityError):
        add_reminder(99999, "meeting", "exact", "2026-12-31", "10:00", "Тест", db_path=db_file)

    user = upsert_user("Тест", "123", 77, "7777", db_path=db_file)

    # Invalid category (CHECK constraint)
    with pytest.raises(sqlite3.IntegrityError):
        add_reminder(user["id"], "invalid_cat", "exact", "2026-12-31", "10:00", "Тест", db_path=db_file)

    # Invalid schedule_type (CHECK constraint)
    with pytest.raises(sqlite3.IntegrityError):
        add_reminder(user["id"], "meeting", "invalid_sched", "2026-12-31", "10:00", "Тест", db_path=db_file)


def test_stats_crud(tmp_path):
    db_file = str(tmp_path / "reiko.db")
    init_db(db_file)
    user = upsert_user("Стат", "123", 88, "8888", db_path=db_file)
    user_id = user["id"]

    stats_initial = get_user_stats(user_id, db_path=db_file)
    assert stats_initial["summary_text"] == ""

    upsert_user_stats(user_id, "Сводка на сегодня: 2 задачи.", db_path=db_file)
    stats_updated = get_user_stats(user_id, db_path=db_file)
    assert stats_updated["summary_text"] == "Сводка на сегодня: 2 задачи."


def test_adduser_cli_success(tmp_path):
    db_file = str(tmp_path / "reiko.db")
    cmd = [
        sys.executable,
        ADDUSER_PATH,
        "Константин",
        "9,89211234567",
        "12345678",
        "--dtmf",
        "4321",
        "--db",
        db_file,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    assert result.returncode == 0
    assert "User successfully saved" in result.stdout
    assert "4321" in result.stdout

    # Verify in DB
    u = get_user_by_telegram_id(12345678, db_path=db_file)
    assert u is not None
    assert u["name"] == "Константин"
    assert u["dtmf_code"] == "4321"


def test_adduser_cli_invalid_dtmf(tmp_path):
    db_file = str(tmp_path / "reiko.db")
    # Invalid DTMF (3 digits)
    cmd1 = [
        sys.executable,
        ADDUSER_PATH,
        "Тест",
        "123",
        "1111",
        "--dtmf",
        "123",
        "--db",
        db_file,
    ]
    res1 = subprocess.run(cmd1, capture_output=True, text=True)
    assert res1.returncode != 0
    assert "Error" in res1.stderr

    # Invalid DTMF (letters)
    cmd2 = [
        sys.executable,
        ADDUSER_PATH,
        "Тест",
        "123",
        "1111",
        "--dtmf",
        "abcd",
        "--db",
        db_file,
    ]
    res2 = subprocess.run(cmd2, capture_output=True, text=True)
    assert res2.returncode != 0
    assert "Error" in res2.stderr


def test_adduser_cli_duplicate_dtmf(tmp_path):
    db_file = str(tmp_path / "reiko.db")
    # First user
    subprocess.run(
        [
            sys.executable,
            ADDUSER_PATH,
            "Юзер1",
            "111",
            "1001",
            "--dtmf",
            "9999",
            "--db",
            db_file,
        ],
        check=True,
    )

    # Second user with same DTMF
    res = subprocess.run(
        [
            sys.executable,
            ADDUSER_PATH,
            "Юзер2",
            "222",
            "1002",
            "--dtmf",
            "9999",
            "--db",
            db_file,
        ],
        capture_output=True,
        text=True,
    )
    assert res.returncode != 0
    assert "Database Integrity Error" in res.stderr
