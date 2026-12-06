from datetime import date, datetime, timedelta, timezone
from typing import Annotated, Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    field_serializer,
    field_validator,
    model_validator,
)

from runrail import access, variables
from runrail.crontab import validate_cron
from runrail.models import (
    EnvironmentStatus,
    EnvironmentType,
    LockMode,
    RestartPolicy,
    ServiceStartMode,
    ServiceState,
    ServiceStopReason,
    TaskType,
)
from runrail.notify import check_target
from runrail.run_parameters import check_definitions
from runrail.services.windows import validate_windows


def _as_utc(value: datetime) -> datetime:
    """SQLite returns naive datetimes; tag them as UTC so API clients parse them correctly."""
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


UTCDateTime = Annotated[datetime, AfterValidator(_as_utc)]



def webhook_url(value: str | None) -> str | None:
    """A webhook (an http(s) URL with a host) or an Apprise URL. Anything else
    (file://, a bare path) is refused; notify.check_target says which."""
    if value is None or not value.strip():
        return None
    value = value.strip()
    if variables.references(value):
        # Kept in a secret and read when an alert goes out; delivery checks
        # what it turns out to be.
        return value
    return check_target(value)


# ─── What a narrower token is not shown ─────────────────────────────────
# A webhook address is a credential (whoever has a Slack webhook URL can post
# with it), and environment values are where tokens get pasted. Reading
# RunRail does not need either, so below full access the address is cut to
# its host and the values are blanked. Names stay: they explain a run.

HIDDEN = "••••••"


def shown_address(value: str | None) -> str | None:
    if not value or access.may(access.FULL):
        return value
    if variables.REFERENCE.fullmatch(value.strip()):
        return value  # only the secret's name, which is not the address
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https"):
        # An Apprise URL keeps its token where a webhook keeps its host.
        return f"{parts.scheme}://…" if parts.scheme and "://" in value else HIDDEN
    return f"{parts.scheme}://{parts.hostname}/…" if parts.hostname else HIDDEN


def shown_values(values: dict[str, Any] | None) -> dict[str, Any] | None:
    if not values or access.may(access.FULL):
        return values
    return {name: HIDDEN for name in values}


def no_secret_reference(value: Any, what: str) -> Any:
    """Refuse {{ secrets.NAME }} in something that ends up on a command line."""
    texts = value.values() if isinstance(value, dict) else [value]
    if any(variables.refers_to_secret(text) for text in texts):
        raise ValueError(f"{what}: {variables.NOT_IN_COMMANDS}")
    return value


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class ProjectIn(BaseModel):
    name: str
    root_path: str
    description: str | None = None
    default_environment_id: int | None = None


class ProjectOut(ProjectIn, ORMModel):
    id: int
    created_at: UTCDateTime
    updated_at: UTCDateTime


class EnvironmentIn(BaseModel):
    name: str
    env_type: EnvironmentType = EnvironmentType.python
    executable: str | None = None
    conda_env: str | None = None
    env_vars_json: dict[str, Any] | None = None
    description: str | None = None
    create_venv: bool = False
    packages: list[str] = Field(default_factory=list)
    base_executable: str | None = None


class EnvironmentRebuild(BaseModel):
    packages: list[str] | None = None
    base_executable: str | None = None


class EnvironmentUpdate(BaseModel):
    name: str | None = None
    env_type: EnvironmentType | None = None
    executable: str | None = None
    conda_env: str | None = None
    env_vars_json: dict[str, Any] | None = None
    description: str | None = None

    @field_validator("env_type", mode="before")
    @classmethod
    def empty_environment_type(cls, value):
        return None if value in (None, "", "null") else value


class EnvironmentOut(ORMModel):
    id: int
    name: str
    env_type: EnvironmentType
    executable: str | None
    conda_env: str | None
    env_vars_json: dict[str, Any] | None
    description: str | None
    managed: bool
    status: EnvironmentStatus
    base_executable: str | None
    packages_json: list[str]
    active_packages_json: list[str]
    python_version: str | None
    build_log: str | None
    last_error: str | None
    last_built_at: UTCDateTime | None
    build_started_at: UTCDateTime | None
    created_at: UTCDateTime
    updated_at: UTCDateTime

    @field_serializer("env_vars_json")
    def _shown_values(self, value: dict[str, Any] | None) -> dict[str, Any] | None:
        return shown_values(value)


