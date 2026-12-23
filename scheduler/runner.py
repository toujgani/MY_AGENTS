"""Planificateur de missions récurrentes, règles instantanées et bilans quotidiens."""

import threading
from typing import Any, Optional

from apscheduler.schedulers.background import BackgroundScheduler

from agents.agents import run_mission_pipeline
from automation.daily_report import build_daily_summary, export_daily_report, format_daily_markdown
from automation.notifier import send_alert
from automation.rules_engine import evaluate_rules
from browser.actions_registry import find_action, get_actions_for_url
from browser.controller import BrowserController
from config import BROWSER_PROFILE, DATA_DIR
from database import (
    create_pending_action,
    get_scheduled_jobs,
    save_task,
    update_scheduled_job_run,
)

SCHEDULER_PROFILE = str(DATA_DIR / "scheduler_browser_profile")
_RUN_LOCK = threading.Lock()


def _open_available_profile(site_url: str, headless: bool) -> BrowserController:
    """Utilise le profil principal s'il est libre, sinon bascule sur le profil isolé."""
    for profile in (BROWSER_PROFILE, SCHEDULER_PROFILE):
        controller = BrowserController(user_data_dir=profile, headless=headless)
        try:
            controller.open(site_url)
            return controller
        except Exception:
            controller.close()
    raise RuntimeError("Impossible d'ouvrir le navigateur (profils verrouillés ou URL inaccessible).")


def run_daily_report_job(
    job: dict[str, Any],
    db_path: Optional[str] = None,
) -> dict[str, Any]:
    """Génère, exporte et envoie le bilan automatique de fin de journée."""
    job_id = int(job["id"])
    try:
        summary = build_daily_summary(db_path=db_path)
        report_path = export_daily_report(summary)
        markdown = format_daily_markdown(summary)
        send_alert(
            title=f"Bilan journalier ({summary['date']})",
            message=markdown[:1200],
            level="info",
            channel_override="daily_report",
            db_path=db_path,
        )
        msg = f"Bilan généré : {report_path.name}"
        update_scheduled_job_run(job_id, msg, db_path=db_path)
        return {"ok": True, "message": msg, "report_path": str(report_path)}
    except Exception as exc:
        err = f"Erreur bilan : {exc}"
        update_scheduled_job_run(job_id, err, db_path=db_path)
        return {"ok": False, "message": err}


