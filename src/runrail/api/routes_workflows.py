
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.orm import Session, selectinload

from runrail import chaining, changelog, notify, runtime_settings
from runrail.api.crud import (
    apply_update,
    check_schedulable,
    create_backfill,
    create_run,
    ensure_environment_ready,
    get_or_404,
    save,
)
from runrail.api.ws import manager as ws_manager
from runrail.db import get_db
from runrail.models import (
    LockMode,
    Project,
    RunStatus,
    Task,
    TaskRun,
    TaskRunStatus,
    TaskType,
    TriggerType,
    Workflow,
    WorkflowRun,
    WorkflowUpstream,
    now,
)
from runrail.run_parameters import ParameterError
from runrail.schemas import (
    BackfillCreate,
    RunCreate,
    TaskIn,
    TaskOut,
    WorkflowIn,
    WorkflowOut,
    WorkflowRunOut,
)

router = APIRouter(prefix="/api")


def _validate_dependencies(
    db: Session, workflow_id: int, name: str, depends_on: list[str],
    exclude_task_id: int | None = None,
) -> None:
    """Reject dependencies on unknown tasks and dependency cycles at write time."""
    tasks = db.scalars(select(Task).where(Task.workflow_id == workflow_id)).all()
    graph = {t.name: set(t.depends_on_json or []) for t in tasks if t.id != exclude_task_id}
    graph[name] = set(depends_on)
    unknown = sorted(dep for dep in depends_on if dep != name and dep not in graph)
    if unknown:
        raise HTTPException(422, f"Unknown task dependencies: {', '.join(unknown)}")
    visiting: set[str] = set()
    visited: set[str] = set()

    def has_cycle(node: str) -> bool:
        if node in visited: return False
        if node in visiting: return True
        visiting.add(node)
        if any(has_cycle(dep) for dep in graph.get(node, ())): return True
        visiting.discard(node); visited.add(node)
        return False

    if has_cycle(name):
        raise HTTPException(422, "These dependencies would create a cycle")


def _ensure_workflow_runnable(db: Session, workflow: Workflow) -> None:
    project = db.get(Project, workflow.project_id) if workflow.project_id else None
    tasks = db.scalars(select(Task).where(Task.workflow_id == workflow.id)).all()
    if not tasks:
        raise HTTPException(409, "Add at least one task before running this workflow")
    for task in tasks:
        task_project = db.get(Project, task.project_id) if task.project_id else project
        environment_id = (
            task.environment_id
            or workflow.default_environment_id
            or (task_project.default_environment_id if task_project else None)
        )
        if task.task_type in (TaskType.python, TaskType.notebook) and environment_id is None:
            raise HTTPException(
                409, f"Task '{task.name}' requires an execution environment"
            )
        ensure_environment_ready(db, environment_id)


@router.get("/workflows", response_model=list[WorkflowOut])
def list_workflows(db: Session = Depends(get_db)):
    return db.scalars(select(Workflow).options(selectinload(Workflow.upstream_links))
                      .order_by(Workflow.name)).all()


@router.post("/workflows", response_model=WorkflowOut, status_code=201)
def create_workflow(data: WorkflowIn, db: Session = Depends(get_db)):
    ensure_environment_ready(db, data.default_environment_id)
    workflow = Workflow(**data.model_dump(exclude={"after"}))
    _set_after_or_422(db, workflow, data.after)
    _schedulable_or_422(workflow)
    saved = save(db, workflow)
    changelog.created(db, saved)
    ws_manager.notify({"type": "workflow_updated", "id": saved.id})
    return saved


def _set_after_or_422(db: Session, workflow: Workflow, after: list[int] | None) -> None:
    """Check and store what the workflow runs after. None leaves the links as
    they are but still checks them against the row: a schedule added to a
    chained workflow is refused, not quietly kept beside the chain."""
    ids = workflow.after if after is None else after
    try:
        # No autoflush: the row may carry a pending rename that clashes, which
        # save() reports as a 409 rather than this check as a 500.
        with db.no_autoflush:
            ids = chaining.check_upstreams(db, workflow.id, workflow.name, ids, workflow.schedule_cron)
    except chaining.ChainError as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from None
    if after is not None:
        chaining.set_upstreams(workflow, ids)


def _schedulable_or_422(workflow: Workflow) -> None:
    try:
        check_schedulable(workflow)
    except ParameterError as exc:
        raise HTTPException(422, str(exc)) from None


@router.get("/workflows/{object_id}", response_model=WorkflowOut)
def get_workflow(object_id: int, db: Session = Depends(get_db)):
    return get_or_404(db, Workflow, object_id)


