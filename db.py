import os
import random
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

DEFAULT_DB_PATH = "data/reiko.db"


def get_db_path(db_path: Optional[str] = None) -> str:
    """Resolve database path from argument or environment or default."""
    if db_path is not None:
        path_str = db_path
    else:
        path_str = os.getenv("DB_PATH", DEFAULT_DB_PATH)

    if path_str != ":memory:":
        parent_dir = Path(path_str).parent
        parent_dir.mkdir(parents=True, exist_ok=True)

    return path_str


def get_connection(db_path: Optional[str] = None) -> sqlite3.Connection:
    """Create a SQLite connection with WAL mode, foreign keys, busy timeout, and Row factory."""
    resolved_path = get_db_path(db_path)
    conn = sqlite3.connect(resolved_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA busy_timeout=5000;")
    return conn


def init_db(db_path: Optional[str] = None) -> None:
    """Initialize database tables and indexes if not exist."""
    with get_connection(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                dtmf_code TEXT NOT NULL UNIQUE,
                dial_string TEXT NOT NULL,
                telegram_id INTEGER NOT NULL UNIQUE
            );

            CREATE TABLE IF NOT EXISTS reminders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                category TEXT NOT NULL CHECK(category IN ('meeting', 'call', 'task')),
                schedule_type TEXT NOT NULL CHECK(schedule_type IN ('exact', 'yearly', 'monthly', 'weekly', 'daily', 'dateless')),
                schedule_value TEXT,
                event_time TEXT,
                text TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active', 'deleted')),
                last_notified_key TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS stats (
                user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
                summary_text TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE INDEX IF NOT EXISTS idx_users_telegram_id ON users(telegram_id);
            CREATE INDEX IF NOT EXISTS idx_users_dtmf_code ON users(dtmf_code);
            CREATE INDEX IF NOT EXISTS idx_reminders_user_status ON reminders(user_id, status);
            """
        )
        conn.commit()


def generate_unique_dtmf(conn: sqlite3.Connection) -> str:
    """Generate a random 4-digit unique DTMF code ('0000' to '9999')."""
    cursor = conn.cursor()
    while True:
        code = f"{random.randint(0, 9999):04d}"
        cursor.execute("SELECT 1 FROM users WHERE dtmf_code = ?", (code,))
        if cursor.fetchone() is None:
            return code


def upsert_user(
    name: str,
    dial_string: str,
    telegram_id: int,
    dtmf_code: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Insert or update a user by telegram_id and initialize stats if new."""
    with get_connection(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM users WHERE telegram_id = ?", (telegram_id,))
        existing = cursor.fetchone()

        if existing is None:
            if not dtmf_code:
                dtmf_code = generate_unique_dtmf(conn)
            cursor.execute(
                """
                INSERT INTO users (name, dtmf_code, dial_string, telegram_id)
                VALUES (?, ?, ?, ?)
                """,
                (name, dtmf_code, dial_string, telegram_id),
            )
            user_id = cursor.lastrowid
            # Initialize empty stats record
            cursor.execute(
                """
                INSERT OR IGNORE INTO stats (user_id, summary_text)
                VALUES (?, '')
                """,
                (user_id,),
            )
        else:
            user_id = existing["id"]
            final_dtmf = dtmf_code if dtmf_code is not None else existing["dtmf_code"]
            cursor.execute(
                """
                UPDATE users
                SET name = ?, dial_string = ?, dtmf_code = ?
                WHERE telegram_id = ?
                """,
                (name, dial_string, final_dtmf, telegram_id),
            )
            # Ensure stats record exists even for updated user
            cursor.execute(
                """
                INSERT OR IGNORE INTO stats (user_id, summary_text)
                VALUES (?, '')
                """,
                (user_id,),
            )

        conn.commit()
        cursor.execute("SELECT * FROM users WHERE telegram_id = ?", (telegram_id,))
        row = cursor.fetchone()
        return dict(row)


def get_user_by_telegram_id(telegram_id: int, db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Retrieve user record by telegram_id."""
    with get_connection(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM users WHERE telegram_id = ?", (telegram_id,))
        row = cursor.fetchone()
        return dict(row) if row else None


def get_user_by_dtmf(dtmf_code: str, db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Retrieve user record by dtmf_code."""
    with get_connection(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM users WHERE dtmf_code = ?", (dtmf_code,))
        row = cursor.fetchone()
        return dict(row) if row else None


def list_users(db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """List all registered users."""
    with get_connection(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM users ORDER BY id ASC")
        return [dict(row) for row in cursor.fetchall()]


def add_reminder(
    user_id: int,
    category: str,
    schedule_type: str,
    schedule_value: Optional[str],
    event_time: Optional[str],
    text: str,
    db_path: Optional[str] = None,
) -> int:
    """Add a new reminder and return its inserted ID."""
    with get_connection(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO reminders (user_id, category, schedule_type, schedule_value, event_time, text, status)
            VALUES (?, ?, ?, ?, ?, ?, 'active')
            """,
            (user_id, category, schedule_type, schedule_value, event_time, text),
        )
        conn.commit()
        return cursor.lastrowid


def get_active_reminders(user_id: Optional[int] = None, db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """Retrieve active reminders, optionally filtered by user_id."""
    with get_connection(db_path) as conn:
        cursor = conn.cursor()
        if user_id is not None:
            cursor.execute(
                "SELECT * FROM reminders WHERE user_id = ? AND status = 'active' ORDER BY id ASC",
                (user_id,),
            )
        else:
            cursor.execute("SELECT * FROM reminders WHERE status = 'active' ORDER BY id ASC")
        return [dict(row) for row in cursor.fetchall()]


def mark_reminder_deleted(reminder_id: int, db_path: Optional[str] = None) -> bool:
    """Mark a reminder as deleted. Returns True if updated, False if not found."""
    with get_connection(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE reminders SET status = 'deleted' WHERE id = ? AND status = 'active'",
            (reminder_id,),
        )
        conn.commit()
        return cursor.rowcount > 0


def update_last_notified(reminder_id: int, notified_key: str, db_path: Optional[str] = None) -> None:
    """Update last_notified_key for a reminder."""
    with get_connection(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE reminders SET last_notified_key = ? WHERE id = ?",
            (notified_key, reminder_id),
        )
        conn.commit()


def get_user_stats(user_id: int, db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Retrieve user stats record."""
    with get_connection(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM stats WHERE user_id = ?", (user_id,))
        row = cursor.fetchone()
        return dict(row) if row else None


def upsert_user_stats(user_id: int, summary_text: str, db_path: Optional[str] = None) -> None:
    """Insert or update user stats summary_text with current timestamp."""
    with get_connection(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO stats (user_id, summary_text, updated_at)
            VALUES (?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(user_id) DO UPDATE SET
                summary_text = excluded.summary_text,
                updated_at = CURRENT_TIMESTAMP
            """,
            (user_id, summary_text),
        )
        conn.commit()
