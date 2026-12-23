"""Couche de persistance SQLite pour missions, validations, alertes et planifications."""

import json
import sqlite3
from typing import Any, Optional

from config import DATABASE


def _connect(db_path: Optional[str] = None) -> sqlite3.Connection:
    connection = sqlite3.connect(db_path or DATABASE)
    connection.row_factory = sqlite3.Row
    return connection


def _ensure_column(connection: sqlite3.Connection, table: str, column: str, definition: str) -> None:
    cols = {row["name"] for row in connection.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in cols:
        connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def initialize_database(db_path: Optional[str] = None) -> None:
    """Crée les tables nécessaires si elles n'existent pas et applique les migrations."""
    with _connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                mission_id TEXT,
                agent TEXT NOT NULL,
                task TEXT NOT NULL,
                result TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS pending_actions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                mission_id TEXT,
                action_name TEXT NOT NULL,
                target_url TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                reason TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'pending',
                execution_result TEXT DEFAULT '',
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS scheduled_jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                site_url TEXT NOT NULL,
                task_prompt TEXT NOT NULL,
                interval_minutes INTEGER NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1,
                auto_execute INTEGER NOT NULL DEFAULT 1,
                mode TEXT NOT NULL DEFAULT 'smart',
                job_type TEXT NOT NULL DEFAULT 'mission',
                daily_time TEXT DEFAULT '',
                last_run_at DATETIME,
                last_status TEXT DEFAULT 'Jamais exécutée',
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                message TEXT NOT NULL,
                level TEXT NOT NULL DEFAULT 'info',
                channel TEXT NOT NULL DEFAULT 'system',
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        _ensure_column(connection, "scheduled_jobs", "auto_execute", "INTEGER NOT NULL DEFAULT 1")
        _ensure_column(connection, "scheduled_jobs", "mode", "TEXT NOT NULL DEFAULT 'smart'")
        _ensure_column(connection, "scheduled_jobs", "job_type", "TEXT NOT NULL DEFAULT 'mission'")
        _ensure_column(connection, "scheduled_jobs", "daily_time", "TEXT DEFAULT ''")
        connection.commit()


def save_task(
    agent: str,
    task: str,
    result: str,
    status: str,
    mission_id: Optional[str] = None,
    db_path: Optional[str] = None,
) -> int:
    """Enregistre une exécution d'agent dans la table tasks."""
    with _connect(db_path) as connection:
        cursor = connection.execute(
            """
            INSERT INTO tasks (mission_id, agent, task, result, status)
            VALUES (?, ?, ?, ?, ?)
            """,
            (mission_id, agent, task, result, status),
        )
        connection.commit()
        return int(cursor.lastrowid)


def get_tasks(
    limit: int = 100,
    agent_filter: Optional[str] = None,
    db_path: Optional[str] = None,
) -> list[tuple[Any, ...]]:
    """Retourne l'historique des tâches sous forme de tuples."""
    query = "SELECT id, agent, task, result, status, created_at FROM tasks"
    params: list[Any] = []
    if agent_filter and agent_filter != "Tous":
        query += " WHERE agent = ?"
        params.append(agent_filter)
    query += " ORDER BY id DESC LIMIT ?"
    params.append(limit)

    with _connect(db_path) as connection:
        rows = connection.execute(query, params).fetchall()
        return [
            (
                row["id"],
                row["agent"],
                row["task"],
                row["result"],
                row["status"],
                row["created_at"],
            )
            for row in rows
        ]


def create_pending_action(
    action_name: str,
    target_url: str,
    payload: dict[str, Any],
    reason: str = "",
    mission_id: Optional[str] = None,
    status: str = "pending",
    execution_result: str = "",
    db_path: Optional[str] = None,
) -> int:
    """Ajoute une action contrôlée (en attente ou déjà exécutée)."""
    with _connect(db_path) as connection:
        cursor = connection.execute(
            """
            INSERT INTO pending_actions (
                mission_id, action_name, target_url, payload_json, reason, status, execution_result
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                mission_id,
                action_name,
                target_url,
                json.dumps(payload, ensure_ascii=False),
                reason,
                status,
                execution_result,
            ),
        )
        connection.commit()
        return int(cursor.lastrowid)


def get_pending_actions(
    status_filter: Optional[str] = None,
    limit: int = 50,
    db_path: Optional[str] = None,
) -> list[dict[str, Any]]:
    """Récupère les actions en attente ou traitées."""
    query = "SELECT * FROM pending_actions"
    params: list[Any] = []
    if status_filter and status_filter != "Toutes":
        query += " WHERE status = ?"
        params.append(status_filter)
    query += " ORDER BY id DESC LIMIT ?"
    params.append(limit)

    with _connect(db_path) as connection:
        rows = connection.execute(query, params).fetchall()
        results: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            try:
                item["payload"] = json.loads(item["payload_json"])
            except json.JSONDecodeError:
                item["payload"] = {}
            results.append(item)
        return results


def update_pending_action_status(
    action_id: int,
    status: str,
    execution_result: str = "",
    db_path: Optional[str] = None,
) -> None:
    """Met à jour le statut et le résultat d'une action en attente."""
    with _connect(db_path) as connection:
        connection.execute(
            """
            UPDATE pending_actions
            SET status = ?, execution_result = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (status, execution_result, action_id),
        )
        connection.commit()


def save_scheduled_job(
    name: str,
    site_url: str,
    task_prompt: str,
    interval_minutes: int,
    enabled: bool = True,
    auto_execute: bool = True,
    mode: str = "smart",
    job_type: str = "mission",
    daily_time: str = "",
    db_path: Optional[str] = None,
) -> int:
    """Crée une tâche programmée récurrente ou quotidienne."""
    with _connect(db_path) as connection:
        cursor = connection.execute(
            """
            INSERT INTO scheduled_jobs (
                name, site_url, task_prompt, interval_minutes, enabled,
                auto_execute, mode, job_type, daily_time
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                name,
                site_url,
                task_prompt,
                max(1, int(interval_minutes)),
                1 if enabled else 0,
                1 if auto_execute else 0,
                mode,
                job_type,
                daily_time.strip(),
            ),
        )
        connection.commit()
        return int(cursor.lastrowid)


def get_scheduled_jobs(
    only_enabled: bool = False,
    db_path: Optional[str] = None,
) -> list[dict[str, Any]]:
    """Liste les tâches programmées."""
    query = "SELECT * FROM scheduled_jobs"
    if only_enabled:
        query += " WHERE enabled = 1"
    query += " ORDER BY id DESC"
    with _connect(db_path) as connection:
        rows = connection.execute(query).fetchall()
        return [dict(row) for row in rows]


def toggle_scheduled_job(
    job_id: int,
    enabled: bool,
    db_path: Optional[str] = None,
) -> None:
    """Active ou désactive une tâche programmée."""
    with _connect(db_path) as connection:
        connection.execute(
            "UPDATE scheduled_jobs SET enabled = ? WHERE id = ?",
            (1 if enabled else 0, job_id),
        )
        connection.commit()


def update_scheduled_job_run(
    job_id: int,
    last_status: str,
    db_path: Optional[str] = None,
) -> None:
    """Enregistre la dernière exécution d'une tâche programmée."""
    with _connect(db_path) as connection:
        connection.execute(
            """
            UPDATE scheduled_jobs
            SET last_run_at = CURRENT_TIMESTAMP, last_status = ?
            WHERE id = ?
            """,
            (last_status, job_id),
        )
        connection.commit()


def delete_scheduled_job(job_id: int, db_path: Optional[str] = None) -> None:
    """Supprime une tâche programmée."""
    with _connect(db_path) as connection:
        connection.execute("DELETE FROM scheduled_jobs WHERE id = ?", (job_id,))
        connection.commit()


def save_notification(
    title: str,
    message: str,
    level: str = "info",
    channel: str = "system",
    db_path: Optional[str] = None,
) -> int:
    """Enregistre une alerte dans la table notifications."""
    with _connect(db_path) as connection:
        cursor = connection.execute(
            """
            INSERT INTO notifications (title, message, level, channel)
            VALUES (?, ?, ?, ?)
            """,
            (title, message, level, channel),
        )
        connection.commit()
        return int(cursor.lastrowid)


def get_notifications(
    limit: int = 50,
    db_path: Optional[str] = None,
) -> list[dict[str, Any]]:
    """Retourne les dernières alertes enregistrées."""
    with _connect(db_path) as connection:
        rows = connection.execute(
            "SELECT * FROM notifications ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]


def get_daily_stats(
    day_iso: str,
    db_path: Optional[str] = None,
) -> dict[str, Any]:
    """Calcule les statistiques journalières pour le bilan de fin de journée."""
    with _connect(db_path) as connection:
        tasks_count = connection.execute(
            "SELECT COUNT(*) FROM tasks WHERE date(created_at) = ?",
            (day_iso,),
        ).fetchone()[0]

        action_rows = connection.execute(
            """
            SELECT status, COUNT(*) as cnt
            FROM pending_actions
            WHERE date(created_at) = ?
            GROUP BY status
            """,
            (day_iso,),
        ).fetchall()
        actions_by_status = {row["status"]: int(row["cnt"]) for row in action_rows}

        notif_rows = connection.execute(
            """
            SELECT title, message, level, created_at
            FROM notifications
            WHERE date(created_at) = ?
            ORDER BY id DESC LIMIT 20
            """,
            (day_iso,),
        ).fetchall()
        notif_count = connection.execute(
            "SELECT COUNT(*) FROM notifications WHERE date(created_at) = ?",
            (day_iso,),
        ).fetchone()[0]

    return {
        "tasks_count": int(tasks_count),
        "actions_by_status": actions_by_status,
        "notifications_count": int(notif_count),
        "recent_notifications": [dict(r) for r in notif_rows],
    }