@router.put("/workflows/{object_id}", response_model=WorkflowOut)
def update_workflow(object_id: int, data: WorkflowIn, db: Session = Depends(get_db)):
    ensure_environment_ready(db, data.default_environment_id)
    workflow = get_or_404(db, Workflow, object_id)
    before = changelog.snapshot(workflow)
    was_enabled, was_watched = workflow.enabled, workflow.missed_run_grace_minutes
    changes = data.model_dump(exclude_unset=True)
    after = changes.pop("after", None)
    workflow = apply_update(workflow, changes)
    _set_after_or_422(db, workflow, after)
    if workflow.enabled and not was_enabled:
        mark_enabled(workflow)
    # A workflow nobody watches any more has nothing to be "still missing".
    if workflow.schedule_cron is None or (was_watched and not workflow.missed_run_grace_minutes):
        workflow.missed_notified_at = None
    # The invariant belongs to the stored row, not to one payload: a partial
    # update that clears the resource while saying nothing about the mode would
    # otherwise leave `exclusive` behind, claiming a rule with nothing to apply
    # it to.
    if not workflow.lock_resource:
        workflow.lock_mode = LockMode.shared
    try:
        check_schedulable(workflow)
    except ParameterError as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from None
    saved = save(db, workflow)
    changelog.updated(db, before, saved)
    ws_manager.notify({"type": "workflow_updated", "id": saved.id})
    return saved


class ScheduleSwitch(BaseModel):
    enabled: bool


@router.post("/workflows/{object_id}/schedule", response_model=WorkflowOut)
def switch_schedule(object_id: int, data: ScheduleSwitch, db: Session = Depends(get_db)):
    """Pause or resume a workflow without editing it: what someone operating
    RunRail may do, where saving the workflow needs full access."""
    workflow = get_or_404(db, Workflow, object_id)
    before = changelog.snapshot(workflow)
    if data.enabled and not workflow.enabled:
        mark_enabled(workflow)
    workflow.enabled = data.enabled
    saved = save(db, workflow)
    changelog.updated(db, before, saved, "resumed" if data.enabled else "paused")
    ws_manager.notify({"type": "workflow_updated", "id": saved.id})
    return saved


def mark_enabled(workflow: Workflow) -> None:
    """Switching a workflow on starts a new count for auto-pause and closes the
    record of the pause that switched it off."""
    workflow.enabled_at = now()
    workflow.auto_paused_at = None
    workflow.auto_paused_run_id = None


@router.post("/workflows/{object_id}/notify-test")
def test_notification(object_id: int, db: Session = Depends(get_db)):
    """Post a test message to the workflow's webhook now, and say what happened.
    Delivery failures are otherwise only logged and recorded on the workflow."""
    workflow = get_or_404(db, Workflow, object_id)
    url = workflow.notify_webhook_url or runtime_settings.current("notify_webhook_url")
    if not url:
        raise HTTPException(400, "No webhook is configured for this workflow or as the default")
    error = notify.send(url, f"🔔 RunRail: test message for workflow '{workflow.name}'.",
                        workflow if workflow.notify_webhook_url else None,
                        event="test", workflow=workflow.name)
    workflow.webhook_error, workflow.webhook_error_at = error, (now() if error else None)
    db.commit()
    return {"ok": error is None, "error": error, "url_host": notify.shown_host(url)}


@router.delete("/workflows/{object_id}", status_code=204)
def delete_workflow(object_id: int, db: Session = Depends(get_db)):
    workflow = get_or_404(db, Workflow, object_id)
    before = changelog.snapshot(workflow)
    # Workflows that ran after this one simply stop starting on their own.
    # The foreign key cascades this too; said here so it never rests on a
    # SQLite connection having foreign keys switched on.
    db.execute(delete(WorkflowUpstream).where(WorkflowUpstream.upstream_id == object_id))
    db.delete(workflow); db.commit()
    changelog.deleted(db, before)
    ws_manager.notify({"type": "workflow_updated", "id": object_id})
    return Response(status_code=204)


@router.get("/workflows/{object_id}/chain")
def workflow_chain(object_id: int, db: Session = Depends(get_db)):
    """What this workflow runs after (each with its last result, and whether it
    has succeeded since this one last started) and what runs after it."""
    return chaining.chain_view(db, get_or_404(db, Workflow, object_id))


@router.post("/workflows/{object_id}/run", response_model=WorkflowRunOut, status_code=201)
def run_workflow(object_id: int, data: RunCreate, db: Session = Depends(get_db)):
    workflow = get_or_404(db, Workflow, object_id)
    _ensure_workflow_runnable(db, workflow)
    try:
        run = create_run(db, workflow, TriggerType.manual, data.parameters)
    except ParameterError as exc:
        raise HTTPException(422, str(exc)) from None
    ws_manager.notify({"type": "run_created", "id": run.id, "workflow_id": run.workflow_id})
    return run


@router.post("/workflows/{object_id}/backfill", response_model=list[WorkflowRunOut], status_code=201)
def backfill_workflow(object_id: int, data: BackfillCreate, db: Session = Depends(get_db)):
    workflow = get_or_404(db, Workflow, object_id)
    _ensure_workflow_runnable(db, workflow)
    try:
        runs = create_backfill(db, workflow, data.from_date, data.to_date, data.parameters)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    for run in runs:
        ws_manager.notify({"type": "run_created", "id": run.id, "workflow_id": run.workflow_id})
    return runs


