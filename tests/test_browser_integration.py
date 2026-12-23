"""Tests d'intégration Playwright : lecture, scan, batch, tableau et enregistreur."""

import pytest

from browser.actions_registry import build_action_from_recording, build_action_from_scan, find_action
from browser.controller import BrowserController
from config import DEMO_SITE_PATH


def test_browser_read_scan_batch_table_and_recorder(tmp_path):
    profile_dir = str(tmp_path / "browser_profile")
    controller = BrowserController(user_data_dir=profile_dir, headless=True)
    try:
        title = controller.open(DEMO_SITE_PATH.resolve().as_uri())
        assert "Portail Entreprise" in title

        page = controller.read_page()
        assert "DOSSIER-001" in page["content"]

        # Extraction tableau HTML
        rows = controller.extract_table_rows("table")
        assert len(rows) == 4
        assert rows[0]["Référence"] == "DOSSIER-001"

        # Auto-scan formulaire
        scan = controller.scan_page_forms()
        selectors = [f["selector"] for f in scan["fields"]]
        assert "#reference" in selectors
        assert "#statut" in selectors

        built = build_action_from_scan(
            name="auto_scan_test",
            label="Test Scan",
            url_contains="demo_site.html",
            requires_confirmation=False,
            selected_fields=[
                {"selector": "#reference", "label": "Référence", "kind": "fill", "param_name": "reference"},
                {"selector": "#statut", "label": "Statut", "kind": "select", "param_name": "statut", "options": ["Vérifié"]},
                {"selector": "#commentaire", "label": "Commentaire", "kind": "fill", "param_name": "commentaire"},
            ],
            submit_selector="#btn-enregistrer",
        )
        assert len(built["steps"]) == 4

        # Exécution par lot (batch)
        action = find_action("mettre_a_jour_dossier_demo")
        assert action is not None
        batch_res = controller.execute_batch_actions(
            action,
            [
                {"reference": "DOSSIER-001", "statut": "Vérifié", "commentaire": "Lot 1 OK"},
                {"reference": "DOSSIER-004", "statut": "Validé", "commentaire": "Lot 2 OK"},
            ],
        )
        assert all(r["success"] for r in batch_res)

        # Macro recorder
        controller.start_recording()
        controller.page.locator("#reference").fill("DOSSIER-001")
        controller.page.locator("#reference").dispatch_event("change")
        controller.page.locator("#btn-enregistrer").click()
        recorded = controller.stop_recording()
        assert len(recorded) >= 2
        macro = build_action_from_recording("Rec Test", "Rec Test", "demo_site.html", False, recorded)
        assert len(macro["steps"]) >= 2

        with pytest.raises(ValueError):
            controller.execute_controlled_action(
                action,
                {"reference": "", "statut": "Vérifié", "commentaire": "Vide"},
            )
    finally:
        controller.close()
