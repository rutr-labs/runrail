"""Every request is checked here: is it signed in, and may it do this?

One table, RULES, says what each route needs. A route that is not in it
needs full access, and a test fails until it is added, so nothing new is
reachable by a narrower token by accident.

A browser shows its session cookie; a script sends `Authorization: Bearer
<token>`. A request with neither gets 401, and one whose token is too narrow
gets 403 with the scope it would need. WebSocket handshakes are held to the
same rules.
"""

import re
from functools import lru_cache
from http.cookies import SimpleCookie

import anyio
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send
from starlette.websockets import WebSocketClose

from runrail import access
from runrail.access import FULL, READ, RUN, Principal
from runrail.config import get_settings
from runrail.db import SessionLocal

#: Routes anyone may call: they are how a browser gets signed in.
PUBLIC = "public"

RULES: dict[str, str] = {
    # ── signing in ──
    "GET /api/health": PUBLIC,
    "GET /api/auth/status": PUBLIC,
    "POST /api/auth/sign-in": PUBLIC,
    "POST /api/auth/sign-out": READ,
    "GET /api/access/tokens": FULL,
    "POST /api/access/tokens": FULL,
    "DELETE /api/access/tokens/{token_id}": FULL,

    # ── looking ──
    "GET /openapi.json": READ,
    "GET /docs": READ,
    "GET /docs/oauth2-redirect": READ,
    "GET /redoc": READ,
    "GET /api/activity": READ,
    "GET /api/logs/search": READ,
    "GET /api/runs/notes/summary": READ,
    "GET /api/runs/{run_id}/notes": READ,
    "GET /api/workflows/{workflow_id}/task-durations": READ,
    "GET /api/workflows/{workflow_id}/schedule-gaps": READ,
    "GET /api/runs/{run_id}/outputs": READ,
    "GET /api/runs/{run_id}/report": READ,
    "GET /api/task-runs/{task_run_id}/notebook-progress": READ,
    "GET /api/workflows/{workflow}/latest-report": READ,
    "GET /api/workflows/{workflow}/latest-report/html": READ,
    "GET /api/runs/{run_id}/export": READ,
    "GET /api/projects": READ,
    "GET /api/projects/{object_id}": READ,
    "GET /api/environments": READ,
    "GET /api/environments/{object_id}": READ,
    "GET /api/runs/{object_id}/resume-plan": READ,
    "GET /api/approvals": READ,
    "GET /api/services": READ,
    "GET /api/services/supervisor": READ,
    "GET /api/services/{service_id}": READ,
    "GET /api/services/{service_id}/sessions": READ,
    "GET /api/services/{service_id}/log": READ,
    "GET /api/settings": READ,
    "GET /api/system/status": READ,
    "GET /api/workflows": READ,
    "GET /api/workflows/{object_id}": READ,
    "GET /api/workflows/{object_id}/chain": READ,
    "GET /api/workflows/{workflow_id}/tasks": READ,
    "GET /api/tasks/{object_id}": READ,
    "GET /api/variables": READ,
    "GET /api/runs": READ,
    "GET /api/runs/{object_id}": READ,
    "GET /api/runs/{object_id}/compare": READ,
    "GET /api/task-runs/{object_id}": READ,
    "GET /api/task-runs/{object_id}/stdout": READ,
    "GET /api/task-runs/{object_id}/stderr": READ,
    "GET /api/stats/summary": READ,
    "GET /api/stats/daily": READ,
    "GET /api/artifacts": READ,
    "GET /api/artifacts/{object_id}": READ,
    "GET /api/artifacts/{object_id}/download": READ,
    "WS /api/ws": READ,
    "WS /api/ws/task-runs/{task_run_id}/logs": READ,

    # ── operating: starting and stopping what already exists ──
    "POST /api/workflows/{object_id}/run": RUN,
    "POST /api/workflows/{object_id}/backfill": RUN,
    "POST /api/workflows/{object_id}/schedule": RUN,
    "POST /api/runs/{object_id}/cancel": RUN,
    "POST /api/runs/{object_id}/retry": RUN,
    "POST /api/runs/{object_id}/resume": RUN,
    "POST /api/task-runs/{object_id}/approve": RUN,
    "POST /api/task-runs/{object_id}/reject": RUN,
    "POST /api/services/{service_id}/start": RUN,
    "POST /api/services/{service_id}/stop": RUN,
    "POST /api/services/{service_id}/resume": RUN,
    "POST /api/services/{service_id}/restart": RUN,
    "POST /api/system/pause": RUN,
    "POST /api/workflows/{workflow_id}/snooze": RUN,
    "DELETE /api/workflows/{workflow_id}/snooze": RUN,
    "POST /api/runs/{run_id}/notes": RUN,
    "PUT /api/run-notes/{note_id}": RUN,
    "DELETE /api/run-notes/{note_id}": RUN,
    "POST /api/artifacts/{artifact_id}/render": RUN,

    # ── changing what RunRail runs, and the machine it runs on ──
    "GET /api/filesystem": FULL,
    "POST /api/projects": FULL,
    "PUT /api/projects/{object_id}": FULL,
    "DELETE /api/projects/{object_id}": FULL,
    "POST /api/environments": FULL,
    "PUT /api/environments/{object_id}": FULL,
    "POST /api/environments/{object_id}/rebuild": FULL,
    "POST /api/environments/{object_id}/validate": FULL,
    "DELETE /api/environments/{object_id}": FULL,
    "POST /api/services": FULL,
    "PUT /api/services/{service_id}": FULL,
    "DELETE /api/services/{service_id}": FULL,
    "PUT /api/settings": FULL,
    "POST /api/settings/notify-test": FULL,
    # The change log names who did what, so reading it is not for a token
    # that only looks. There is no route that writes to it.
    "GET /api/change-log": FULL,
    "GET /api/workflows/{workflow_id}/history": FULL,
    "GET /api/system/retention-preview": FULL,
    "GET /api/system/backup": FULL,
    "GET /api/system/restore-points": FULL,
    "POST /api/system/restore/preview": FULL,
    "POST /api/system/restore": FULL,
    "POST /api/workflows": FULL,
    "PUT /api/workflows/{object_id}": FULL,
    "POST /api/workflows/{object_id}/notify-test": FULL,
    "DELETE /api/workflows/{object_id}": FULL,
    "POST /api/workflows/{workflow_id}/tasks": FULL,
    "PUT /api/tasks/{object_id}": FULL,
    "DELETE /api/tasks/{object_id}": FULL,
    "POST /api/variables": FULL,
    "PATCH /api/variables/{object_id}": FULL,
    "DELETE /api/variables/{object_id}": FULL,
}

