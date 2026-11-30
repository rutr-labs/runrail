#!/usr/bin/env python
"""After an upgrade, check that RunRail still reads everything it had saved.

CI fills a home with the latest release on PyPI (its own scripts/seed_demo.py,
then tests/fixtures/upgrade_home.yml through its `runrail apply`, then a
secret through its API), starts this checkout's RunRail on that home, and
runs this against it:

    RUNRAIL_CHECK_TOKEN=$(runrail token --plain) python scripts/check_upgrade.py http://127.0.0.1:8799

The token is how the script signs in; without it, a RunRail that asks for
sign-in answers 401 to everything, which the script first checks it does.

It loads every page of the API that takes no arguments, then the detail pages
of a few of each kind of thing (workflows, runs, task runs, services,
projects, environments, artifacts), and fails on any server error. A page may
answer 404 or 409 where there is nothing to show; a 5xx means the upgrade
broke reading something an older version saved. Every variable and secret
the older version saved has to open and still be available to everything.
Then it starts one quick workflow and waits for it to succeed, so tasks still
run, and checks that its tasks received those variables.

Standard library only, so it needs nothing installed beside RunRail.
"""

import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

#: Pages that take no arguments but are not reads: a download of the whole
#: home, and a filesystem browser that needs a folder to open.
SKIP = {"/api/system/backup", "/api/filesystem"}
#: Pages that need a value to show anything.
QUERY = {"/api/logs/search": "?q=INFO", "/api/system/retention-preview": "?days=30"}
#: How many of each kind of thing to open.
SAMPLE = 5
TERMINAL = {"success", "failed", "cancelled"}

failures: list[str] = []

#: Read from the environment, not the command line, where other users of the
#: machine could see it in the process list.
TOKEN = os.environ.get("RUNRAIL_CHECK_TOKEN", "").strip()


