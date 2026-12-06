import os
from functools import lru_cache
from pathlib import Path

from platformdirs import user_data_path
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def _default_home() -> Path:
    """Per-user application-data directory, chosen per OS by platformdirs.

    macOS:   ~/Library/Application Support/RunRail
    Linux:   ~/.local/share/RunRail   (honours $XDG_DATA_HOME)
    Windows: %LOCALAPPDATA%\\RunRail

    Overridden by RUNRAIL_HOME. A stable location (rather than ./.runrail in
    the current directory) means `pipx install runrail && runrail serve` keeps
    one database, log, and artifact store regardless of where it is launched.
    """
    return user_data_path("RunRail", appauthor=False, roaming=False)


class Settings(BaseSettings):
    # No env_file here: get_settings() names the one in the data folder.
    model_config = SettingsConfigDict(env_prefix="RUNRAIL_", extra="ignore", env_ignore_empty=True)

    home: Path = Field(default_factory=_default_home)
    db_url: str | None = None
    host: str = "127.0.0.1"
    port: int = 8080
    worker_poll_seconds: float = 1.0
    worker_concurrency: int = 4
    # Max tasks of a single run executing at once (independent DAG branches).
    task_parallelism: int = 4
    browse_root: Path = Path.home()
    # When set, finished runs older than this many days (and their log/artifact
    # files) are deleted automatically by the scheduler. Essential for
    # high-frequency schedules that create hundreds of runs per day.
    # Negative is refused: -1 is truthy and would delete every finished run.
    retention_days: int | None = Field(default=None, ge=0)
    # How long change-log entries are kept, in days; 0 keeps them all. Pins
    # the Settings page figure when set.
    change_log_days: int | None = Field(default=365, ge=0)
    # Default webhook for run notifications (Slack/Teams incoming webhooks work);
    # a workflow's own notify_webhook_url overrides this.
    notify_webhook_url: str | None = None
    # Absolute base URL for links that leave the machine — the footer of an
    # exported run file, a report permalink. Set it when RunRail sits behind a
    # proxy; the fallback only resolves inside the same network.
    public_url: str | None = None
    # Names besides loopback, IP addresses and public_url's host that browsers
    # may reach RunRail by, comma-separated; "*" turns the check off. Anything
    # else is refused, which is what stops DNS rebinding (runrail.api.origin).
    allowed_hosts: str | None = None
    # The key secrets are encrypted with, when it should not sit in the home
    # folder: a Fernet key (`runrail secrets-key` prints the current one).
    # Unset, RunRail keeps one in <home>/secrets.key. Never passed to tasks.
    secrets_key: str | None = None
    # Sign-in. On unless set to false, which RunRail accepts only while it
    # listens on this machine alone (runrail.access).
    sign_in: bool = True
    # The owner's sign-in token, when it should not sit in the home folder:
    # at least 32 characters. Unset, RunRail keeps one in <home>/sign-in.token.
    # Never passed to tasks.
    token: str | None = None
    # A certificate and its key (PEM files) to serve HTTPS directly.
    ssl_certfile: Path | None = None
    ssl_keyfile: Path | None = None
    # Start tasks and services with only the basics from RunRail's own
    # environment, plus the names in task_env_pass_through (comma-separated).
    # Pins the Settings page choice when set; the Docker image sets it.
    clean_task_env: bool = False
    task_env_pass_through: str | None = None
    # The Apprise services alerts may use (comma-separated; "*" for all).
    # Pins the Settings page choice when set.
    apprise_services: str | None = None
    # Set by the Docker image. Inside a container RunRail always listens on
    # every address and cannot see how its port is published, so it goes by
    # public_url to tell whether other machines reach it (runrail.access).
    container: bool = False
    # What tasks record of their code for run comparisons: auto, files or off.
    # Pins the Settings page choice when set.
    code_tracking: str | None = None

    @property
    def base_url(self) -> str:
        return (self.public_url or f"http://{self.host}:{self.port}").rstrip("/")

    @property
    def allowed_host_names(self) -> set[str]:
        return {name.strip().lower().rstrip(".") for name in (self.allowed_hosts or "").split(",")
                if name.strip()}

    @property
    def database_url(self) -> str:
        return self.db_url or f"sqlite:///{self.home.resolve() / 'runrail.db'}"

    @property
    def logs_dir(self) -> Path:
        return self.home / "logs"

    @property
    def artifacts_dir(self) -> Path:
        return self.home / "artifacts"

    @property
    def environments_dir(self) -> Path:
        return self.home / "environments"

    def ensure_directories(self) -> None:
        self.home.mkdir(parents=True, exist_ok=True)
        # What RunRail keeps (task logs, notebook outputs, environments,
        # restore points) is readable by this user only. The home folder itself
        # is left alone: RUNRAIL_HOME can be a folder the person also uses.
        for folder in (self.logs_dir, self.artifacts_dir, self.environments_dir, self.home / "backups"):
            folder.mkdir(parents=True, exist_ok=True)
            private(folder, 0o700)


def private(path: Path, mode: int) -> None:
    """Restrict a file or folder RunRail owns to its own user. Not on Windows,
    where these bits mean nothing and the profile folder is already private,
    and not for a path another user owns (a shared mount)."""
    if os.name == "nt":
        return
    try:
        if path.stat().st_uid == os.getuid() and path.stat().st_mode & 0o077:
            path.chmod(mode)
    except OSError:
        pass


ENV_FILE = ".env"


def env_file() -> Path:
    """Where RunRail reads saved settings from: `.env` in its data folder.

    Not the folder it happens to be started in. A `.env` beside the code is
    whatever the last checkout put there, and RunRail's settings include where
    its data lives and whether it asks for sign-in: a repository should not be
    able to change those by being the current directory."""
    return Path(os.environ.get("RUNRAIL_HOME") or _default_home()) / ENV_FILE


def ignored_env_file() -> Path | None:
    """A `.env` in the current folder that sets RUNRAIL_ values, which
    RunRail used to read and no longer does. None when there is nothing to say."""
    here = Path.cwd() / ENV_FILE
    try:
        if here.resolve() == env_file().resolve() or not here.is_file():
            return None
        lines = here.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for line in lines:
        name = line.strip().removeprefix("export ").lstrip()
        if name.upper().startswith("RUNRAIL_") and "=" in name:
            return here
    return None


@lru_cache
def get_settings() -> Settings:
    return Settings(_env_file=env_file())
