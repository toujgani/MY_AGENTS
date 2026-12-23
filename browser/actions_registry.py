"""Registre des actions Playwright autorisées et validation stricte des paramètres."""

import json
from pathlib import Path
import re
from typing import Any, Optional

from config import ACTIONS_CONFIG

ALLOWED_STEP_TYPES = {"fill", "select", "click", "check", "uncheck", "goto", "wait", "press"}


def load_actions(config_path: Optional[str] = None) -> list[dict[str, Any]]:
    """Charge la liste des actions autorisées depuis actions_config.json."""
    path = Path(config_path or ACTIONS_CONFIG)
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    actions = data.get("actions", [])
    return actions if isinstance(actions, list) else []


def save_actions(actions: list[dict[str, Any]], config_path: Optional[str] = None) -> None:
    """Enregistre la liste des actions autorisées."""
    path = Path(config_path or ACTIONS_CONFIG)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump({"actions": actions}, handle, ensure_ascii=False, indent=2)


def upsert_action(action_def: dict[str, Any], config_path: Optional[str] = None) -> None:
    """Ajoute ou met à jour une action autorisée par son nom."""
    actions = load_actions(config_path)
    name = action_def.get("name")
    updated = [a for a in actions if a.get("name") != name]
    updated.append(action_def)
    save_actions(updated, config_path)


def delete_action(action_name: str, config_path: Optional[str] = None) -> None:
    """Supprime une action par son nom."""
    actions = [a for a in load_actions(config_path) if a.get("name") != action_name]
    save_actions(actions, config_path)


def get_actions_for_url(url: str, config_path: Optional[str] = None) -> list[dict[str, Any]]:
    """Filtre les actions autorisées correspondant à l'URL courante."""
    actions = load_actions(config_path)
    matched: list[dict[str, Any]] = []
    for action in actions:
        pattern = str(action.get("url_contains", "")).strip()
        if not pattern or pattern.lower() in url.lower():
            matched.append(action)
    return matched


def find_action(action_name: str, config_path: Optional[str] = None) -> Optional[dict[str, Any]]:
    """Recherche une action autorisée par son nom unique."""
    for action in load_actions(config_path):
        if action.get("name") == action_name:
            return action
    return None


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", text.strip().lower()).strip("_")
    return slug or "champ"


def build_action_from_scan(
    name: str,
    label: str,
    url_contains: str,
    requires_confirmation: bool,
    selected_fields: list[dict[str, Any]],
    submit_selector: str = "",
    description: str = "",
) -> dict[str, Any]:
    """Construit automatiquement une action structurée à partir des champs détectés."""
    clean_name = _slugify(name)
    parameters: list[dict[str, Any]] = []
    steps: list[dict[str, Any]] = []

    for field in selected_fields:
        selector = str(field.get("selector", "")).strip()
        if not selector:
            continue
        param_name = _slugify(field.get("param_name") or field.get("label") or selector)
        field_kind = field.get("kind", "fill")

        if field_kind == "select":
            param_def: dict[str, Any] = {
                "name": param_name,
                "label": field.get("label") or param_name,
                "required": True,
            }
            options = [str(o) for o in field.get("options", []) if str(o).strip()]
            if options:
                param_def["allowed_values"] = options
                param_def["example"] = options[0]
            parameters.append(param_def)
            steps.append({"type": "select", "selector": selector, "param": param_name})
        elif field_kind == "checkbox":
            steps.append({"type": "check", "selector": selector})
        else:
            parameters.append(
                {
                    "name": param_name,
                    "label": field.get("label") or param_name,
                    "required": True,
                    "example": field.get("placeholder", ""),
                }
            )
            steps.append({"type": "fill", "selector": selector, "param": param_name})

    if submit_selector.strip():
        steps.append({"type": "click", "selector": submit_selector.strip()})

    return {
        "name": clean_name,
        "label": label.strip() or clean_name,
        "description": description.strip() or f"Action auto-configurée pour {url_contains or 'le site'}.",
        "url_contains": url_contains.strip(),
        "requires_confirmation": bool(requires_confirmation),
        "parameters": parameters,
        "steps": steps,
    }


def build_action_from_recording(
    name: str,
    label: str,
    url_contains: str,
    requires_confirmation: bool,
    recorded_events: list[dict[str, Any]],
) -> dict[str, Any]:
    """Convertit une séquence de clics/saisies enregistrés en action réutilisable."""
    clean_name = _slugify(name)
    parameters: list[dict[str, Any]] = []
    seen_params: set[str] = set()
    steps: list[dict[str, Any]] = []

    for event in recorded_events:
        etype = event.get("type")
        selector = str(event.get("selector", "")).strip()
        if not selector:
            continue

        if etype in {"fill", "select"}:
            base_param = _slugify(event.get("label") or selector)
            param_name = base_param
            counter = 2
            while param_name in seen_params:
                param_name = f"{base_param}_{counter}"
                counter += 1
            seen_params.add(param_name)

            parameters.append(
                {
                    "name": param_name,
                    "label": event.get("label") or param_name,
                    "required": True,
                    "example": str(event.get("value", "")),
                }
            )
            steps.append({"type": etype, "selector": selector, "param": param_name})
        elif etype in {"click", "check", "uncheck"}:
            steps.append({"type": etype, "selector": selector})

    return {
        "name": clean_name,
        "label": label.strip() or clean_name,
        "description": f"Scénario enregistré automatiquement ({len(steps)} étape(s)).",
        "url_contains": url_contains.strip(),
        "requires_confirmation": bool(requires_confirmation),
        "parameters": parameters,
        "steps": steps,
    }


def validate_action_payload(
    action_def: dict[str, Any],
    payload: dict[str, Any],
) -> tuple[bool, list[str]]:
    """Valide les valeurs fournies contre le schéma de l'action et ses étapes."""
    errors: list[str] = []
    if not isinstance(payload, dict):
        return False, ["Le payload doit être un dictionnaire."]

    for step in action_def.get("steps", []):
        step_type = step.get("type")
        if step_type not in ALLOWED_STEP_TYPES:
            errors.append(f"Type d'étape non autorisé : {step_type}")
        if step_type == "goto":
            if not step.get("url") and not step.get("param"):
                errors.append("URL ou paramètre manquant dans l'étape goto.")
        elif step_type == "wait":
            if not step.get("selector") and not step.get("ms"):
                errors.append("Sélecteur ou durée ms manquant dans l'étape wait.")
        elif not step.get("selector"):
            errors.append("Sélecteur CSS manquant dans une étape.")

    for param in action_def.get("parameters", []):
        name = param.get("name")
        if not name:
            continue
        value = payload.get(name)
        if param.get("required") and (value is None or str(value).strip() == ""):
            errors.append(f"Paramètre obligatoire manquant : {name}")
            continue
        allowed = param.get("allowed_values")
        if allowed and value is not None and str(value) not in allowed:
            errors.append(
                f"Valeur '{value}' non autorisée pour '{name}' (autorisées : {', '.join(allowed)})."
            )

    return len(errors) == 0, errors
