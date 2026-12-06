"""Sign-in: nothing answers without it, and a token does only what its scope says.

The `client` fixture is signed in as the owner. Most tests here start by
taking that away."""

import os
import stat
from datetime import timedelta

import pytest
from sqlalchemy import select, text
from test_interactions import make_shell_task, make_workflow

from runrail import access
from runrail.api.access import PUBLIC, RULES, required_scope
from runrail.db import SessionLocal
from runrail.models import AccessToken, BrowserSession, now


def signed_out(client):
    client.headers.pop("Authorization", None)
    client.cookies.clear()
    return client


def named_token(client, name: str, scope: str, **extra) -> str:
    response = client.post("/api/access/tokens", json={"name": name, "scope": scope, **extra})
    assert response.status_code == 201, response.text
    return response.json()["token"]


def as_token(client, value: str):
    client.cookies.clear()
    client.headers["Authorization"] = f"Bearer {value}"
    return client


# ─── Signed out ─────────────────────────────────────────────────────────


def test_nothing_but_the_health_check_answers_signed_out(client):
    signed_out(client)
    assert client.get("/api/health").status_code == 200
    for path in ("/api/workflows", "/api/runs", "/api/variables", "/api/settings",
                 "/api/system/backup", "/openapi.json", "/docs", "/api/no-such-page"):
        response = client.get(path)
        assert response.status_code == 401, path
        assert response.headers["www-authenticate"] == "Bearer"
    assert client.post("/api/workflows", json={"name": "nope"}).status_code == 401


def test_the_pages_load_signed_out_so_the_sign_in_page_can_show(client):
    assert signed_out(client).get("/sign-in").status_code == 200


def test_status_says_whether_this_browser_is_signed_in(client):
    assert client.get("/api/auth/status").json()["name"] == access.OWNER
    status = signed_out(client).get("/api/auth/status").json()
    assert status == {"sign_in_required": True, "signed_in": False, "name": None, "scope": None,
                      "on_network": False, "https": False}


def test_live_updates_need_sign_in_too(client):
    with client.websocket_connect("/api/ws") as ws:
        assert ws.receive_json() == {"type": "hello"}
    signed_out(client)
    from starlette.websockets import WebSocketDisconnect
    with pytest.raises(WebSocketDisconnect), client.websocket_connect("/api/ws"):
        pass


# ─── Signing in ─────────────────────────────────────────────────────────


def test_the_link_token_is_traded_for_a_cookie_scripts_cannot_read(client):
    owner = access.sign_in_token()
    signed_out(client)
    response = client.post("/api/auth/sign-in", json={"token": owner})
    assert response.status_code == 200, response.text
    assert response.json()["signed_in"] is True
    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=Lax" in cookie and "Path=/" in cookie
    assert owner not in cookie and owner not in response.text
    # The cookie alone is enough from here on.
    assert client.get("/api/workflows").status_code == 200


def test_the_cookie_is_marked_secure_over_https(client, monkeypatch):
    owner = access.sign_in_token()
    signed_out(client)
    monkeypatch.setenv("RUNRAIL_PUBLIC_URL", "https://runrail.example.internal")
    monkeypatch.setenv("RUNRAIL_ALLOWED_HOSTS", "*")
    from runrail.config import get_settings
    get_settings.cache_clear()
    cookie = client.post("/api/auth/sign-in", json={"token": owner}).headers["set-cookie"]
    assert "Secure" in cookie


def test_a_wrong_token_is_refused_and_repeated_guesses_have_to_wait(client):
    signed_out(client)
    for _ in range(10):
        assert client.post("/api/auth/sign-in", json={"token": access.new_token()}).status_code == 401
    assert client.post("/api/auth/sign-in", json={"token": access.new_token()}).status_code == 429


def test_someone_elses_typos_never_lock_out_a_right_token(client):
    """Behind a reverse proxy every browser shares the proxy's address. Ten
    wrong tokens from one person must not stop everyone else signing in."""
    owner = access.sign_in_token()
    signed_out(client)
    for _ in range(12):
        client.post("/api/auth/sign-in", json={"token": access.new_token()})
    assert client.post("/api/auth/sign-in", json={"token": owner}).status_code == 200


