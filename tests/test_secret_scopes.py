"""Where a variable is available, secret references, project variables, what
an export needs, what a run received, and the clean task environment."""

import json
import sys

import pytest
from test_access import as_token, named_token
from typer.testing import CliRunner

from runrail import notify, variables
from runrail.cli import app
from runrail.db import SessionLocal
from runrail.masking import MASK
from runrail.models import Service, ServiceSession, Variable
from runrail.schemas import HIDDEN
from runrail.services import process
from runrail.worker.queue import claim_next_run
from runrail.worker.service import execute_workflow_run
from runrail.workflow_io import apply_workflows, export_workflows

#: Made-up values, long enough to be masked.
SECRET = "example-only-value-one"
OTHER = "example-only-value-two"
NOWHERE = {"everything": False}

PRINT_ENV = "import os; print(sorted(k + '=' + v for k, v in os.environ.items()))"


def _python(code: str) -> str:
    assert '"' not in code
    return f'"{sys.executable}" -c "{code}"'


def add(client, name, value, secret=False, **extra):
    response = client.post("/api/variables", json={"name": name, "value": value, "secret": secret, **extra})
    assert response.status_code == 201, response.text
    return response.json()["saved"]


def make_workflow(client, name, command=None, **extra):
    workflow = client.post("/api/workflows", json={"name": name, "enabled": True, **extra}).json()
    response = client.post(f"/api/workflows/{workflow['id']}/tasks", json={
        "name": "t", "task_type": "shell", "command": command or _python(PRINT_ENV),
        "depends_on_json": [], "retries": 0, "retry_delay_seconds": 0})
    assert response.status_code == 201, response.text
    return workflow


def run(client, workflow):
    run_id = client.post(f"/api/workflows/{workflow['id']}/run", json={"parameters": {}}).json()["id"]
    with SessionLocal() as db:
        execute_workflow_run(db, claim_next_run(db))
    return client.get(f"/api/runs/{run_id}").json()


def stdout(client, finished):
    return client.get(f"/api/task-runs/{finished['task_runs'][0]['id']}/stdout").text


def launch(service_id):
    with SessionLocal() as db:
        return process.launch_spec(db, db.get(Service, service_id))


def project(client, tmp_path, name="etl"):
    return client.post("/api/projects", json={"name": name, "root_path": str(tmp_path)}).json()


# ─── Where it is available ──────────────────────────────────────────────


def test_a_variable_saved_without_a_choice_is_available_to_everything(client):
    saved = add(client, "REGION", "eu-west")
    assert saved["available_to"] == {"everything": True, "projects": [], "workflows": [], "services": []}
    assert saved["project_id"] is None and saved["last_received_at"] is None


def test_a_secret_limited_to_a_workflow_reaches_only_its_tasks(client):
    chosen = make_workflow(client, "chosen")
    other = make_workflow(client, "other")
    add(client, "DB_PASSWORD", SECRET, secret=True,
        available_to={"everything": False, "workflows": [chosen["id"]]})
    add(client, "REGION", "eu-west")
    assert "DB_PASSWORD=" in stdout(client, run(client, chosen))
    elsewhere = stdout(client, run(client, other))
    assert "DB_PASSWORD" not in elsewhere and "REGION=eu-west" in elsewhere


def test_a_secret_out_of_scope_is_absent_but_still_masked_in_output(client):
    add(client, "DB_PASSWORD", SECRET, secret=True, available_to=NOWHERE)
    # The task was not given the secret, and prints its value all the same.
    workflow = make_workflow(client, "leaky", _python(
        f"import os; print('has=' + str('DB_PASSWORD' in os.environ)); print('{SECRET}')"))
    finished = run(client, workflow)
    assert finished["status"] == "success"
    text = stdout(client, finished)
    assert "has=False" in text
    assert SECRET not in text and MASK in text
    assert SECRET not in (finished["task_runs"][0]["rendered_command"] or "")


def test_scope_is_applied_to_services(client, tmp_path):
    inside = client.post("/api/services", json={"name": "inside", "command": "echo hi"}).json()
    outside = client.post("/api/services", json={"name": "outside", "command": "echo hi"}).json()
    add(client, "API_TOKEN", SECRET, secret=True,
        available_to={"everything": False, "services": [inside["id"]]})
    assert launch(inside["id"]).env["API_TOKEN"] == SECRET
    assert "API_TOKEN" not in launch(outside["id"]).env


