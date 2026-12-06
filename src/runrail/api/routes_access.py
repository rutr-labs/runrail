"""Signing in and out, and the named tokens on the Settings page."""

import threading
import time
from collections import deque

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from runrail import access, changelog
from runrail.api.access import read_cookie, session_cookie
from runrail.api.crud import get_or_404
from runrail.config import get_settings
from runrail.db import get_db
from runrail.models import AccessToken, _aware

router = APIRouter(prefix="/api", tags=["access"])

#: Wrong tokens allowed from one address before more wrong ones are turned
#: away unchecked. A token is far too long to guess; this keeps a client that
#: tries anyway from keeping the database and the change log busy.
#:
#: A right token is never turned away. Behind a reverse proxy every browser
#: arrives from the proxy's address, so a limit that refused everyone from an
#: address once it was reached would let one person's typos sign everyone out.
MAX_FAILURES = 10
FAILURE_WINDOW_SECONDS = 300.0
_failures: dict[str, deque[float]] = {}
_failures_lock = threading.Lock()


def _recent_failures(address: str, *, add: bool = False) -> int:
    moment = time.monotonic()
    with _failures_lock:
        seen = _failures.setdefault(address, deque())
        while seen and moment - seen[0] > FAILURE_WINDOW_SECONDS:
            seen.popleft()
        if add:
            seen.append(moment)
        if not seen:
            _failures.pop(address, None)
        return len(seen)


def forget_failures() -> None:
    with _failures_lock:
        _failures.clear()


class SignIn(BaseModel):
    token: str = Field(min_length=1, max_length=512)


class TokenIn(BaseModel):
    name: str
    scope: str = access.READ
    expires_in_days: int | None = None


def _status(request: Request) -> dict:
    settings = get_settings()
    principal = getattr(request.state, "principal", None)
    return {
        "sign_in_required": settings.sign_in,
        "signed_in": principal is not None,
        "name": principal.name if principal else None,
        "scope": principal.scope if principal else None,
        # For the notice on the Access section: reachable from other machines
        # over plain HTTP, where the token can be read on the way.
        "on_network": not access.is_loopback(settings.host),
        "https": request.url.scheme == "https" or access.serves_https(settings),
    }


def _when(moment) -> str | None:
    return _aware(moment).isoformat() if moment else None


def _token_out(row: AccessToken) -> dict:
    return {"id": row.id, "name": row.name, "scope": row.scope, "hint": row.hint,
            "created_at": _aware(row.created_at), "expires_at": _aware(row.expires_at),
            "last_used_at": _aware(row.last_used_at),
            "expired": access._expired(row.expires_at)}


@router.get("/auth/status")
def status(request: Request):
    return _status(request)


@router.post("/auth/sign-in")
def sign_in(body: SignIn, request: Request, response: Response, db: Session = Depends(get_db)):
    """Trade a token for a session cookie."""
    address = request.client.host if request.client else "unknown"
    principal = access.resolve_token(db, body.token)
    if principal is None:
        if _recent_failures(address) >= MAX_FAILURES:
            raise HTTPException(429, "Too many attempts with a wrong token. Wait a few minutes and try again.")
        failures = _recent_failures(address, add=True)
        # The address it came from and nothing of what was tried. One entry
        # when an address starts getting it wrong and one if it reaches the
        # limit, rather than one per attempt: ten typos are one event.
        if failures == 1:
            changelog.record(db, "sign-in failed", "access", who=changelog.NOBODY,
                             after={"address": address})
        elif failures == MAX_FAILURES:
            changelog.record(db, "sign-in failed", "access", who=changelog.NOBODY,
                             after={"address": address, "attempts": failures})
        raise HTTPException(401, "That token is not valid. Run 'runrail token' for a new link.")
    value = access.start_session(db, principal)
    response.headers.append("set-cookie", session_cookie(request.scope, value))
    request.state.principal = principal
    return _status(request)


@router.post("/auth/sign-out")
def sign_out(request: Request, response: Response, db: Session = Depends(get_db)):
    access.end_session(db, read_cookie(request.scope, request.headers))
    response.headers.append("set-cookie", session_cookie(request.scope, "", clear=True))
    return {"signed_in": False}


@router.get("/access/tokens")
def list_tokens(db: Session = Depends(get_db)):
    rows = db.scalars(select(AccessToken).order_by(AccessToken.created_at.desc(), AccessToken.id.desc())).all()
    return {"tokens": [_token_out(row) for row in rows], "scopes": list(access.SCOPES),
            "from_environment": access.from_environment()}


@router.post("/access/tokens", status_code=201)
def create_token(body: TokenIn, db: Session = Depends(get_db)):
    """Make a named token. This response is the only time its value is shown."""
    try:
        row, value = access.create_token(db, body.name, body.scope, body.expires_in_days)
    except access.AccessError as exc:
        raise HTTPException(422, str(exc)) from None
    changelog.record(db, "token made", "token", thing_id=row.id, name=row.name,
                     after={"scope": row.scope, "expires_at": _when(row.expires_at)})
    return {**_token_out(row), "token": value}


@router.delete("/access/tokens/{token_id}", status_code=204)
def revoke_token(token_id: int, db: Session = Depends(get_db)):
    """Revoke a token. Browsers that signed in with it are signed out too."""
    row = get_or_404(db, AccessToken, token_id)
    token_name, scope = row.name, row.scope
    db.delete(row)
    db.commit()
    changelog.record(db, "token revoked", "token", thing_id=token_id, name=token_name,
                     before={"scope": scope})