def test_signing_out_ends_the_session(client):
    owner = access.sign_in_token()
    signed_out(client)
    client.post("/api/auth/sign-in", json={"token": owner})
    assert client.post("/api/auth/sign-out").status_code == 200
    client.cookies.clear()
    assert client.get("/api/workflows").status_code == 401
    with SessionLocal() as db:
        assert db.scalars(select(BrowserSession)).all() == []


def test_a_browser_in_use_stays_signed_in(client):
    """Thirty days from the last visit, not from the first: a session seen
    after an hour or more is extended and its cookie sent again."""
    owner = access.sign_in_token()
    signed_out(client)
    client.post("/api/auth/sign-in", json={"token": owner})
    assert "set-cookie" not in client.get("/api/workflows").headers
    with SessionLocal() as db:
        row = db.scalars(select(BrowserSession)).one()
        row.last_seen_at = now() - timedelta(hours=2)
        row.expires_at = now() + timedelta(days=3)
        db.commit()
    assert "Max-Age=2592000" in client.get("/api/workflows").headers["set-cookie"]
    with SessionLocal() as db:
        from runrail.models import _aware
        assert _aware(db.scalars(select(BrowserSession)).one().expires_at) > now() + timedelta(days=29)


def test_an_expired_session_signs_nobody_in(client):
    owner = access.sign_in_token()
    signed_out(client)
    client.post("/api/auth/sign-in", json={"token": owner})
    with SessionLocal() as db:
        db.scalars(select(BrowserSession)).one().expires_at = now() - timedelta(seconds=1)
        db.commit()
    assert client.get("/api/workflows").status_code == 401


# ─── Scopes ─────────────────────────────────────────────────────────────


def test_a_read_token_looks_and_changes_nothing(client):
    workflow = make_workflow(client, "nightly")
    make_shell_task(client, workflow["id"], "t", "exit 0")
    as_token(client, named_token(client, "Office TV", "read"))
    assert client.get("/api/workflows").status_code == 200
    assert client.get("/api/runs").status_code == 200
    for method, path, body in (
            ("post", f"/api/workflows/{workflow['id']}/run", {"parameters": {}}),
            ("post", f"/api/workflows/{workflow['id']}/schedule", {"enabled": False}),
            ("post", "/api/workflows", {"name": "mine"}),
            ("post", "/api/variables", {"name": "X", "value": "1"}),
            ("post", "/api/access/tokens", {"name": "another", "scope": "full"}),
            ("get", "/api/system/backup", None),
            ("get", "/api/filesystem", None),
            ("get", "/api/access/tokens", None)):
        response = client.request(method, path, json=body)
        assert response.status_code == 403, (method, path, response.text)
    assert "Office TV" in response.json()["detail"]


def test_a_run_token_operates_what_exists_and_edits_nothing(client):
    workflow = make_workflow(client, "nightly")
    make_shell_task(client, workflow["id"], "t", "exit 0")
    as_token(client, named_token(client, "Deploy script", "run"))
    assert client.post(f"/api/workflows/{workflow['id']}/run", json={"parameters": {}}).status_code == 201
    paused = client.post(f"/api/workflows/{workflow['id']}/schedule", json={"enabled": False})
    assert paused.status_code == 200 and paused.json()["enabled"] is False
    assert client.post(f"/api/workflows/{workflow['id']}/schedule", json={"enabled": True}).json()["enabled"] is True
    assert client.put(f"/api/workflows/{workflow['id']}", json={"name": "renamed"}).status_code == 403
    assert client.post(f"/api/workflows/{workflow['id']}/tasks", json={
        "name": "extra", "task_type": "shell", "command": "exit 0"}).status_code == 403
    assert client.put("/api/settings", json={}).status_code == 403


def test_a_full_token_does_what_the_owner_does(client):
    as_token(client, named_token(client, "Provisioning", "full"))
    assert client.post("/api/workflows", json={"name": "made-by-script"}).status_code == 201
    assert client.get("/api/access/tokens").status_code == 200


