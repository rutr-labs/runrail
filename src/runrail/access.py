"""Sign-in: who is asking, and how much they may do.

RunRail runs commands, so reaching it has to mean being allowed to. There are
no passwords. The owner opens a link that carries a token, as Jupyter does;
the browser trades it for a cookie and the token leaves the address bar.
Anything else (a script, a wallboard, a colleague who only needs to look)
gets a named token of its own from Settings, with one of three scopes:

    read   see workflows, runs and logs
    run    read, plus start, retry, cancel, approve, pause and restart
    full   everything, including editing workflows, secrets and settings

Which scope a request needs is one table, runrail.api.access.RULES.

The owner's token is a file in the data folder that only this user can read
(or RUNRAIL_TOKEN), so `runrail token` can print the link again. Named tokens
and browser sessions are kept as SHA-256 digests: all of them are 32 random
bytes, so a digest gives nothing to guess at and cannot be turned back.

The CLI is not part of this. It works on the data folder directly, and
whoever can read that folder already has everything in it.
"""

import base64
import contextvars
import hashlib
import hmac
import ipaddress
import os
import secrets
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from runrail.config import Settings, get_settings, private
from runrail.models import AccessToken, BrowserSession, _aware, now

READ, RUN, FULL = "read", "run", "full"
#: Least to most: each scope includes the ones before it.
SCOPES = (READ, RUN, FULL)

TOKEN_PREFIX = "rr_"
TOKEN_FILE = "sign-in.token"
TOKEN_ENV = "RUNRAIL_TOKEN"
MIN_TOKEN_LENGTH = 32
OWNER = "Owner"

#: A browser stays signed in this long after it was last used.
SESSION_LIFETIME = timedelta(days=30)
#: How stale "last seen" and "last used" may get before a request writes them.
SESSION_TOUCH = timedelta(hours=1)
TOKEN_TOUCH = timedelta(minutes=1)

MAX_NAME_LENGTH = 64
MAX_EXPIRY_DAYS = 3650


class AccessError(ValueError):
    """A token that cannot be made as asked, or a setup RunRail will not start in."""


@dataclass(frozen=True)
class Principal:
    """Whoever a request comes from."""

    name: str
    scope: str
    token_id: int | None = None
    session_id: int | None = None

    def allows(self, needed: str) -> bool:
        return SCOPES.index(self.scope) >= SCOPES.index(needed)


#: Every request, when sign-in is switched off.
LOCAL = Principal("This computer", FULL)

#: The principal of the request being answered, for code that shapes a
#: response by scope (runrail.schemas hides stored addresses below full).
current_principal: contextvars.ContextVar[Principal | None] = contextvars.ContextVar(
    "runrail_principal", default=None)


def may(needed: str) -> bool:
    """Whether the request being answered has this scope. True outside a
    request: the CLI, the worker and the scheduler are not signed-in users."""
    principal = current_principal.get()
    return principal is None or principal.allows(needed)


def new_token() -> str:
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _same(a: str, b: str) -> bool:
    return hmac.compare_digest(digest(a), digest(b))


# ─── Where RunRail listens ──────────────────────────────────────────────


def is_loopback(host: str) -> bool:
    name = host.strip("[]").lower()
    if name == "localhost":
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except ValueError:
        return False


def check_startup(host: str, settings: Settings | None = None) -> None:
    """Refuse a setup that would leave RunRail open to a network."""
    settings = settings or get_settings()
    if not settings.sign_in and not is_loopback(host):
        raise AccessError(
            f"RunRail will not listen on {host} with sign-in turned off: anyone who could reach it "
            "could run commands here. Remove RUNRAIL_SIGN_IN=false, or listen on 127.0.0.1.")
    if settings.token is not None and len(settings.token.strip()) < MIN_TOKEN_LENGTH:
        raise AccessError(f"{TOKEN_ENV} must be at least {MIN_TOKEN_LENGTH} characters. "
                          "Leave it unset and RunRail makes one for you.")
    if bool(settings.ssl_certfile) != bool(settings.ssl_keyfile):
        raise AccessError("HTTPS needs both a certificate and its key: "
                          "set --ssl-certfile and --ssl-keyfile together.")


def on_network(settings: Settings | None = None) -> bool:
    """Whether other machines can reach this RunRail, as far as it can tell.

    Normally that is the address it listens on. In a container it listens on
    every address whatever happens outside: the port may be published on the
    host alone, which is what the shipped compose file does, and warning
    everyone about a network they are not on helps nobody. There, the address
    people are told to use says it: a public_url that is not this machine."""
    settings = settings or get_settings()
    if settings.container:
        host = urlsplit(settings.public_url or "").hostname
        return bool(host) and not is_loopback(host)
    return not is_loopback(settings.host)


def serves_https(settings: Settings | None = None) -> bool:
    """Whether browsers reach this RunRail over HTTPS, as far as it can tell."""
    settings = settings or get_settings()
    return bool(settings.ssl_certfile) or (settings.public_url or "").lower().startswith("https://")


# ─── The owner's sign-in token ──────────────────────────────────────────


def token_path(settings: Settings | None = None) -> Path:
    return (settings or get_settings()).home / TOKEN_FILE


def _seal(value: str) -> bytes:
    """What goes in the token file: DPAPI-sealed on Windows, as the secrets
    key is, and the token itself elsewhere."""
    from runrail import variables
    if os.name == "nt":
        return variables._DPAPI_PREFIX + base64.b64encode(variables._dpapi(value.encode(), protect=True)) + b"\n"
    return value.encode() + b"\n"


def _unseal(raw: bytes) -> str:
    from runrail import variables
    raw = raw.strip()
    if raw.startswith(variables._DPAPI_PREFIX):
        raw = variables._dpapi(base64.b64decode(raw[len(variables._DPAPI_PREFIX):]), protect=False)
    return raw.decode()