def test_a_variable_limited_to_a_project_reaches_its_workflows_and_services(client, tmp_path):
    etl = project(client, tmp_path)
    add(client, "WAREHOUSE", "etl-only", available_to={"everything": False, "projects": [etl["id"]]})
    inside = make_workflow(client, "inside", project_id=etl["id"])
    outside = make_workflow(client, "outside")
    assert "WAREHOUSE=etl-only" in stdout(client, run(client, inside))
    assert "WAREHOUSE" not in stdout(client, run(client, outside))
    service = client.post("/api/services", json={"name": "api", "command": "echo hi",
                                                 "project_id": etl["id"]}).json()
    assert launch(service["id"]).env["WAREHOUSE"] == "etl-only"


def test_where_it_is_available_can_be_changed_and_is_checked(client):
    workflow = make_workflow(client, "chosen")
    saved = add(client, "REGION", "eu-west")
    changed = client.patch(f"/api/variables/{saved['id']}", json={
        "available_to": {"everything": False, "workflows": [workflow["id"]]}})
    assert changed.status_code == 200
    row = changed.json()["variables"][0]
    assert row["available_to"] == {"everything": False, "projects": [], "workflows": [workflow["id"]],
                                   "services": []}
    assert changed.json()["places"]["workflows"] == [{"id": workflow["id"], "name": "chosen"}]
    refused = client.patch(f"/api/variables/{saved['id']}", json={
        "available_to": {"everything": False, "workflows": [9999]}})
    assert refused.status_code == 422 and "No workflow with id 9999" in refused.text
    assert client.patch(f"/api/variables/{saved['id']}",
                        json={"available_to": {"everywhere": True}}).status_code == 422


# ─── Project variables and the order of precedence ──────────────────────


def test_precedence_is_global_then_project_then_environment_then_service(client, tmp_path):
    etl = project(client, tmp_path)
    for name in ("A", "B", "C", "D"):
        add(client, f"LEVEL_{name}", "global")
    for name in ("B", "C", "D"):
        add(client, f"LEVEL_{name}", "project", project_id=etl["id"])
    environment = client.post("/api/environments", json={
        "name": "shell-env", "env_type": "system", "executable": sys.executable,
        "env_vars_json": {"LEVEL_C": "environment", "LEVEL_D": "environment"}}).json()
    service = client.post("/api/services", json={
        "name": "api", "command": "echo hi", "project_id": etl["id"],
        "environment_id": environment["id"], "env_vars_json": {"LEVEL_D": "service"}}).json()
    env = launch(service["id"]).env
    assert [env[f"LEVEL_{name}"] for name in "ABCD"] == ["global", "project", "environment", "service"]

    workflow = make_workflow(client, "wf", project_id=etl["id"], default_environment_id=environment["id"])
    text = stdout(client, run(client, workflow))
    for expected in ("LEVEL_A=global", "LEVEL_B=project", "LEVEL_C=environment", "LEVEL_D=environment"):
        assert expected in text

    outside = make_workflow(client, "outside")
    assert "LEVEL_B=global" in stdout(client, run(client, outside))


def test_the_list_says_where_a_more_specific_value_takes_over(client, tmp_path):
    etl = project(client, tmp_path)
    add(client, "REGION", "global")
    add(client, "REGION", "project", project_id=etl["id"])
    client.post("/api/services", json={"name": "api", "command": "echo hi",
                                       "env_vars_json": {"REGION": "service"}})
    listing = client.get("/api/variables").json()["variables"]
    assert [(v["name"], v["project"]) for v in listing] == [("REGION", None), ("REGION", "etl")]
    assert listing[0]["overridden_in"] == ["project etl", "service api"]
    # The service is not in the project, so the project's own value is never set against it.
    assert listing[1]["overridden_in"] == []
    assert listing[1]["available_to"]["everything"] is False


def test_a_project_may_repeat_a_global_name_but_not_its_own(client, tmp_path):
    etl = project(client, tmp_path)
    add(client, "REGION", "global")
    add(client, "REGION", "project", project_id=etl["id"])
    again = client.post("/api/variables", json={"name": "region", "value": "x", "project_id": etl["id"]})
    assert again.status_code == 422 and "Project etl already has a variable called region" in again.text
    missing = client.post("/api/variables", json={"name": "X", "value": "1", "project_id": 9999})
    assert missing.status_code == 422


def test_deleting_a_project_takes_its_variables_with_it(client, tmp_path):
    etl = project(client, tmp_path)
    add(client, "REGION", "project", project_id=etl["id"])
    assert client.delete(f"/api/projects/{etl['id']}").status_code == 204
    assert client.get("/api/variables").json()["variables"] == []


# ─── References ─────────────────────────────────────────────────────────


