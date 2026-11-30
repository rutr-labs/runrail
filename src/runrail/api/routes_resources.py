import os
from pathlib import Path, PureWindowsPath

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from runrail import changelog
from runrail.api.crud import apply_update, ensure_environment_ready, get_or_404, save
from runrail.config import get_settings
from runrail.db import get_db
from runrail.environments import (
    environment_ids_in_use,
    remove_managed_files,
    validate_external,
    validate_package_specs,
)
from runrail.models import Environment, EnvironmentStatus, EnvironmentType, Project
from runrail.schemas import (
    EnvironmentIn,
    EnvironmentOut,
    EnvironmentRebuild,
    EnvironmentUpdate,
    ProjectIn,
    ProjectOut,
)

router = APIRouter(prefix="/api")


def _reaches_out(path: str, root: Path) -> bool:
    """A path that names a network share, a device, or another drive than the
    browse root — anything that must not even be looked at."""
    text = path.strip()
    if text.startswith(("\\\\", "//")):
        return True
    if os.name == "nt":
        anchor = PureWindowsPath(text).anchor
        if anchor and anchor.lower() != PureWindowsPath(str(root)).anchor.lower():
            return True
    return False


@router.get("/filesystem")
def browse_filesystem(
    path: str | None = None,
    mode: str = Query("all", pattern="^(all|files|directories)$"),
):
    """Browse the configured local root for project and task path selection."""
    root = get_settings().browse_root.expanduser().resolve()
    if path and _reaches_out(path, root):
        # Refused before the path touches the filesystem: on Windows,
        # resolving a UNC path opens it, which sends the user's credentials to
        # whatever host it names — and any web page can make this request.
        raise HTTPException(403, f"Path must be inside {root}")
    target = Path(path).expanduser().resolve() if path else root
    if target != root and root not in target.parents:
        raise HTTPException(403, f"Path must be inside {root}")
    if not target.is_dir():
        raise HTTPException(404, "Directory not found")
    try:
        children = sorted(target.iterdir(), key=lambda item: (not item.is_dir(), item.name.lower()))
    except PermissionError as exc:
        raise HTTPException(403, "Directory cannot be read") from exc
    entries = []
    for item in children:
        try:
            is_dir = item.is_dir()
        except OSError:
            continue
        if item.name.startswith("."):
            continue
        if mode == "directories" and not is_dir:
            continue
        entries.append({"name": item.name, "path": str(item), "is_directory": is_dir})
    return {
        "root": str(root),
        "path": str(target),
        "parent": str(target.parent) if target != root else None,
        "entries": entries,
    }


@router.get("/projects", response_model=list[ProjectOut])
def list_projects(db: Session = Depends(get_db)):
    return db.scalars(select(Project).order_by(Project.name)).all()


@router.post("/projects", response_model=ProjectOut, status_code=201)
def create_project(data: ProjectIn, db: Session = Depends(get_db)):
    ensure_environment_ready(db, data.default_environment_id)
    project = save(db, Project(**data.model_dump()))
    changelog.created(db, project)
    return project


@router.get("/projects/{object_id}", response_model=ProjectOut)
def get_project(object_id: int, db: Session = Depends(get_db)):
    return get_or_404(db, Project, object_id)


@router.put("/projects/{object_id}", response_model=ProjectOut)
def update_project(object_id: int, data: ProjectIn, db: Session = Depends(get_db)):
    ensure_environment_ready(db, data.default_environment_id)
    project = get_or_404(db, Project, object_id)
    before = changelog.snapshot(project)
    saved = save(db, apply_update(project, data.model_dump(exclude_unset=True)))
    changelog.updated(db, before, saved)
    return saved


@router.delete("/projects/{object_id}", status_code=204)
def delete_project(object_id: int, db: Session = Depends(get_db)):
    project = get_or_404(db, Project, object_id)
    before = changelog.snapshot(project)
    db.delete(project); db.commit()
    changelog.deleted(db, before)
    return Response(status_code=204)


@router.get("/environments", response_model=list[EnvironmentOut])
def list_environments(db: Session = Depends(get_db)):
    return db.scalars(select(Environment).order_by(Environment.name)).all()


