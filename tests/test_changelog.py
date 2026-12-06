"""The change log: every change to what RunRail is set up to do leaves an
entry saying who made it and what it was before, and nothing secret is in it.

The `client` fixture is signed in as the owner."""

import json
import sys
from datetime import timedelta

import pytest
from sqlalchemy import select, text, update
from test_access import as_token, named_token, signed_out
from test_interactions import execute_next_run, make_shell_task, make_workflow, start_run

from runrail import access, changelog
from runrail.db import SessionLocal
from runrail.models import Change, WorkflowRun, now

#: Made up for these tests; nothing here is a real credential.
HOOK = "https://hooks.example.invalid/services/not-a-real-hook"
SECRET = "example-secret-value-not-real"


def entries(client, **filters) -> list[dict]:
    response = client.get("/api/change-log", params={"limit": 200, **filters})
    assert response.status_code == 200, response.text
    return response.json()["entries"]


def latest(client, **filters) -> dict:
    return entries(client, **filters)[0]


def said(entry: dict) -> tuple[str, str, str | None]:
    return entry["action"], entry["kind"], entry["name"]


def everything_stored() -> str:
    with SessionLocal() as db:
        rows = db.execute(text("SELECT * FROM change_log")).all()
    return json.dumps([list(map(str, row)) for row in rows], ensure_ascii=False)


# ─── What is recorded ───────────────────────────────────────────────────


def test_a_workflow_and_its_tasks_are_recorded_with_what_changed(client):
    workflow = make_workflow(client, "nightly", description="Loads sales")
    created = latest(client)
    assert said(created) == ("created", "workflow", "nightly")
    assert created["who"] == access.OWNER and created["source"] == "api" and created["token_id"] is None
    assert created["before"] is None and created["after"]["description"] == "Loads sales"

    task = make_shell_task(client, workflow["id"], "load", "python load.py")
    assert said(latest(client)) == ("created", "task", "nightly / load")

    client.put(f"/api/tasks/{task['id']}", json={"name": "load", "task_type": "shell",
                                                 "command": "python load.py --full"})
    edit = latest(client)
    assert said(edit) == ("updated", "task", "nightly / load")
    # Only the field that changed, as it was and as it is.
    assert edit["before"] == {"command": "python load.py"}
    assert edit["after"] == {"command": "python load.py --full"}

    client.put(f"/api/workflows/{workflow['id']}", json={"name": "nightly", "schedule_cron": "0 6 * * *"})
    edit = latest(client)
    assert edit["before"]["schedule_cron"] is None and edit["after"]["schedule_cron"] == "0 6 * * *"

    client.delete(f"/api/tasks/{task['id']}")
    gone = latest(client)
    assert said(gone) == ("deleted", "task", "nightly / load")
    assert gone["before"]["command"] == "python load.py --full" and gone["after"] is None

    client.delete(f"/api/workflows/{workflow['id']}")
    assert said(latest(client)) == ("deleted", "workflow", "nightly")


def test_saving_a_form_as_it_was_opened_records_nothing(client):
    workflow = make_workflow(client, "steady")
    count = len(entries(client))
    assert client.put(f"/api/workflows/{workflow['id']}", json={"name": "steady"}).status_code == 200
    assert len(entries(client)) == count


def test_what_a_workflow_points_at_is_recorded_by_name(client):
    project = client.post("/api/projects", json={"name": "sales", "root_path": "/srv/sales"}).json()
    first = make_workflow(client, "extract")
    second = make_workflow(client, "report")
    client.put(f"/api/workflows/{second['id']}", json={"name": "report", "project_id": project["id"],
                                                       "after": [first["id"]]})
    edit = latest(client)
    assert edit["after"] == {"project": "sales", "after": ["extract"]}


def test_projects_environments_and_services_are_recorded(client):
    project = client.post("/api/projects", json={"name": "sales", "root_path": "/srv/sales"}).json()
    assert said(latest(client)) == ("created", "project", "sales")
    client.put(f"/api/projects/{project['id']}", json={"name": "sales", "root_path": "/srv/sales-2"})
    assert latest(client)["after"] == {"root_path": "/srv/sales-2"}

    environment = client.post("/api/environments", json={"name": "plain", "env_type": "python", "executable": sys.executable}).json()
    assert said(latest(client)) == ("created", "environment", "plain")
    client.put(f"/api/environments/{environment['id']}", json={"description": "The machine's own"})
    assert latest(client)["after"] == {"description": "The machine's own"}

    service = client.post("/api/services", json={"name": "sync", "command": "python sync.py"}).json()
    assert said(latest(client)) == ("created", "service", "sync")
    client.put(f"/api/services/{service['id']}", json={"name": "sync", "command": "python sync.py --fast"})
    assert latest(client)["before"] == {"command": "python sync.py"}

    for path, kind, name in ((f"/api/services/{service['id']}", "service", "sync"),
                             (f"/api/environments/{environment['id']}", "environment", "plain"),
                             (f"/api/projects/{project['id']}", "project", "sales")):
        assert client.delete(path).status_code == 204
        assert said(latest(client)) == ("deleted", kind, name)