def test_a_narrower_token_is_not_shown_addresses_or_environment_values(client):
    """A webhook URL is a credential and environment values are where tokens
    get pasted. Names stay visible; the values need full access."""
    address = "https://hooks.example.invalid/services/T000/B000/not-a-real-hook"
    workflow = make_workflow(client, "alerts", notify_webhook_url=address)
    service = client.post("/api/services", json={
        "name": "api", "command": "sleep 1", "env_vars_json": {"REGION": "eu-west-1"},
        "notify_webhook_url": address}).json()
    assert client.get(f"/api/workflows/{workflow['id']}").json()["notify_webhook_url"] == address
    as_token(client, named_token(client, "Viewer", "read"))
    seen = client.get(f"/api/workflows/{workflow['id']}").json()
    assert seen["notify_webhook_url"] == "https://hooks.example.invalid/…"
    listed = client.get(f"/api/services/{service['id']}").json()
    assert listed["env_vars_json"] == {"REGION": "••••••"}
    assert "not-a-real-hook" not in client.get("/api/workflows").text + client.get("/api/services").text


def test_every_route_says_what_it_needs(client):
    """A route that is not in RULES needs full access, which is safe, but it
    should be a decision. Adding a route fails here until it has a line."""
    served = {f"{method.upper()} {path}" for path, methods in client.get("/openapi.json").json()["paths"].items()
              for method in methods}
    served |= {"GET /openapi.json", "GET /docs", "GET /docs/oauth2-redirect", "GET /redoc",
               "WS /api/ws", "WS /api/ws/task-runs/{task_run_id}/logs"}
    assert served - set(RULES) == set(), "routes with no rule"
    assert set(RULES) - served == set(), "rules for routes that are gone"
    assert [rule for rule, needed in RULES.items() if needed == PUBLIC] == [
        "GET /api/health", "GET /api/auth/status", "POST /api/auth/sign-in"]


def test_a_request_no_rule_covers_needs_full_access():
    assert required_scope("POST", "/api/something/new") == access.FULL
    assert required_scope("GET", "/api/services/supervisor") == access.READ
    assert required_scope("HEAD", "/api/workflows") == access.READ
    # Not a way in: the health check has no POST, and the router says so.
    assert required_scope("POST", "/api/health") == PUBLIC


def test_a_wrong_method_on_a_public_path_is_a_405_not_a_door(client):
    assert signed_out(client).post("/api/health", json={}).status_code == 405
    assert client.delete("/api/auth/sign-in").status_code == 405


# ─── Named tokens ───────────────────────────────────────────────────────


def test_a_token_is_shown_once_and_only_its_digest_is_kept(client):
    value = named_token(client, "Deploy script", "run", expires_in_days=30)
    assert value.startswith("rr_")
    listed = client.get("/api/access/tokens").json()["tokens"]
    assert [(t["name"], t["scope"], t["hint"]) for t in listed] == [("Deploy script", "run", value[-4:])]
    assert "token" not in listed[0] and value not in client.get("/api/access/tokens").text
    with SessionLocal() as db:
        row = db.execute(text("SELECT * FROM access_tokens")).one()
        assert value not in [str(column) for column in row]
        assert access.digest(value) in row


@pytest.mark.parametrize("body, problem", [
    ({"name": " ", "scope": "read"}, "name"),
    ({"name": "x", "scope": "admin"}, "Scope"),
    ({"name": "x", "scope": "read", "expires_in_days": 0}, "between"),
    ({"name": "Owner", "scope": "read"}, "your own sign-in"),
])
def test_a_token_that_makes_no_sense_is_refused(client, body, problem):
    response = client.post("/api/access/tokens", json=body)
    assert response.status_code == 422 and problem in response.json()["detail"]


def test_two_tokens_cannot_share_a_name(client):
    named_token(client, "Deploy script", "run")
    assert client.post("/api/access/tokens", json={"name": "Deploy script", "scope": "read"}).status_code == 422