def test_a_service_value_can_refer_to_a_secret_and_the_api_shows_only_the_reference(client):
    add(client, "API_TOKEN", SECRET, secret=True, available_to=NOWHERE)
    service = client.post("/api/services", json={
        "name": "api", "command": "echo hi",
        "env_vars_json": {"UPSTREAM_AUTH": "Bearer {{ secrets.API_TOKEN }}"}}).json()
    spec = launch(service["id"])
    assert spec.env["UPSTREAM_AUTH"] == f"Bearer {SECRET}"
    # Available to nothing on its own: it arrives only under the name that refers to it.
    assert "API_TOKEN" not in spec.env
    shown = client.get(f"/api/services/{service['id']}").text
    assert "{{ secrets.API_TOKEN }}" in shown and SECRET not in shown
    row = client.get("/api/variables").json()["variables"][0]
    assert row["referred_in"] == ["service api"]


def test_an_environment_value_can_refer_to_a_secret(client):
    add(client, "DB_PASSWORD", SECRET, secret=True, available_to=NOWHERE)
    environment = client.post("/api/environments", json={
        "name": "shell-env", "env_type": "system", "executable": sys.executable,
        "env_vars_json": {"PGPASSWORD": "{{ secrets.DB_PASSWORD }}"}}).json()
    workflow = make_workflow(client, "wf", _python(
        "import os; print('same=' + str(os.environ['PGPASSWORD'] == '" + SECRET + "'))"),
        default_environment_id=environment["id"])
    finished = run(client, workflow)
    assert "same=True" in stdout(client, finished)
    assert SECRET not in client.get(f"/api/environments/{environment['id']}").text
    assert finished["task_runs"][0]["received_json"] == {"variables": [], "secrets": ["DB_PASSWORD"]}


def test_a_reference_means_the_projects_own_secret_when_it_has_one(client, tmp_path):
    etl = project(client, tmp_path)
    add(client, "API_TOKEN", SECRET, secret=True, available_to=NOWHERE)
    add(client, "API_TOKEN", OTHER, secret=True, project_id=etl["id"])
    values = {"env_vars_json": {"AUTH": "{{ secrets.API_TOKEN }}"}}
    inside = client.post("/api/services", json={"name": "inside", "command": "echo hi",
                                                "project_id": etl["id"], **values}).json()
    outside = client.post("/api/services", json={"name": "outside", "command": "echo hi", **values}).json()
    assert launch(inside["id"]).env["AUTH"] == OTHER
    assert launch(outside["id"]).env["AUTH"] == SECRET


def test_alert_addresses_can_refer_to_a_secret(client, monkeypatch):
    posted = []
    monkeypatch.setattr(notify, "deliver", lambda url, text, **fields: posted.append(url))
    add(client, "ALERTS_URL", "https://hooks.example.invalid/workflow", secret=True, available_to=NOWHERE)
    add(client, "DEFAULT_URL", "https://hooks.example.invalid/default", secret=True, available_to=NOWHERE)
    workflow = client.post("/api/workflows", json={
        "name": "wf", "notify_webhook_url": "{{ secrets.ALERTS_URL }}"}).json()
    assert workflow["notify_webhook_url"] == "{{ secrets.ALERTS_URL }}"
    answer = client.post(f"/api/workflows/{workflow['id']}/notify-test").json()
    assert answer == {"ok": True, "error": None, "url_host": None}

    saved = client.put("/api/settings", json={"notify_webhook_url": "{{ secrets.DEFAULT_URL }}"})
    assert saved.status_code == 200
    assert "hooks.example.invalid" not in client.get("/api/settings").text
    assert client.post("/api/settings/notify-test").json()["ok"] is True

    service = client.post("/api/services", json={
        "name": "api", "command": "echo hi", "notify_webhook_url": "{{ secrets.ALERTS_URL }}"}).json()
    with SessionLocal() as db:
        target = variables.Target.of(db.get(Service, service["id"]))
    assert notify.send(service["notify_webhook_url"], "x", target) is None
    assert posted == ["https://hooks.example.invalid/workflow", "https://hooks.example.invalid/default",
                      "https://hooks.example.invalid/workflow"]


def test_a_delivery_error_does_not_show_the_address_kept_in_a_secret(client, monkeypatch):
    address = "https://hooks.example.invalid/workflow"
    add(client, "ALERTS_URL", address, secret=True, available_to=NOWHERE)
    monkeypatch.setattr(notify, "deliver", lambda url, text, **fields: f"URLError: could not reach {url}")
    workflow = client.post("/api/workflows", json={
        "name": "wf", "notify_webhook_url": "{{ secrets.ALERTS_URL }}"}).json()
    answer = client.post(f"/api/workflows/{workflow['id']}/notify-test").text
    assert address not in answer and MASK in answer
    assert address not in client.get(f"/api/workflows/{workflow['id']}").text


