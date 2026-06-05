"""Gmail access: OAuth, incremental sync, message fetch, label management.

Scope is gmail.modify (read + label). We never call send or delete — label-only by design.
"""
import base64
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]
_ROOT = Path(__file__).parent
_CREDS = _ROOT / "credentials.json"
_TOKEN = _ROOT / "token.json"


def get_service():
    """Return an authorized Gmail service. Opens a browser once on first run."""
    creds = None
    if _TOKEN.exists():
        creds = Credentials.from_authorized_user_file(str(_TOKEN), SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not _CREDS.exists():
                raise SystemExit(
                    f"Missing {_CREDS.name}. Create an OAuth Desktop client in Google Cloud "
                    "(see README.md §Setup) and save it as credentials.json in the project root."
                )
            flow = InstalledAppFlow.from_client_secrets_file(str(_CREDS), SCOPES)
            creds = flow.run_local_server(port=0)
        _TOKEN.write_text(creds.to_json())
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def list_recent_ids(service, n):
    """Most recent N message IDs (newest first). Used for --backfill and first-run seed."""
    resp = service.users().messages().list(userId="me", maxResults=n).execute()
    return [m["id"] for m in resp.get("messages", [])]


def current_history_id(service):
    return service.users().getProfile(userId="me").execute()["historyId"]


def list_new_ids(service, start_history_id):
    """New message IDs since start_history_id, plus the cursor to store next.

    Returns (ids, new_cursor). If the stored historyId has expired (Gmail returns 404),
    returns (None, None) to signal the caller should fall back to a backfill.
    """
    ids, page_token = [], None
    try:
        while True:
            resp = (
                service.users().history().list(
                    userId="me",
                    startHistoryId=start_history_id,
                    historyTypes=["messageAdded"],
                    pageToken=page_token,
                ).execute()
            )
            for h in resp.get("history", []):
                for added in h.get("messagesAdded", []):
                    ids.append(added["message"]["id"])
            page_token = resp.get("nextPageToken")
            if not page_token:
                new_cursor = resp.get("historyId", start_history_id)
                break
    except HttpError as e:
        if e.resp.status == 404:  # historyId too old / expired
            return None, None
        raise
    # De-dup while preserving order.
    seen, unique = set(), []
    for i in ids:
        if i not in seen:
            seen.add(i)
            unique.append(i)
    return unique, new_cursor


def _decode(data):
    return base64.urlsafe_b64decode(data.encode("utf-8")).decode("utf-8", errors="replace")


def _extract_body(payload):
    """Best-effort plain-text body. Walks multipart, prefers text/plain, falls back to html."""
    mime = payload.get("mimeType", "")
    body_data = payload.get("body", {}).get("data")
    if mime == "text/plain" and body_data:
        return _decode(body_data)
    if "parts" in payload:
        for part in payload["parts"]:
            text = _extract_body(part)
            if text:
                return text
    if mime == "text/html" and body_data:
        return _decode(body_data)  # caller truncates; raw HTML is acceptable signal
    return ""


def get_message(service, msg_id, body_char_limit):
    """Fetch one message as a flat dict of the fields the classifier needs."""
    msg = service.users().messages().get(userId="me", id=msg_id, format="full").execute()
    headers = {h["name"].lower(): h["value"] for h in msg["payload"].get("headers", [])}
    body = _extract_body(msg["payload"])[:body_char_limit]
    return {
        "id": msg["id"],
        "thread_id": msg["threadId"],
        "subject": headers.get("subject", "(no subject)"),
        "from": headers.get("from", ""),
        "to": headers.get("to", ""),
        "cc": headers.get("cc", ""),
        "list_unsubscribe": headers.get("list-unsubscribe", ""),
        "snippet": msg.get("snippet", ""),
        "body": body,
    }


def ensure_labels(service, label_names):
    """Create any missing AI/* labels. Returns {name: label_id} for all requested names."""
    existing = {
        lb["name"]: lb["id"]
        for lb in service.users().labels().list(userId="me").execute().get("labels", [])
    }
    for name in label_names:
        if name not in existing:
            created = service.users().labels().create(
                userId="me",
                body={
                    "name": name,
                    "labelListVisibility": "labelShow",
                    "messageListVisibility": "show",
                },
            ).execute()
            existing[name] = created["id"]
    return {name: existing[name] for name in label_names}


def apply_labels(service, msg_id, add_label_ids):
    service.users().messages().modify(
        userId="me", id=msg_id, body={"addLabelIds": add_label_ids}
    ).execute()


def labels_id_to_name(service):
    return {
        lb["id"]: lb["name"]
        for lb in service.users().labels().list(userId="me").execute().get("labels", [])
    }


def message_label_ids(service, msg_id):
    """Current label IDs on a message, or None if it no longer exists (deleted/expunged)."""
    try:
        msg = service.users().messages().get(
            userId="me", id=msg_id, format="minimal"
        ).execute()
        return msg.get("labelIds", [])
    except HttpError as e:
        if e.resp.status == 404:
            return None
        raise