def test_settings_saved_from_the_page_are_recorded(client):
    client.put("/api/settings", json={"worker_concurrency": 6, "notify_webhook_url": HOOK})
    saved = latest(client)
    assert said(saved) == ("updated", "settings", "Settings")
    assert saved["before"] == {"worker_concurrency": 4, "notify_webhook_url": None}
    assert saved["after"] == {"worker_concurrency": 6, "notify_webhook_url": "https://hooks.example.invalid/…"}


def test_pausing_and_resuming_is_recorded_for_a_workflow_and_for_everything(client):
    workflow = make_workflow(client, "nightly")
    client.post(f"/api/workflows/{workflow['id']}/schedule", json={"enabled": False})
    paused = latest(client)
    assert said(paused) == ("paused", "workflow", "nightly")
    assert paused["before"] == {"enabled": True} and paused["after"] == {"enabled": False}
    client.post(f"/api/workflows/{workflow['id']}/schedule", json={"enabled": True})
    assert said(latest(client)) == ("resumed", "workflow", "nightly")

    client.post(f"/api/workflows/{workflow['id']}/snooze", params={"minutes": 30, "pause_runs": True})
    assert said(latest(client)) == ("snoozed", "workflow", "nightly")
    client.delete(f"/api/workflows/{workflow['id']}/snooze")
    assert said(latest(client)) == ("snooze ended", "workflow", "nightly")

    client.post("/api/system/pause", json={"paused": True})
    assert said(latest(client)) == ("paused", "system", "RunRail")
    count = len(entries(client))
    client.post("/api/system/pause", json={"paused": True})  # already paused: nothing new
    assert len(entries(client)) == count
    client.post("/api/system/pause", json={"paused": False})
    assert said(latest(client)) == ("resumed", "system", "RunRail")


def test_tokens_made_and_revoked_are_recorded_without_the_token(client):
    value = named_token(client, "Deploy script", "run", expires_in_days=30)
    made = latest(client)
    assert said(made) == ("token made", "token", "Deploy script")
    assert made["after"]["scope"] == "run" and made["after"]["expires_at"]
    token_id = client.get("/api/access/tokens").json()["tokens"][0]["id"]
    client.delete(f"/api/access/tokens/{token_id}")
    assert said(latest(client)) == ("token revoked", "token", "Deploy script")
    stored = everything_stored()
    assert value not in stored and value[-4:] not in stored and access.digest(value) not in stored


def test_a_failed_sign_in_is_recorded_without_what_was_tried(client):
    owner = client.headers["Authorization"]
    signed_out(client)
    assert client.post("/api/auth/sign-in", json={"token": "rr_a-wrong-guess-at-the-token"}).status_code == 401
    client.headers["Authorization"] = owner
    failed = latest(client)
    assert said(failed) == ("sign-in failed", "access", None)
    assert failed["who"] == changelog.NOBODY and failed["source"] == "api"
    assert failed["after"] == {"address": "testclient"}
    assert "a-wrong-guess" not in everything_stored()


def test_a_run_of_wrong_tokens_is_two_entries_not_one_per_attempt(client):
    """The first wrong token from an address, and the one that reaches the
    limit. Attempts past it are turned away unchecked and not written."""
    from runrail.api.routes_access import MAX_FAILURES
    owner = client.headers["Authorization"]
    signed_out(client)
    for attempt in range(MAX_FAILURES + 5):
        client.post("/api/auth/sign-in", json={"token": f"rr_wrong-{attempt}"})
    client.headers["Authorization"] = owner
    entries = [e for e in client.get("/api/change-log").json()["entries"] if e["action"] == "sign-in failed"]
    assert [e["after"] for e in reversed(entries)] == [
        {"address": "testclient"}, {"address": "testclient", "attempts": MAX_FAILURES}]


