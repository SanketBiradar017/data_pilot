"""Google OAuth 2.0 + Drive (browse) + Sheets (read) over plain HTTPS.

Scopes are READ-ONLY (spreadsheets.readonly, drive.metadata.readonly): DataPilot can list and read spreadsheets but can never change or delete them.
Every network call goes through `_client()` so tests can swap in a fake Google; nothing here talks to the database."""
from __future__ import annotations

import re
import secrets
from datetime import UTC, datetime, timedelta
from urllib.parse import quote, urlencode

import httpx
import jwt
import pandas as pd

from backend.app.config import settings
from backend.app.core.exceptions import AppError
from backend.app.services import appconfig

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
DRIVE_FILES = "https://www.googleapis.com/drive/v3/files"
SHEETS = "https://sheets.googleapis.com/v4/spreadsheets"
SCOPES = ["openid", "email", "https://www.googleapis.com/auth/spreadsheets.readonly", "https://www.googleapis.com/auth/drive.metadata.readonly"]
SHEET_ID = re.compile(r"^[A-Za-z0-9_-]{10,120}$")
STATE_PURPOSE = "google_oauth"


class GoogleError(AppError):
    status_code = 502


class GoogleAuthError(GoogleError):
    """The stored grant no longer works (revoked, expired, password changed): the user must connect again."""
    status_code = 401


def configured() -> bool:
    return bool(settings.google_client_id and settings.google_client_secret)


def redirect_uri() -> str:
    return settings.google_redirect_uri or f"{appconfig.get('platform')['public_url'].rstrip('/')}/api/v1/integrations/google/callback"


def _client() -> httpx.Client:
    return httpx.Client(timeout=20.0)


def _need_config() -> None:
    if not configured():
        raise GoogleError("Google Sheets is not set up on this server. An administrator must set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET.", 503)


# ---------------------------------------------------------------- OAuth
def make_state(user_id: int) -> str:
    """Signed, short-lived, single-purpose state: binds the browser round trip to the signed-in user (CSRF protection)."""
    return jwt.encode({"sub": str(user_id), "purpose": STATE_PURPOSE, "nonce": secrets.token_hex(8), "exp": datetime.now(UTC) + timedelta(minutes=10)}, settings.secret_key, algorithm="HS256")


def read_state(state: str) -> int | None:
    try:
        p = jwt.decode(state, settings.secret_key, algorithms=["HS256"])
        return int(p["sub"]) if p.get("purpose") == STATE_PURPOSE else None
    except (jwt.PyJWTError, KeyError, ValueError):
        return None


def auth_url(user_id: int) -> str:
    _need_config()
    q = {"client_id": settings.google_client_id, "redirect_uri": redirect_uri(), "response_type": "code", "scope": " ".join(SCOPES), "access_type": "offline",
         "prompt": "consent", "include_granted_scopes": "true", "state": make_state(user_id)}
    return f"{AUTH_URL}?{urlencode(q)}"


def _token_request(data: dict) -> dict:
    _need_config()
    try:
        with _client() as c:
            r = c.post(TOKEN_URL, data={**data, "client_id": settings.google_client_id, "client_secret": settings.google_client_secret})
    except httpx.HTTPError as e:
        raise GoogleError(f"Could not reach Google: {type(e).__name__}") from e
    body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    if r.status_code != 200:
        if body.get("error") == "invalid_grant":
            raise GoogleAuthError("Google no longer accepts this connection. Please connect your Google account again.")
        raise GoogleError(f"Google refused the request ({body.get('error', r.status_code)}).")
    return body


def exchange_code(code: str) -> dict:
    """-> {access_token, refresh_token, expires_at, scopes, email}"""
    tok = _token_request({"code": code, "grant_type": "authorization_code", "redirect_uri": redirect_uri()})
    email = ""
    try:
        with _client() as c:
            email = c.get(USERINFO_URL, headers={"Authorization": f"Bearer {tok['access_token']}"}).json().get("email", "")
    except (httpx.HTTPError, ValueError):
        pass
    if not email:
        raise GoogleError("Google did not share the account's email address.")
    return {"access_token": tok["access_token"], "refresh_token": tok.get("refresh_token", ""), "expires_at": datetime.now(UTC) + timedelta(seconds=int(tok.get("expires_in", 3600))),
            "scopes": tok.get("scope", ""), "email": email.lower()}


def refresh_access(refresh_token: str) -> tuple[str, datetime]:
    tok = _token_request({"refresh_token": refresh_token, "grant_type": "refresh_token"})
    return tok["access_token"], datetime.now(UTC) + timedelta(seconds=int(tok.get("expires_in", 3600)))


def revoke(token: str) -> None:
    """Best effort: ask Google to invalidate the grant. Failure is not an error (the local copy is deleted either way)."""
    if not token:
        return
    try:
        with _client() as c:
            c.post(REVOKE_URL, data={"token": token})
    except httpx.HTTPError:
        pass


