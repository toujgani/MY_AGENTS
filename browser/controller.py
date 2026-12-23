"""Contrôleur Playwright persistant : lecture, scan auto, enregistreur, lot et PDF."""

from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

from config import BROWSER_PROFILE, DOWNLOADS_DIR, MAX_PAGE_CONTENT_CHARS
from browser.actions_registry import validate_action_payload
from playwright.sync_api import sync_playwright

ALLOWED_SCHEMES = {"http", "https", "file"}

_SCAN_DOM_SCRIPT = """
() => {
  function bestSelector(el, idx) {
    if (el.id) return "#" + CSS.escape(el.id);
    const name = el.getAttribute("name");
    if (name) return el.tagName.toLowerCase() + '[name="' + name.replace(/"/g, '\\"') + '"]';
    const aria = el.getAttribute("aria-label");
    if (aria) return el.tagName.toLowerCase() + '[aria-label="' + aria.replace(/"/g, '\\"') + '"]';
    const placeholder = el.getAttribute("placeholder");
    if (placeholder) return el.tagName.toLowerCase() + '[placeholder="' + placeholder.replace(/"/g, '\\"') + '"]';
    return el.tagName.toLowerCase() + ":nth-of-type(" + (idx + 1) + ")";
  }

  function findLabel(el) {
    if (el.id) {
      const lbl = document.querySelector('label[for="' + CSS.escape(el.id) + '"]');
      if (lbl && lbl.innerText.trim()) return lbl.innerText.trim();
    }
    const parentLabel = el.closest("label");
    if (parentLabel && parentLabel.innerText.trim()) return parentLabel.innerText.trim();
    return (
      el.getAttribute("aria-label") ||
      el.getAttribute("placeholder") ||
      el.getAttribute("name") ||
      el.id ||
      el.innerText?.trim() ||
      el.value ||
      el.tagName.toLowerCase()
    ).slice(0, 80);
  }

  const fields = [];
  const buttons = [];
  const els = Array.from(document.querySelectorAll("input, select, textarea, button"));
  els.forEach((el, idx) => {
    const style = window.getComputedStyle(el);
    if (style.display === "none" || style.visibility === "hidden" || el.disabled) return;
    const tag = el.tagName.toLowerCase();
    const type = (el.getAttribute("type") || "").toLowerCase();

    if (tag === "button" || (tag === "input" && (type === "submit" || type === "button"))) {
      buttons.push({
        selector: bestSelector(el, idx),
        label: (el.innerText || el.value || findLabel(el)).trim().slice(0, 80)
      });
      return;
    }

    if (tag === "input" && (type === "hidden" || type === "file" || type === "password")) {
      return;
    }

    let kind = "fill";
    let options = [];
    if (tag === "select") {
      kind = "select";
      options = Array.from(el.options).map(o => o.value || o.text).filter(Boolean).slice(0, 25);
    } else if (type === "checkbox") {
      kind = "checkbox";
    }

    fields.push({
      selector: bestSelector(el, idx),
      label: findLabel(el),
      kind: kind,
      placeholder: el.getAttribute("placeholder") || "",
      options: options
    });
  });

  return { fields: fields.slice(0, 40), buttons: buttons.slice(0, 25) };
}
"""

_RECORDER_START_SCRIPT = """
() => {
  window.__multiAgentRecorded = [];
  if (window.__multiAgentRecorderActive) return true;
  window.__multiAgentRecorderActive = true;

  function sel(el) {
    if (!el || !el.tagName) return "";
    if (el.id) return "#" + CSS.escape(el.id);
    const name = el.getAttribute("name");
    if (name) return el.tagName.toLowerCase() + '[name="' + name.replace(/"/g, '\\"') + '"]';
    const aria = el.getAttribute("aria-label");
    if (aria) return el.tagName.toLowerCase() + '[aria-label="' + aria.replace(/"/g, '\\"') + '"]';
    return "";
  }

  function lbl(el) {
    return (
      el.getAttribute("aria-label") ||
      el.getAttribute("placeholder") ||
      el.getAttribute("name") ||
      el.id ||
      (el.innerText || "").trim() ||
      el.tagName.toLowerCase()
    ).slice(0, 60);
  }

  document.addEventListener("change", (ev) => {
    const el = ev.target;
    const s = sel(el);
    if (!s) return;
    const tag = el.tagName.toLowerCase();
    const t = (el.getAttribute("type") || "").toLowerCase();
    if (t === "password") return;
    if (tag === "select") {
      window.__multiAgentRecorded.push({ type: "select", selector: s, label: lbl(el), value: el.value });
    } else if (t === "checkbox") {
      window.__multiAgentRecorded.push({ type: el.checked ? "check" : "uncheck", selector: s, label: lbl(el) });
    } else if (tag === "input" || tag === "textarea") {
      window.__multiAgentRecorded.push({ type: "fill", selector: s, label: lbl(el), value: el.value });
    }
  }, true);

  document.addEventListener("click", (ev) => {
    const btn = ev.target.closest("button, input[type='submit'], input[type='button'], a");
    if (!btn) return;
    const s = sel(btn);
    if (!s) return;
    window.__multiAgentRecorded.push({ type: "click", selector: s, label: lbl(btn) });
  }, true);

  return true;
}
"""

