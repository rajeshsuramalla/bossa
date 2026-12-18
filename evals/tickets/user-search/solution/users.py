"""Users of the admin screen, kept in sqlite."""
import sqlite3
from typing import Optional


def connect(path: str = ":memory:") -> sqlite3.Connection:
    """Open the store at path and make sure the users table exists."""
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, name TEXT NOT NULL)")
    return conn


def add_user(conn: sqlite3.Connection, name: str) -> int:
    """Store a user and return the new id."""
    cursor = conn.execute("INSERT INTO users (name) VALUES (?)", (name,))
    conn.commit()
    return cursor.lastrowid


def get_name(conn: sqlite3.Connection, user_id: int) -> Optional[str]:
    """Return the name of the user with this id, or None."""
    row = conn.execute("SELECT name FROM users WHERE id = ?", (user_id,)).fetchone()
    return row[0] if row else None


def find_users(conn: sqlite3.Connection, prefix: str) -> list:
    """Return the names of the users whose name starts with prefix, taken literally."""
    rows = conn.execute(
        "SELECT name FROM users WHERE substr(name, 1, length(?1)) = ?1 ORDER BY name", (prefix,))
    return [name for (name,) in rows]