class WorkflowIn(BaseModel):
    name: str
    description: str | None = None
    schedule_cron: str | None = None
    schedule_timezone: str | None = None
    enabled: bool = True
    max_concurrent_runs: int = Field(default=1, ge=1)
    project_id: int | None = None
    default_environment_id: int | None = None
    notify_webhook_url: str | None = None
    auto_pause_failures: int | None = Field(default=None, ge=1)
    # Configuration only. Operator state (snooze_until, snooze_pauses_runs,
    # missed_notified_at, sla_breached_at) must never appear here: apply_update
    # writes every key of WorkflowIn.model_dump(), so an edit-modal save would
    # silently clear a snooze. Those live on dedicated endpoints instead.
    missed_run_grace_minutes: int | None = Field(default=None, ge=1)
    sla_minutes: int | None = Field(default=None, ge=1)
    # Configuration: the named resource this workflow serialises on. NULL is no
    # locking, and the mode is inert without a resource.
    lock_resource: str | None = Field(default=None, max_length=255)
    lock_mode: LockMode = LockMode.shared
    # Configuration: the run form ("Run with…"), see runrail.run_parameters.
    run_parameters_json: list[dict[str, Any]] | None = None
    # Configuration: ids of the workflows this one runs after, instead of a
    # schedule (runrail.chaining). Empty is none. Not a column: the routes
    # store it as links, so it is popped before the row is written.
    after: list[int] = Field(default_factory=list)

    @field_validator("run_parameters_json")
    @classmethod
    def _valid_run_form(cls, value: list[dict[str, Any]] | None) -> list[dict[str, Any]] | None:
        return check_definitions(value)

    @field_validator("notify_webhook_url")
    @classmethod
    def _webhook_is_http(cls, value: str | None) -> str | None:
        return webhook_url(value)

    @field_validator("lock_resource")
    @classmethod
    def _blank_resource_is_no_lock(cls, value: str | None) -> str | None:
        # An empty box in the edit modal means "no lock". Normalising here
        # rather than in a model validator matters: assigning to self inside an
        # `after` validator marks the field as *set*, and PUT now writes only
        # the fields a client actually sent — so every workflow update would
        # carry a lock_resource nobody mentioned, wiping a lock set elsewhere.
        return (value or "").strip() or None

    @model_validator(mode="after")
    def _mode_needs_a_resource(self) -> "WorkflowIn":
        # A mode stored without a resource claims a rule it never applies. Only
        # assign when it is actually wrong, so an untouched mode stays unset.
        if not self.lock_resource and self.lock_mode is not LockMode.shared:
            self.lock_mode = LockMode.shared
        return self

    @field_validator("schedule_cron")
    @classmethod
    def _runnable_crontab(cls, value: str | None) -> str | None:
        # sync() skips a crontab APScheduler cannot parse, so an unvalidated one
        # is a workflow that reads as scheduled and never runs — "60 9 * * *"
        # labelled "daily at 10:00" forever. Rejecting it here is the only place
        # anybody is still looking at the form.
        return validate_cron(value) if value and value.strip() else None

    @field_validator("schedule_timezone")
    @classmethod
    def _known_timezone(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            ZoneInfo(value)
        except Exception as exc:  # ZoneInfoNotFoundError, ValueError on bad keys
            raise ValueError(f"Unknown IANA timezone: {value!r}") from exc
        return value


class WorkflowOut(WorkflowIn, ORMModel):
    id: int
    created_at: UTCDateTime
    updated_at: UTCDateTime
    snooze_until: UTCDateTime | None = None
    snooze_pauses_runs: bool = False
    snoozed: bool = False  # from the model property, via from_attributes
    webhook_error: str | None = None
    webhook_error_at: UTCDateTime | None = None
    auto_paused_at: UTCDateTime | None = None

    @field_validator("run_parameters_json")
    @classmethod
    def _valid_run_form(cls, value: list[dict[str, Any]] | None) -> list[dict[str, Any]] | None:
        return value  # shown as stored; it was checked on the way in

    @field_validator("notify_webhook_url")
    @classmethod
    def _webhook_is_http(cls, value: str | None) -> str | None:
        # Shown as stored. Before 0.9.0 any text was accepted here, and a row
        # saved then must still list: delivery refuses it and says why, and
        # the next save asks for a real URL.
        return value

    @field_validator("schedule_cron")
    @classmethod
    def _runnable_crontab(cls, value: str | None) -> str | None:
        # Overrides WorkflowIn's check, deliberately. A YAML import or a hand
        # edit writes the column directly, and refusing to SHOW such a row would
        # take the whole workflow list down with it; schedule-gaps already
        # reports it as invalid_cron where the operator can act on it.
        return value

    @field_serializer("notify_webhook_url")
    def _shown_address(self, value: str | None) -> str | None:
        return shown_address(value)


class SnoozeIn(BaseModel):
    until: UTCDateTime
    pause_runs: bool = False

    @field_validator("until")
    @classmethod
    def _bounded_window(cls, value: datetime) -> datetime:
        # A fat-fingered year must not permanently mute a pipeline.
        current = datetime.now(timezone.utc)
        if value <= current:
            raise ValueError("Snooze must end in the future")
        if value > current + timedelta(days=30):
            raise ValueError("Snooze cannot exceed 30 days")
        return value


class TaskIn(BaseModel):
    name: str
    task_type: TaskType
    project_id: int | None = None
    environment_id: int | None = None
    command: str | None = None
    script_path: str | None = None
    notebook_path: str | None = None
    sql_path: str | None = None
    cwd: str | None = None
    depends_on_json: list[str] = Field(default_factory=list)
    parameters_json: dict[str, Any] | None = None
    retries: int = Field(default=0, ge=0)
    retry_delay_seconds: int = Field(default=60, ge=0)
    timeout_seconds: int | None = Field(default=None, ge=1)
    requires_approval: bool = False
    approval_prompt: str | None = Field(default=None, max_length=2000)

    @field_validator("command", "script_path", "notebook_path", "sql_path", "cwd", "parameters_json")
    @classmethod
    def _no_secrets_on_the_command_line(cls, value: Any) -> Any:
        return no_secret_reference(value, "A task's command, paths and parameters")

    @model_validator(mode="after")
    def check_required_source(self) -> "TaskIn":
        required = {
            TaskType.shell: ("command", self.command),
            TaskType.python: ("script_path or command", self.script_path or self.command),
            TaskType.notebook: ("notebook_path", self.notebook_path),
            TaskType.sql: ("sql_path", self.sql_path),
        }
        field, value = required[self.task_type]
        if not value:
            raise ValueError(f"A {self.task_type.value} task requires {field}")
        if self.name in self.depends_on_json:
            raise ValueError("A task cannot depend on itself")
        return self


class TaskOut(TaskIn, ORMModel):
    id: int
    workflow_id: int | None
    created_at: UTCDateTime
    updated_at: UTCDateTime

    @field_validator("command", "script_path", "notebook_path", "sql_path", "cwd", "parameters_json")
    @classmethod
    def _no_secrets_on_the_command_line(cls, value: Any) -> Any:
        return value  # shown as stored; the task itself refuses to start


class RunCreate(BaseModel):
    parameters: dict[str, Any] = Field(default_factory=dict)


class BackfillCreate(BaseModel):
    from_date: date = Field(alias="from")
    to_date: date = Field(alias="to")
    parameters: dict[str, Any] = Field(default_factory=dict)


class TaskRunOut(ORMModel):
    id: int
    workflow_run_id: int
    task_id: int
    task_name: str | None = None
    task_type: str | None = None
    status: str
    attempt: int
    started_at: UTCDateTime | None
    finished_at: UTCDateTime | None
    duration_seconds: float | None
    exit_code: int | None
    error_message: str | None
    rendered_command: str | None
    #: Names of the variables and secrets it was started with; never values.
    received_json: dict[str, list[str]] | None = None
    created_at: UTCDateTime
    resume_index: int = 0
    approval_note: str | None = None
    approved_at: UTCDateTime | None = None


class WorkflowRunOut(ORMModel):
    id: int
    workflow_id: int
    status: str
    trigger_type: str
    run_key: str | None
    parameters_json: dict[str, Any] | None
    started_at: UTCDateTime | None
    finished_at: UTCDateTime | None
    duration_seconds: float | None
    created_at: UTCDateTime
    resume_count: int = 0
    sla_breached_at: UTCDateTime | None = None
    triggered_by_run_id: int | None = None
    # Who started it by hand; None for a scheduled or chained run.
    started_by: str | None = None


class ResumeIn(BaseModel):
    """Task names to force out of the reuse set; everything else is decided by
    the plan."""

    rerun: list[str] = Field(default_factory=list)


class ApprovalDecision(BaseModel):
    """Why the gate was decided. Optional: the decision itself is the payload."""

    note: str | None = Field(default=None, max_length=2000)


class RunNoteIn(BaseModel):
    body: str = Field(min_length=1, max_length=4000)

    @field_validator("body")
    @classmethod
    def _body_has_content(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("A note needs a body")
        return value


class RunNoteOut(ORMModel):
    id: int
    workflow_run_id: int
    body: str
    created_at: UTCDateTime
    updated_at: UTCDateTime


class WorkflowRunDetail(WorkflowRunOut):
    task_runs: list[TaskRunOut] = Field(default_factory=list)
    # Lazy-loaded from the relationship while the request session is open; the
    # run page reads them here instead of making a second round trip.
    notes: list[RunNoteOut] = Field(default_factory=list)
    # For a chained run: the upstream run that started it, named, so the page
    # can say "after ingest-sales #812". None when that run is gone.
    triggered_by: dict[str, Any] | None = None


# ─── Services ─────────────────────────────────────────────────────────────

class ServiceIn(BaseModel):
    """A service's configuration. PUT writes only the fields a client sends
    (exclude_unset), so nothing here may assign to self in a model validator."""

    name: str = Field(min_length=1, max_length=255)
    description: str | None = None
    command: str = Field(min_length=1)
    cwd: str | None = None
    project_id: int | None = None
    environment_id: int | None = None
    env_vars_json: dict[str, Any] | None = None
    start_mode: ServiceStartMode = ServiceStartMode.manual
    windows: list[dict[str, Any]] = Field(default_factory=list)
    timezone: str | None = None
    #: Unset on create means: never for a manual service (it was started by
    #: hand), always for the others.
    restart_policy: RestartPolicy | None = None
    stop_timeout_seconds: int = Field(default=30, ge=1, le=3600)
    lock_resource: str | None = Field(default=None, max_length=255)
    lock_mode: LockMode = LockMode.exclusive
    notify_webhook_url: str | None = None

    @field_validator("notify_webhook_url")
    @classmethod
    def _webhook_is_http(cls, value: str | None) -> str | None:
        return webhook_url(value)

    @field_validator("command")
    @classmethod
    def _command_is_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Command is required")
        return no_secret_reference(value.strip(), "A service's command")

    @field_validator("windows")
    @classmethod
    def _valid_windows(cls, value: list) -> list:
        return validate_windows(value)

    @field_validator("timezone")
    @classmethod
    def _known_zone(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            ZoneInfo(value)
        except Exception as exc:
            raise ValueError(f"Unknown IANA timezone: {value!r}") from exc
        return value

    @field_validator("lock_resource")
    @classmethod
    def _blank_is_no_lock(cls, value: str | None) -> str | None:
        return (value or "").strip() or None

    @model_validator(mode="after")
    def _schedule_needs_windows(self) -> "ServiceIn":
        if (self.start_mode == ServiceStartMode.schedule and "windows" in self.model_fields_set
                and not self.windows):
            raise ValueError("A scheduled service needs at least one window")
        return self


class ServiceSessionOut(ORMModel):
    id: int
    started_at: UTCDateTime
    stopped_at: UTCDateTime | None = None
    pid: int | None = None
    exit_code: int | None = None
    stop_reason: ServiceStopReason | None = None
    command: str | None = None
    received_json: dict[str, list[str]] | None = None


class ServiceOut(ORMModel):
    id: int
    key: str
    name: str
    description: str | None = None
    command: str
    cwd: str | None = None
    project_id: int | None = None
    environment_id: int | None = None
    env_vars_json: dict[str, Any] | None = None
    start_mode: ServiceStartMode
    windows: list[dict[str, Any]] = Field(default_factory=list)
    timezone: str | None = None
    restart_policy: RestartPolicy
    stop_timeout_seconds: int
    lock_resource: str | None = None
    lock_mode: LockMode
    notify_webhook_url: str | None = None
    override_running: bool | None = None
    override_until: UTCDateTime | None = None
    override_reason: str | None = None
    state: ServiceState
    state_detail: str | None = None
    state_since: UTCDateTime | None = None
    next_attempt_at: UTCDateTime | None = None
    #: Per core, as top reports it; divide by cpu_count for the machine's share.
    cpu_percent: float | None = None
    rss_bytes: int | None = None
    process_count: int | None = None
    thread_count: int | None = None
    resources_at: UTCDateTime | None = None
    cpu_count: int = 1
    created_at: UTCDateTime
    updated_at: UTCDateTime
    # Computed per request:
    should_run: bool = False
    next_change: UTCDateTime | None = None
    current_session: ServiceSessionOut | None = None
    last_session: ServiceSessionOut | None = None

    @field_serializer("notify_webhook_url")
    def _shown_address(self, value: str | None) -> str | None:
        return shown_address(value)

    @field_serializer("env_vars_json")
    def _shown_values(self, value: dict[str, Any] | None) -> dict[str, Any] | None:
        return shown_values(value)