@pytest.mark.parametrize("field", ["command", "script_path", "cwd"])
def test_a_reference_is_refused_in_a_task_command(client, field):
    workflow = client.post("/api/workflows", json={"name": "wf"}).json()
    body = {"name": "t", "task_type": "shell", "command": "echo hi", field: "run --token {{ secrets.API_TOKEN }}"}
    response = client.post(f"/api/workflows/{workflow['id']}/tasks", json=body)
    assert response.status_code == 422
    assert "visible in the machine's process list" in response.text


def test_a_reference_is_refused_in_task_parameters_and_service_commands(client):
    workflow = client.post("/api/workflows", json={"name": "wf"}).json()
    response = client.post(f"/api/workflows/{workflow['id']}/tasks", json={
        "name": "t", "task_type": "shell", "command": "echo hi",
        "parameters_json": {"token": "{{ secrets.API_TOKEN }}"}})
    assert response.status_code == 422 and "process list" in response.text
    response = client.post("/api/services", json={
        "name": "api", "command": "serve --token {{ secrets.API_TOKEN }}"})
    assert response.status_code == 422 and "process list" in response.text


def test_a_command_saved_with_a_reference_still_lists_and_refuses_to_start(client):
    workflow = make_workflow(client, "wf")
    with SessionLocal() as db:
        from runrail.models import Task
        task = db.query(Task).filter_by(workflow_id=workflow["id"]).one()
        task.command = "echo {{ secrets.API_TOKEN }}"
        db.commit()
    assert client.get(f"/api/workflows/{workflow['id']}/tasks").status_code == 200
    finished = run(client, workflow)
    assert finished["status"] == "failed"
    assert "process list" in finished["task_runs"][0]["error_message"]


def test_a_missing_secret_is_named_wherever_it_was_referred_to(client, monkeypatch):
    service = client.post("/api/services", json={
        "name": "api", "command": "echo hi", "env_vars_json": {"AUTH": "{{ secrets.GONE }}"}}).json()
    with pytest.raises(RuntimeError) as failure:
        launch(service["id"])
    assert str(failure.value) == ("This service's variables, AUTH refers to the secret GONE, which does "
                                  "not exist. Add it under Settings, Variables & secrets")

    environment = client.post("/api/environments", json={
        "name": "shell-env", "env_type": "system", "executable": sys.executable,
        "env_vars_json": {"PGPASSWORD": "{{ secrets.GONE }}"}}).json()
    workflow = make_workflow(client, "wf", default_environment_id=environment["id"],
                             notify_webhook_url="{{ secrets.GONE }}")
    finished = run(client, workflow)
    assert finished["status"] == "failed"
    assert ("Environment 'shell-env', PGPASSWORD refers to the secret GONE, which does not exist"
            in finished["task_runs"][0]["error_message"])

    monkeypatch.setattr(notify, "deliver", lambda *a, **k: pytest.fail("nothing should be posted"))
    answer = client.post(f"/api/workflows/{workflow['id']}/notify-test").json()
    assert answer["ok"] is False
    assert answer["error"].startswith("Not sent: The webhook address refers to the secret GONE")


def test_a_plain_variable_is_not_a_secret_to_refer_to(client):
    add(client, "REGION", "eu-west")
    service = client.post("/api/services", json={
        "name": "api", "command": "echo hi", "env_vars_json": {"WHERE": "{{ secrets.REGION }}"}}).json()
    with pytest.raises(RuntimeError, match="refers to the secret REGION, which does not exist"):
        launch(service["id"])


# ─── Exports and applies ────────────────────────────────────────────────


def test_an_export_lists_the_names_a_workflow_needs_and_never_a_value(client, tmp_path):
    etl = project(client, tmp_path)
    add(client, "REGION", "eu-west")
    add(client, "DB_PASSWORD", SECRET, secret=True)
    add(client, "ALERTS_URL", "https://hooks.example.invalid/x", secret=True, available_to=NOWHERE)
    add(client, "ELSEWHERE", OTHER, secret=True, available_to=NOWHERE)
    add(client, "WAREHOUSE", "etl", project_id=etl["id"])
    make_workflow(client, "nightly", project_id=etl["id"], notify_webhook_url="{{ secrets.ALERTS_URL }}")
    client.post("/api/services", json={"name": "api", "command": "echo hi",
                                       "env_vars_json": {"AUTH": "{{ secrets.ELSEWHERE }}"}})
    with SessionLocal() as db:
        exported = export_workflows(db)
        single = export_workflows(db, "nightly")
    assert exported["workflows"][0]["needs"] == {"variables": ["REGION", "WAREHOUSE"],
                                                 "secrets": ["ALERTS_URL", "DB_PASSWORD"]}
    assert single["workflows"][0]["needs"] == exported["workflows"][0]["needs"]
    assert exported["services"][0]["needs"] == {"variables": ["REGION"],
                                                "secrets": ["DB_PASSWORD", "ELSEWHERE"]}
    assert {"name": "WAREHOUSE", "value": "etl", "project": "etl"} in exported["variables"]
    text = json.dumps(exported)
    assert SECRET not in text and OTHER not in text and "hooks.example.invalid" not in text


