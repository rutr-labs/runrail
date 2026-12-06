"""The change log: who changed what RunRail is set up to do, and when.

Every route and command that changes configuration calls one of the functions
here after its own commit, so the whole of what is recorded, and how, can be
read in this one file:

    created(db, obj)                 a new workflow, task, service, ...
    before = snapshot(obj)
    updated(db, before, obj)         only the fields that differ are kept
    deleted(db, before)
    record(db, action, kind, ...)    everything that is not one of those

"Who" is the owner, a token's name, or, for the `runrail` command, the OS
account that ran it. Runs are not entries; a run says who started it itself
(WorkflowRun.started_by).

What is never written: a variable's or secret's value (its name, and that it
changed, is), an environment value (names only), a webhook address past its
host, or a token. An environment value or an address that is a reference to
a secret, {{ secrets.NAME }}, is the exception that is not one: it is the
secret's name, and is written as it stands, so "moved to a secret" can be
read from the entry. Where a variable is available, and the project it
belongs to, are recorded by name. Every string is also passed through the secrets masker, so
a secret pasted into a command does not land here either. Entries are not
edited or deleted by anything but `prune`, which drops those older than the
"Keep the change log for" setting.

This is a record for the people who share a RunRail, not a tamper-proof one:
whoever can write to the data folder can edit the database.
"""

import copy
import enum
import getpass
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, object_session

from runrail import access, variables
from runrail.models import (
    Change,
    Environment,
    Project,
    Service,
    Task,
    Variable,
    Workflow,
    now,
)

API, CLI = "api", "cli"

#: Stands in for a value that is not kept, and for one that changed unseen.
HIDDEN = "••••••"
CHANGED = "changed"
#: "Who" for a sign-in that failed: there is nobody to name.
NOBODY = "Not signed in"

#: What is kept of each kind of thing: its configuration, and none of the
#: state RunRail writes itself (a service's process, an environment's build).
_FIELDS: dict[type, tuple[str, tuple[str, ...]]] = {
    Workflow: ("workflow", (
        "name", "description", "schedule_cron", "schedule_timezone", "enabled",
        "max_concurrent_runs", "project_id", "default_environment_id", "notify_webhook_url",
        "auto_pause_failures", "missed_run_grace_minutes", "sla_minutes", "lock_resource",
        "lock_mode", "run_parameters_json", "after")),
    Task: ("task", (
        "name", "task_type", "project_id", "environment_id", "command", "script_path",
        "notebook_path", "sql_path", "cwd", "depends_on_json", "parameters_json", "retries",
        "retry_delay_seconds", "timeout_seconds", "requires_approval", "approval_prompt")),
    Service: ("service", (
        "name", "description", "command", "cwd", "project_id", "environment_id",
        "env_vars_json", "start_mode", "windows_json", "timezone", "restart_policy",
        "stop_timeout_seconds", "lock_resource", "lock_mode", "notify_webhook_url")),
    Environment: ("environment", (
        "name", "env_type", "executable", "conda_env", "env_vars_json", "description",
        "managed", "base_executable", "packages_json")),
    Project: ("project", ("name", "root_path", "description", "default_environment_id")),
    # The value is compared and never kept; see _shown. A project's own
    # variable names its project; a global one says where it is available.
    Variable: ("variable", ("name", "secret", "description", "value", "project_id",
                            "available_to")),
}

#: Columns that point at another row are recorded by that row's name.
_NAMED = {"project_id": ("project", Project), "environment_id": ("environment", Environment),
          "default_environment_id": ("default_environment", Environment)}

_ADDRESSES = frozenset({"notify_webhook_url"})
_VALUES = frozenset({"env_vars"})


@dataclass(frozen=True)
class Snapshot:
    """A thing's configuration at one moment, as stored. Kept in memory to
    compare against; `_shown` decides what of it may be written down."""

    kind: str
    id: int | None
    name: str
    workflow_id: int | None
    values: dict[str, Any] = field(default_factory=dict)


def os_account() -> str:
    try:
        return getpass.getuser()
    except Exception:  # no passwd entry for this uid, as in some containers
        return "unknown"


def actor() -> tuple[str, int | None, str]:
    """Who is making this change, the token they hold if any, and from where.
    Outside a request it is the `runrail` command, run by an OS account."""
    principal = access.current_principal.get()
    if principal is not None:
        return principal.name, principal.token_id, API
    return os_account(), None, CLI