def _write_token_file(path: Path, value: str, *, replace: bool) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | getattr(os, "O_BINARY", 0)
    flags |= os.O_TRUNC if replace else os.O_EXCL
    descriptor = os.open(path, flags, 0o600)
    with os.fdopen(descriptor, "wb") as out:
        out.write(_seal(value))
    private(path, 0o600)


def from_environment(settings: Settings | None = None) -> bool:
    return bool((settings or get_settings()).token)


def sign_in_token(settings: Settings | None = None, *, create: bool = False) -> str | None:
    """The owner's token, or None when there is none yet and `create` is False."""
    settings = settings or get_settings()
    if settings.token:
        return settings.token.strip()
    path = token_path(settings)
    try:
        return _unseal(path.read_bytes())
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as exc:
        raise AccessError(f"{path} cannot be read ({exc}). Run 'runrail token --reset' to make a new one.") from None
    if not create:
        return None
    try:
        _write_token_file(path, new_token(), replace=False)
    except FileExistsError:
        pass  # another process made it first: use theirs
    return _unseal(path.read_bytes())


def reset_sign_in_token(db: Session, settings: Settings | None = None) -> str:
    """A new owner token. Every browser that signed in with the old link is
    signed out; named tokens are not touched."""
    settings = settings or get_settings()
    if settings.token:
        raise AccessError(f"The sign-in token comes from {TOKEN_ENV}: change it there and restart RunRail.")
    value = new_token()
    _write_token_file(token_path(settings), value, replace=True)
    db.execute(delete(BrowserSession).where(BrowserSession.token_id.is_(None)))
    db.commit()
    return value


def sign_in_url(base_url: str, token: str) -> str:
    """The link that signs a browser in. The token rides in the fragment,
    which browsers keep to themselves: it reaches no server log, proxy or
    Referer header. The page hands it to the API and clears the address bar."""
    return f"{base_url.rstrip('/')}/sign-in#token={token}"


# ─── Named tokens ───────────────────────────────────────────────────────


def create_token(db: Session, name: str, scope: str, expires_in_days: int | None) -> tuple[AccessToken, str]:
    """Make a named token. The value is returned here and nowhere else."""
    name = " ".join((name or "").split())
    if not name:
        raise AccessError("Give the token a name, such as what will use it")
    if len(name) > MAX_NAME_LENGTH:
        raise AccessError(f"A token name is at most {MAX_NAME_LENGTH} characters")
    if name.lower() == OWNER.lower():
        raise AccessError(f"'{OWNER}' is the name of your own sign-in; pick another")
    if scope not in SCOPES:
        raise AccessError(f"Scope must be one of {', '.join(SCOPES)}")
    if expires_in_days is not None and not 1 <= expires_in_days <= MAX_EXPIRY_DAYS:
        raise AccessError(f"A token lasts between 1 and {MAX_EXPIRY_DAYS} days, or does not expire")
    if db.scalar(select(AccessToken.id).where(AccessToken.name == name)) is not None:
        raise AccessError(f"There is already a token named '{name}'")
    value = new_token()
    row = AccessToken(name=name, scope=scope, token_hash=digest(value), hint=value[-4:],
                      expires_at=now() + timedelta(days=expires_in_days) if expires_in_days else None)
    db.add(row)
    db.commit()
    return row, value


def _expired(moment) -> bool:
    return moment is not None and _aware(moment) <= now()


def resolve_token(db: Session, value: str | None) -> Principal | None:
    """Who a token belongs to, or None for one that is unknown or expired."""
    value = (value or "").strip()
    if not value:
        return None
    owner = sign_in_token()
    if owner and _same(value, owner):
        return Principal(OWNER, FULL)
    row = db.scalar(select(AccessToken).where(AccessToken.token_hash == digest(value)))
    if row is None or _expired(row.expires_at):
        return None
    if row.last_used_at is None or now() - _aware(row.last_used_at) > TOKEN_TOUCH:
        row.last_used_at = now()
        db.commit()
    return Principal(row.name, row.scope, token_id=row.id)


# ─── Signed-in browsers ─────────────────────────────────────────────────


def start_session(db: Session, principal: Principal) -> str:
    """Sign a browser in as `principal`; returns the cookie's value."""
    db.execute(delete(BrowserSession).where(BrowserSession.expires_at <= now()))
    value = secrets.token_urlsafe(32)
    db.add(BrowserSession(session_hash=digest(value), token_id=principal.token_id,
                          expires_at=now() + SESSION_LIFETIME))
    db.commit()
    return value


def resolve_session(db: Session, value: str | None) -> tuple[Principal | None, bool]:
    """Who a session cookie belongs to, and whether its life was just
    extended (the cookie should then be sent again with a new expiry)."""
    if not value:
        return None, False
    row = db.scalar(select(BrowserSession).where(BrowserSession.session_hash == digest(value)))
    if row is None or _expired(row.expires_at):
        return None, False
    if row.token_id is None:
        principal = Principal(OWNER, FULL, session_id=row.id)
    else:
        token = db.get(AccessToken, row.token_id)
        if token is None or _expired(token.expires_at):
            return None, False
        principal = Principal(token.name, token.scope, token_id=token.id, session_id=row.id)
    renewed = now() - _aware(row.last_seen_at) > SESSION_TOUCH
    if renewed:
        row.last_seen_at = now()
        row.expires_at = now() + SESSION_LIFETIME
        db.commit()
    return principal, renewed


def end_session(db: Session, value: str | None) -> None:
    if value:
        db.execute(delete(BrowserSession).where(BrowserSession.session_hash == digest(value)))
        db.commit()
