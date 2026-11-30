"""Settings and system: what the Settings page reads and changes.

Settings are validated and stored by runrail.runtime_settings, which also
tells the page which ones the environment pins. The system endpoints never
block on anything slow — storage figures and the update check come from
background measurements with their age attached.
"""

import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from runrail import changelog, notify, runtime_settings, system
from runrail.api.ws import manager as ws_manager
from runrail.db import get_db
from runrail.models import now
from runrail.schemas import shown_address

router = APIRouter(prefix="/api", tags=["system"])

#: A backup upload larger than this is refused before it is read in full.
MAX_RESTORE_BYTES = 512 * 1024 * 1024


@router.get("/settings")
def list_settings(db: Session = Depends(get_db)):
    settings = runtime_settings.describe(db)
    for item in settings:
        # The default webhook is a credential; see runrail.schemas.shown_address.
        if item["key"] == "notify_webhook_url":
            item["value"] = shown_address(item["value"])
    return {"settings": settings,
            "event_kinds": list(runtime_settings.EVENT_KINDS)}


@router.put("/settings")
def update_settings(values: dict[str, Any], db: Session = Depends(get_db)):
    """Save the given settings. All or nothing: the first invalid value (422)
    or environment-pinned key (409) stops the whole save."""
    try:
        for key in values:
            runtime_settings.definition(key)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from None
    before = _setting_values(db, values)
    try:
        saved = runtime_settings.save(db, values)
    except runtime_settings.SettingLocked as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    old, new = changelog.difference(before, _setting_values(db, values))
    if new:
        changelog.record(db, "updated", "settings", name="Settings", before=old, after=new)
    if "change_log_days" in values:
        changelog.prune(db)
    # A retention figure applies now, not at the scheduler's next pass hours
    # away; the page follows the cleanup through /system/status.
    days = runtime_settings.current("retention_days")
    if "retention_days" in values and days:
        system.cleanup.start(days)
    ws_manager.notify({"type": "system_updated"})
    return {"settings": saved, "event_kinds": list(runtime_settings.EVENT_KINDS)}


def _setting_values(db: Session, keys) -> dict[str, Any]:
    """The effective value of each of these settings, as stored."""
    return {item["key"]: item["value"] for item in runtime_settings.describe(db)
            if item["key"] in keys}


@router.post("/settings/notify-test")
def test_default_webhook(db: Session = Depends(get_db)):
    """Post a test message to the default webhook now, policy or no policy."""
    url = runtime_settings.current("notify_webhook_url")
    if not url:
        raise HTTPException(400, "No default webhook is set")
    error = notify.deliver(url, "🔔 RunRail: test message from Settings.", event="test")
    return {"ok": error is None, "error": error, "url_host": urlsplit(url).hostname}


@router.get("/system/status")
def system_status(refresh: bool = False, db: Session = Depends(get_db)):
    return system.status(db, refresh=refresh)


class PauseIn(BaseModel):
    paused: bool


@router.post("/system/pause")
def set_paused(data: PauseIn, db: Session = Depends(get_db)):
    """Pause (or resume) everything new: queued runs wait and services are not
    started until resumed; what is executing finishes. The status reply says
    how much is still draining."""
    was_paused = bool(_setting_values(db, {"paused"}).get("paused"))
    try:
        runtime_settings.save(db, {"paused": data.paused})
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    if was_paused != data.paused:
        changelog.record(db, "paused" if data.paused else "resumed", "system", name="RunRail")
    ws_manager.notify({"type": "system_updated"})
    return system.status(db)


@router.get("/system/retention-preview")
def retention_preview(days: int = Query(..., ge=0), db: Session = Depends(get_db)):
    return system.retention_preview(db, days)


@router.get("/system/backup")
def download_backup(background: BackgroundTasks, include_key: bool = Query(False),
                    db: Session = Depends(get_db)):
    """A zip of the configuration (YAML), the SQLite database and a manifest;
    with `include_key`, also the key that opens the secrets inside."""
    handle = tempfile.NamedTemporaryFile(prefix="runrail-backup-", suffix=".zip", delete=False)
    handle.close()
    path = Path(handle.name)
    try:
        system.write_backup(db, path, include_key=include_key)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    background.add_task(path.unlink, missing_ok=True)
    stamp = now().strftime("%Y%m%d-%H%M%S")
    return FileResponse(path, media_type="application/zip",
                        filename=f"runrail-backup-{stamp}.zip")


@router.get("/system/restore-points")
def restore_points():
    return {"points": system.list_restore_points(), "directory": str(system.backups_dir())}


async def _upload(request: Request) -> bytes:
    """The zip from the request body: declared as one, and read with a running
    cap rather than trusting Content-Length (a chunked upload has none)."""
    if not request.headers.get("content-type", "").startswith("application/zip"):
        raise HTTPException(415, "Send the backup as application/zip")
    length = request.headers.get("content-length")
    if length and int(length) > MAX_RESTORE_BYTES:
        raise HTTPException(413, "That backup is too large to restore through the browser; "
                                 "use `runrail restore` on the machine")
    parts, total = [], 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > MAX_RESTORE_BYTES:
            raise HTTPException(413, "That backup is too large to restore through the browser; "
                                     "use `runrail restore` on the machine")
        parts.append(chunk)
    data = b"".join(parts)
    if not data:
        raise HTTPException(400, "Send the backup zip as the request body")
    return data


@router.post("/system/restore/preview")
async def restore_preview(request: Request):
    data = await _upload(request)
    try:
        return system.inspect_backup(data)
    except system.BackupError as exc:
        raise HTTPException(422, str(exc)) from None


@router.post("/system/restore")
async def restore(request: Request, db: Session = Depends(get_db)):
    """Apply the backup's configuration. The database file inside it is not
    touched from here: that is `runrail restore <zip>` with the server stopped."""
    data = await _upload(request)
    try:
        summary = system.restore_configuration(db, data)
    except system.BackupError as exc:
        raise HTTPException(422, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(422, f"The configuration could not be applied: {exc}") from None
    return {"summary": summary}
