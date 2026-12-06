"""A value typed into a run form cannot become a command.

Starting a run is less than editing a workflow: a `run` token may do the
first and not the second. A text value that reached a shell command as
written would erase that line."""

import pytest
from test_interactions import make_shell_task, make_workflow

from runrail import shell_values
from runrail.run_parameters import check_definitions
from runrail.shell_values import UnsafeValue, check, names_used, special_characters

FORM = [{"name": "region", "type": "text"},
        {"name": "note", "type": "text", "raw": True},
        {"name": "greeting", "type": "text", "default": "hello; world"},
        {"name": "size", "type": "choice", "choices": ["s", "m|l"]},
        {"name": "count", "type": "number"}]


def test_which_characters_a_shell_acts_on():
    assert special_characters("eu-west-1") == []
    assert special_characters("two words, 50% off, a*b, ~/x #1", windows=False) == []
    assert special_characters("a; b && c | d", windows=False) == [";", "&", "|"]
    assert special_characters("$(id) `id` > out", windows=False) == ["$", "(", ")", "`", ">"]
    assert special_characters("it's \"quoted\"\\n", windows=False) == ["'", '"', "\\"]
    assert special_characters("line\nbreak", windows=False) == ["\n"]
    # cmd.exe expands %NAME% and !NAME!, and ^ escapes.
    assert special_characters("50% of %PATH% ^ !x!", windows=True) == ["%", "^", "!"]


def test_which_values_a_template_reaches():
    assert names_used("load.sh --region {{ region }} {{ ds }}") == {"region", "ds"}
    assert names_used("echo {{ region | upper }}") == {"region"}
    assert names_used("echo plain") == set()
    # Reaching into the whole mapping reaches every value.
    assert names_used("echo {{ parameters['region'] }}") is None
    assert names_used("echo {{ unclosed") is None


def test_a_value_that_would_run_as_a_command_is_refused_with_the_way_out():
    with pytest.raises(UnsafeValue) as refused:
        check(["load.sh --region {{ region }}"], {"region": "eu; rm -rf ~"}, FORM, windows=False)
    message = str(refused.value)
    assert "region" in message and ";" in message
    assert "RUNRAIL_PARAM_REGION" in message and "raw" in message


@pytest.mark.parametrize("values", [
    {"region": "eu-west-1"},                    # nothing a shell acts on
    {"region": "two words"},                    # a space is the author's to quote
    {"note": "anything; goes | here"},          # marked raw
    {"greeting": "hello; world"},               # the form's own default, untouched
    {"size": "m|l"},                            # a choice is one of the author's options
    {"count": 3},                               # checked as a number already
    {"unused": "x; y"},                         # no command uses it
])
def test_what_is_let_through(values):
    check(["load.sh --region {{ region }} {{ note }} {{ greeting }} {{ size }} {{ count }}"],
          values, check_definitions(FORM), windows=False)


def test_a_default_that_was_changed_is_checked_like_any_value():
    with pytest.raises(UnsafeValue):
        check(["echo {{ greeting }}"], {"greeting": "hello; id"}, FORM, windows=False)


def test_a_value_nobody_declared_is_checked_too():
    with pytest.raises(UnsafeValue):
        check(["echo {{ extra }}"], {"extra": "$(id)"}, FORM, windows=False)
    with pytest.raises(UnsafeValue):
        check(["echo {{ parameters.extra }}"], {"extra": ["a", "b"]}, None, windows=False)


def test_only_commands_a_shell_reads_count():
    class Task:
        def __init__(self, task_type, command):
            self.task_type, self.command = task_type, command
    tasks = [Task("shell", "a {{ x }}"), Task("python", "python b.py {{ x }}"),
             Task("python", None), Task("notebook", None), Task("sql", None)]
    assert shell_values.shell_commands(tasks) == ["a {{ x }}", "python b.py {{ x }}", None]


def test_raw_is_kept_on_text_parameters_only():
    saved = check_definitions([{"name": "a", "type": "text", "raw": True},
                               {"name": "b", "type": "number", "raw": True}])
    assert saved == [{"name": "a", "type": "text", "raw": True}, {"name": "b", "type": "number"}]


# ─── Through the API and the worker ─────────────────────────────────────


def _flow(client, command, form):
    workflow = make_workflow(client, "guarded", run_parameters_json=form)
    make_shell_task(client, workflow["id"], "t", command)
    return workflow["id"]


def test_starting_a_run_says_so_at_once(client):
    flow = _flow(client, "echo {{ region }}", [{"name": "region", "type": "text"}])
    refused = client.post(f"/api/workflows/{flow}/run", json={"parameters": {"region": "eu; id"}})
    assert refused.status_code == 422 and "RUNRAIL_PARAM_REGION" in refused.json()["detail"]
    assert client.get("/api/runs").json() == [] or all(
        run["workflow_id"] != flow for run in client.get("/api/runs").json())
    assert client.post(f"/api/workflows/{flow}/run", json={"parameters": {"region": "eu-west-1"}}).status_code == 201


def test_a_backfill_is_held_to_the_same_rule(client):
    flow = _flow(client, "echo {{ region }} {{ ds }}", [{"name": "region", "type": "text"}])
    refused = client.post(f"/api/workflows/{flow}/backfill", json={
        "from": "2026-11-01", "to": "2026-11-02", "parameters": {"region": "a|b"}})
    # A backfill answers 400 for anything it will not queue, as it always has.
    assert refused.status_code == 400 and "RUNRAIL_PARAM_REGION" in refused.json()["detail"]
    assert client.post(f"/api/workflows/{flow}/backfill", json={
        "from": "2026-11-01", "to": "2026-11-02", "parameters": {"region": "eu"}}).status_code == 201


def test_marking_the_parameter_raw_lets_the_value_through(client):
    flow = _flow(client, "echo {{ query }}", [{"name": "query", "type": "text", "raw": True}])
    assert client.post(f"/api/workflows/{flow}/run",
                       json={"parameters": {"query": "a | b"}}).status_code == 201


def test_a_run_queued_another_way_is_stopped_when_the_task_starts(client):
    """The schedule and chained runs do not pass through the API's check, and
    a command can change after a run was queued. The worker looks again."""
    from test_interactions import execute_next_run

    from runrail.db import SessionLocal
    from runrail.models import TaskRun, TaskRunStatus, TriggerType, WorkflowRun

    flow = _flow(client, "echo {{ region }}", [{"name": "region", "type": "text"}])
    with SessionLocal() as db:
        db.add(WorkflowRun(workflow_id=flow, status="queued", trigger_type=TriggerType.schedule,
                           parameters_json={"region": "eu; echo injected"}))
        db.commit()
    assert execute_next_run(client) is not None
    with SessionLocal() as db:
        attempt = db.query(TaskRun).one()
        assert attempt.status == TaskRunStatus.failed
        assert "RUNRAIL_PARAM_REGION" in (attempt.error_message or "")
        assert "injected" not in (attempt.error_message or "")
