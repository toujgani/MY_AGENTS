"""Tests des fonctionnalités avancées : règles, Excel/CSV, PDF, alertes et bilan."""

from unittest.mock import MagicMock, patch

import pandas as pd
from pypdf import PdfWriter

from automation.batch_importer import build_batch_payloads, load_tabular_file
from automation.daily_report import build_daily_summary, export_daily_report, format_daily_markdown
from automation.document_reader import compare_document_with_page, read_pdf_text
from automation.notifier import send_alert
from automation.rules_engine import compute_page_hash, evaluate_rules
from browser.actions_registry import build_action_from_recording, load_actions
from database import create_pending_action, get_notifications, initialize_database, save_scheduled_job, save_task
from scheduler.runner import MissionScheduler, run_daily_report_job


def test_rules_engine_and_hash():
    h1 = compute_page_hash("DOSSIER-001")
    h2 = compute_page_hash("DOSSIER-002")
    assert h1 != h2

    hits = evaluate_rules("DOSSIER-003 : -1 200 DH | RIB Manquant")
    names = {h["name"] for h in hits}
    assert "montant_negatif" in names
    assert "piece_manquante" in names


def test_excel_and_csv_batch_importer(tmp_path):
    df = pd.DataFrame(
        [
            {"Ref": "DOSSIER-001", "Statut": "Vérifié", "Note": "OK"},
            {"Ref": "", "Statut": "Invalide", "Note": "KO"},
        ]
    )
    xlsx_path = tmp_path / "batch.xlsx"
    csv_path = tmp_path / "batch.csv"
    df.to_excel(xlsx_path, index=False)
    df.to_csv(csv_path, index=False)

    rows_xlsx = load_tabular_file(xlsx_path)
    rows_csv = load_tabular_file(csv_path)
    assert len(rows_xlsx) == 2
    assert len(rows_csv) == 2

    action = load_actions()[0]
    valid, invalid = build_batch_payloads(
        rows_xlsx,
        action,
        {"reference": "Ref", "statut": "Statut", "commentaire": "Note"},
    )
    assert len(valid) == 1
    assert valid[0]["payload"]["reference"] == "DOSSIER-001"
    assert len(invalid) == 1


def test_pdf_reader_and_document_comparison(tmp_path):
    pdf_path = tmp_path / "sample.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    with pdf_path.open("wb") as handle:
        writer.write(handle)

    pdf_info = read_pdf_text(pdf_path)
    assert pdf_info["page_count"] == 1

    mock_resp = MagicMock()
    mock_resp.raise_for_status.return_value = None
    mock_resp.json.return_value = {"message": {"content": "Correspondance validée."}}
    with patch("agents.agents.requests.post", return_value=mock_resp):
        report = compare_document_with_page(
            "Client Atlas SARL 45000 DH",
            {"title": "Portail", "url": "file:///demo.html", "content": "DOSSIER-001 Atlas SARL"},
        )
    assert "Correspondance" in report


def test_notifier_and_daily_report(tmp_path):
    db_file = str(tmp_path / "daily.db")
    initialize_database(db_file)

    save_task("Researcher", "Audit", "OK", "Terminé", "m1", db_file)
    create_pending_action(
        "mettre_a_jour_dossier_demo",
        "file:///demo.html",
        {"reference": "DOSSIER-001"},
        status="executed",
        execution_result="OK",
        db_path=db_file,
    )

    with patch("automation.notifier.requests.post") as mock_post:
        mock_post.return_value.raise_for_status.return_value = None
        res_alert = send_alert(
            "Test Alerte",
            "Anomalie critique",
            level="critical",
            config={"webhook_enabled": True, "webhook_url": "https://hooks.test/abc"},
            db_path=db_file,
        )
    assert "sqlite" in res_alert["delivered"]
    assert "webhook" in res_alert["delivered"]
    assert len(get_notifications(db_path=db_file)) == 1

    summary = build_daily_summary(db_path=db_file)
    assert summary["tasks_count"] == 1
    assert summary["actions_by_status"]["executed"] == 1
    md = format_daily_markdown(summary)
    assert "Bilan Journalier" in md

    exported = export_daily_report(summary, output_dir=tmp_path)
    assert exported.exists()

    job_id = save_scheduled_job(
        "Bilan 18h",
        "",
        "",
        1440,
        job_type="daily_report",
        daily_time="18:00",
        db_path=db_file,
    )
    sched = MissionScheduler(db_path=db_file)
    sched.start()
    try:
        assert len(sched.scheduler.get_jobs()) == 1
    finally:
        sched.shutdown()

    out = run_daily_report_job({"id": job_id}, db_path=db_file)
    assert out["ok"] is True


def test_build_action_from_recording():
    events = [
        {"type": "fill", "selector": "#reference", "label": "Référence", "value": "DOSSIER-001"},
        {"type": "select", "selector": "#statut", "label": "Statut", "value": "Vérifié"},
        {"type": "click", "selector": "#btn-enregistrer", "label": "Enregistrer"},
    ]
    built = build_action_from_recording(
        name="Macro Demo",
        label="Macro Demo",
        url_contains="demo_site.html",
        requires_confirmation=False,
        recorded_events=events,
    )
    assert built["name"] == "macro_demo"
    assert built["requires_confirmation"] is False
    assert len(built["parameters"]) == 2
    assert len(built["steps"]) == 3