def _label(column: str) -> str:
    if column in _NAMED:
        return _NAMED[column][0]
    return column.removesuffix("_json")


def _plain(value: Any) -> Any:
    if isinstance(value, enum.Enum):
        return value.value
    return copy.deepcopy(value)


def snapshot(obj: Any) -> Snapshot:
    kind, columns = _FIELDS[type(obj)]
    db = object_session(obj)
    values: dict[str, Any] = {}
    for column in columns:
        if column == "after":  # a workflow's upstreams, by name
            names = [db.get(Workflow, upstream_id) for upstream_id in obj.after] if db else []
            values["after"] = sorted(row.name for row in names if row is not None)
            continue
        if column == "available_to":  # a global variable's places, by name
            if obj.project_id is None:
                values["available_to"] = _places(db, obj)
            continue
        value = getattr(obj, column)
        if column in _NAMED and value is not None:
            row = db.get(_NAMED[column][1], value) if db else None
            value = row.name if row is not None else f"#{value}"
        values[_label(column)] = _plain(value)
    name, workflow_id = obj.name, None
    if isinstance(obj, Workflow):
        workflow_id = obj.id
    elif isinstance(obj, Task):
        workflow_id = obj.workflow_id
        if obj.workflow is not None:
            name = f"{obj.workflow.name} / {obj.name}"
    return Snapshot(kind, obj.id, name, workflow_id, values)


def _places(db: Session | None, row: Variable) -> Any:
    """Where a variable is available, in words: "everything", or the chosen
    places by name, as ["project etl", "workflow nightly"]. None chosen is
    "nothing": it is used only where a value refers to it."""
    if row.everything:
        return "everything"
    found: list[str] = []
    for kind, model in variables.PLACES.items():
        ids = (row.places_json or {}).get(kind) or []
        rows = [db.get(model, place_id) for place_id in ids] if db else []
        found += sorted(f"{kind[:-1]} {place.name}" for place in rows if place is not None)
    return found or "nothing"


def _reference(value: Any) -> bool:
    """A value that is one {{ secrets.NAME }} and nothing else. It names a
    secret and holds none of it, so it is written down as it stands."""
    return isinstance(value, str) and variables.REFERENCE.fullmatch(value.strip()) is not None


def address(value: Any) -> Any:
    """A webhook address cut to its host, as runrail.schemas.shown_address
    shows it to a narrower token: the rest of it is a credential."""
    if not value or not isinstance(value, str):
        return value
    if _reference(value):
        return value.strip()
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https"):
        # An Apprise URL keeps its token where a webhook keeps its host.
        return f"{parts.scheme}://…" if parts.scheme and "://" in value else HIDDEN
    return f"{parts.scheme}://{parts.hostname}/…" if parts.hostname else HIDDEN


def _masked(value: Any, masker) -> Any:
    if isinstance(value, str):
        return masker.text(value)
    if isinstance(value, list):
        return [_masked(item, masker) for item in value]
    if isinstance(value, dict):
        return {str(key): _masked(item, masker) for key, item in value.items()}
    return value


def _shown(key: str, value: Any, masker, was: Any = ...) -> Any:
    """`value` as it may be written down. `was` is the value it replaces, when
    there is one: a hidden value that changed has to say so, since the two
    would otherwise read the same."""
    changed = was is not ... and was != value
    if key == "value":
        return CHANGED if changed else HIDDEN
    if key in _VALUES:
        if not isinstance(value, dict):
            return None if not value else HIDDEN
        before = was if isinstance(was, dict) else {}
        return {str(name): item.strip() if _reference(item)
                else CHANGED if name in before and before[name] != item else HIDDEN
                for name, item in value.items()}
    if key in _ADDRESSES:
        shown = address(value)
        if changed and shown and shown == address(was):
            return f"{shown} ({CHANGED})"
        return shown
    return _masked(value, masker)