def test_an_apply_reports_what_is_missing_without_failing(client, tmp_path):
    data = {
        "workflows": [{"name": "nightly", "notify_webhook_url": "{{ secrets.ALERTS_URL }}",
                       "needs": {"variables": ["REGION"], "secrets": ["DB_PASSWORD"]},
                       "tasks": [{"name": "t", "task_type": "shell", "command": "echo hi"}]}],
        "services": [{"name": "api", "command": "echo hi",
                      "env_vars": {"AUTH": "{{ secrets.DB_PASSWORD }}"}}],
        "variables": [{"name": "REGION", "value": "eu-west"}],
    }
    with SessionLocal() as db:
        summary = apply_workflows(db, data)
    assert summary["created"] == ["variable REGION", "nightly", "service api"]
    assert summary["missing"] == [
        "workflow nightly needs the secret ALERTS_URL, which is not set on this machine",
        "workflow nightly needs the secret DB_PASSWORD, which is not set on this machine",
        "service api needs the secret DB_PASSWORD, which is not set on this machine",
    ]
    add(client, "DB_PASSWORD", SECRET, secret=True)
    add(client, "ALERTS_URL", "https://hooks.example.invalid/x", secret=True, available_to=NOWHERE)
    with SessionLocal() as db:
        assert "missing" not in apply_workflows(db, data)


def test_the_apply_command_says_what_is_missing(client, tmp_path):
    file = tmp_path / "workflows.yaml"
    file.write_text("workflows:\n  - name: nightly\n    needs: {secrets: [DB_PASSWORD]}\n"
                    "    tasks:\n      - {name: t, task_type: shell, command: echo hi}\n", encoding="utf-8")
    result = CliRunner().invoke(app, ["apply", str(file)])
    assert result.exit_code == 0, result.output
    assert "created: nightly" in result.output
    assert ("missing: workflow nightly needs the secret DB_PASSWORD, which is not set on this machine"
            in result.output)


def test_a_restore_reports_what_is_missing(client, tmp_path):
    add(client, "DB_PASSWORD", SECRET, secret=True)
    make_workflow(client, "nightly")
    backup = client.get("/api/system/backup")
    assert backup.status_code == 200
    with SessionLocal() as db:
        db.query(Variable).delete()
        db.commit()
    variables.invalidate()
    restored = client.post("/api/system/restore", content=backup.content,
                           headers={"Content-Type": "application/zip"})
    assert restored.status_code == 200, restored.text
    assert restored.json()["summary"]["missing"] == [
        "workflow nightly needs the secret DB_PASSWORD, which is not set on this machine"]


def test_where_a_variable_is_available_survives_an_export_and_apply(client):
    workflow = make_workflow(client, "nightly")
    add(client, "REGION", "eu-west", available_to={"everything": False, "workflows": [workflow["id"]]})
    with SessionLocal() as db:
        exported = export_workflows(db)
    assert exported["variables"] == [{"name": "REGION", "value": "eu-west", "available_to": {
        "projects": [], "workflows": ["nightly"], "services": []}}]
    exported["variables"][0]["available_to"]["workflows"].append("not-here")
    with SessionLocal() as db:
        summary = apply_workflows(db, exported)
    assert summary["missing"] == ["variable REGION is limited to the workflow not-here, "
                                  "which is not on this machine"]
    row = client.get("/api/variables").json()["variables"][0]
    assert row["available_to"]["workflows"] == [workflow["id"]] and not row["available_to"]["everything"]


# ─── Received ───────────────────────────────────────────────────────────


def test_a_run_records_the_names_it_received_and_never_a_value(client):
    add(client, "REGION", "eu-west")
    saved = add(client, "DB_PASSWORD", SECRET, secret=True)
    add(client, "ELSEWHERE", OTHER, secret=True, available_to=NOWHERE)
    finished = run(client, make_workflow(client, "wf"))
    task_run = finished["task_runs"][0]
    assert task_run["received_json"] == {"variables": ["REGION"], "secrets": ["DB_PASSWORD"]}
    text = json.dumps(finished)
    assert SECRET not in text and "eu-west" not in text
    rows = {v["name"]: v for v in client.get("/api/variables").json()["variables"]}
    assert rows["DB_PASSWORD"]["last_received_run_id"] == finished["id"]
    assert rows["DB_PASSWORD"]["last_received_at"] is not None
    assert rows["ELSEWHERE"]["last_received_at"] is None
    # Being received is not a change to the secret itself.
    assert rows["DB_PASSWORD"]["updated_at"] == saved["updated_at"]