_EXTRACT_TABLES_SCRIPT = """
(selector) => {
  const table = document.querySelector(selector || "table");
  if (!table) return [];
  const headers = Array.from(table.querySelectorAll("thead th, tr:first-child th")).map(
    (th, i) => th.innerText.trim() || ("col_" + (i + 1))
  );
  const bodyRows = Array.from(table.querySelectorAll("tbody tr"));
  const rowsToRead = bodyRows.length ? bodyRows : Array.from(table.querySelectorAll("tr")).slice(1);
  return rowsToRead.map((tr) => {
    const cells = Array.from(tr.querySelectorAll("td")).map((td) => td.innerText.trim());
    const obj = {};
    cells.forEach((val, idx) => {
      const key = headers[idx] || ("col_" + (idx + 1));
      obj[key] = val;
    });
    return obj;
  }).filter((row) => Object.keys(row).length > 0);
}
"""


def normalize_target_url(url: str) -> str:
    """Valide et normalise une URL cible ou un chemin local."""
    cleaned = url.strip()
    if not cleaned:
        raise ValueError("L'adresse du site est vide.")

    candidate_path = Path(cleaned)
    if candidate_path.exists() and "://" not in cleaned:
        return candidate_path.resolve().as_uri()

    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in ALLOWED_SCHEMES:
        raise ValueError(
            f"Schéma URL non supporté ({parsed.scheme or 'aucun'}). "
            "Utilisez http://, https:// ou file://."
        )
    return cleaned