def test_an_approval_and_a_rejection_are_recorded_with_the_note(client):
    workflow = make_workflow(client, "release")
    make_shell_task(client, workflow["id"], "publish", "echo out", requires_approval=True)
    for decision, note in (("approve", "Checked the numbers"), ("reject", "Not today")):
        run_id = start_run(client, workflow["id"])
        execute_next_run(client)
        gate = next(g for g in client.get("/api/approvals").json() if g["run_id"] == run_id)
        response = client.post(f"/api/task-runs/{gate['task_run_id']}/{decision}", json={"note": note})
        assert response.status_code == 200, response.text
        decided = latest(client)
        assert said(decided) == (f"{decision}ed" if decision == "reject" else "approved", "run",
                                 f"release #{run_id} / publish")
        assert decided["after"] == {"note": note} and decided["workflow_id"] == workflow["id"]
        execute_next_run(client)


def test_applying_a_file_records_the_file_and_each_thing_it_changed(client):
    from runrail.workflow_io import apply_workflows
    document = {"workflows": [{"name": "from-file", "tasks": [
        {"name": "one", "task_type": "shell", "command": "echo one"}]}]}
    with SessionLocal() as db:
        apply_workflows(db, document, source="flows.yml")
    recorded = {said(entry) for entry in entries(client)}
    assert {("file applied", "configuration", "flows.yml"), ("created", "workflow", "from-file"),
            ("created", "task", "from-file / one")} <= recorded

    document["workflows"][0]["tasks"][0]["command"] = "echo two"
    with SessionLocal() as db:
        apply_workflows(db, document, source="flows.yml")
    edit = latest(client, kind="task")
    assert edit["before"] == {"command": "echo one"} and edit["after"] == {"command": "echo two"}
    # Called outside a request, as the runrail command does.
    assert edit["source"] == "cli" and edit["who"] == changelog.os_account()


def test_restoring_a_backups_configuration_is_recorded(client):
    make_workflow(client, "kept")
    backup = client.get("/api/system/backup").content
    response = client.post("/api/system/restore", content=backup, headers={"Content-Type": "application/zip"})
    assert response.status_code == 200, response.text
    restored = latest(client, kind="configuration")
    assert restored["action"] == "backup restored" and restored["who"] == access.OWNER


def test_restoring_the_database_from_the_command_line_is_recorded_in_it(client, monkeypatch):
    from pathlib import Path

    from runrail import cli
    monkeypatch.setattr(changelog, "os_account", lambda: "ops")
    cli._note_restore(Path("runrail-backup.zip"), {"created_at": "2026-11-01T06:00:00+00:00",
                                                   "runrail_version": "0.9.1"})
    restored = latest(client)
    assert said(restored) == ("backup restored", "database", "runrail-backup.zip")
    assert restored["who"] == "ops" and restored["source"] == "cli"
    assert restored["after"]["runrail_version"] == "0.9.1"


def test_a_file_that_is_refused_records_nothing(client):
    from runrail.workflow_io import apply_workflows
    with SessionLocal() as db, pytest.raises(ValueError):
        apply_workflows(db, {"workflows": [{"tasks": []}]}, source="broken.yml")
    assert entries(client) == []


# ─── Who ────────────────────────────────────────────────────────────────


def test_a_change_made_with_a_token_names_the_token(client):
    value = named_token(client, "Deploy script", "full")
    token_id = client.get("/api/access/tokens").json()["tokens"][0]["id"]
    make_workflow(as_token(client, value), "by-script")
    made = latest(client)
    assert made["who"] == "Deploy script" and made["token_id"] == token_id and made["source"] == "api"


def test_with_sign_in_off_changes_are_by_this_computer(client, monkeypatch):
    monkeypatch.setenv("RUNRAIL_SIGN_IN", "false")
    from runrail.config import get_settings
    get_settings.cache_clear()
    make_workflow(signed_out(client), "local")
    assert latest(client)["who"] == access.LOCAL.name


