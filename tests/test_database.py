"""Tests de la couche SQLite (tasks, pending_actions, scheduled_jobs)."""

from database import (
    create_pending_action,
    delete_scheduled_job,
    get_pending_actions,
    get_scheduled_jobs,
    get_tasks,
    initialize_database,
    save_scheduled_job,
    save_task,
    toggle_scheduled_job,
    update_pending_action_status,
    update_scheduled_job_run,
)


def test_tasks_crud_and_filter(tmp_path):
    db_file = str(tmp_path / "test.db")
    initialize_database(db_file)

    save_task("Researcher", "Analyser page", "OK recherche", "Terminé", "m1", db_file)
    save_task("Operator", "Préparer saisie", "OK op", "À approuver", "m1", db_file)

    all_rows = get_tasks(db_path=db_file)
    assert len(all_rows) == 2
    assert all_rows[0][1] == "Operator"
    assert all_rows[1][1] == "Researcher"

    filtered = get_tasks(agent_filter="Researcher", db_path=db_file)
    assert len(filtered) == 1
    assert filtered[0][3] == "OK recherche"


def test_pending_actions_lifecycle(tmp_path):
    db_file = str(tmp_path / "test.db")
    initialize_database(db_file)

    action_id = create_pending_action(
        action_name="mettre_a_jour_dossier_demo",
        target_url="file:///demo_site.html",
        payload={"reference": "DOSSIER-001", "statut": "Vérifié", "commentaire": "RAS"},
        reason="Dossier complet",
        mission_id="m2",
        db_path=db_file,
    )

    pending = get_pending_actions(status_filter="pending", db_path=db_file)
    assert len(pending) == 1
    assert pending[0]["id"] == action_id
    assert pending[0]["payload"]["reference"] == "DOSSIER-001"

    update_pending_action_status(action_id, "executed", "Dossier mis à jour", db_path=db_file)
    assert get_pending_actions(status_filter="pending", db_path=db_file) == []
    executed = get_pending_actions(status_filter="executed", db_path=db_file)
    assert len(executed) == 1
    assert executed[0]["execution_result"] == "Dossier mis à jour"


def test_scheduled_jobs_crud(tmp_path):
    db_file = str(tmp_path / "test.db")
    initialize_database(db_file)

    job_id = save_scheduled_job(
        name="Audit matin",
        site_url="https://example.com",
        task_prompt="Vérifier les dossiers",
        interval_minutes=30,
        db_path=db_file,
    )
    jobs = get_scheduled_jobs(db_path=db_file)
    assert len(jobs) == 1
    assert jobs[0]["enabled"] == 1

    toggle_scheduled_job(job_id, False, db_path=db_file)
    assert get_scheduled_jobs(only_enabled=True, db_path=db_file) == []

    update_scheduled_job_run(job_id, "Succès", db_path=db_file)
    all_jobs = get_scheduled_jobs(db_path=db_file)
    assert all_jobs[0]["last_status"] == "Succès"

    delete_scheduled_job(job_id, db_path=db_file)
    assert get_scheduled_jobs(db_path=db_file) == []