COOKIE_PREFIX = "runrail_session"


def cookie_name(scope: Scope) -> str:
    """One cookie per port. Browsers share cookies across the ports of a host,
    so two RunRails on one machine would otherwise sign each other out."""
    server = scope.get("server")
    return f"{COOKIE_PREFIX}_{server[1]}" if server and server[1] else COOKIE_PREFIX


def session_cookie(scope: Scope, value: str, *, clear: bool = False) -> str:
    """The Set-Cookie header. HttpOnly keeps the session from scripts on the
    page; SameSite=Lax keeps it off requests another site makes, and still
    lets a link to a report open signed in."""
    https = scope.get("scheme") in ("https", "wss") or access.serves_https()
    age = 0 if clear else int(access.SESSION_LIFETIME.total_seconds())
    parts = [f"{cookie_name(scope)}={'' if clear else value}", "Path=/", f"Max-Age={age}",
             "HttpOnly", "SameSite=Lax"]
    if https:
        parts.append("Secure")
    return "; ".join(parts)


def read_cookie(scope: Scope, headers: Headers) -> str | None:
    raw = headers.get("cookie")
    if not raw:
        return None
    jar = SimpleCookie()
    try:
        jar.load(raw)
    except Exception:  # a cookie header this parser rejects signs nobody in
        return None
    morsel = jar.get(cookie_name(scope))
    return morsel.value if morsel else None


