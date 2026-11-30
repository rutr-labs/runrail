"""The change log, to read. Nothing here writes: entries come from
runrail.changelog as changes happen, and there is no route that edits or
deletes one."""

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from runrail import changelog
from runrail.api.crud import get_or_404
from runrail.db import get_db
from runrail.models import Change, Workflow

router = APIRouter(prefix="/api", tags=["change-log"])


def _utc(instant: datetime) -> datetime:
    return instant.replace(tzinfo=UTC) if instant.tzinfo is None else instant.astimezone(UTC)


def _page(db: Session, stmt, before: int | None, limit: int) -> dict:
    """Newest first, `limit` at a time. `next_before` is what to send as
    `before` for the page after this one, or null on the last."""
    if before is not None:
        stmt = stmt.where(Change.id < before)
    rows = db.scalars(stmt.order_by(Change.id.desc()).limit(limit + 1)).all()
    more = len(rows) > limit
    rows = rows[:limit]
    return {"entries": [changelog.entry_out(row) for row in rows],
            "next_before": rows[-1].id if more else None}


@router.get("/change-log")
def list_changes(kind: str | None = None, thing_id: int | None = None,
                 name: str | None = Query(None, max_length=255), who: str | None = None,
                 action: str | None = None,
                 since: datetime | None = None, until: datetime | None = None,
                 before: int | None = Query(None, ge=1), limit: int = Query(50, ge=1, le=200),
                 db: Session = Depends(get_db)):
    """Who changed what, newest first.

    `kind` is workflow, task, service, environment, project, variable,
    settings, token, access, run, system, configuration or database;
    `thing_id` with it names one thing, and `name` matches part of a name.
    `since` and `until` bound the time (an instant without an offset is UTC).
    The reply also lists the kinds and people there are entries for, for the
    filters on the page.
    """
    stmt = select(Change)
    if kind:
        stmt = stmt.where(Change.kind == kind)
    if thing_id is not None:
        stmt = stmt.where(Change.thing_id == thing_id)
    if name and name.strip():
        stmt = stmt.where(func.lower(Change.thing_name).contains(name.strip().lower(), autoescape=True))
    if who:
        stmt = stmt.where(Change.who == who)
    if action:
        stmt = stmt.where(Change.action == action)
    if since:
        stmt = stmt.where(Change.at >= _utc(since))
    if until:
        stmt = stmt.where(Change.at < _utc(until))
    page = _page(db, stmt, before, limit)
    page["kinds"] = sorted(db.scalars(select(Change.kind).distinct()))
    page["people"] = sorted(db.scalars(select(Change.who).distinct()))
    return page


@router.get("/workflows/{workflow_id}/history")
def workflow_history(workflow_id: int, before: int | None = Query(None, ge=1),
                     limit: int = Query(50, ge=1, le=200), db: Session = Depends(get_db)):
    """Changes to one workflow and its tasks, and the approvals on its runs,
    newest first."""
    get_or_404(db, Workflow, workflow_id)
    return _page(db, select(Change).where(Change.workflow_id == workflow_id), before, limit)