def test_a_name_an_environment_sets_itself_is_not_received(client):
    add(client, "REGION", "global")
    environment = client.post("/api/environments", json={
        "name": "shell-env", "env_type": "system", "executable": sys.executable,
        "env_vars_json": {"REGION": "from-environment"}}).json()
    finished = run(client, make_workflow(client, "wf", default_environment_id=environment["id"]))
    assert finished["task_runs"][0]["received_json"] == {"variables": [], "secrets": []}


def test_a_service_start_notes_what_it_received(client):
    from runrail.models import now
    from runrail.services.supervisor import ServiceSupervisor
    add(client, "DB_PASSWORD", SECRET, secret=True)
    service = client.post("/api/services", json={
        "name": "api", "command": _python("print('up')"), "start_mode": "manual"}).json()
    supervisor = ServiceSupervisor()
    try:
        with SessionLocal() as db:
            supervisor._start(db, db.get(Service, service["id"]), now())
            session = db.query(ServiceSession).filter_by(service_id=service["id"]).one()
            assert session.received_json == {"variables": [], "secrets": ["DB_PASSWORD"]}
    finally:
        for live in list(supervisor.live.values()):
            process.kill(live.pid)
        supervisor.shutdown()
    row = client.get("/api/variables").json()["variables"][0]
    assert row["last_received_at"] is not None and row["last_received_run_id"] is None


# ─── The change log ─────────────────────────────────────────────────────


def changes(client) -> list[dict]:
    return client.get("/api/change-log", params={"limit": 200}).json()["entries"]


def test_the_change_log_says_where_a_variable_is_available_by_name(client, tmp_path):
    etl = project(client, tmp_path)
    workflow = make_workflow(client, "nightly")
    service = client.post("/api/services", json={"name": "api", "command": "echo hi"}).json()
    saved = add(client, "DB_PASSWORD", SECRET, secret=True,
                available_to={"everything": False, "workflows": [workflow["id"]]})
    made = changes(client)[0]
    assert (made["action"], made["kind"], made["name"]) == ("created", "variable", "DB_PASSWORD")
    assert made["after"] == {"name": "DB_PASSWORD", "secret": True,
                             "available_to": ["workflow nightly"]}

    client.patch(f"/api/variables/{saved['id']}", json={"available_to": {
        "everything": False, "projects": [etl["id"]], "services": [service["id"]]}})
    edit = changes(client)[0]
    assert edit["before"] == {"available_to": ["workflow nightly"]}
    assert edit["after"] == {"available_to": ["project etl", "service api"]}

    client.patch(f"/api/variables/{saved['id']}", json={"available_to": {"everything": True}})
    assert changes(client)[0]["after"] == {"available_to": "everything"}
    client.patch(f"/api/variables/{saved['id']}", json={"available_to": NOWHERE})
    assert changes(client)[0]["after"] == {"available_to": "nothing"}
    # Saved again as it is: nothing to record.
    count = len(changes(client))
    client.patch(f"/api/variables/{saved['id']}", json={"available_to": NOWHERE})
    assert len(changes(client)) == count
    assert SECRET not in json.dumps(changes(client))


def test_the_change_log_names_the_project_a_variable_belongs_to(client, tmp_path):
    etl = project(client, tmp_path)
    saved = add(client, "REGION", "project-only-value", project_id=etl["id"])
    made = changes(client)[0]
    assert made["after"] == {"name": "REGION", "secret": False, "project": "etl"}
    client.delete(f"/api/variables/{saved['id']}")
    assert changes(client)[0]["before"] == {"name": "REGION", "secret": False, "project": "etl"}
    assert "project-only-value" not in json.dumps(changes(client))