def test_an_expired_token_is_refused(client):
    value = named_token(client, "Short lived", "read", expires_in_days=1)
    with SessionLocal() as db:
        db.scalars(select(AccessToken)).one().expires_at = now() - timedelta(seconds=1)
        db.commit()
    assert as_token(client, value).get("/api/workflows").status_code == 401


def test_revoking_a_token_signs_out_the_browsers_that_used_it(client):
    value = named_token(client, "Office TV", "read")
    token_id = client.get("/api/access/tokens").json()["tokens"][0]["id"]
    owner = client.headers["Authorization"]
    signed_out(client)
    assert client.post("/api/auth/sign-in", json={"token": value}).json()["name"] == "Office TV"
    session = dict(client.cookies)
    client.cookies.clear()
    client.headers["Authorization"] = owner
    assert client.delete(f"/api/access/tokens/{token_id}").status_code == 204
    signed_out(client)
    client.cookies.update(session)
    assert client.get("/api/workflows").status_code == 401
    assert as_token(client, value).get("/api/workflows").status_code == 401


def test_using_a_token_records_when(client):
    value = named_token(client, "Deploy script", "run")
    owner = client.headers["Authorization"]
    assert client.get("/api/access/tokens").json()["tokens"][0]["last_used_at"] is None
    as_token(client, value).get("/api/workflows")
    client.headers["Authorization"] = owner
    assert client.get("/api/access/tokens").json()["tokens"][0]["last_used_at"] is not None


# ─── The owner's token ──────────────────────────────────────────────────


def test_the_owners_token_is_a_private_file_and_a_new_one_signs_browsers_out(client):
    old = access.sign_in_token()
    path = access.token_path()
    if os.name != "nt":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    signed_out(client)
    client.post("/api/auth/sign-in", json={"token": old})
    assert client.get("/api/workflows").status_code == 200
    with SessionLocal() as db:
        new = access.reset_sign_in_token(db)
    assert new != old and access.sign_in_token() == new
    assert client.get("/api/workflows").status_code == 401
    client.cookies.clear()
    assert client.post("/api/auth/sign-in", json={"token": old}).status_code == 401
    assert client.post("/api/auth/sign-in", json={"token": new}).status_code == 200


def test_a_token_from_the_environment_is_used_and_cannot_be_reset_from_here(client, monkeypatch):
    supplied = access.new_token()
    monkeypatch.setenv("RUNRAIL_TOKEN", supplied)
    from runrail.config import get_settings
    get_settings.cache_clear()
    assert as_token(client, supplied).get("/api/workflows").status_code == 200
    with SessionLocal() as db, pytest.raises(access.AccessError, match="RUNRAIL_TOKEN"):
        access.reset_sign_in_token(db)


def test_the_sign_in_link_keeps_the_token_out_of_what_servers_see():
    link = access.sign_in_url("http://127.0.0.1:8080/", "rr_example")
    assert link == "http://127.0.0.1:8080/sign-in#token=rr_example"


def test_tasks_are_not_started_with_runrails_own_credentials(client, monkeypatch):
    from runrail import variables
    monkeypatch.setenv("RUNRAIL_TOKEN", access.new_token())
    monkeypatch.setenv("RUNRAIL_SECRETS_KEY", "not-shown-to-tasks")
    monkeypatch.setenv("RUNRAIL_PORT", "8080")
    environment = variables.child_environment()
    assert "RUNRAIL_TOKEN" not in environment and "RUNRAIL_SECRETS_KEY" not in environment
    assert environment["RUNRAIL_PORT"] == "8080"


# ─── Starting up ────────────────────────────────────────────────────────


def _settings(monkeypatch, **env):
    from runrail.config import get_settings
    for name, value in env.items():
        monkeypatch.setenv(f"RUNRAIL_{name}", value)
    get_settings.cache_clear()
    return get_settings()