def request(base: str, path: str, data: dict | None = None, *, signed_in: bool = True) -> tuple[int, object]:
    body = json.dumps(data).encode() if data is not None else None
    headers = {"Content-Type": "application/json"}
    if TOKEN and signed_in:
        headers["Authorization"] = f"Bearer {TOKEN}"
    req = urllib.request.Request(base + path, data=body, method="POST" if body else "GET", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as response:
            raw = response.read()
            status = response.status
    except urllib.error.HTTPError as exc:
        raw, status = exc.read(), exc.code
    try:
        return status, json.loads(raw)
    except ValueError:
        return status, None


def check(base: str, path: str, *, must_exist: bool = False) -> object:
    status, payload = request(base, path)
    if status >= 500 or (must_exist and status != 200):
        failures.append(f"{status} GET {path}: {str(payload)[:300]}")
    print(f"{status} {path}")
    return payload if status == 200 else None


def ids(rows: object, key: str = "id") -> list[int]:
    """The first few, and every one tests/fixtures/upgrade_home.yml made:
    those have every optional field set."""
    if not isinstance(rows, list):
        return []
    return [row[key] for i, row in enumerate(rows)
            if i < SAMPLE or str(row.get("name", "")).startswith("upgrade_")]


def main(base: str) -> int:
    base = base.rstrip("/")
    for _ in range(120):  # the first start after an upgrade runs the migrations
        try:
            if request(base, "/api/health")[0] == 200:
                break
        except OSError:
            pass
        time.sleep(1)
    else:
        print("RunRail did not answer on", base)
        return 1
    # An upgraded home asks for sign-in like a new one.
    status, _ = request(base, "/api/workflows", signed_in=False)
    if TOKEN and status != 401:
        failures.append(f"{status} GET /api/workflows without a token: expected 401")
    print(f"{status} /api/workflows (signed out)")

    status, spec = request(base, "/openapi.json")
    gets = sorted(path for path, ops in spec["paths"].items() if "get" in ops)

    # Every page that takes no arguments has to load.
    found: dict[str, object] = {}
    for path in gets:
        if "{" not in path and path not in SKIP:
            found[path] = check(base, path + QUERY.get(path, ""), must_exist=True)

    # Secrets the previous release encrypted still open.
    saved = (found.get("/api/variables") or {}).get("variables") or []
    for variable in saved:
        if variable.get("problem"):
            failures.append(f"secret {variable['name']} no longer opens: {variable['problem']}")
        # ...and reach what they reached before: the previous release gave
        # every variable and secret to every task and service.
        if not (variable.get("available_to") or {}).get("everything"):
            failures.append(f"{variable['name']} is no longer available to everything: "
                            f"{variable.get('available_to')}")
    if not any(variable.get("secret") for variable in saved):
        failures.append("the home has no secret to check; the upgrade job saves one")
    if "UPGRADE_REGION" not in [variable["name"] for variable in saved]:
        failures.append("the variable UPGRADE_REGION from the fixture is gone")

    # Then a few of each kind of thing, through every page that shows one.
    runs = check(base, f"/api/runs?limit={SAMPLE * 4}", must_exist=True)
    workflows = found.get("/api/workflows")
    task_runs: list[int] = []
    for run_id in ids(runs):
        detail = check(base, f"/api/runs/{run_id}") or {}
        task_runs += ids(detail.get("task_runs") or [])
    tasks: list[int] = []
    for workflow_id in ids(workflows):
        tasks += ids(check(base, f"/api/workflows/{workflow_id}/tasks"))
    by_name = {
        "workflow": ids(workflows) + [w["name"] for w in (workflows or [])[:SAMPLE]],
        "run": ids(runs),
        "task_run": task_runs[:SAMPLE * 2],
        "task": tasks[:SAMPLE * 2],
        "service": ids(found.get("/api/services")),
        "project": ids(found.get("/api/projects")),
        "environment": ids(found.get("/api/environments")),
        "artifact": ids(found.get("/api/artifacts")),
    }
    for path in gets:
        if "{" not in path:
            continue
        kind = re.match(r"/api/([a-z-]+)/", path).group(1).replace("-", "_").rstrip("s")
        for value in by_name.get(kind, []):
            if isinstance(value, str) and "{workflow}" not in path:
                continue
            check(base, re.sub(r"\{[a-z_]+\}", str(value), path, count=1))

    # Tasks still run: one quick workflow, started now, has to succeed.
    started = start_quick_run(base, workflows or [])
    if started is None:
        failures.append("no quick workflow without an approval gate to run")
    else:
        deadline = time.monotonic() + 180
        run: dict = {}
        while time.monotonic() < deadline:
            run = check(base, f"/api/runs/{started}") or {}
            if run.get("status") in TERMINAL:
                break
            time.sleep(2)
        if run.get("status") != "success":
            failures.append(f"run {started} ended as {run.get('status')!r}, not success")
        # ...and were started with what the previous release had saved.
        for task_run in run.get("task_runs") or []:
            if task_run.get("status") != "success":
                continue
            received = task_run.get("received_json") or {}
            if "UPGRADE_REGION" not in (received.get("variables") or []):
                failures.append(f"task run {task_run['id']} did not receive UPGRADE_REGION: {received}")

    if failures:
        print("\nAfter the upgrade:")
        for line in failures:
            print("  " + line)
        return 1
    print("\nEverything the previous release saved still reads, and a run succeeds.")
    return 0


def start_quick_run(base: str, workflows: list[dict]) -> int | None:
    """Start the quickest workflow with no approval gate; its run's id. One
    of the demo's stand-in pipelines (a `--seconds` in its command) first:
    those run a script from the project folder in its environment."""
    picked: tuple[bool, float, int] | None = None
    for workflow in workflows:
        if not workflow.get("enabled"):
            continue
        status, tasks = request(base, f"/api/workflows/{workflow['id']}/tasks")
        if status != 200 or not tasks or any(t.get("requires_approval") for t in tasks):
            continue
        seconds = sum(float((re.search(r"--seconds (\d+(?:\.\d+)?)", t.get("command") or "")
                             or [0, 0])[1]) for t in tasks)
        candidate = (seconds == 0, seconds, workflow["id"])
        if picked is None or candidate < picked:
            picked = candidate
    if picked is None:
        return None
    workflow_id = picked[2]
    status, run = request(base, f"/api/workflows/{workflow_id}/run", {"parameters": {}})
    if status not in (200, 201) or not isinstance(run, dict):
        failures.append(f"{status} starting workflow {workflow_id}: {str(run)[:300]}")
        return None
    print(f"started run {run['id']} of workflow {workflow_id}")
    return run["id"]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8799"))