def test_the_change_log_shows_a_value_moved_to_a_secret_as_the_reference(client):
    """What "Move to a secret" does: the secret is saved, then the form it
    came from is saved with a reference in place of the value."""
    address = "https://hooks.example.invalid/services/plain"
    service = client.post("/api/services", json={
        "name": "api", "command": "echo hi", "notify_webhook_url": address,
        "env_vars_json": {"API_TOKEN": SECRET, "MODE": "fast"}}).json()
    client.post("/api/variables", json={"name": "API_TOKEN", "value": SECRET, "secret": True,
                                        "available_to": NOWHERE, "description": "Moved from a plain value"})
    made = changes(client)[0]
    assert made["after"] == {"name": "API_TOKEN", "secret": True, "available_to": "nothing",
                             "description": "Moved from a plain value"}
    client.post("/api/variables", json={"name": "API_WEBHOOK", "value": address, "secret": True,
                                        "available_to": NOWHERE})
    client.put(f"/api/services/{service['id']}", json={
        "name": "api", "command": "echo hi", "notify_webhook_url": "{{ secrets.API_WEBHOOK }}",
        "env_vars_json": {"API_TOKEN": "{{ secrets.API_TOKEN }}", "MODE": "fast"}})
    edit = changes(client)[0]
    assert (edit["action"], edit["kind"], edit["name"]) == ("updated", "service", "api")
    assert edit["before"] == {"notify_webhook_url": "https://hooks.example.invalid/…",
                              "env_vars": {"API_TOKEN": "••••••", "MODE": "••••••"}}
    assert edit["after"] == {"notify_webhook_url": "{{ secrets.API_WEBHOOK }}",
                             "env_vars": {"API_TOKEN": "{{ secrets.API_TOKEN }}", "MODE": "••••••"}}

    # A reference inside a longer value is not shown: the rest of it is still a value.
    client.put(f"/api/services/{service['id']}", json={
        "name": "api", "command": "echo hi", "notify_webhook_url": "{{ secrets.API_WEBHOOK }}",
        "env_vars_json": {"API_TOKEN": "Bearer-prefix {{ secrets.API_TOKEN }}", "MODE": "fast"}})
    assert changes(client)[0]["after"] == {"env_vars": {"API_TOKEN": "changed", "MODE": "••••••"}}

    client.put("/api/settings", json={"notify_webhook_url": address})
    client.put("/api/settings", json={"notify_webhook_url": "{{ secrets.API_WEBHOOK }}"})
    moved = changes(client)[0]
    assert moved["kind"] == "settings"
    assert moved["before"] == {"notify_webhook_url": "https://hooks.example.invalid/…"}
    assert moved["after"] == {"notify_webhook_url": "{{ secrets.API_WEBHOOK }}"}

    stored = json.dumps(changes(client))
    assert SECRET not in stored and "services/plain" not in stored and "Bearer-prefix" not in stored


def test_the_change_log_records_the_task_environment_settings(client):
    saved = client.put("/api/settings", json={"clean_task_env": True,
                                              "task_env_pass_through": ["HTTPS_PROXY"]})
    assert saved.status_code == 200
    entry = changes(client)[0]
    assert (entry["action"], entry["kind"]) == ("updated", "settings")
    assert entry["before"] == {"clean_task_env": False, "task_env_pass_through": []}
    assert entry["after"] == {"clean_task_env": True, "task_env_pass_through": ["HTTPS_PROXY"]}


def test_applying_a_file_records_where_its_variables_are_available(client):
    make_workflow(client, "nightly")
    with SessionLocal() as db:
        from runrail import changelog
        with changelog.watching(db, "applied", "workflows.yaml"):
            apply_workflows(db, {"variables": [{"name": "REGION", "value": "applied-value",
                                               "available_to": {"workflows": ["nightly"]}}]})
    made = next(e for e in changes(client) if e["kind"] == "variable")
    assert made["after"] == {"name": "REGION", "secret": False, "available_to": ["workflow nightly"]}
    assert "applied-value" not in json.dumps(changes(client))


# ─── Below full access ──────────────────────────────────────────────────


def test_a_narrower_token_sees_names_and_no_values(client):
    add(client, "REGION", "eu-west")
    add(client, "DB_PASSWORD", SECRET, secret=True)
    as_token(client, named_token(client, "Wallboard", "read"))
    listing = client.get("/api/variables")
    assert listing.status_code == 200
    rows = listing.json()["variables"]
    assert [(v["name"], v["value"]) for v in rows] == [("REGION", HIDDEN), ("DB_PASSWORD", None)]
    assert "eu-west" not in listing.text
    assert client.post("/api/variables", json={"name": "X", "value": "1"}).status_code == 403
    assert client.patch(f"/api/variables/{rows[0]['id']}",
                        json={"available_to": {"everything": True}}).status_code == 403


def test_a_narrower_token_sees_a_reference_but_not_a_plain_address(client):
    plain = client.post("/api/workflows", json={
        "name": "plain", "notify_webhook_url": "https://hooks.example.invalid/abc"}).json()
    referred = client.post("/api/workflows", json={
        "name": "referred", "notify_webhook_url": "{{ secrets.ALERTS_URL }}"}).json()
    as_token(client, named_token(client, "Wallboard", "read"))
    assert client.get(f"/api/workflows/{plain['id']}").json()["notify_webhook_url"] \
        == "https://hooks.example.invalid/…"
    assert client.get(f"/api/workflows/{referred['id']}").json()["notify_webhook_url"] \
        == "{{ secrets.ALERTS_URL }}"


# ─── The clean task environment ─────────────────────────────────────────


