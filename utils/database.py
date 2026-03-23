import sqlite3
import json
import os
from datetime import datetime, date
from typing import Optional

DB_PATH = os.getenv("DB_PATH", "fixmyci.db")
DAILY_LIMIT = int(os.getenv("DAILY_LIMIT", "1000"))


def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_conn()
    c = conn.cursor()

    c.execute("""
        CREATE TABLE IF NOT EXISTS fix_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pipeline_id TEXT NOT NULL,
            project_id TEXT,
            platform TEXT DEFAULT 'gitlab',
            status TEXT,
            root_cause TEXT,
            category TEXT,
            pattern_name TEXT,
            fix_description TEXT,
            file_changes TEXT,
            mr_url TEXT,
            confidence REAL,
            explain_text TEXT,
            vulnerabilities TEXT,
            secrets_found TEXT,
            optimizer_suggestions TEXT,
            created_at TEXT DEFAULT (datetime('now')),
            resolved_at TEXT
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS known_fixes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pattern_name TEXT NOT NULL,
            root_cause TEXT,
            fix_description TEXT,
            file_changes TEXT,
            success_count INTEGER DEFAULT 1,
            last_used TEXT DEFAULT (datetime('now'))
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS usage_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            day TEXT NOT NULL,
            count INTEGER DEFAULT 0,
            UNIQUE(day)
        )
    """)

    conn.commit()
    conn.close()


# ── Deduplication ────────────────────────────────────────────────────────────

def is_pipeline_processed(pipeline_id: str) -> bool:
    """
    Check SQLite directly — survives server restarts.
    Returns True if this pipeline_id has already been processed.
    """
    conn = get_conn()
    c = conn.cursor()
    c.execute(
        "SELECT status FROM fix_history WHERE pipeline_id = ? AND status IN ('mr_created','analyzing','generating_fix','creating_mr','error') LIMIT 1",
        (pipeline_id,)
    )
    row = c.fetchone()
    conn.close()
    return row is not None


def mark_pipeline_seen(pipeline_id: str):
    """
    Insert a placeholder record immediately so concurrent webhook calls
    are blocked before the agent even starts.
    """
    conn = get_conn()
    c = conn.cursor()
    c.execute("""
        INSERT OR IGNORE INTO fix_history (pipeline_id, status, created_at)
        VALUES (?, 'analyzing', datetime('now'))
    """, (pipeline_id,))
    conn.commit()
    conn.close()


# ── Rate Limiting ─────────────────────────────────────────────────────────────

def get_today_usage() -> int:
    """Return how many fixes have been triggered today."""
    today = date.today().isoformat()
    conn = get_conn()
    c = conn.cursor()
    c.execute("SELECT count FROM usage_log WHERE day = ?", (today,))
    row = c.fetchone()
    conn.close()
    return row["count"] if row else 0


def increment_usage() -> int:
    """Increment today's usage counter. Returns new count."""
    today = date.today().isoformat()
    conn = get_conn()
    c = conn.cursor()
    c.execute("""
        INSERT INTO usage_log (day, count) VALUES (?, 1)
        ON CONFLICT(day) DO UPDATE SET count = count + 1
    """, (today,))
    conn.commit()
    c.execute("SELECT count FROM usage_log WHERE day = ?", (today,))
    count = c.fetchone()["count"]
    conn.close()
    return count


def check_rate_limit() -> dict:
    """
    Check if the daily limit has been reached.
    Returns { allowed: bool, used: int, limit: int, remaining: int }
    """
    used = get_today_usage()
    remaining = max(0, DAILY_LIMIT - used)
    return {
        "allowed": used < DAILY_LIMIT,
        "used": used,
        "limit": DAILY_LIMIT,
        "remaining": remaining,
    }
    
    
