"""Variables and secrets: the list on the Settings page, and changes to it.

A secret's value never leaves the server once saved: the list says whether it
is set and whether it can still be decrypted, never what it is. Below full
access a plain variable's value is not shown either, like an environment's.
"""

import os
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from runrail import access, changelog, runtime_settings, variables
from runrail.api.crud import get_or_404
from runrail.config import get_settings
from runrail.db import get_db
from runrail.models import Environment, Service, Variable, Workflow, _aware
from runrail.schemas import HIDDEN

router = APIRouter(prefix="/api", tags=["variables"])


class VariableIn(BaseModel):
    name: str
    value: str
    secret: bool = False
    description: str | None = None
    #: Set, this is the project's own variable.
    project_id: int | None = None
    #: {"everything": true} or {"projects": [...], "workflows": [...],
    #: "services": [...]}. Left out, it is available to everything.
    available_to: dict[str, Any] | None = None


class VariableChange(BaseModel):
    name: str | None = None
    value: str | None = None
    secret: bool | None = None
    description: str | None = None
    available_to: dict[str, Any] | None = None


#: An environment can be used from any project; a project's own variable is
#: never "overridden" by another project's.
_ANY, _NO_PROJECT = "any", "none"


class _Context:
    """What the list needs to know about everything else, read once."""

    def __init__(self, db: Session):
        self.snapshot = variables.load(db)
        self.places = {kind: dict(db.execute(select(model.id, model.name).order_by(model.name)).all())
                       for kind, model in variables.PLACES.items()}
        #: Where a more specific value takes a name over, by upper-cased name:
        #: (label, the project it is tied to or None).
        self.overrides: dict[str, list[tuple[str, int | str | None]]] = {}
        #: Where a secret is referred to, by upper-cased name.
        self.referred: dict[str, list[tuple[str, int | str | None]]] = {}
        for row in db.scalars(select(Variable).where(Variable.project_id.is_not(None))):
            project = self.places["projects"].get(row.project_id, "?")
            self.overrides.setdefault(row.name.upper(), []).append((f"project {project}", _NO_PROJECT))
        for name, env_vars in db.execute(select(Environment.name, Environment.env_vars_json)):
            self._values(f"environment {name}", _ANY, env_vars)
        for name, project_id, env_vars, url in db.execute(select(
                Service.name, Service.project_id, Service.env_vars_json, Service.notify_webhook_url)):
            self._values(f"service {name}", project_id, env_vars)
            self._refers(f"service {name}'s alerts", project_id, url)
        for name, project_id, url in db.execute(select(
                Workflow.name, Workflow.project_id, Workflow.notify_webhook_url)):
            self._refers(f"workflow {name}'s alerts", project_id, url)
        self._refers("the default webhook", None, runtime_settings.current("notify_webhook_url"))

    def _values(self, label: str, project_id: int | str | None, env_vars: dict | None) -> None:
        for key, value in (env_vars or {}).items():
            self.overrides.setdefault(str(key).upper(), []).append((label, project_id))
            self._refers(label, project_id, value)

    def _refers(self, label: str, project_id: int | str | None, value: object) -> None:
        for name in variables.references(value):
            found = self.referred.setdefault(name.upper(), [])
            if (label, project_id) not in found:
                found.append((label, project_id))

    def overridden_in(self, row: Variable) -> list[str]:
        found = self.overrides.get(row.name.upper(), [])
        if row.project_id is None:
            return [label for label, _ in found]
        # A project's own variable is only ever set against that project's
        # services, and against any environment.
        return [label for label, project_id in found if project_id in (_ANY, row.project_id)]

    def referred_in(self, row: Variable) -> list[str]:
        """Where a value refers to this secret. A reference in a project
        means that project's own secret of the name when it has one."""
        if not row.secret:
            return []
        own = {(entry.project_id, entry.name.upper()) for entry in self.snapshot.entries
               if entry.secret and entry.project_id is not None}
        out = []
        for label, project_id in self.referred.get(row.name.upper(), []):
            shadowed = project_id is not None and (project_id, row.name.upper()) in own
            if (row.project_id is None and not shadowed) or (
                    row.project_id is not None and project_id in (_ANY, row.project_id)):
                out.append(label)
        return out