@router.get("/workflows/{workflow_id}/tasks", response_model=list[TaskOut])
def list_tasks(workflow_id: int, db: Session = Depends(get_db)):
    get_or_404(db, Workflow, workflow_id)
    return db.scalars(select(Task).where(Task.workflow_id == workflow_id).order_by(Task.id)).all()


@router.post("/workflows/{workflow_id}/tasks", response_model=TaskOut, status_code=201)
def create_task(workflow_id: int, data: TaskIn, db: Session = Depends(get_db)):
    get_or_404(db, Workflow, workflow_id)
    ensure_environment_ready(db, data.environment_id)
    _validate_dependencies(db, workflow_id, data.name, data.depends_on_json)
    saved = save(db, Task(workflow_id=workflow_id, **data.model_dump()))
    changelog.created(db, saved)
    ws_manager.notify({"type": "workflow_updated", "id": workflow_id})
    return saved


@router.get("/tasks/{object_id}", response_model=TaskOut)
def get_task(object_id: int, db: Session = Depends(get_db)):
    return get_or_404(db, Task, object_id)


@router.put("/tasks/{object_id}", response_model=TaskOut)
def update_task(object_id: int, data: TaskIn, db: Session = Depends(get_db)):
    task = get_or_404(db, Task, object_id)
    ensure_environment_ready(db, data.environment_id)
    before = changelog.snapshot(task)
    old_name = task.name
    if task.workflow_id is not None:
        _validate_dependencies(
            db, task.workflow_id, data.name, data.depends_on_json, exclude_task_id=task.id
        )
        if data.name != old_name:  # keep sibling dependencies pointing at the renamed task
            for sibling in db.scalars(select(Task).where(Task.workflow_id == task.workflow_id,
                                                         Task.id != task.id)):
                if old_name in (sibling.depends_on_json or []):
                    sibling.depends_on_json = [
                        data.name if dep == old_name else dep for dep in sibling.depends_on_json
                    ]
    saved = save(db, apply_update(task, data.model_dump(exclude_unset=True)))
    changelog.updated(db, before, saved)
    if saved.workflow_id is not None:
        ws_manager.notify({"type": "workflow_updated", "id": saved.workflow_id})
    return saved


@router.delete("/tasks/{object_id}", status_code=204)
def delete_task(object_id: int, db: Session = Depends(get_db)):
    task = get_or_404(db, Task, object_id)
    # A running run will reach this task with the definition it started with,
    # and its attempt could not even be recorded once the row is gone (task
    # runs reference the task). Edits apply from the next run; a delete waits.
    if task.workflow_id is not None and db.scalar(select(WorkflowRun.id).where(
            WorkflowRun.workflow_id == task.workflow_id,
            WorkflowRun.status == RunStatus.running).limit(1)) is not None:
        raise HTTPException(409, f"Task '{task.name}' belongs to a run that is executing; "
                                 "delete it once the run finishes, or cancel the run")
    # A run parked on this task's gate has to be released BEFORE the row goes.
    # TaskRun.task_id cascades on delete, so the gate row disappears with the
    # task while the run stays waiting_approval — a state whose only exits were
    # approve and reject, both now impossible. That run would hold its
    # concurrency slot and its resource lock forever; worse, the held slot makes
    # every later scheduled fire coalesce into nothing, so the workflow's
    # schedule dies silently and the watchdog stays quiet because
    # waiting_approval reads as in-flight.
    parked = db.scalars(
        select(WorkflowRun)
        .join(TaskRun, TaskRun.workflow_run_id == WorkflowRun.id)
        .where(TaskRun.task_id == task.id,
               TaskRun.status == TaskRunStatus.awaiting_approval,
               WorkflowRun.status == RunStatus.waiting_approval)).unique().all()
    for run in parked:
        run.status = RunStatus.cancelled
        run.finished_at = now()
        for row in db.scalars(select(TaskRun).where(
                TaskRun.workflow_run_id == run.id,
                TaskRun.status.in_((TaskRunStatus.queued, TaskRunStatus.awaiting_approval)))):
            row.status = TaskRunStatus.cancelled
            row.error_message = "The task this run was waiting on was deleted"

    if task.workflow_id is not None:  # drop the deleted task from sibling dependency lists
        for sibling in db.scalars(select(Task).where(Task.workflow_id == task.workflow_id,
                                                     Task.id != task.id)):
            if task.name in (sibling.depends_on_json or []):
                sibling.depends_on_json = [d for d in sibling.depends_on_json if d != task.name]
    before = changelog.snapshot(task)
    db.delete(task); db.commit()
    changelog.deleted(db, before)
    for run in parked:
        ws_manager.notify({"type": "run_updated", "id": run.id})
    if task.workflow_id is not None:
        ws_manager.notify({"type": "workflow_updated", "id": task.workflow_id})
    return Response(status_code=204)
