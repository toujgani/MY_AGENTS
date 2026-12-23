"""Tests du planificateur de tâches programmées et de l'exécution automatique."""

from unittest.mock import MagicMock, patch

from config import DEMO_SITE_PATH
from database import (
    get_pending_actions,
    get_scheduled_jobs,
    get_tasks,
    initialize_database,
    save_scheduled_job,
)
from scheduler.runner import MissionScheduler, run_single_scheduled_job


def _fake_ollama_post(url, json, timeout):
    sys_prompt = json["messages"][0]["content"]
    resp = MagicMock()
    resp.raise_for_status.return_value = None
    if "Tu es Operator." in sys_prompt:
        content = (
            '```json\n{"proposed_actions": [{"action_name": "mettre_a_jour_dossier_demo", '
            '"reason": "DOSSIER-001 complet", "payload": {"reference": "DOSSIER-001", '
            '"statut": "Vérifié", "commentaire": "Validé par audit"}}]}\n```'
        )
    else:
        content = "Analyse OK"
    resp.json.return_value = {"message": {"content": content}}
    return resp


def test_run_single_scheduled_job_queues_when_confirmation_required(tmp_path):
    db_file = str(tmp_path / "sched.db")
    initialize_database(db_file)
    job_id = save_scheduled_job(
        name="Audit démo",
        site_url=DEMO_SITE_PATH.resolve().as_uri(),
        task_prompt="Analyser les dossiers et proposer la mise à jour.",
        interval_minutes=15,
        auto_execute=True,
        mode="smart",
        db_path=db_file,
    )
    job = get_scheduled_jobs(db_path=db_file)[0]
    assert job["id"] == job_id

    with patch("agents.agents.requests.post", side_effect=_fake_ollama_post):
        outcome = run_single_scheduled_job(job, db_path=db_file, headless=True)

    assert outcome["ok"] is True
    assert len(get_tasks(db_path=db_file)) == 4
    pending = get_pending_actions(status_filter="pending", db_path=db_file)
    assert len(pending) == 1
    assert pending[0]["payload"]["reference"] == "DOSSIER-001"


def test_run_single_scheduled_job_auto_executes_unconfirmed_action(tmp_path):
    db_file = str(tmp_path / "sched_auto.db")
    initialize_database(db_file)
    save_scheduled_job(
        name="Audit auto",
        site_url=DEMO_SITE_PATH.resolve().as_uri(),
        task_prompt="Mettre à jour DOSSIER-001",
        interval_minutes=15,
        auto_execute=True,
        mode="fast",
        db_path=db_file,
    )
    job = get_scheduled_jobs(db_path=db_file)[0]

    auto_action = {
        "name": "mettre_a_jour_dossier_demo",
        "label": "Auto Demo",
        "url_contains": "demo_site.html",
        "requires_confirmation": False,
        "parameters": [
            {"name": "reference", "required": True},
            {"name": "statut", "required": True, "allowed_values": ["Vérifié"]},
            {"name": "commentaire", "required": True},
        ],
        "steps": [
            {"type": "fill", "selector": "#reference", "param": "reference"},
            {"type": "select", "selector": "#statut", "param": "statut"},
            {"type": "fill", "selector": "#commentaire", "param": "commentaire"},
            {"type": "click", "selector": "#btn-enregistrer"},
        ],
    }

    with (
        patch("agents.agents.requests.post", side_effect=_fake_ollama_post),
        patch("scheduler.runner.find_action", return_value=auto_action),
    ):
        outcome = run_single_scheduled_job(job, db_path=db_file, headless=True)

    assert outcome["ok"] is True
    assert "1 auto" in outcome["message"]
    executed = get_pending_actions(status_filter="executed", db_path=db_file)
    assert len(executed) == 1
    assert "DOSSIER-001" in executed[0]["execution_result"]


def test_mission_scheduler_sync_and_shutdown(tmp_path):
    db_file = str(tmp_path / "sched_sync.db")
    initialize_database(db_file)
    save_scheduled_job("Job 1", "https://example.com", "Lire", 10, enabled=True, db_path=db_file)
    save_scheduled_job("Job 2", "https://example.com", "Lire", 20, enabled=False, db_path=db_file)

    scheduler = MissionScheduler(db_path=db_file)
    scheduler.start()
    try:
        active_jobs = scheduler.scheduler.get_jobs()
        assert len(active_jobs) == 1
    finally:
        scheduler.shutdown()