# ---------------------------------------------------------------- API calls
def _get(url: str, access: str, params: dict | None = None) -> dict:
    try:
        with _client() as c:
            r = c.get(url, params=params, headers={"Authorization": f"Bearer {access}"})
    except httpx.HTTPError as e:
        raise GoogleError(f"Could not reach Google: {type(e).__name__}") from e
    if r.status_code == 401:
        raise GoogleAuthError("Google rejected the saved sign-in. Please connect your Google account again.")
    if r.status_code == 403:
        raise GoogleError("Google denied access to that spreadsheet. Check that the connected account can open it.", 403)
    if r.status_code == 404:
        raise GoogleError("That spreadsheet or worksheet was not found. It may have been deleted or renamed.", 404)
    if r.status_code == 429:
        raise GoogleError("Google is rate-limiting requests. DataPilot will try again later.", 429)
    if r.status_code >= 400:
        raise GoogleError(f"Google returned an error ({r.status_code}).")
    return r.json()


def check_sheet_id(sid: str) -> str:
    if not SHEET_ID.match(sid or ""):
        raise AppError("That does not look like a Google Sheets id.", 422)
    return sid


def list_spreadsheets(access: str, q: str = "", page_token: str | None = None, page_size: int = 25) -> dict:
    safe = (q or "").replace("\\", " ").replace("'", " ")[:80].strip()
    query = "mimeType='application/vnd.google-apps.spreadsheet' and trashed=false" + (f" and name contains '{safe}'" if safe else "")
    params = {"q": query, "pageSize": max(1, min(page_size, 50)), "orderBy": "modifiedTime desc", "fields": "nextPageToken, files(id,name,modifiedTime,owners(displayName))"}
    if page_token:
        params["pageToken"] = page_token
    d = _get(DRIVE_FILES, access, params)
    return {"files": [{"id": f["id"], "name": f.get("name", ""), "modified": f.get("modifiedTime"), "owner": (f.get("owners") or [{}])[0].get("displayName", "")} for f in d.get("files", [])],
            "next_page_token": d.get("nextPageToken")}


def list_worksheets(access: str, spreadsheet_id: str) -> dict:
    d = _get(f"{SHEETS}/{check_sheet_id(spreadsheet_id)}", access, {"fields": "properties.title,sheets.properties(sheetId,title,gridProperties,hidden)"})
    return {"title": d.get("properties", {}).get("title", ""), "worksheets": [
        {"id": s["properties"]["sheetId"], "title": s["properties"]["title"], "rows": s["properties"].get("gridProperties", {}).get("rowCount"),
         "columns": s["properties"].get("gridProperties", {}).get("columnCount")} for s in d.get("sheets", []) if not s["properties"].get("hidden")]}


def fetch_values(access: str, spreadsheet_id: str, title: str) -> list[list]:
    rng = "'" + title.replace("'", "''") + "'"
    d = _get(f"{SHEETS}/{check_sheet_id(spreadsheet_id)}/values/{quote(rng, safe='')}", access,
             {"valueRenderOption": "UNFORMATTED_VALUE", "dateTimeRenderOption": "FORMATTED_STRING", "majorDimension": "ROWS"})
    return d.get("values", [])


def values_to_frame(values: list[list]) -> tuple[pd.DataFrame, list[str]]:
    """Rows from the Sheets API -> a DataFrame. The first non-empty row is the header; ragged rows are padded; blank rows and columns are dropped."""
    notes: list[str] = []
    rows = [r for r in values if any(str(c).strip() != "" for c in r)]
    if len(rows) < 2:
        raise AppError("That worksheet has no data rows (it needs a header row and at least one row of data).", 422)
    width = max(len(r) for r in rows)
    grid = [list(r) + [None] * (width - len(r)) for r in rows]
    header, body = grid[0], grid[1:]
    names: list[str] = []
    for i, h in enumerate(header):
        base = re.sub(r"\s+", " ", str(h).strip()) if h not in (None, "") else f"column_{i + 1}"
        name, n = base, 2
        while name in names:
            name, n = f"{base}_{n}", n + 1
        names.append(name)
    if any(h in (None, "") for h in header):
        notes.append("Some columns had no header and were named column_N.")
    df = pd.DataFrame(body, columns=names).replace("", None)
    keep = [c for c in df.columns if df[c].notna().any()]
    if len(keep) < len(df.columns):
        notes.append(f"Dropped {len(df.columns) - len(keep)} empty column(s).")
    df = df[keep].reset_index(drop=True)
    if len(df) > settings.google_max_rows:
        df = df.head(settings.google_max_rows)
        notes.append(f"Only the first {settings.google_max_rows:,} rows were imported.")
    return df, notes