def run_single_scheduled_job(
    job: dict[str, Any],
    db_path: Optional[str] = None,
    headless: bool = True,
    model: Optional[str] = None,
) -> dict[str, Any]:
    """Exécute une tâche programmée (mission web ou bilan quotidien)."""
    if job.get("job_type") == "daily_report":
        return run_daily_report_job(job, db_path=db_path)

    job_id = int(job["id"])
    site_url = str(job["site_url"])
    task_prompt = str(job["task_prompt"])
    auto_execute_job = bool(job.get("auto_execute", 1))
    mode = str(job.get("mode", "smart"))

    if not _RUN_LOCK.acquire(blocking=False):
        return {"ok": False, "message": "Une exécution programmée est déjà en cours."}

    controller: Optional[BrowserController] = None
    try:
        controller = _open_available_profile(site_url, headless=headless)
        page_data = controller.read_page()

        # 1. Évaluation instantanée des règles métier Python
        rule_hits = evaluate_rules(page_data["content"])
        for hit in rule_hits:
            if hit["severity"] == "critical":
                send_alert(
                    title=f"Alerte règle : {hit['label']}",
                    message=f"{hit['message']} ({', '.join(hit['matches'])})",
                    level="critical",
                    channel_override="rules_engine",
                    db_path=db_path,
                )

        allowed_actions = get_actions_for_url(page_data["url"])
        result = run_mission_pipeline(
            task=task_prompt,
            page_data=page_data,
            allowed_actions=allowed_actions,
            parallel=False,
            mode=mode,
            model=model,
        )
        mission_id = result["mission_id"]

        save_task("Researcher", task_prompt, result["research"], "Terminé (Planifié)", mission_id, db_path)
        save_task("Validator", task_prompt, result["validation"], "Terminé (Planifié)", mission_id, db_path)
        save_task("Operator", task_prompt, result["operator"], "Terminé (Planifié)", mission_id, db_path)
        save_task("Supervisor", task_prompt, result["report"], "Terminé (Planifié)", mission_id, db_path)

        queued = 0
        auto_executed = 0
        for proposal in result.get("proposed_actions", []):
            action_name = proposal["action_name"]
            action_def = find_action(action_name)
            requires_confirm = bool(action_def.get("requires_confirmation", True)) if action_def else True

            if auto_execute_job and action_def and not requires_confirm:
                try:
                    exec_res = controller.execute_controlled_action(action_def, proposal["payload"])
                    create_pending_action(
                        action_name=action_name,
                        target_url=page_data["url"],
                        payload=proposal["payload"],
                        reason=proposal.get("reason", ""),
                        mission_id=mission_id,
                        status="executed",
                        execution_result=exec_res["feedback"],
                        db_path=db_path,
                    )
                    auto_executed += 1
                except Exception as exc:
                    create_pending_action(
                        action_name=action_name,
                        target_url=page_data["url"],
                        payload=proposal["payload"],
                        reason=proposal.get("reason", ""),
                        mission_id=mission_id,
                        status="failed",
                        execution_result=str(exc),
                        db_path=db_path,
                    )
            else:
                create_pending_action(
                    action_name=action_name,
                    target_url=page_data["url"],
                    payload=proposal["payload"],
                    reason=proposal.get("reason", ""),
                    mission_id=mission_id,
                    status="pending",
                    db_path=db_path,
                )
                queued += 1

        status_msg = (
            f"Succès (mission {mission_id} : {auto_executed} auto, {queued} en attente, {len(rule_hits)} règle(s))"
        )
        update_scheduled_job_run(job_id, status_msg, db_path=db_path)
        return {"ok": True, "message": status_msg, "mission_id": mission_id}
    except Exception as exc:
        err_msg = f"Erreur : {exc}"
        update_scheduled_job_run(job_id, err_msg, db_path=db_path)
        send_alert(
            title=f"Échec tâche #{job_id}",
            message=err_msg,
            level="warning",
            channel_override="scheduler",
            db_path=db_path,
        )
        return {"ok": False, "message": err_msg}
    finally:
        if controller is not None:
            controller.close()
        _RUN_LOCK.release()


class MissionScheduler:
    """Orchestre les jobs récurrents et bilans quotidiens stockés dans SQLite."""

    def __init__(self, db_path: Optional[str] = None):
        self.db_path = db_path
        self.scheduler = BackgroundScheduler(daemon=True)
        self._started = False

    def start(self) -> None:
        """Démarre le scheduler et synchronise les jobs actifs."""
        if not self._started:
            self.scheduler.start()
            self._started = True
        self.sync_jobs()

    def sync_jobs(self) -> None:
        """Synchronise les jobs APScheduler avec la table scheduled_jobs."""
        if not self._started:
            return
        self.scheduler.remove_all_jobs()
        for job in get_scheduled_jobs(only_enabled=True, db_path=self.db_path):
            job_id = int(job["id"])
            if job.get("job_type") == "daily_report" and job.get("daily_time"):
                try:
                    hour_str, min_str = str(job["daily_time"]).split(":")
                    self.scheduler.add_job(
                        run_daily_report_job,
                        trigger="cron",
                        hour=int(hour_str),
                        minute=int(min_str),
                        id=f"daily_report_{job_id}",
                        args=[job, self.db_path],
                        replace_existing=True,
                        max_instances=1,
                    )
                    continue
                except ValueError:
                    pass

            interval = max(1, int(job["interval_minutes"]))
            self.scheduler.add_job(
                run_single_scheduled_job,
                trigger="interval",
                minutes=interval,
                id=f"mission_job_{job_id}",
                args=[job, self.db_path, True],
                replace_existing=True,
                max_instances=1,
            )

    def shutdown(self) -> None:
        """Arrête proprement le scheduler."""
        if self._started:
            self.scheduler.shutdown(wait=False)
            self._started = False
