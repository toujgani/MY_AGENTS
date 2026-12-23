"""Lecture de documents PDF et comparaison intelligente avec la page web."""

import base64
from io import BytesIO
from pathlib import Path
from typing import Any, Optional, Union

from pypdf import PdfReader
import requests

from agents.agents import format_page_context, validator
from config import OLLAMA_KEEP_ALIVE, OLLAMA_NUM_CTX, OLLAMA_TIMEOUT, OLLAMA_URL


def read_pdf_text(source: Union[str, Path, bytes, Any], max_chars: int = 8000) -> dict[str, Any]:
    """Extrait le texte d'un fichier PDF local ou téléversé."""
    if isinstance(source, (str, Path)):
        reader = PdfReader(str(source))
    elif isinstance(source, bytes):
        reader = PdfReader(BytesIO(source))
    else:
        raw = source.getvalue() if hasattr(source, "getvalue") else source.read()
        reader = PdfReader(BytesIO(raw))

    pages_text: list[str] = []
    for idx, page in enumerate(reader.pages, start=1):
        extracted = (page.extract_text() or "").strip()
        if extracted:
            pages_text.append(f"--- Page {idx} ---\n{extracted}")

    full_text = "\n\n".join(pages_text)
    return {
        "page_count": len(reader.pages),
        "text": full_text[:max_chars],
        "truncated": len(full_text) > max_chars,
    }


def inspect_image_with_ollama(
    image_bytes: bytes,
    prompt: str = "Extrais les informations clés visibles sur ce document (nom, référence, montant, RIB).",
    model: str = "qwen2.5vl:3b",
) -> str:
    """Analyse une image via un modèle vision Ollama local si installé."""
    encoded = base64.b64encode(image_bytes).decode("ascii")
    response = requests.post(
        OLLAMA_URL,
        json={
            "model": model,
            "messages": [
                {
                    "role": "user",
                    "content": f"{prompt}\nRéponds en français de manière structurée.",
                    "images": [encoded],
                }
            ],
            "stream": False,
            "keep_alive": OLLAMA_KEEP_ALIVE,
            "options": {"num_ctx": OLLAMA_NUM_CTX, "num_predict": 500},
        },
        timeout=OLLAMA_TIMEOUT,
    )
    response.raise_for_status()
    return response.json()["message"]["content"]


def compare_document_with_page(
    doc_text: str,
    page_data: dict[str, Any],
    model: Optional[str] = None,
    max_tokens: int = 550,
) -> str:
    """Compare un document (PDF/image) avec la page web active via Validator."""
    page_ctx = format_page_context(page_data, max_chars=4000)
    context = (
        f"{page_ctx}\n\n"
        "<DOCUMENT_EXTRAIT>\n"
        f"{doc_text[:4500]}\n"
        "</DOCUMENT_EXTRAIT>"
    )
    task = (
        "Compare les informations du document extrait avec les informations affichées sur la page web. "
        "Liste : 1) les correspondances confirmées, 2) les écarts ou incohérences (nom, référence, montant, RIB), "
        "3) si le dossier peut être validé ou doit être bloqué."
    )
    return validator.run(task, context, model=model, max_tokens=max_tokens)