def _empty(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == {}


def _described(values: dict[str, Any]) -> dict[str, Any] | None:
    """A whole thing, for the entry that says it was created or deleted."""
    masker = variables.masker()
    out = {key: _shown(key, value, masker) for key, value in values.items()
           if not _empty(value) and key != "value"}
    return out or None


def difference(before: dict[str, Any], after: dict[str, Any]) -> tuple[dict, dict]:
    """The fields that differ, as (before, after), each as it may be shown."""
    masker = variables.masker()
    old, new = {}, {}
    for key in after:
        if before.get(key) == after[key]:
            continue
        old[key] = _shown(key, before.get(key), masker)
        new[key] = _shown(key, after[key], masker, was=before.get(key))
    return old, new


def record(db: Session, action: str, kind: str, *, thing_id: int | None = None,
           name: str | None = None, workflow_id: int | None = None,
           before: dict[str, Any] | None = None, after: dict[str, Any] | None = None,
           who: str | None = None) -> Change:
    """Write one entry and commit it. Call after the change itself is saved."""
    actor_name, token_id, source = actor()
    if who is not None:  # a request from nobody in particular: a failed sign-in
        actor_name, token_id, source = who, None, API
    masker = variables.masker()
    entry = Change(at=now(), who=actor_name[:128], token_id=token_id, source=source,
                   action=action, kind=kind, thing_id=thing_id,
                   thing_name=masker.text(name)[:512] if name else None, workflow_id=workflow_id,
                   before=before or None, after=after or None)
    db.add(entry)
    db.commit()
    return entry


def created(db: Session, obj: Any, action: str = "created") -> Change:
    now_is = snapshot(obj)
    return record(db, action, now_is.kind, thing_id=now_is.id, name=now_is.name,
                  workflow_id=now_is.workflow_id, after=_described(now_is.values))


def updated(db: Session, before: Snapshot, obj: Any, action: str = "updated") -> Change | None:
    """Nothing is written when nothing changed: a form saved as it was opened."""
    now_is = snapshot(obj)
    old, new = difference(before.values, now_is.values)
    if not new:
        return None
    return record(db, action, now_is.kind, thing_id=now_is.id, name=now_is.name,
                  workflow_id=now_is.workflow_id, before=old, after=new)


def deleted(db: Session, before: Snapshot) -> Change:
    return record(db, "deleted", before.kind, thing_id=before.id, name=before.name,
                  workflow_id=before.workflow_id, before=_described(before.values))


# ─── Many things at once: a YAML file applied, a backup restored ────────


def _everything(db: Session) -> dict[tuple[str, int], Snapshot]:
    found = {}
    for model in _FIELDS:
        for obj in db.scalars(select(model)):
            taken = snapshot(obj)
            found[(taken.kind, taken.id)] = taken
    return found


@contextmanager
def watching(db: Session, action: str, name: str | None = None,
             summary: dict[str, Any] | None = None) -> Iterator[dict[str, Any]]:
    """Record whatever the block changes: one entry for the file or backup
    itself, then one for each thing it created, updated or deleted. The block
    may fill in the dict it is given, which becomes that first entry's detail.
    Nothing is recorded if the block raises."""
    before = _everything(db)
    detail: dict[str, Any] = summary if summary is not None else {}
    yield detail
    db.expire_all()
    after = _everything(db)
    record(db, action, "configuration", name=name,
           after={key: value for key, value in detail.items() if not _empty(value)})
    for key, taken in after.items():
        was = before.get(key)
        if was is None:
            record(db, "created", taken.kind, thing_id=taken.id, name=taken.name,
                   workflow_id=taken.workflow_id, after=_described(taken.values))
            continue
        old, new = difference(was.values, taken.values)
        if new:
            record(db, "updated", taken.kind, thing_id=taken.id, name=taken.name,
                   workflow_id=taken.workflow_id, before=old, after=new)
    for key, was in before.items():
        if key not in after:
            deleted(db, was)


# ─── Reading and keeping ────────────────────────────────────────────────


def entry_out(row: Change) -> dict[str, Any]:
    from runrail.models import _aware
    return {"id": row.id, "at": _aware(row.at), "who": row.who, "token_id": row.token_id,
            "source": row.source, "action": row.action, "kind": row.kind,
            "thing_id": row.thing_id, "name": row.thing_name, "workflow_id": row.workflow_id,
            "before": row.before, "after": row.after}


def prune(db: Session, days: int | None = ...) -> int:
    """Drop entries older than the "Keep the change log for" setting; returns
    how many went. No setting (empty) keeps everything."""
    if days is ...:
        from runrail import runtime_settings
        days = runtime_settings.current("change_log_days")
    if not days:
        return 0
    result = db.execute(delete(Change).where(Change.at < now() - timedelta(days=days)))
    db.commit()
    return result.rowcount or 0