def is_project_recently_fixed(project_id: str, within_minutes: int = 10) -> bool:
    """Block fixing the same project more than once every N minutes."""
    conn = get_conn()
    c = conn.cursor()
    c.execute("""
        SELECT id FROM fix_history
        WHERE project_id = ?
        AND status IN ('mr_created', 'analyzing', 'generating_fix', 'creating_mr')
        AND created_at > datetime('now', ? )
        LIMIT 1
    """, (project_id, f'-{within_minutes} minutes'))
    row = c.fetchone()
    conn.close()
    return row is not None


# ── Fix History ───────────────────────────────────────────────────────────────

def save_fix(data: dict):
    conn = get_conn()
    c = conn.cursor()
    c.execute("""
        INSERT OR REPLACE INTO fix_history
        (pipeline_id, project_id, platform, status, root_cause, category,
         pattern_name, fix_description, file_changes, mr_url, confidence,
         explain_text, vulnerabilities, secrets_found, optimizer_suggestions, created_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
    """, (
        data.get("pipeline_id"),
        data.get("project_id"),
        data.get("platform", "gitlab"),
        data.get("status"),
        data.get("root_cause"),
        data.get("category"),
        data.get("pattern_name"),
        data.get("fix_description"),
        json.dumps(data.get("file_changes", [])),
        data.get("mr_url"),
        data.get("confidence"),
        data.get("explain_text"),
        json.dumps(data.get("vulnerabilities", [])),
        json.dumps(data.get("secrets_found", [])),
        json.dumps(data.get("optimizer_suggestions", [])),
        datetime.utcnow().isoformat(),
    ))
    conn.commit()
    conn.close()


def get_history(limit: int = 50) -> list[dict]:
    conn = get_conn()
    c = conn.cursor()
    c.execute("SELECT * FROM fix_history ORDER BY created_at DESC LIMIT ?", (limit,))
    rows = [dict(r) for r in c.fetchall()]
    conn.close()
    for r in rows:
        for field in ("file_changes", "vulnerabilities", "secrets_found", "optimizer_suggestions"):
            if r.get(field):
                try:
                    r[field] = json.loads(r[field])
                except Exception:
                    r[field] = []
    return rows


def get_stats() -> dict:
    conn = get_conn()
    c = conn.cursor()
    c.execute("SELECT COUNT(*) as total FROM fix_history")
    total = c.fetchone()["total"]
    c.execute("SELECT COUNT(*) as fixed FROM fix_history WHERE status='mr_created'")
    fixed = c.fetchone()["fixed"]
    c.execute("SELECT AVG(confidence) as avg_conf FROM fix_history WHERE confidence IS NOT NULL")
    avg_conf = c.fetchone()["avg_conf"] or 0
    c.execute("SELECT category, COUNT(*) as cnt FROM fix_history GROUP BY category ORDER BY cnt DESC LIMIT 5")
    top_categories = [dict(r) for r in c.fetchall()]
    conn.close()
    rate = check_rate_limit()
    hours_saved = fixed * 0.5
    return {
        "total": total,
        "fixed": fixed,
        "avg_confidence": round(avg_conf, 2),
        "hours_saved": round(hours_saved, 1),
        "top_categories": top_categories,
        "usage_today": rate["used"],
        "daily_limit": rate["limit"],
        "remaining_today": rate["remaining"],
    }


def find_similar_fix(pattern_name: str) -> Optional[dict]:
    if not pattern_name:
        return None
    conn = get_conn()
    c = conn.cursor()
    c.execute("""
        SELECT fix_description, file_changes, confidence
        FROM fix_history
        WHERE pattern_name = ? AND status = 'mr_created'
        ORDER BY created_at DESC LIMIT 1
    """, (pattern_name,))
    row = c.fetchone()
    conn.close()
    if row:
        result = dict(row)
        if result.get("file_changes"):
            try:
                result["file_changes"] = json.loads(result["file_changes"])
            except Exception:
                result["file_changes"] = []
        return result
    return None


init_db()
