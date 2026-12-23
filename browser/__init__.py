"""Package de pilotage Playwright et registre d'actions contrôlées."""

from browser.actions_registry import (
    build_action_from_recording,
    build_action_from_scan,
    delete_action,
    find_action,
    get_actions_for_url,
    load_actions,
    save_actions,
    upsert_action,
    validate_action_payload,
)
from browser.controller import BrowserController

__all__ = [
    "BrowserController",
    "build_action_from_recording",
    "build_action_from_scan",
    "delete_action",
    "find_action",
    "get_actions_for_url",
    "load_actions",
    "save_actions",
    "upsert_action",
    "validate_action_payload",
]