def _key_state() -> dict:
    settings = get_settings()
    if settings.secrets_key:
        source = "environment"
    elif variables.key_path(settings).exists():
        source = "file"
    else:
        source = None
    state = {"source": source, "variable": variables.KEY_ENV,
             "path": str(variables.key_path(settings).resolve()),
             "sealed_to_account": source == "file" and os.name == "nt",
             "id": None, "problem": None}
    if source:
        try:
            state["id"] = variables.key_id(variables.load_key(settings))
        except variables.SecretsKeyError as exc:
            state["problem"] = str(exc)
    return state


def _out(row: Variable, context: _Context) -> dict:
    value = None if row.secret else row.value
    if value and not access.may(access.FULL):
        value = HIDDEN
    return {
        "id": row.id, "name": row.name, "secret": row.secret,
        "value": value,
        "description": row.description,
        "problem": context.snapshot.unreadable.get(row.id) if row.secret else None,
        "project_id": row.project_id,
        "project": context.places["projects"].get(row.project_id) if row.project_id else None,
        "available_to": variables.available_to(row),
        "overridden_in": context.overridden_in(row),
        "referred_in": context.referred_in(row),
        "last_received_at": _aware(row.last_received_at),
        "last_received_run_id": row.last_received_run_id,
        "created_at": _aware(row.created_at), "updated_at": _aware(row.updated_at),
    }


def _listing(db: Session) -> dict:
    context = _Context(db)
    rows = sorted(db.scalars(select(Variable)), key=lambda row: (
        row.project_id is not None, context.places["projects"].get(row.project_id, ""),
        row.secret, row.name))
    return {"variables": [_out(row, context) for row in rows],
            "key": _key_state(),
            # What "available to" can be set to: every project, workflow and service.
            "places": {kind: [{"id": place_id, "name": name} for place_id, name in names.items()]
                       for kind, names in context.places.items()}}


@router.get("/variables")
def list_variables(db: Session = Depends(get_db)):
    return _listing(db)


def _refusal(exc: Exception) -> HTTPException:
    if isinstance(exc, variables.SecretsKeyError):
        return HTTPException(409, f"Secrets cannot be saved: {exc}")
    return HTTPException(422, str(exc))


@router.post("/variables", status_code=201)
def create_variable(body: VariableIn, db: Session = Depends(get_db)):
    try:
        row = variables.create(db, body.name, body.value, secret=body.secret,
                               description=body.description, project_id=body.project_id,
                               available_to=body.available_to)
    except (variables.VariableError, variables.SecretsKeyError) as exc:
        db.rollback()
        raise _refusal(exc) from None
    changelog.created(db, row)
    listing = _listing(db)
    return {**listing, "saved": next(v for v in listing["variables"] if v["id"] == row.id)}


@router.patch("/variables/{object_id}")
def update_variable(object_id: int, body: VariableChange, db: Session = Depends(get_db)):
    row = get_or_404(db, Variable, object_id)
    before = changelog.snapshot(row)
    try:
        variables.update(db, row, name=body.name, value=body.value, secret=body.secret,
                         description=body.description, available_to=body.available_to)
    except (variables.VariableError, variables.SecretsKeyError) as exc:
        db.rollback()
        raise _refusal(exc) from None
    changelog.updated(db, before, row)
    return _listing(db)


@router.delete("/variables/{object_id}")
def delete_variable(object_id: int, db: Session = Depends(get_db)):
    row = get_or_404(db, Variable, object_id)
    before = changelog.snapshot(row)
    variables.delete(db, row)
    changelog.deleted(db, before)
    return _listing(db)
