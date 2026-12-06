import os
import signal
import sys
import threading
import time
import webbrowser
from datetime import date, datetime
from pathlib import Path

import typer
import uvicorn
from sqlalchemy import select

from runrail import access, changelog
from runrail.api.crud import create_backfill, create_run
from runrail.config import env_file, get_settings, ignored_env_file
from runrail.db import SessionLocal, init_db
from runrail.models import RunStatus, TriggerType, Workflow, WorkflowRun, _aware, now
from runrail.scheduler.service import SchedulerService
from runrail.worker.service import WorkerService

app = typer.Typer(help="RunRail: workflows for the scripts you already have", no_args_is_help=True)


def _workflow(db, name: str) -> Workflow:
    workflow = db.scalar(select(Workflow).where(Workflow.name == name))
    if not workflow: raise typer.BadParameter(f"Workflow '{name}' does not exist")
    return workflow


def _params(values: list[str] | None) -> dict[str, str]:
    result = {}
    for value in values or []:
        if "=" not in value: raise typer.BadParameter(f"Parameter must be key=value: {value}")
        key, item = value.split("=", 1); result[key] = item
    return result


@app.command()
def init() -> None:
    """Create RunRail's home, database, log, and artifact directories."""
    init_db()
    typer.echo(f"RunRail initialized at {get_settings().home.resolve()}")


