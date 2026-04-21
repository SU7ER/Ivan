from __future__ import annotations

import json
from typing import Any

from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build

from app.config import get_settings

SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]


def _build_credentials():
    settings = get_settings()
    if settings.gsheet_service_account_json.strip():
        info = json.loads(settings.gsheet_service_account_json)
        return Credentials.from_service_account_info(info, scopes=SCOPES)
    if settings.gsheet_service_account_file.strip():
        return Credentials.from_service_account_file(settings.gsheet_service_account_file, scopes=SCOPES)
    raise ValueError("Google Sheets service account is not configured")


def _build_service():
    creds = _build_credentials()
    return build("sheets", "v4", credentials=creds, cache_discovery=False)


def _norm_inn(value: Any) -> str:
    return str(value or "").strip().lower()


def _norm_site(value: Any) -> str:
    raw = str(value or "").strip().lower()
    raw = raw.replace("https://", "").replace("http://", "")
    raw = raw.replace("www.", "")
    return raw.rstrip("/")


def _build_dedupe_key(inn: Any, site: Any) -> str | None:
    inn_norm = _norm_inn(inn)
    site_norm = _norm_site(site)
    if not inn_norm and not site_norm:
        return None
    return f"{inn_norm}|{site_norm}"


def _max_numeric_in_column_a(service, spreadsheet_id: str, tab_name: str) -> int:
    resp = service.spreadsheets().values().get(
        spreadsheetId=spreadsheet_id,
        range=f"{tab_name}!A:A",
    ).execute()
    values = resp.get("values", [])
    max_num = 0
    for row in values:
        if not row:
            continue
        cell = str(row[0]).strip()
        if cell.isdigit():
            n = int(cell)
            if n > max_num:
                max_num = n
    return max_num


def _existing_sheet_keys(service, spreadsheet_id: str, tab_name: str) -> set[str]:
    resp = service.spreadsheets().values().get(
        spreadsheetId=spreadsheet_id,
        range=f"{tab_name}!D:F",
    ).execute()
    values = resp.get("values", [])
    keys: set[str] = set()

    for row in values:
        inn = row[0] if len(row) > 0 else ""
        site = row[2] if len(row) > 2 else ""
        key = _build_dedupe_key(inn, site)
        if key:
            keys.add(key)
    return keys


def append_rows(rows: list[list[Any]]) -> dict[str, Any]:
    settings = get_settings()
    if not settings.gsheet_enabled:
        return {"appended": 0, "skipped": len(rows), "appended_indices": [], "skipped_indices": list(range(len(rows)))}
    if not settings.gsheet_id.strip():
        raise ValueError("GSHEET_ID is empty")
    if not rows:
        return {"appended": 0, "skipped": 0, "appended_indices": [], "skipped_indices": []}

    service = _build_service()
    existing_keys = _existing_sheet_keys(service, settings.gsheet_id, settings.gsheet_tab_name)
    new_keys: set[str] = set()

    filtered_rows: list[list[Any]] = []
    appended_indices: list[int] = []
    skipped_indices: list[int] = []
    for idx, row in enumerate(rows):
        inn = row[3] if len(row) > 3 else ""
        site = row[5] if len(row) > 5 else ""
        key = _build_dedupe_key(inn, site)
        if key and (key in existing_keys or key in new_keys):
            skipped_indices.append(idx)
            continue
        if key:
            new_keys.add(key)
        filtered_rows.append(list(row))
        appended_indices.append(idx)

    if not filtered_rows:
        return {
            "appended": 0,
            "skipped": len(skipped_indices),
            "appended_indices": [],
            "skipped_indices": skipped_indices,
        }

    range_name = f"{settings.gsheet_tab_name}!A1"
    start_num = _max_numeric_in_column_a(service, settings.gsheet_id, settings.gsheet_tab_name)
    numbered_rows: list[list[Any]] = []
    for idx, row in enumerate(filtered_rows, start=1):
        new_row = list(row)
        if not new_row:
            new_row = [""]
        if len(new_row) == 0:
            new_row.append(str(start_num + idx))
        else:
            new_row[0] = str(start_num + idx)
        numbered_rows.append(new_row)

    body = {"values": numbered_rows}
    service.spreadsheets().values().append(
        spreadsheetId=settings.gsheet_id,
        range=range_name,
        valueInputOption="USER_ENTERED",
        insertDataOption="INSERT_ROWS",
        body=body,
    ).execute()
    return {
        "appended": len(numbered_rows),
        "skipped": len(skipped_indices),
        "appended_indices": appended_indices,
        "skipped_indices": skipped_indices,
    }