def test_sign_in_can_be_turned_off_only_on_this_machine(client, monkeypatch):
    settings = _settings(monkeypatch, SIGN_IN="false")
    access.check_startup("127.0.0.1", settings)
    access.check_startup("localhost", settings)
    for host in ("0.0.0.0", "10.0.4.12", "::"):
        with pytest.raises(access.AccessError, match="sign-in turned off"):
            access.check_startup(host, settings)
    assert signed_out(client).get("/api/workflows").status_code == 200


def test_a_short_token_or_half_a_certificate_stops_the_start(monkeypatch, tmp_path):
    with pytest.raises(access.AccessError, match="at least 32"):
        access.check_startup("127.0.0.1", _settings(monkeypatch, TOKEN="short"))
    monkeypatch.delenv("RUNRAIL_TOKEN")
    with pytest.raises(access.AccessError, match="both a certificate and its key"):
        access.check_startup("127.0.0.1", _settings(monkeypatch, SSL_CERTFILE=str(tmp_path / "cert.pem")))


def test_start_up_warns_about_plain_http_on_a_network_and_keeps_the_token_out_of_logs(client, monkeypatch, capsys):
    from runrail.cli import _announce
    _announce(_settings(monkeypatch, HOST="0.0.0.0"), open_browser=False)
    shown = capsys.readouterr()
    assert "plain HTTP" in shown.err
    # Not a terminal here, as in a container: the link is asked for, not logged.
    assert "runrail token" in shown.out and access.sign_in_token() not in shown.out + shown.err
    _announce(_settings(monkeypatch, HOST="0.0.0.0", PUBLIC_URL="https://runrail.example.internal"),
              open_browser=False)
    assert "plain HTTP" not in capsys.readouterr().err
    _announce(_settings(monkeypatch, HOST="127.0.0.1"), open_browser=False)
    assert capsys.readouterr().err == ""


def test_runrail_token_prints_a_link_for_the_address_it_last_started_on(client, monkeypatch):
    from typer.testing import CliRunner

    from runrail.cli import _announce, app
    _announce(_settings(monkeypatch, PORT="8791"), open_browser=False)
    monkeypatch.delenv("RUNRAIL_PORT")
    _settings(monkeypatch)
    shown = CliRunner().invoke(app, ["token"]).output.strip()
    assert shown == f"http://127.0.0.1:8791/sign-in#token={access.sign_in_token()}"
    assert CliRunner().invoke(app, ["token", "--plain"]).output.strip() == access.sign_in_token()
    old = access.sign_in_token()
    assert "signed out" in CliRunner().invoke(app, ["token", "--reset"]).output
    assert access.sign_in_token() != old


def test_a_container_goes_by_the_address_people_use_not_the_one_it_listens_on(client, monkeypatch, capsys):
    """In a container RunRail listens on every address whatever the host
    publishes. The shipped compose file publishes the port on the host alone,
    and telling everyone their token can be read "on the network" was wrong
    there. Only an address other machines use says so."""
    from runrail.cli import _announce
    settings = _settings(monkeypatch, HOST="0.0.0.0", CONTAINER="true")
    assert access.on_network(settings) is False
    _announce(settings, open_browser=False)
    assert capsys.readouterr().err == ""
    assert client.get("/api/auth/status").json()["on_network"] is False

    for local in ("http://localhost:8080", "http://127.0.0.1:8080"):
        assert access.on_network(_settings(monkeypatch, PUBLIC_URL=local)) is False

    shared = _settings(monkeypatch, PUBLIC_URL="http://10.0.0.12:8080")
    assert access.on_network(shared) is True
    _announce(shared, open_browser=False)
    warned = capsys.readouterr().err
    assert "http://10.0.0.12:8080 over plain HTTP" in warned and "--ssl-certfile" not in warned
    assert client.get("/api/auth/status").json()["on_network"] is True

    _announce(_settings(monkeypatch, PUBLIC_URL="https://runrail.example.internal"), open_browser=False)
    assert capsys.readouterr().err == ""


def test_outside_a_container_the_listening_address_still_decides(monkeypatch):
    assert access.on_network(_settings(monkeypatch, HOST="0.0.0.0")) is True
    assert access.on_network(_settings(monkeypatch, HOST="127.0.0.1")) is False