def test_the_basics_on_posix_are_what_a_program_needs_to_start():
    base = {"PATH": "/usr/bin", "HOME": "/home/me", "TMPDIR": "/tmp", "LANG": "en_GB.UTF-8",
            "LC_ALL": "C", "AWS_PROFILE": "prod", "path": "lower", "HTTPS_PROXY": "http://proxy:3128"}
    kept = variables.basics(base, ["HTTPS_PROXY"], windows=False)
    assert kept == {"PATH": "/usr/bin", "HOME": "/home/me", "TMPDIR": "/tmp", "LANG": "en_GB.UTF-8",
                    "LC_ALL": "C", "HTTPS_PROXY": "http://proxy:3128"}


def test_the_basics_on_windows_keep_the_system_variables_whatever_their_case():
    base = {"Path": r"C:\Windows\system32", "SystemRoot": r"C:\Windows", "ComSpec": r"C:\Windows\cmd.exe",
            "PATHEXT": ".COM;.EXE", "TEMP": r"C:\Temp", "USERPROFILE": r"C:\Users\me",
            "APPDATA": r"C:\Users\me\AppData\Roaming", "ProgramFiles(x86)": r"C:\Program Files (x86)",
            "AWS_PROFILE": "prod", "https_proxy": "http://proxy:3128"}
    kept = variables.basics(base, ["HTTPS_PROXY"], windows=True)
    assert "AWS_PROFILE" not in kept
    assert set(kept) == set(base) - {"AWS_PROFILE"}


def test_the_clean_environment_is_off_by_default_and_keeps_only_the_basics_when_on(client, monkeypatch):
    monkeypatch.setenv("LEFT_BEHIND", "from-runrail")
    monkeypatch.setenv("KEPT_BY_NAME", "passed")
    add(client, "REGION", "eu-west")
    assert variables.child_environment()["LEFT_BEHIND"] == "from-runrail"

    settings = {s["key"]: s for s in client.get("/api/settings").json()["settings"]}
    assert settings["clean_task_env"]["value"] is False and settings["task_env_pass_through"]["value"] == []
    saved = client.put("/api/settings", json={"clean_task_env": True,
                                              "task_env_pass_through": ["KEPT_BY_NAME"]})
    assert saved.status_code == 200, saved.text
    env = variables.child_environment()
    assert "LEFT_BEHIND" not in env
    assert env["KEPT_BY_NAME"] == "passed" and env["REGION"] == "eu-west" and "PATH" in env

    finished = run(client, make_workflow(client, "wf", _python(
        "import os; print('left=' + str('LEFT_BEHIND' in os.environ)); print('region=' + os.environ['REGION'])")))
    assert finished["status"] == "success"
    assert "left=False" in stdout(client, finished) and "region=eu-west" in stdout(client, finished)


def test_the_pass_through_list_takes_names_only_and_never_runrails_own(client, monkeypatch):
    refused = client.put("/api/settings", json={"task_env_pass_through": ["NOT A NAME"]})
    assert refused.status_code == 422
    refused = client.put("/api/settings", json={"task_env_pass_through": ["RUNRAIL_SECRETS_KEY"]})
    assert refused.status_code == 422 and "never passed to tasks" in refused.text
    monkeypatch.setenv("RUNRAIL_TOKEN", "x" * 40)
    client.put("/api/settings", json={"clean_task_env": True})
    assert "RUNRAIL_TOKEN" not in variables.child_environment()


def test_the_environment_can_pin_the_clean_task_environment(client, monkeypatch):
    from runrail import runtime_settings
    from runrail.config import get_settings
    monkeypatch.setenv("RUNRAIL_CLEAN_TASK_ENV", "true")
    monkeypatch.setenv("RUNRAIL_TASK_ENV_PASS_THROUGH", "HTTPS_PROXY, SSL_CERT_FILE")
    get_settings.cache_clear()
    runtime_settings.invalidate()
    try:
        assert runtime_settings.current("clean_task_env") is True
        assert runtime_settings.current("task_env_pass_through") == ["HTTPS_PROXY", "SSL_CERT_FILE"]
        settings = {s["key"]: s for s in client.get("/api/settings").json()["settings"]}
        assert settings["clean_task_env"]["locked"] and settings["clean_task_env"]["env_var"] == "RUNRAIL_CLEAN_TASK_ENV"
        assert client.put("/api/settings", json={"clean_task_env": False}).status_code == 409
    finally:
        monkeypatch.delenv("RUNRAIL_CLEAN_TASK_ENV")
        monkeypatch.delenv("RUNRAIL_TASK_ENV_PASS_THROUGH")
        get_settings.cache_clear()
        runtime_settings.invalidate()


def test_the_container_image_starts_tasks_with_a_clean_environment():
    from pathlib import Path
    dockerfile = (Path(__file__).parent.parent / "Dockerfile").read_text(encoding="utf-8")
    assert "RUNRAIL_CLEAN_TASK_ENV=true" in dockerfile