def bearer(headers: Headers) -> str | None:
    kind, _, value = (headers.get("authorization") or "").partition(" ")
    return value.strip() if kind.lower() == "bearer" and value.strip() else None


def _identify(token: str | None, cookie: str | None) -> tuple[Principal | None, bool]:
    with SessionLocal() as db:
        if token is not None:
            return access.resolve_token(db, token), False
        return access.resolve_session(db, cookie)


@lru_cache(maxsize=1)
def _patterns() -> tuple[tuple[str, re.Pattern[str], str], ...]:
    """RULES as (method, path pattern, scope). A fixed path is tried before
    one with a parameter in the same place, as the router itself does:
    /services/supervisor is not service number "supervisor"."""
    compiled = []
    for rule, needed in RULES.items():
        method, _, path = rule.partition(" ")
        pattern = "/".join("[^/]+" if part.startswith("{") else re.escape(part) for part in path.split("/"))
        compiled.append((path.count("{"), method, re.compile(pattern), needed))
    compiled.sort(key=lambda item: item[0])
    return tuple((method, pattern, needed) for _, method, pattern, needed in compiled)


def required_scope(method: str, path: str) -> str:
    """What this request needs; full when no rule covers it. HEAD is asked
    what GET is."""
    method = "GET" if method == "HEAD" else method
    open_path = False
    for rule_method, pattern, needed in _patterns():
        if not pattern.fullmatch(path):
            continue
        if rule_method == method:
            return needed
        open_path = open_path or needed == PUBLIC
    # Another method on a public path runs nothing: the router answers 405,
    # which says more than "sign in" would.
    return PUBLIC if open_path else FULL


def guarded(path: str) -> bool:
    """The API and its generated documentation. The pages themselves are
    public: they hold no data, and the sign-in page is one of them."""
    return path.startswith("/api/") or path in ("/api", "/openapi.json", "/redoc") or path.startswith("/docs")


class AccessMiddleware:
    """Pure ASGI, like SameOriginMiddleware, so WebSocket handshakes pass
    through it too."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket") or not guarded(scope["path"]):
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        needed = required_scope("WS" if scope["type"] == "websocket" else scope["method"], scope["path"])
        renewed_cookie: str | None = None
        if not get_settings().sign_in:
            principal: Principal | None = access.LOCAL
        else:
            cookie = read_cookie(scope, headers)
            principal, renewed = await anyio.to_thread.run_sync(_identify, bearer(headers), cookie)
            if renewed and cookie:
                renewed_cookie = session_cookie(scope, cookie)
        scope.setdefault("state", {})["principal"] = principal
        if needed != PUBLIC:
            if principal is None:
                await self._refuse(scope, receive, send, 401, "Sign in to continue")
                return
            if not principal.allows(needed):
                await self._refuse(scope, receive, send, 403,
                                   f"This needs {needed} access, and '{principal.name}' has {principal.scope}")
                return
        token = access.current_principal.set(principal)
        try:
            await self.app(scope, receive, _with_cookie(send, renewed_cookie) if renewed_cookie else send)
        finally:
            access.current_principal.reset(token)

    @staticmethod
    async def _refuse(scope: Scope, receive: Receive, send: Send, status: int, detail: str) -> None:
        if scope["type"] == "websocket":
            await WebSocketClose(code=1008, reason=detail[:120])(scope, receive, send)
            return
        headers = {"WWW-Authenticate": "Bearer"} if status == 401 else None
        await JSONResponse({"detail": detail}, status_code=status, headers=headers)(scope, receive, send)


def _with_cookie(send: Send, cookie: str) -> Send:
    async def wrapped(message):
        if message["type"] == "http.response.start":
            message = {**message, "headers": [*message.get("headers", []), (b"set-cookie", cookie.encode())]}
        await send(message)
    return wrapped
