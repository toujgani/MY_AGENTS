"""Importation Excel/CSV et préparation des saisies par lot."""

from io import BytesIO
from pathlib import Path
from typing import Any, Union

import pandas as pd

from browser.actions_registry import validate_action_payload


def load_tabular_file(source: Union[str, Path, Any], filename: str = "") -> list[dict[str, Any]]:
    """Charge un fichier CSV ou Excel (.xlsx/.xls) en liste de dictionnaires."""
    inferred_name = filename or (str(source) if isinstance(source, (str, Path)) else getattr(source, "name", ""))
    suffix = Path(inferred_name).suffix.lower()

    if isinstance(source, (str, Path)):
        path = Path(source)
        if suffix in {".xlsx", ".xls"}:
            df = pd.read_excel(path)
        else:
            df = pd.read_csv(path)
    else:
        raw = source.getvalue() if hasattr(source, "getvalue") else source.read()
        bio = BytesIO(raw)
        if suffix in {".xlsx", ".xls"}:
            df = pd.read_excel(bio)
        else:
            df = pd.read_csv(bio)

    df = df.fillna("")
    return [
        {str(k): str(v).strip() for k, v in row.items()}
        for row in df.to_dict(orient="records")
    ]


def build_batch_payloads(
    rows: list[dict[str, Any]],
    action_def: dict[str, Any],
    column_mapping: dict[str, str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Mappe les lignes Excel/CSV vers des payloads validés et signale les lignes invalides."""
    valid_items: list[dict[str, Any]] = []
    invalid_items: list[dict[str, Any]] = []

    for idx, row in enumerate(rows, start=1):
        payload: dict[str, Any] = {}
        for param_name, col_name in column_mapping.items():
            if col_name and col_name != "(Ignorer)":
                payload[param_name] = str(row.get(col_name, "")).strip()

        ok, errs = validate_action_payload(action_def, payload)
        if ok:
            valid_items.append({"row_index": idx, "payload": payload})
        else:
            invalid_items.append({"row_index": idx, "payload": payload, "errors": errs})

    return valid_items, invalid_items
