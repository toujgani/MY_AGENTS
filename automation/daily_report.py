"""Génération du bilan automatique de fin de journée."""

from datetime import date
from pathlib import Path
from typing import Any, Optional

from config import REPORTS_DIR
from database import get_daily_stats


def build_daily_summary(
    target_date: Optional[str] = None,
    db_path: Optional[str] = None,
) -> dict[str, Any]:
    """Agrège les indicateurs d'activité du jour depuis SQLite."""
    day_str = target_date or date.today().isoformat()
    stats = get_daily_stats(day_str, db_path=db_path)
    stats["date"] = day_str
    return stats


def format_daily_markdown(summary: dict[str, Any]) -> str:
    """Formate le bilan quotidien en Markdown lisible."""
    day_str = summary["date"]
    actions_by_status = summary.get("actions_by_status", {})
    lines = [
        f"# Bilan Journalier Multi-Agent AI — {day_str}",
        "",
        f"- **Missions / Étapes agents exécutées** : {summary.get('tasks_count', 0)}",
        f"- **Actions exécutées automatiquement / approuvées** : {actions_by_status.get('executed', 0)}",
        f"- **Actions en attente de validation** : {actions_by_status.get('pending', 0)}",
        f"- **Actions rejetées** : {actions_by_status.get('rejected', 0)}",
        f"- **Actions en échec** : {actions_by_status.get('failed', 0)}",
        f"- **Alertes / Règles déclenchées** : {summary.get('notifications_count', 0)}",
        "",
        "## Dernières alertes du jour",
    ]
    alerts = summary.get("recent_notifications", [])
    if alerts:
        for alert in alerts:
            lines.append(f"- [{alert['level'].upper()}] **{alert['title']}** : {alert['message']} ({alert['created_at']})")
    else:
        lines.append("- Aucune alerte enregistrée aujourd'hui.")

    return "\n".join(lines)


def export_daily_report(
    summary: dict[str, Any],
    output_dir: Optional[Path] = None,
) -> Path:
    """Sauvegarde le bilan quotidien en fichier Markdown dans data/reports."""
    target_dir = Path(output_dir or REPORTS_DIR)
    target_dir.mkdir(parents=True, exist_ok=True)
    report_path = target_dir / f"bilan_{summary['date']}.md"
    report_path.write_text(format_daily_markdown(summary), encoding="utf-8")
    return report_path
