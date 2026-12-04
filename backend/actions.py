"""Issue call-scoped rep capabilities and persist approved drafts in the demo CRM."""
import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta

from agents.checker.store import DataStore
from backend.models import AfterCall, DraftKind


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue_actions(store: DataStore, call_id: str, summary: AfterCall) -> dict[str, str]:
    token = secrets.token_urlsafe(32)
    store.put("action_drafts", call_id, {
        "token_hash": _digest(token),
        "expires_at": datetime.now(UTC) + timedelta(hours=1),
        "drafts": {draft.kind: {"title": draft.title, "body": draft.body} for draft in summary.drafts},
    })
    return {"call_id": call_id, "token": token}


def approve_action(store: DataStore, call_id: str, kind: DraftKind, token: str,
                   edited_body: str | None) -> bool:
    pending = store.get("action_drafts", call_id)
    if (pending is None or pending["expires_at"] <= datetime.now(UTC)
            or not hmac.compare_digest(pending["token_hash"], _digest(token))):
        return False
    draft = pending["drafts"].get(kind)
    if draft is None:
        return False
    body = edited_body if edited_body is not None else draft["body"]
    store.put("actions", f"{call_id}:{kind}", {
        "call_id": call_id, "kind": kind, "title": draft["title"], "body": body,
        "status": "approved", "edited": body != draft["body"],
    })
    return True