def test_the_command_line_is_recorded_under_the_os_account(client, tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from runrail.cli import app
    monkeypatch.setattr(changelog, "os_account", lambda: "ops")
    file = tmp_path / "flows.yml"
    file.write_text("workflows:\n  - name: from-cli\n    tasks:\n"
                    "      - {name: one, task_type: shell, command: echo one}\n", encoding="utf-8")
    runner = CliRunner()
    assert runner.invoke(app, ["apply", str(file)]).exit_code == 0
    applied = latest(client, kind="configuration")
    assert said(applied) == ("file applied", "configuration", "flows.yml")
    assert applied["who"] == "ops" and applied["source"] == "cli"

    assert runner.invoke(app, ["token", "--reset", "--plain"]).exit_code == 0
    with SessionLocal() as db:
        reset = db.scalar(select(Change).order_by(Change.id.desc()).limit(1))
    assert (reset.action, reset.who, reset.source) == ("sign-in link reset", "ops", "cli")


# ─── Who started a run ──────────────────────────────────────────────────


def test_a_run_says_who_started_it(client, monkeypatch):
    workflow = make_workflow(client, "nightly")
    make_shell_task(client, workflow["id"], "load", "echo ok")
    by_owner = start_run(client, workflow["id"])
    assert client.get(f"/api/runs/{by_owner}").json()["started_by"] == access.OWNER

    owner = client.headers["Authorization"]
    value = named_token(client, "Deploy script", "run")
    by_token = start_run(as_token(client, value), workflow["id"])
    client.headers["Authorization"] = owner
    assert client.get(f"/api/runs/{by_token}").json()["started_by"] == "Deploy script"
    execute_next_run(client); execute_next_run(client)
    retried = client.post(f"/api/runs/{by_owner}/retry").json()
    assert retried["started_by"] == access.OWNER

    from typer.testing import CliRunner

    from runrail.cli import app
    monkeypatch.setattr(changelog, "os_account", lambda: "ops")
    assert CliRunner().invoke(app, ["run", "nightly"]).exit_code == 0
    newest = client.get("/api/runs", params={"workflow_id": workflow["id"], "limit": 1}).json()[0]
    assert (newest["trigger_type"], newest["started_by"]) == ("cli", "ops")


def test_a_scheduled_or_chained_run_names_nobody(client):
    from runrail.scheduler.service import enqueue_scheduled
    workflow = make_workflow(client, "clockwork", schedule_cron="0 6 * * *")
    make_shell_task(client, workflow["id"], "tick", "echo ok")
    enqueue_scheduled(workflow["id"])
    run = client.get("/api/runs", params={"workflow_id": workflow["id"]}).json()[0]
    assert run["trigger_type"] == "schedule" and run["started_by"] is None
    # Runs are not entries: the log holds the workflow and its task, no more.
    assert {entry["kind"] for entry in entries(client)} == {"workflow", "task"}


# ─── What is never written ──────────────────────────────────────────────


def test_a_variable_is_recorded_by_name_and_never_by_value(client):
    plain = client.post("/api/variables", json={"name": "REGION", "value": "eu-west-plain-value"}).json()["saved"]
    made = latest(client)
    assert said(made) == ("created", "variable", "REGION")
    assert made["after"] == {"name": "REGION", "secret": False, "available_to": "everything"}

    client.patch(f"/api/variables/{plain['id']}", json={"value": "us-east-plain-value"})
    edit = latest(client)
    assert edit["before"] == {"value": changelog.HIDDEN} and edit["after"] == {"value": changelog.CHANGED}

    secret = client.post("/api/variables", json={"name": "API_KEY", "value": SECRET, "secret": True}).json()["saved"]
    assert latest(client)["after"] == {"name": "API_KEY", "secret": True, "available_to": "everything"}
    client.patch(f"/api/variables/{secret['id']}", json={"value": SECRET + "-rotated"})
    assert latest(client)["after"] == {"value": changelog.CHANGED}
    client.patch(f"/api/variables/{plain['id']}", json={"secret": True})
    assert latest(client)["after"] == {"secret": True, "value": changelog.CHANGED}
    client.delete(f"/api/variables/{secret['id']}")
    assert latest(client)["before"] == {"name": "API_KEY", "secret": True, "available_to": "everything"}

    stored = everything_stored()
    for value in ("eu-west-plain-value", "us-east-plain-value", SECRET):
        assert value not in stored
    # Nor the encrypted form: there is nothing here to take away and work on.
    with SessionLocal() as db:
        for (ciphertext,) in db.execute(text("SELECT value FROM variables")):
            assert ciphertext not in stored


def test_webhooks_are_kept_as_their_host_and_environment_values_blanked(client):
    workflow = make_workflow(client, "alerting", notify_webhook_url=HOOK)
    assert latest(client)["after"]["notify_webhook_url"] == "https://hooks.example.invalid/…"
    client.put(f"/api/workflows/{workflow['id']}", json={"name": "alerting", "notify_webhook_url": HOOK + "-2"})
    # Same host, so the entry has to say the address changed.
    assert latest(client)["after"] == {"notify_webhook_url": "https://hooks.example.invalid/… (changed)"}

    service = client.post("/api/services", json={
        "name": "sync", "command": "python sync.py", "notify_webhook_url": HOOK,
        "env_vars_json": {"REGION": "eu-env-value", "MODE": "fast-env-value"}}).json()
    made = latest(client)
    assert made["after"]["env_vars"] == {"REGION": changelog.HIDDEN, "MODE": changelog.HIDDEN}
    client.put(f"/api/services/{service['id']}", json={
        "name": "sync", "command": "python sync.py",
        "env_vars_json": {"REGION": "us-env-value", "MODE": "fast-env-value", "EXTRA": "new-env-value"}})
    edit = latest(client)
    assert edit["before"] == {"env_vars": {"REGION": changelog.HIDDEN, "MODE": changelog.HIDDEN}}
    assert edit["after"] == {"env_vars": {"REGION": changelog.CHANGED, "MODE": changelog.HIDDEN,
                                          "EXTRA": changelog.HIDDEN}}

    environment = client.post("/api/environments", json={
        "name": "plain", "env_type": "python", "executable": sys.executable,
        "env_vars_json": {"TOKEN": "pasted-env-value"}}).json()
    assert latest(client)["after"]["env_vars"] == {"TOKEN": changelog.HIDDEN}
    client.delete(f"/api/environments/{environment['id']}")

    stored = everything_stored()
    for value in ("not-a-real-hook", "eu-env-value", "us-env-value", "fast-env-value", "new-env-value",
                  "pasted-env-value"):
        assert value not in stored


def test_a_secret_pasted_into_a_command_is_masked_in_the_entry(client):
    client.post("/api/variables", json={"name": "API_KEY", "value": SECRET, "secret": True})
    workflow = make_workflow(client, "careless")
    make_shell_task(client, workflow["id"], "call", f"curl -H 'X-Key: {SECRET}' https://example.invalid")
    assert latest(client)["after"]["command"] == "curl -H 'X-Key: ••••••' https://example.invalid"
    assert SECRET not in everything_stored()


# ─── Reading it ─────────────────────────────────────────────────────────


def test_only_full_access_reads_the_change_log(client):
    workflow = make_workflow(client, "nightly")
    owner = client.headers["Authorization"]
    for scope in ("read", "run"):
        client.headers["Authorization"] = owner
        value = named_token(client, f"{scope} token", scope)
        as_token(client, value)
        for path in ("/api/change-log", f"/api/workflows/{workflow['id']}/history"):
            response = client.get(path)
            assert response.status_code == 403, (scope, path)
            assert "full access" in response.json()["detail"]
    client.headers["Authorization"] = owner
    value = named_token(client, "auditor", "full")
    assert as_token(client, value).get("/api/change-log").status_code == 200
    assert signed_out(client).get("/api/change-log").status_code == 401


def test_the_log_filters_by_kind_thing_who_name_and_time(client):
    first = make_workflow(client, "alpha")
    make_workflow(client, "beta")
    client.post("/api/projects", json={"name": "alpha-project", "root_path": "/srv/a"})
    value = named_token(client, "Deploy script", "full")
    owner = client.headers["Authorization"]
    make_workflow(as_token(client, value), "gamma")
    client.headers["Authorization"] = owner

    assert {e["name"] for e in entries(client, kind="workflow")} == {"alpha", "beta", "gamma"}
    assert [e["name"] for e in entries(client, kind="workflow", thing_id=first["id"])] == ["alpha"]
    assert [e["name"] for e in entries(client, who="Deploy script")] == ["gamma"]
    assert {e["name"] for e in entries(client, name="ALPHA")} == {"alpha", "alpha-project"}
    assert entries(client, name="100%") == []

    with SessionLocal() as db:
        db.execute(update(Change).where(Change.thing_name == "alpha").values(at=now() - timedelta(days=3)))
        db.commit()
    cutoff = (now() - timedelta(days=1)).isoformat()
    assert "alpha" not in {e["name"] for e in entries(client, since=cutoff)}
    assert [e["name"] for e in entries(client, until=cutoff)] == ["alpha"]

    listing = client.get("/api/change-log").json()
    assert listing["kinds"] == ["project", "token", "workflow"]
    assert listing["people"] == ["Deploy script", access.OWNER]


def test_the_log_is_read_a_page_at_a_time_newest_first(client):
    for index in range(5):
        make_workflow(client, f"flow-{index}")
    page = client.get("/api/change-log", params={"limit": 2}).json()
    assert [e["name"] for e in page["entries"]] == ["flow-4", "flow-3"]
    page = client.get("/api/change-log", params={"limit": 2, "before": page["next_before"]}).json()
    assert [e["name"] for e in page["entries"]] == ["flow-2", "flow-1"]
    page = client.get("/api/change-log", params={"limit": 2, "before": page["next_before"]}).json()
    assert [e["name"] for e in page["entries"]] == ["flow-0"] and page["next_before"] is None


def test_a_workflows_history_is_its_own_changes_and_its_tasks(client):
    workflow = make_workflow(client, "nightly")
    other = make_workflow(client, "other")
    task = make_shell_task(client, workflow["id"], "load", "python old.py")
    make_shell_task(client, other["id"], "elsewhere", "echo no")
    client.put(f"/api/tasks/{task['id']}", json={"name": "load", "task_type": "shell", "command": "python new.py"})
    history = client.get(f"/api/workflows/{workflow['id']}/history").json()["entries"]
    assert [said(entry) for entry in history] == [
        ("updated", "task", "nightly / load"), ("created", "task", "nightly / load"),
        ("created", "workflow", "nightly")]
    assert history[0]["before"] == {"command": "python old.py"}
    assert history[0]["after"] == {"command": "python new.py"}
    assert client.get("/api/workflows/9999/history").status_code == 404


def test_entries_cannot_be_changed_through_the_api(client):
    make_workflow(client, "nightly")
    entry = latest(client)
    for method in ("post", "put", "patch", "delete"):
        for path in ("/api/change-log", f"/api/change-log/{entry['id']}"):
            response = client.request(method, path, json={"who": "Somebody else"})
            assert response.status_code in (404, 405), (method, path, response.status_code)
    assert latest(client) == entry
    # Nothing the app serves writes to it: reading is the only route there is.
    paths = client.get("/openapi.json").json()["paths"]
    assert {path: sorted(methods) for path, methods in paths.items() if "change-log" in path or "history" in path} == {
        "/api/change-log": ["get"], "/api/workflows/{workflow_id}/history": ["get"]}


# ─── How long it is kept ────────────────────────────────────────────────


def _age_entry(name: str, days: int) -> None:
    with SessionLocal() as db:
        db.execute(update(Change).where(Change.thing_name == name).values(at=now() - timedelta(days=days)))
        db.commit()


def test_entries_are_kept_a_year_unless_the_setting_says_otherwise(client):
    setting = next(s for s in client.get("/api/settings").json()["settings"] if s["key"] == "change_log_days")
    assert setting["value"] == 365 and setting["title"] == "Keep the change log for"
    for name in ("recent", "last-spring", "long-ago"):
        make_workflow(client, name)
    _age_entry("last-spring", 200)
    _age_entry("long-ago", 400)
    with SessionLocal() as db:
        assert changelog.prune(db) == 1
    assert {e["name"] for e in entries(client, kind="workflow")} == {"recent", "last-spring"}


def test_the_cleanup_pass_prunes_the_change_log_even_with_run_retention_off(client):
    from runrail.scheduler.service import SchedulerService
    make_workflow(client, "long-ago")
    _age_entry("long-ago", 400)
    SchedulerService._cleanup()
    assert entries(client, kind="workflow") == []


def test_a_shorter_keep_time_applies_when_it_is_saved_and_empty_keeps_everything(client):
    make_workflow(client, "last-spring")
    _age_entry("last-spring", 200)
    assert client.put("/api/settings", json={"change_log_days": None}).status_code == 200
    with SessionLocal() as db:
        assert changelog.prune(db) == 0
    assert client.put("/api/settings", json={"change_log_days": 90}).status_code == 200
    assert entries(client, kind="workflow") == []
    # The save that shortened it is itself on record.
    assert latest(client)["after"] == {"change_log_days": 90}
    assert client.put("/api/settings", json={"change_log_days": 0}).status_code == 422


def test_run_retention_leaves_the_change_log_alone(client):
    from runrail.maintenance import cleanup_runs
    workflow = make_workflow(client, "nightly")
    make_shell_task(client, workflow["id"], "load", "echo ok")
    for _ in range(2):
        start_run(client, workflow["id"])
        execute_next_run(client)
    with SessionLocal() as db:
        db.execute(update(WorkflowRun).values(finished_at=now() - timedelta(days=60)))
        db.commit()
        assert cleanup_runs(db, 30).runs_deleted == 1
    assert len(entries(client)) == 2
