"""Moteur de règles métier déterministes (exécution instantanée sans LLM)."""

import hashlib
import json
from pathlib import Path
import re
from typing import Any, Optional

from config import RULES_CONFIG


def compute_page_hash(text: str) -> str:
    """Calcule une empreinte SHA-256 pour détecter si la page a changé."""
    return hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()


def load_rules(config_path: Optional[str] = None) -> list[dict[str, Any]]:
    """Charge les règles métier depuis business_rules.json."""
    path = Path(config_path or RULES_CONFIG)
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    rules = data.get("rules", [])
    return rules if isinstance(rules, list) else []


def save_rules(rules: list[dict[str, Any]], config_path: Optional[str] = None) -> None:
    """Enregistre la liste des règles métier."""
    path = Path(config_path or RULES_CONFIG)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump({"rules": rules}, handle, ensure_ascii=False, indent=2)


def upsert_rule(rule_def: dict[str, Any], config_path: Optional[str] = None) -> None:
    """Ajoute ou met à jour une règle métier."""
    rules = [r for r in load_rules(config_path) if r.get("name") != rule_def.get("name")]
    rules.append(rule_def)
    save_rules(rules, config_path)


def delete_rule(rule_name: str, config_path: Optional[str] = None) -> None:
    """Supprime une règle métier par son nom."""
    rules = [r for r in load_rules(config_path) if r.get("name") != rule_name]
    save_rules(rules, config_path)


def evaluate_rules(
    page_text: str,
    rules: Optional[list[dict[str, Any]]] = None,
    config_path: Optional[str] = None,
) -> list[dict[str, Any]]:
    """Évalue instantanément les règles Python sur le texte d'une page."""
    active_rules = rules if rules is not None else load_rules(config_path)
    hits: list[dict[str, Any]] = []
    text = page_text or ""

    for rule in active_rules:
        if not rule.get("enabled", True):
            continue
        rtype = rule.get("rule_type", "contains")
        pattern = str(rule.get("pattern", ""))
        if not pattern:
            continue

        matched_snippets: list[str] = []
        triggered = False

        if rtype == "contains":
            if pattern.lower() in text.lower():
                triggered = True
                matched_snippets.append(pattern)
        elif rtype == "missing":
            if pattern.lower() not in text.lower():
                triggered = True
                matched_snippets.append(f"Absent : {pattern}")
        elif rtype == "regex":
            try:
                found = re.findall(pattern, text, flags=re.IGNORECASE)
                if found:
                    triggered = True
                    matched_snippets = [str(m).strip() for m in found[:5]]
            except re.error:
                continue

        if triggered:
            hits.append(
                {
                    "name": rule.get("name", "regle"),
                    "label": rule.get("label", rule.get("name", "Règle")),
                    "severity": rule.get("severity", "warning"),
                    "message": rule.get("message", ""),
                    "matches": matched_snippets,
                    "action_name": rule.get("action_name", ""),
                    "action_payload": rule.get("action_payload", {}),
                }
            )
    return hits