def _deduplicate_recorded_events(raw_events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Conserve la dernière valeur saisie pour un même champ consécutif."""
    cleaned: list[dict[str, Any]] = []
    for ev in raw_events:
        if (
            cleaned
            and ev.get("type") in {"fill", "select"}
            and cleaned[-1].get("type") == ev.get("type")
            and cleaned[-1].get("selector") == ev.get("selector")
        ):
            cleaned[-1] = ev
        else:
            cleaned.append(ev)
    return cleaned


class BrowserController:
    """Gère une session Chromium persistante pilotée par Playwright."""

    def __init__(
        self,
        user_data_dir: Optional[str] = None,
        headless: bool = False,
    ):
        self.user_data_dir = user_data_dir or BROWSER_PROFILE
        self.headless = headless
        self.playwright = None
        self.context = None
        self.page = None

    def is_connected(self) -> bool:
        """Indique si une page active est ouverte."""
        if not self.page:
            return False
        try:
            return not self.page.is_closed()
        except Exception:
            return False

    def open(self, url: str) -> str:
        """Ouvre le navigateur persistant et charge l'URL cible."""
        target = normalize_target_url(url)
        Path(self.user_data_dir).mkdir(parents=True, exist_ok=True)

        self.close()
        self.playwright = sync_playwright().start()
        self.context = self.playwright.chromium.launch_persistent_context(
            user_data_dir=self.user_data_dir,
            headless=self.headless,
            accept_downloads=True,
        )
        self.page = self.context.pages[0] if self.context.pages else self.context.new_page()
        self.page.goto(target, wait_until="domcontentloaded", timeout=60000)
        return self.page.title()

    def read_page(self, max_chars: int = MAX_PAGE_CONTENT_CHARS) -> dict[str, str]:
        """Lit le titre, l'URL et le texte visible de la page courante."""
        if not self.is_connected():
            raise RuntimeError("Navigateur non connecté")
        title = self.page.title()
        text = self.page.locator("body").inner_text(timeout=15000)
        return {
            "title": title,
            "url": self.page.url,
            "content": text[:max_chars],
        }

    def scan_page_forms(self) -> dict[str, Any]:
        """Détecte automatiquement les champs et boutons visibles de la page."""
        if not self.is_connected():
            raise RuntimeError("Navigateur non connecté")
        result = self.page.evaluate(_SCAN_DOM_SCRIPT)
        result["url"] = self.page.url
        result["title"] = self.page.title()
        return result

    def extract_table_rows(self, table_selector: str = "table") -> list[dict[str, str]]:
        """Extrait les lignes d'un tableau HTML visible sur la page."""
        if not self.is_connected():
            raise RuntimeError("Navigateur non connecté")
        return self.page.evaluate(_EXTRACT_TABLES_SCRIPT, table_selector)

    def start_recording(self) -> None:
        """Active l'enregistreur d'actions utilisateur sur la page courante."""
        if not self.is_connected():
            raise RuntimeError("Navigateur non connecté")
        self.page.evaluate(_RECORDER_START_SCRIPT)

    def stop_recording(self) -> list[dict[str, Any]]:
        """Récupère les gestes enregistrés par l'utilisateur."""
        if not self.is_connected():
            raise RuntimeError("Navigateur non connecté")
        raw = self.page.evaluate("() => window.__multiAgentRecorded || []")
        self.page.evaluate("() => { window.__multiAgentRecorded = []; }")
        return _deduplicate_recorded_events(raw if isinstance(raw, list) else [])

    def download_file_from_link(
        self,
        selector: str,
        dest_dir: Optional[Path] = None,
    ) -> Path:
        """Clique sur un lien/bouton et sauvegarde le fichier téléchargé."""
        if not self.is_connected():
            raise RuntimeError("Navigateur non connecté")
        target_dir = Path(dest_dir or DOWNLOADS_DIR)
        target_dir.mkdir(parents=True, exist_ok=True)
        with self.page.expect_download(timeout=30000) as download_info:
            self.page.locator(selector).first.click(timeout=10000)
        download = download_info.value
        dest_path = target_dir / download.suggested_filename
        download.save_as(str(dest_path))
        return dest_path

    def execute_controlled_action(
        self,
        action_def: dict[str, Any],
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        """Exécute uniquement une action pré-définie et validée sur la page courante."""
        if not self.is_connected():
            raise RuntimeError("Navigateur non connecté")

        current_url = self.page.url
        url_pattern = str(action_def.get("url_contains", "")).strip()
        if url_pattern and url_pattern.lower() not in current_url.lower():
            raise ValueError(
                f"URL courante incompatible ({current_url}) : attendu '{url_pattern}'."
            )

        is_valid, errors = validate_action_payload(action_def, payload)
        if not is_valid:
            raise ValueError(" ; ".join(errors))

        executed_steps: list[str] = []
        for step in action_def.get("steps", []):
            step_type = step["type"]

            if step_type == "goto":
                target = step.get("url") or str(payload[step["param"]])
                safe_url = normalize_target_url(target)
                self.page.goto(safe_url, wait_until="domcontentloaded", timeout=60000)
                executed_steps.append(f"goto({safe_url})")
                continue

            if step_type == "wait":
                if step.get("selector"):
                    self.page.locator(step["selector"]).first.wait_for(timeout=15000)
                    executed_steps.append(f"wait({step['selector']})")
                else:
                    ms = min(5000, max(100, int(step.get("ms", 500))))
                    self.page.wait_for_timeout(ms)
                    executed_steps.append(f"wait({ms}ms)")
                continue

            selector = step["selector"]
            locator = self.page.locator(selector).first

            if step_type == "fill":
                value = str(payload[step["param"]])
                locator.fill(value, timeout=10000)
                executed_steps.append(f"fill({selector})")
            elif step_type == "select":
                value = str(payload[step["param"]])
                locator.select_option(value, timeout=10000)
                executed_steps.append(f"select({selector})")
            elif step_type == "click":
                locator.click(timeout=10000)
                executed_steps.append(f"click({selector})")
            elif step_type == "check":
                locator.check(timeout=10000)
                executed_steps.append(f"check({selector})")
            elif step_type == "uncheck":
                locator.uncheck(timeout=10000)
                executed_steps.append(f"uncheck({selector})")
            elif step_type == "press":
                key = str(step.get("key", "Enter"))
                locator.press(key, timeout=10000)
                executed_steps.append(f"press({selector}, {key})")

        self.page.wait_for_timeout(250)
        feedback = ""
        notice = self.page.locator("#resultat-action")
        try:
            if notice.count() > 0:
                feedback = notice.first.inner_text(timeout=2000).strip()
        except Exception:
            feedback = ""

        return {
            "success": True,
            "url": self.page.url,
            "steps": executed_steps,
            "feedback": feedback or f"Action exécutée ({', '.join(executed_steps)}).",
        }

    def execute_batch_actions(
        self,
        action_def: dict[str, Any],
        payloads: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Exécute une action contrôlée en chaîne sur plusieurs lignes/dossiers."""
        results: list[dict[str, Any]] = []
        for idx, payload in enumerate(payloads, start=1):
            try:
                res = self.execute_controlled_action(action_def, payload)
                results.append({"index": idx, "success": True, "payload": payload, "feedback": res["feedback"]})
            except Exception as exc:
                results.append({"index": idx, "success": False, "payload": payload, "feedback": str(exc)})
        return results

    def take_screenshot(self, output_path: str) -> str:
        """Prend une capture d'écran de la page courante."""
        if not self.is_connected():
            raise RuntimeError("Navigateur non connecté")
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        self.page.screenshot(path=output_path, full_page=False)
        return output_path

    def close(self) -> None:
        """Ferme proprement le contexte Playwright."""
        if self.context:
            try:
                self.context.close()
            except Exception:
                pass
        if self.playwright:
            try:
                self.playwright.stop()
            except Exception:
                pass
        self.context = None
        self.playwright = None
        self.page = None