def _apply_yaml(file: Path) -> None:
    """Apply a workflows YAML (shared by 'apply', 'import', and first-run)."""
    import yaml

    from runrail.workflow_io import apply_workflows

    init_db()
    try:
        data = yaml.safe_load(file.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise typer.BadParameter(f"Could not read {file}: {exc}") from exc
    with SessionLocal() as db:
        try:
            summary = apply_workflows(db, data or {}, source=file.name)
        except (ValueError, KeyError) as exc:
            raise typer.BadParameter(str(exc)) from exc
    for verb in ("created", "updated"):
        for wf_name in summary[verb]:
            typer.echo(f"{verb}: {wf_name}")
    # Said, not refused: the file is applied, and this is what to add.
    for line in summary.get("missing", []):
        typer.echo(f"missing: {line}")


def _import_source(source: Path) -> None:
    """Import a previous data directory or a workflows YAML into this home.

    Directories are copied before init_db so the normal startup migrations
    upgrade the imported database; YAML files need the schema first, so there
    the order flips.
    """
    from runrail.importer import ImportSourceError, import_home

    source = source.expanduser()
    if source.is_dir():
        settings = get_settings()
        if settings.db_url is not None:
            # The copy would land in a file the app never opens, and the
            # summary would still say "Imported" with a workflow count.
            raise typer.BadParameter(
                "RUNRAIL_DB_URL is set, so this RunRail does not read a runrail.db in its "
                "home; a data-directory import has nowhere to go. Unset it to import into "
                "SQLite, or point RUNRAIL_DB_URL at the database you want to use.")
        try:
            lines = import_home(source, settings.home, on_progress=typer.echo)
        except ImportSourceError as exc:
            raise typer.BadParameter(str(exc)) from exc
        init_db()  # upgrades the imported database to the current schema
        with SessionLocal() as db:
            changelog.record(db, "imported", "database", name=str(source.resolve()))
        typer.echo(f"Imported {source.expanduser().resolve()} → {settings.home.resolve()}")
        for line in lines:
            typer.echo(f"  {line}")
    elif source.is_file():
        _apply_yaml(source)
    else:
        raise typer.BadParameter(f"{source} does not exist")


@app.command("import")
def import_data(source: str = typer.Argument(
        ..., help="A previous RunRail data directory, or a YAML file from 'runrail export'")) -> None:
    """Import an existing RunRail data directory or workflows YAML into this home."""
    _import_source(Path(source))


@app.command()
def backup(out: str | None = typer.Option(None, "--out", help="Where to write the zip"),
           include_secrets_key: bool = typer.Option(
               False, "--include-secrets-key",
               help="Put the key that opens the secrets in the zip; keep it like a password")) -> None:
    """Write a backup zip: configuration as YAML, the SQLite database, a manifest."""
    from runrail import system
    init_db()
    path = Path(out) if out else Path(f"runrail-backup-{datetime.now():%Y%m%d-%H%M%S}.zip")
    with SessionLocal() as db:
        manifest = system.write_backup(db, path, include_key=include_secrets_key)
    counts = manifest["counts"]
    typer.echo(f"Wrote {path} — {counts['workflows']} workflows, {counts['services']} services, "
               f"{counts['runs']} runs" + ("" if manifest["includes_database"]
                                          else " (configuration only: PostgreSQL)"))


@app.command("secrets-key")
def secrets_key() -> None:
    """Print the key this home encrypts secrets with, to move it into
    RUNRAIL_SECRETS_KEY or keep a copy somewhere safe."""
    from runrail import variables
    try:
        key = variables.load_key(get_settings())
    except variables.SecretsKeyError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from None
    if key is None:
        typer.echo("No secrets key yet: one is made when the first secret is saved.", err=True)
        raise typer.Exit(1)
    typer.echo("Anyone with this key and a copy of the database can read every secret.", err=True)
    typer.echo(key.decode())


@app.command()
def restore(archive: str = typer.Argument(..., help="A zip from 'runrail backup'"),
            yes: bool = typer.Option(False, "--yes", help="Do not ask")) -> None:
    """Replace this home's database with the one in a backup. Stop RunRail first."""
    from runrail import system
    settings = get_settings()
    path = Path(archive)
    if not path.is_file():
        raise typer.BadParameter(f"{path} is not a file")
    try:
        found = system.inspect_backup(path)
    except system.BackupError as exc:
        raise typer.BadParameter(str(exc)) from None
    manifest = found["manifest"]
    typer.echo(f"Backup from {manifest.get('created_at')} by RunRail {manifest.get('runrail_version')}: "
               f"{manifest.get('counts', {}).get('runs', '?')} runs, "
               f"{manifest.get('counts', {}).get('workflows', '?')} workflows")
    typer.echo(f"This replaces the database at {settings.home.resolve()} (kept as a restore point).")
    if not yes and not typer.confirm("Continue?", default=False):
        raise typer.Exit(1)
    try:
        for line in system.restore_database(path, settings):
            typer.echo(line)
    except system.BackupError as exc:
        typer.echo(f"Not restored: {exc}", err=True)
        raise typer.Exit(1) from None
    _note_restore(path, manifest)


def _note_restore(path: Path, manifest: dict) -> None:
    """Say in the restored database's change log that it was restored. A
    backup from before the change log existed has no table for it until the
    next start runs the migrations, and is left as it is."""
    from sqlalchemy import inspect

    from runrail import db as database
    try:
        if not inspect(database.engine).has_table("change_log"):
            return
        with SessionLocal() as db:
            changelog.record(db, "backup restored", "database", name=path.name,
                             after={"backup_made": manifest.get("created_at"),
                                    "runrail_version": manifest.get("runrail_version")})
    except Exception as exc:  # the restore itself is done; say so and carry on
        typer.echo(f"The restore was not added to the change log: {exc}", err=True)


def _offer_first_run_import() -> None:
    """On a brand-new home, offer to bring over an existing setup (TTY only)."""
    from runrail.importer import is_fresh_home

    settings = get_settings()
    if not is_fresh_home(settings) or not (sys.stdin.isatty() and sys.stdout.isatty()):
        return
    typer.echo(f"Setting up a new RunRail workspace at {settings.home.resolve()}")
    typer.echo("  Have an existing setup? Enter the path to its data directory")
    typer.echo("  (e.g. ./.runrail) or a workflows YAML from 'runrail export'.")
    typer.echo("  Press Enter to start fresh.")
    try:
        answer = typer.prompt("Import from", default="", show_default=False).strip()
    except typer.Abort:  # Ctrl+C / Ctrl+D at the offer means "no import", not "don't start"
        typer.echo("")
        return
    if not answer:
        return
    try:
        _import_source(Path(answer))
    except typer.BadParameter as exc:
        typer.echo(f"Import failed: {exc.message}", err=True)
        typer.echo("Fix the source and retry with 'runrail import <path>', or run "
                   "'runrail serve' again to start fresh.", err=True)
        raise typer.Exit(1) from exc


def _check_home_writable() -> None:
    """Say plainly when the data folder belongs to someone else. The usual
    cause is a container volume made before RunRail stopped running as root."""
    home = get_settings().home
    try:
        home.mkdir(parents=True, exist_ok=True)
        probe = home / ".write-check"
        probe.write_bytes(b"")
        probe.unlink()
    except OSError:
        typer.secho(
            f"RunRail cannot write to its data folder, {home}. If this is a container volume from "
            "before 0.10, hand it to RunRail's user once:\n"
            "  docker compose run --rm --user root runrail chown -R runrail:runrail /data",
            fg=typer.colors.RED, err=True)
        raise typer.Exit(1) from None


def _listen(host: str | None, port: int | None, certfile: Path | None, keyfile: Path | None):
    """Settle where this process listens, and refuse a setup that would leave
    RunRail open. Flags are written back to the environment so the API, which
    reads settings on its own, sees the same answer."""
    for name, value in (("HOST", host), ("PORT", port), ("SSL_CERTFILE", certfile), ("SSL_KEYFILE", keyfile)):
        if value is not None:
            os.environ[f"RUNRAIL_{name}"] = str(value)
    get_settings.cache_clear()
    settings = get_settings()
    ignored = ignored_env_file()
    if ignored is not None:
        typer.secho(
            f"Note: {ignored} sets RUNRAIL_ values, and RunRail no longer reads a .env from the folder "
            f"it is started in. Move those lines to {env_file()} to keep them.",
            fg=typer.colors.YELLOW, err=True)
    try:
        access.check_startup(settings.host, settings)
        if settings.sign_in:
            access.sign_in_token(settings, create=True)
    except access.AccessError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(1) from None
    return settings


def _local_url(settings) -> str:
    """The address to open from this machine."""
    if settings.public_url:
        return settings.public_url.rstrip("/")
    host = settings.host if access.is_loopback(settings.host) else "localhost"
    if ":" in host:
        host = f"[{host.strip('[]')}]"
    return f"{'https' if settings.ssl_certfile else 'http'}://{host}:{settings.port}"


#: Where the address RunRail last started on is kept, so `runrail token` can
#: print a link with the right port when that came from a flag.
ADDRESS_FILE = "server.url"


def _remember_address(settings, url: str) -> None:
    try:
        (settings.home / ADDRESS_FILE).write_text(url + "\n", encoding="utf-8")
    except OSError:
        pass  # only a convenience: the link then shows the configured port


def _last_address(settings) -> str:
    if not settings.public_url:
        try:
            saved = (settings.home / ADDRESS_FILE).read_text(encoding="utf-8").strip()
        except OSError:
            saved = ""
        if saved.startswith(("http://", "https://")):
            return saved
    return _local_url(settings)


def _announce(settings, *, open_browser: bool) -> None:
    """Say where RunRail is and how to get in. The sign-in link is shown only
    to a person at a terminal: output that is piped somewhere (a log file, a
    container's log) is told to ask for it with `runrail token` instead."""
    url = _local_url(settings)
    _remember_address(settings, url)
    typer.echo(f"RunRail is ready at {url}")
    if access.on_network(settings) and not access.serves_https(settings):
        if settings.container:
            # A container cannot see how its port is published; the address
            # people were given says other machines use it.
            warning = (f"Warning: RunRail is reached at {settings.public_url} over plain HTTP, so the "
                       "sign-in token can be read by others on the network. Put an HTTPS proxy in "
                       "front and set RUNRAIL_PUBLIC_URL to its https:// address.")
        else:
            warning = (f"Warning: RunRail is listening on {settings.host} over plain HTTP, so the sign-in "
                       "token can be read by others on the network. Pass --ssl-certfile and "
                       "--ssl-keyfile, or put an HTTPS proxy in front and set RUNRAIL_PUBLIC_URL to "
                       "its https:// address.")
        typer.secho(warning, fg=typer.colors.YELLOW, err=True)
    if not settings.sign_in:
        typer.secho("Sign-in is turned off (RUNRAIL_SIGN_IN=false): anything on this machine can use RunRail.",
                    fg=typer.colors.YELLOW, err=True)
        return
    if not sys.stdout.isatty():
        typer.echo("Run 'runrail token' for the sign-in link.")
        return
    link = access.sign_in_url(url, access.sign_in_token(settings))
    typer.echo(f"Sign in with this link (it works until you run 'runrail token --reset'):\n  {link}")
    if open_browser and access.is_loopback(settings.host):
        timer = threading.Timer(1.5, lambda: webbrowser.open(link))
        timer.daemon = True
        timer.start()


def _serve_api(settings) -> None:
    uvicorn.run("runrail.api.app:app", host=settings.host, port=settings.port,
                ssl_certfile=str(settings.ssl_certfile) if settings.ssl_certfile else None,
                ssl_keyfile=str(settings.ssl_keyfile) if settings.ssl_keyfile else None)


_CERT = typer.Option(None, "--ssl-certfile", help="Certificate (PEM) to serve HTTPS with")
_KEY = typer.Option(None, "--ssl-keyfile", help="The certificate's private key (PEM)")
_NO_BROWSER = typer.Option(False, "--no-browser", help="Do not open the sign-in link in a browser")


@app.command()
def api(host: str | None = None, port: int | None = None,
        ssl_certfile: Path | None = _CERT, ssl_keyfile: Path | None = _KEY,
        no_browser: bool = _NO_BROWSER) -> None:
    """Start the API and bundled web UI only."""
    _check_home_writable()
    init_db(); settings = _listen(host, port, ssl_certfile, ssl_keyfile)
    _announce(settings, open_browser=not no_browser)
    _serve_api(settings)


@app.command()
def token(reset: bool = typer.Option(False, "--reset", help="Make a new token; signs out every browser "
                                                              "that used the old link"),
          plain: bool = typer.Option(False, "--plain", help="Print the token alone, for a script")) -> None:
    """Print the link that signs a browser in to this RunRail."""
    init_db(); settings = get_settings()
    try:
        if reset:
            with SessionLocal() as db:
                value = access.reset_sign_in_token(db, settings)
                changelog.record(db, "sign-in link reset", "access")
        else:
            value = access.sign_in_token(settings, create=True)
    except access.AccessError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(1) from None
    if plain:
        typer.echo(value)
        return
    if reset:
        typer.echo("New token made. Browsers that used the old link are signed out.")
    typer.echo(access.sign_in_url(_last_address(settings), value))


@app.command()
def worker(concurrency: int | None = typer.Option(None, "--concurrency", min=1,
                                                  help="Max runs executing at once")) -> None:
    """Start a local subprocess worker."""
    init_db()
    service = WorkerService(concurrency=concurrency)
    typer.echo(f"RunRail worker started (concurrency {service.concurrency})")
    service.run()


@app.command()
def scheduler() -> None:
    """Start the scheduling clock only."""
    init_db(); typer.echo("RunRail scheduler started"); SchedulerService().run_forever()


def _executing_summary(worker_service: WorkerService) -> list[str]:
    """Human lines for what is still executing, with a median-based ETA."""
    run_ids = worker_service.executing_run_ids()
    if not run_ids:
        return ["Waiting for the worker to finish up… (Ctrl+C to force quit)"]
    lines = []
    with SessionLocal() as db:
        for run_id in run_ids:
            run = db.get(WorkflowRun, run_id)
            if run is None:
                continue
            workflow = db.get(Workflow, run.workflow_id)
            name = workflow.name if workflow else f"workflow {run.workflow_id}"
            # Through _aware: PostgreSQL hands back an aware datetime and SQLite a
            # naive one, and subtracting a mix of the two raises TypeError.
            started = _aware(run.started_at) or _aware(run.created_at)
            elapsed = (now() - started).total_seconds()
            durations = sorted(d for d in db.scalars(
                select(WorkflowRun.duration_seconds).where(
                    WorkflowRun.workflow_id == run.workflow_id,
                    WorkflowRun.status == RunStatus.success,
                    WorkflowRun.duration_seconds.is_not(None),
                ).order_by(WorkflowRun.id.desc()).limit(5)
            ) if d is not None)
            median = durations[len(durations) // 2] if durations else None
            eta = (f"~{max(0.0, median - elapsed):.0f}s remaining (median {median:.0f}s)"
                   if median is not None else f"{elapsed:.0f}s elapsed")
            lines.append(f"  run #{run.id} of '{name}' — {eta}")
    if lines:
        lines.append("Waiting for the run(s) above to finish. Press Ctrl+C again to force quit.")
    return lines or ["Waiting for the worker to finish up… (Ctrl+C to force quit)"]


def _drain_worker(worker_service: WorkerService, thread: threading.Thread) -> None:
    """Wait for executing runs after shutdown begins; a second Ctrl+C force-quits."""
    def force(*_):
        typer.echo("\nForce quitting — interrupted runs will be marked failed on the next start.")
        from runrail.worker.runners import kill_running_tasks
        kill_running_tasks()
        os._exit(130)
    # Explicit handler: uvicorn/asyncio leave SIGINT dispositions in an
    # unreliable state after their own shutdown dance.
    try:
        signal.signal(signal.SIGINT, force)
        signal.signal(signal.SIGTERM, force)
    except ValueError:
        pass  # not the main thread; KeyboardInterrupt fallback below still applies
    try:
        last_note = 0.0
        while thread.is_alive():
            thread.join(timeout=1)
            if not thread.is_alive():
                break
            if time.monotonic() - last_note >= 5:
                last_note = time.monotonic()
                for line in _executing_summary(worker_service):
                    typer.echo(line)
        typer.echo("RunRail stopped cleanly.")
    except KeyboardInterrupt:
        force()


@app.command()
def serve(host: str | None = None, port: int | None = None,
          ssl_certfile: Path | None = _CERT, ssl_keyfile: Path | None = _KEY,
          no_browser: bool = _NO_BROWSER) -> None:
    """Start API, UI, scheduler, and local worker together."""
    _check_home_writable()
    _offer_first_run_import()
    init_db(); settings = _listen(host, port, ssl_certfile, ssl_keyfile)
    worker_service = WorkerService(); scheduler_service = SchedulerService()
    thread = threading.Thread(target=worker_service.run, kwargs={"install_signals": False},
                              name="runrail-worker", daemon=True)
    thread.start(); scheduler_service.start()
    _announce(settings, open_browser=not no_browser)
    try:
        _serve_api(settings)
    except KeyboardInterrupt:
        pass  # uvicorn re-raises the captured SIGINT after its own shutdown
    finally:
        scheduler_service.shutdown()
        worker_service.stop()
        _drain_worker(worker_service, thread)


@app.command("run")
def run_workflow(name: str, param: list[str] | None = typer.Option(None, "--param")) -> None:
    """Queue a workflow run."""
    init_db()
    with SessionLocal() as db:
        try:
            run = create_run(db, _workflow(db, name), TriggerType.cli, _params(param))
        except ValueError as exc:  # a parameter the run form refuses
            raise typer.BadParameter(str(exc)) from None
        typer.echo(f"Queued workflow run {run.id}")


@app.command()
def backfill(name: str, from_date: str = typer.Option(..., "--from"),
             to_date: str = typer.Option(..., "--to"),
             param: list[str] | None = typer.Option(None, "--param")) -> None:
    """Queue one workflow run per date in an inclusive range."""
    init_db()
    with SessionLocal() as db:
        try:
            start, end = date.fromisoformat(from_date), date.fromisoformat(to_date)
        except ValueError as exc:
            raise typer.BadParameter("Dates must use YYYY-MM-DD") from exc
        try:
            runs = create_backfill(db, _workflow(db, name), start, end, _params(param))
        except ValueError as exc:
            raise typer.BadParameter(str(exc)) from exc
        typer.echo(f"Queued {len(runs)} backfill run(s)")


@app.command()
def export(name: str | None = typer.Argument(None, help="Workflow name; omit for all"),
           output: str | None = typer.Option(None, "--output", "-o",
                                             help="Write to a file instead of stdout")) -> None:
    """Export workflows and their tasks as YAML (projects/environments by name)."""
    import yaml

    from runrail.workflow_io import export_workflows

    init_db()
    with SessionLocal() as db:
        try:
            data = export_workflows(db, name)
        except ValueError as exc:
            raise typer.BadParameter(str(exc)) from exc
    text = yaml.safe_dump(data, sort_keys=False, allow_unicode=True)
    if output:
        Path(output).write_text(text, encoding="utf-8")
        typer.echo(f"Wrote {len(data['workflows'])} workflow(s) to {output}")
    else:
        typer.echo(text)


@app.command()
def apply(file: str = typer.Argument(..., help="YAML file produced by 'runrail export'")) -> None:
    """Create or update workflows from a YAML file (declarative upsert by name)."""
    _apply_yaml(Path(file))


@app.command()
def cleanup(older_than_days: int = typer.Option(30, "--older-than-days", min=1,
                                                help="Delete finished runs older than this"),
            dry_run: bool = typer.Option(False, "--dry-run",
                                         help="Report what would be deleted without deleting")) -> None:
    """Delete old finished runs plus their log and artifact files."""
    from runrail.maintenance import cleanup_runs

    init_db()
    with SessionLocal() as db:
        stats = cleanup_runs(db, older_than_days, dry_run=dry_run)
    action = "Would delete" if dry_run else "Deleted"
    typer.echo(f"{action} {stats.runs_deleted} run(s) and {stats.files_deleted} file(s)")
    for error in stats.errors:
        typer.echo(f"warning: {error}", err=True)


@app.command()
def status() -> None:
    """Show workflows and recent run statuses."""
    init_db()
    with SessionLocal() as db:
        workflows = db.scalars(select(Workflow).order_by(Workflow.name)).all()
        for workflow in workflows:
            latest = db.scalar(select(WorkflowRun).where(WorkflowRun.workflow_id == workflow.id)
                               .order_by(WorkflowRun.created_at.desc()).limit(1))
            typer.echo(f"{workflow.name:30} {latest.status.value if latest else 'never run'}")