@router.post("/environments", response_model=EnvironmentOut, status_code=201)
def create_environment(data: EnvironmentIn, db: Session = Depends(get_db)):
    if db.scalar(select(Environment.id).where(Environment.name == data.name)) is not None:
        raise HTTPException(409, "An environment with that name already exists")
    if data.create_venv and data.env_type != EnvironmentType.python:
        raise HTTPException(400, "Managed environments must use the Python environment type")
    packages = data.packages
    if data.create_venv:
        try:
            packages = validate_package_specs(data.packages)  # fail fast, not mid-build
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    values = data.model_dump(exclude={"create_venv", "packages", "base_executable"})
    environment = Environment(
        **values,
        managed=data.create_venv,
        status=EnvironmentStatus.creating if data.create_venv else EnvironmentStatus.ready,
        base_executable=data.base_executable,
        packages_json=packages,
    )
    if not data.create_venv:
        try:
            validate_external(environment)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    saved = save(db, environment)
    changelog.created(db, saved)
    return saved


@router.get("/environments/{object_id}", response_model=EnvironmentOut)
def get_environment(object_id: int, db: Session = Depends(get_db)):
    return get_or_404(db, Environment, object_id)


@router.put("/environments/{object_id}", response_model=EnvironmentOut)
def update_environment(object_id: int, data: EnvironmentUpdate, db: Session = Depends(get_db)):
    environment = get_or_404(db, Environment, object_id)
    if environment.status in (EnvironmentStatus.creating, EnvironmentStatus.building):
        raise HTTPException(409, "Environment cannot be edited while a build is in progress")
    values = data.model_dump(exclude_unset=True)
    if values.get("env_type") is None:
        values.pop("env_type", None)
    if environment.managed:
        values = {
            key: value for key, value in values.items()
            if key in {"name", "description", "env_vars_json"}
        }
    before = changelog.snapshot(environment)
    apply_update(environment, values)
    if not environment.managed:
        try:
            validate_external(environment)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    saved = save(db, environment)
    changelog.updated(db, before, saved)
    return saved


@router.post("/environments/{object_id}/rebuild", response_model=EnvironmentOut)
def rebuild_environment(
    object_id: int, data: EnvironmentRebuild, db: Session = Depends(get_db)
):
    environment = get_or_404(db, Environment, object_id)
    if not environment.managed:
        raise HTTPException(400, "Only managed environments can be rebuilt")
    if environment.status in (EnvironmentStatus.creating, EnvironmentStatus.building):
        raise HTTPException(409, "An environment build is already in progress")
    before = changelog.snapshot(environment)
    if data.packages is not None:
        try:
            environment.packages_json = validate_package_specs(data.packages)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    if data.base_executable is not None:
        environment.base_executable = data.base_executable
    environment.status = EnvironmentStatus.creating
    environment.last_error = None
    saved = save(db, environment)
    changelog.updated(db, before, saved, "rebuilt")
    return saved


@router.post("/environments/{object_id}/validate", response_model=EnvironmentOut)
def validate_environment(object_id: int, db: Session = Depends(get_db)):
    environment = get_or_404(db, Environment, object_id)
    if environment.managed:
        if environment.status not in (EnvironmentStatus.ready, EnvironmentStatus.degraded) or not environment.executable:
            raise HTTPException(400, environment.last_error or "Environment is not ready")
        return environment
    try:
        validate_external(environment)
    except ValueError as exc:
        environment.status = EnvironmentStatus.failed
        environment.last_error = str(exc)
        db.commit()
        raise HTTPException(400, str(exc)) from exc
    return save(db, environment)


@router.delete("/environments/{object_id}", status_code=204)
def delete_environment(object_id: int, db: Session = Depends(get_db)):
    environment = get_or_404(db, Environment, object_id)
    if environment.status in (EnvironmentStatus.creating, EnvironmentStatus.building):
        raise HTTPException(409, "Environment cannot be removed while a build is in progress")
    # A running task executes from this directory: deleting it would pull the
    # interpreter out from under the process, and send the run's remaining
    # tasks to whatever default environment they fall back to.
    if environment.id in environment_ids_in_use(db):
        raise HTTPException(409, f"Environment '{environment.name}' is in use by a running "
                                 "workflow run; remove it once the run finishes")
    environment_id, managed = environment.id, environment.managed
    before = changelog.snapshot(environment)
    db.delete(environment); db.commit()
    changelog.deleted(db, before)
    if managed:
        remove_managed_files(environment_id)
    return Response(status_code=204)
