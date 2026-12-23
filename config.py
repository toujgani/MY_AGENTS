"""Configuration centrale de la plateforme Multi-Agent AI."""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

PLAYWRIGHT_BROWSERS_DIR = BASE_DIR / ".playwright-browsers"
if PLAYWRIGHT_BROWSERS_DIR.exists():
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(PLAYWRIGHT_BROWSERS_DIR))

OLLAMA_URL = "http://localhost:11434/api/chat"
OLLAMA_TAGS_URL = "http://localhost:11434/api/tags"
OLLAMA_PULL_URL = "http://localhost:11434/api/pull"

MODEL = "qwen2.5:3b"
RECOMMENDED_MODELS = [
    "qwen2.5:1.5b",
    "qwen2.5:3b",
    "qwen2.5:7b",
]

OLLAMA_TIMEOUT = 180
OLLAMA_NUM_CTX = 4096
OLLAMA_KEEP_ALIVE = "15m"

PERFORMANCE_PROFILES = {
    "Rapide (1 agent — Analyse directe)": {
        "mode": "fast",
        "max_tokens": 350,
        "page_chars": 4000,
    },
    "Équilibré (Smart — Recherche + Action)": {
        "mode": "smart",
        "max_tokens": 450,
        "page_chars": 5500,
    },
    "Puissant (4 agents — Tâches complexes)": {
        "mode": "full",
        "max_tokens": 750,
        "page_chars": 8000,
    },
}

COMPANY_SITE = ""
DEMO_SITE_PATH = BASE_DIR / "demo" / "demo_site.html"

BROWSER_PROFILE = str(DATA_DIR / "browser_profile")
DATABASE = str(DATA_DIR / "agents.db")
ACTIONS_CONFIG = str(DATA_DIR / "actions_config.json")
RULES_CONFIG = str(DATA_DIR / "business_rules.json")
NOTIFICATIONS_CONFIG = str(DATA_DIR / "notifications_config.json")
DOWNLOADS_DIR = DATA_DIR / "downloads"
REPORTS_DIR = DATA_DIR / "reports"
DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)
REPORTS_DIR.mkdir(parents=True, exist_ok=True)

MAX_PAGE_CONTENT_CHARS = 5500
DEFAULT_PARALLEL_EXECUTION = False
