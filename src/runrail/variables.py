"""Variables and secrets that tasks and services get in their environment.

Set on the Settings page. A variable is a plain value, shown and editable. A
secret is shown once, when it is entered: it is stored encrypted, reaches
tasks and services only as an environment variable, and its value is masked
wherever RunRail writes or shows output (see runrail.masking).

Each one is available to everything, or only to chosen projects, workflows
and services. A project can also have variables of its own. The order is
global, then the project's, then the environment's, then the service's, so
the most specific value wins.

Limiting where a secret is available keeps it out of environments that have
no use for it: a script that prints its environment, or a dependency that
collects it, cannot leak what it was never given. It is not a wall between
workflows. Tasks run as the user who owns the data folder, and a task that
sets out to read the database and the key can.

A value in an environment's or a service's variables, or an alert address,
can refer to a secret as {{ secrets.NAME }}. The reference is what is stored
and shown; the secret is read when the task or service starts or the alert
goes out. Whoever writes a reference has full access, so it works wherever
it is written, whatever the secret's own "available to" says.

The key is a Fernet key (AES with an HMAC) in <home>/secrets.key, readable by
this user only; on Windows it is also sealed with DPAPI to this Windows
account, so a copy of the folder on another machine or account cannot open it.
RUNRAIL_SECRETS_KEY supplies the key instead. Encryption protects the database
file and its backups, which leave the key out unless asked; it does not
protect against code running as the same user, which can read the key too.
"""

import base64
import hashlib
import logging
import os
import re
import threading
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import func, select
from sqlalchemy import update as sql_update
from sqlalchemy.orm import Session

from runrail import runtime_settings
from runrail.config import Settings, get_settings
from runrail.masking import MIN_LENGTH, Masker
from runrail.models import Project, Service, Variable, Workflow, now

log = logging.getLogger("runrail.variables")

KEY_FILE = "secrets.key"
KEY_ENV = "RUNRAIL_SECRETS_KEY"
#: RunRail's own credentials, which no task or service is started with.
WITHHELD_ENV = frozenset({KEY_ENV, "RUNRAIL_TOKEN"})
_DPAPI_PREFIX = b"dpapi:"

NAME_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
MAX_NAME_LENGTH = 128
MAX_VALUE_BYTES = 64 * 1024
#: Names RunRail sets itself, or that would break how tasks start.
RESERVED_NAMES = frozenset({
    "PATH", "PYTHONPATH", "PYTHONHOME", "PYTHONNOUSERSITE", "PYTHONUNBUFFERED",
    "VIRTUAL_ENV", "JUPYTER_PATH", "COMSPEC", "SYSTEMROOT",
})
RESERVED_PREFIX = "RUNRAIL_"

_CACHE_SECONDS = 2.0


class VariableError(ValueError):
    pass


class SecretsKeyError(RuntimeError):
    """The key cannot be read: a damaged file, a DPAPI seal from another
    Windows account, or a RUNRAIL_SECRETS_KEY that is not a Fernet key."""


# ─── The key ────────────────────────────────────────────────────────────


def key_path(settings: Settings | None = None) -> Path:
    return (settings or get_settings()).home / KEY_FILE


def key_id(key: bytes) -> str:
    """A short name for a key, stored beside each secret, so a secret that no
    longer opens can say it was made with a different key."""
    return hashlib.sha256(key).hexdigest()[:12]


def validate_key(key: bytes, where: str) -> bytes:
    try:
        Fernet(key)
    except (ValueError, TypeError):
        raise SecretsKeyError(f"{where} is not a valid secrets key") from None
    return key


def _seal(key: bytes) -> bytes:
    """What goes in the key file: DPAPI-sealed on Windows, the key elsewhere."""
    if os.name == "nt":
        return _DPAPI_PREFIX + base64.b64encode(_dpapi(key, protect=True)) + b"\n"
    return key + b"\n"


def _unseal(raw: bytes, where: str) -> bytes:
    raw = raw.strip()
    if raw.startswith(_DPAPI_PREFIX):
        if os.name != "nt":
            raise SecretsKeyError(f"{where} was sealed to a Windows account and cannot be read here")
        try:
            raw = _dpapi(base64.b64decode(raw[len(_DPAPI_PREFIX):]), protect=False)
        except (OSError, ValueError) as exc:
            raise SecretsKeyError(f"{where} was sealed to another Windows account or machine ({exc})") from None
    return validate_key(raw, where)


def write_key_file(path: Path, key: bytes) -> None:
    """Create the key file, readable by this user only. Refuses to replace one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    with os.fdopen(descriptor, "wb") as out:
        out.write(_seal(key))


def load_key(settings: Settings | None = None, *, create: bool = False) -> bytes | None:
    """The secrets key, or None when there is none yet and `create` is False."""
    settings = settings or get_settings()
    if settings.secrets_key:
        return validate_key(settings.secrets_key.strip().encode(), KEY_ENV)
    path = key_path(settings)
    try:
        return _unseal(path.read_bytes(), str(path))
    except FileNotFoundError:
        pass
    if not create:
        return None
    try:
        write_key_file(path, Fernet.generate_key())
    except FileExistsError:
        pass  # another process made it first: use theirs
    return _unseal(path.read_bytes(), str(path))


def _dpapi(data: bytes, *, protect: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    call = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    call.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                     ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    call.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    buffer = ctypes.create_string_buffer(data, len(data))
    blob_in = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    blob_out = Blob()
    ui_forbidden = 0x1
    if not call(ctypes.byref(blob_in), None, None, None, None, ui_forbidden, ctypes.byref(blob_out)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(blob_out.pbData, ctypes.c_void_p))


# ─── Checking what is saved ─────────────────────────────────────────────


def check_name(name: object) -> str:
    if not isinstance(name, str) or not name.strip():
        raise VariableError("A name is required")
    name = name.strip()
    if len(name) > MAX_NAME_LENGTH:
        raise VariableError(f"Names are at most {MAX_NAME_LENGTH} characters")
    if not NAME_PATTERN.match(name):
        raise VariableError("Use letters, digits and underscores, not starting with a digit "
                            "(it becomes an environment variable)")
    if name.upper() in RESERVED_NAMES:
        raise VariableError(f"{name} is set by RunRail or the system and cannot be overridden here")
    if name.upper().startswith(RESERVED_PREFIX):
        raise VariableError(f"Names starting with {RESERVED_PREFIX} are kept for RunRail's own settings")
    return name


def check_value(value: object, *, secret: bool) -> str:
    if not isinstance(value, str):
        raise VariableError("The value must be text")
    if "\x00" in value:
        raise VariableError("The value cannot contain a NUL character")
    if len(value.encode()) > MAX_VALUE_BYTES:
        raise VariableError(f"Values are at most {MAX_VALUE_BYTES // 1024} KB")
    if secret and len(value) < MIN_LENGTH:
        raise VariableError(f"A secret must be at least {MIN_LENGTH} characters, "
                            "or it could not be hidden in logs without hiding everything else")
    return value


def _taken(db: Session, name: str, project_id: int | None, exclude: int | None = None) -> bool:
    # Case-insensitive: on Windows DB_HOST and db_host are one variable. A
    # project's own variable may repeat a global name; that is what it is for.
    stmt = select(Variable.id).where(func.upper(Variable.name) == name.upper())
    stmt = stmt.where(Variable.project_id.is_(None) if project_id is None
                      else Variable.project_id == project_id)
    if exclude is not None:
        stmt = stmt.where(Variable.id != exclude)
    return db.scalar(stmt) is not None


def _already(name: str, project: Project | None) -> str:
    if project is None:
        return f"There is already a variable called {name}"
    return f"Project {project.name} already has a variable called {name}"


# ─── Where a variable is available ──────────────────────────────────────

#: The kinds of place a variable can be limited to, and the table of each.
PLACES = {"projects": Project, "workflows": Workflow, "services": Service}


def check_available_to(db: Session, available_to: object) -> tuple[bool, dict[str, list[int]] | None]:
    """{"everything": true}, or {"everything": false, "projects": [ids],
    "workflows": [ids], "services": [ids]}, as (everything, places). No
    places at all is allowed: nothing gets the variable on its own then, and
    it is used where a value refers to it."""
    if not isinstance(available_to, Mapping):
        raise VariableError("Say where it is available: everything, or chosen projects, "
                            "workflows and services")
    unknown = set(available_to) - {"everything", *PLACES}
    if unknown:
        raise VariableError(f"Unknown place: {', '.join(sorted(map(str, unknown)))}")
    if available_to.get("everything", False) is True:
        return True, None
    places: dict[str, list[int]] = {}
    for kind, model in PLACES.items():
        ids = available_to.get(kind) or []
        if not isinstance(ids, list) or any(isinstance(i, bool) or not isinstance(i, int) for i in ids):
            raise VariableError(f"{kind} must be a list of ids")
        ids = sorted(set(ids))
        known = set(db.scalars(select(model.id).where(model.id.in_(ids)))) if ids else set()
        gone = [i for i in ids if i not in known]
        if gone:
            raise VariableError(f"No {kind[:-1]} with id {gone[0]}")
        places[kind] = ids
    return False, places


def available_to(row: Variable) -> dict[str, Any]:
    """Where a row is available, as the API shows and takes it."""
    places = row.places_json or {}
    return {"everything": row.project_id is None and row.everything,
            **{kind: [] if row.everything else list(places.get(kind) or []) for kind in PLACES}}


# ─── Saving ─────────────────────────────────────────────────────────────


def _encrypt(value: str) -> tuple[str, str]:
    key = load_key(create=True)
    return Fernet(key).encrypt(value.encode()).decode(), key_id(key)


def _project(db: Session, project_id: object) -> Project | None:
    if project_id is None:
        return None
    project = db.get(Project, project_id) if isinstance(project_id, int) else None
    if project is None:
        raise VariableError("That project does not exist")
    return project


def create(db: Session, name: object, value: object, *, secret: bool = False,
           description: str | None = None, project_id: int | None = None,
           available_to: object = None) -> Variable:
    """Save a new variable or secret. With a `project_id` it is that
    project's own. Otherwise `available_to` says where it goes; left out, it
    is available to everything, as every variable was before there was a
    choice."""
    name = check_name(name)
    value = check_value(value, secret=secret)
    project = _project(db, project_id)
    if _taken(db, name, project_id):
        raise VariableError(_already(name, project))
    row = Variable(name=name, secret=secret, description=(description or "").strip() or None,
                   project_id=project_id, everything=project is None, places_json=None)
    if project is None and available_to is not None:
        row.everything, row.places_json = check_available_to(db, available_to)
    elif project is not None and available_to is not None:
        raise VariableError("A project's own variable is available to that project; "
                            "leave out where it is available")
    if secret:
        row.value, row.key_id = _encrypt(value)
    else:
        row.value = value
    db.add(row)
    db.commit()
    db.refresh(row)
    invalidate()
    return row


def update(db: Session, row: Variable, *, name: object = None, value: object = None,
           secret: bool | None = None, description: object = None,
           available_to: object = None) -> Variable:
    """Rename, change the value or where it is available, or turn a variable
    into a secret. A secret never turns back: that would show a value that
    was promised hidden."""
    if secret is False and row.secret:
        raise VariableError("A secret cannot be turned back into a plain variable; "
                            "delete it and add a variable instead")
    becomes_secret = bool(secret) and not row.secret
    if name is not None:
        name = check_name(name)
        if _taken(db, name, row.project_id, exclude=row.id):
            raise VariableError(_already(name, _project(db, row.project_id)))
        row.name = name
    if description is not None:
        row.description = str(description).strip() or None
    if available_to is not None:
        if row.project_id is not None:
            raise VariableError("A project's own variable is available to that project")
        row.everything, row.places_json = check_available_to(db, available_to)
    if value is not None or becomes_secret:
        plain = value if value is not None else row.value
        plain = check_value(plain, secret=row.secret or becomes_secret)
        if row.secret or becomes_secret:
            row.value, row.key_id = _encrypt(plain)
            row.secret = True
        else:
            row.value = plain
    db.commit()
    db.refresh(row)
    invalidate()
    return row


def delete(db: Session, row: Variable) -> None:
    db.delete(row)
    db.commit()
    invalidate()


# ─── Reading ────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Target:
    """What is about to start: a task of a workflow, or a service, and the
    project it belongs to. Nothing set is "no place in particular", which
    gets only what is available to everything."""

    workflow_id: int | None = None
    service_id: int | None = None
    project_id: int | None = None

    @classmethod
    def of(cls, target: "Workflow | Service | Target | None") -> "Target":
        if target is None or isinstance(target, Target):
            return target or cls()
        if isinstance(target, Service):
            return cls(service_id=target.id, project_id=target.project_id)
        return cls(workflow_id=target.id, project_id=target.project_id)


@dataclass(frozen=True)
class Entry:
    id: int
    name: str
    secret: bool
    #: None for a secret that could not be decrypted.
    value: str | None
    project_id: int | None
    everything: bool
    projects: frozenset[int] = frozenset()
    workflows: frozenset[int] = frozenset()
    services: frozenset[int] = frozenset()

    def reaches(self, target: Target) -> bool:
        """Whether this target gets it in its environment without asking."""
        if self.project_id is not None:
            return self.project_id == target.project_id
        return (self.everything or target.workflow_id in self.workflows
                or target.service_id in self.services or target.project_id in self.projects)


def _as_the_system_sees(name: str) -> str:
    """DB_HOST and db_host are one environment variable on Windows and two
    everywhere else."""
    return name.upper() if os.name == "nt" else name


class Received:
    """The names, never the values, of what a task or service was started
    with, and the rows they came from."""

    def __init__(self) -> None:
        self._given: dict[str, Entry] = {}     # by the environment name it arrived under
        self._referred: dict[int, Entry] = {}  # secrets a value referred to

    def add(self, entry: Entry) -> None:
        self._given[_as_the_system_sees(entry.name)] = entry

    def refer(self, entry: Entry) -> None:
        self._referred[entry.id] = entry

    def drop(self, name: str) -> None:
        """A more specific value took this name over."""
        self._given.pop(_as_the_system_sees(name), None)

    def _entries(self) -> list[Entry]:
        return [*self._given.values(), *self._referred.values()]

    @property
    def ids(self) -> set[int]:
        return {entry.id for entry in self._entries()}

    def names(self) -> dict[str, list[str]]:
        entries = self._entries()
        return {"variables": sorted({e.name for e in entries if not e.secret}),
                "secrets": sorted({e.name for e in entries if e.secret})}


@dataclass
class Snapshot:
    entries: list[Entry] = field(default_factory=list)
    #: Hides every secret, wherever it is available: output is masked the
    #: same for all of them.
    masker: Masker = field(default_factory=Masker)
    #: Secrets that could not be decrypted, by row id, with the reason.
    unreadable: dict[int, str] = field(default_factory=dict)
    #: The same, by name, for the log.
    unreadable_names: dict[str, str] = field(default_factory=dict)

    def chosen(self, target: Target) -> list[Entry]:
        """What this target gets, global first and then its project's own, so
        that a later one wins over an earlier one of the same name."""
        ordered = sorted(self.entries, key=lambda e: (e.project_id is not None, e.name))
        return [entry for entry in ordered if entry.value is not None and entry.reaches(target)]

    def secret(self, name: str, target: Target) -> Entry | None:
        """The secret a reference means here: the project's own if it has
        one of that name, otherwise the global one."""
        found = [e for e in self.entries if e.secret and e.name.upper() == name.upper()
                 and e.project_id in (None, target.project_id)]
        found.sort(key=lambda e: (e.project_id is None, e.name != name))
        return found[0] if found else None

    @property
    def env(self) -> dict[str, str]:
        """What is available to everything."""
        return {entry.name: entry.value for entry in self.chosen(Target())}


def _decrypt_all(rows: list[Variable], settings: Settings) -> tuple[dict[int, str], dict[int, str]]:
    plain: dict[int, str] = {}
    unreadable: dict[int, str] = {}
    if not any(row.secret for row in rows):
        return plain, unreadable
    try:
        key = load_key(settings)
    except SecretsKeyError as exc:
        key, problem = None, str(exc)
    else:
        problem = "there is no secrets key in this home folder"
    fernet = Fernet(key) if key else None
    current = key_id(key) if key else None
    for row in rows:
        if not row.secret:
            continue
        if fernet is None:
            unreadable[row.id] = problem
            continue
        try:
            plain[row.id] = fernet.decrypt(row.value.encode()).decode()
        except (InvalidToken, ValueError):
            unreadable[row.id] = ("it was encrypted with a different key"
                                  if row.key_id and row.key_id != current
                                  else "it does not decrypt with this home's key")
    return plain, unreadable


def _ids(places: dict | None, kind: str) -> frozenset[int]:
    return frozenset(i for i in ((places or {}).get(kind) or []) if isinstance(i, int))


def load(db: Session, settings: Settings | None = None) -> Snapshot:
    settings = settings or get_settings()
    rows = list(db.scalars(select(Variable).order_by(Variable.name, Variable.id)))
    secrets, unreadable = _decrypt_all(rows, settings)
    entries = [Entry(
        id=row.id, name=row.name, secret=row.secret,
        value=secrets.get(row.id) if row.secret else row.value,
        project_id=row.project_id, everything=row.project_id is None and row.everything,
        projects=_ids(row.places_json, "projects"), workflows=_ids(row.places_json, "workflows"),
        services=_ids(row.places_json, "services"),
    ) for row in rows]
    return Snapshot(entries, Masker(secrets.values()), unreadable,
                    {row.name: unreadable[row.id] for row in rows if row.id in unreadable})


_lock = threading.Lock()
_cached: tuple[float, Snapshot] | None = None
_reported: dict[int, str] = {}


def invalidate() -> None:
    global _cached
    with _lock:
        _cached = None


def current() -> Snapshot:
    """The variables as they are now, from a cache a couple of seconds old —
    so a separate `runrail worker` process sees a change within that. If they
    cannot be read, the last good snapshot is kept: a database blip must not
    stop masking."""
    global _cached
    with _lock:
        cached = _cached
    if cached is not None and time.monotonic() - cached[0] < _CACHE_SECONDS:
        return cached[1]
    from runrail.db import SessionLocal
    try:
        with SessionLocal() as db:
            snapshot = load(db)
    except Exception:
        log.warning("could not read variables; using the last ones read", exc_info=True)
        return cached[1] if cached is not None else Snapshot()
    global _reported
    if snapshot.unreadable != _reported:  # once per change, not every refresh
        for name, problem in snapshot.unreadable_names.items():
            log.warning("secret %s is not set for tasks: %s", name, problem)
        _reported = dict(snapshot.unreadable)
    with _lock:
        _cached = (time.monotonic(), snapshot)
    return snapshot


def masker() -> Masker:
    return current().masker


# ─── Secret references ──────────────────────────────────────────────────

#: {{ secrets.NAME }}, the one form a stored value may use to mean a secret.
REFERENCE = re.compile(r"\{\{\s*secrets\.([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")
#: Anything that reads as an attempt at one, to refuse where none is allowed.
_REFERENCE_LIKE = re.compile(r"\{\{[^}]*\bsecrets\b")

NOT_IN_COMMANDS = ("a secret cannot be referred to here: a command line is visible in the "
                   "machine's process list. The secret is in the task's environment under "
                   "its own name; read it from there")


class MissingSecret(VariableError):
    """A value refers to a secret that is not there, or cannot be read."""


def reference(name: str) -> str:
    return "{{ secrets." + name + " }}"


def references(value: object) -> list[str]:
    """The secrets a stored value refers to, in order, each once."""
    if not isinstance(value, str):
        return []
    return list(dict.fromkeys(REFERENCE.findall(value)))


def refers_to_secret(value: object) -> bool:
    return isinstance(value, str) and _REFERENCE_LIKE.search(value) is not None


def resolve(value: str, target: "Workflow | Service | Target | None", where: str,
            received: Received | None = None, snapshot: Snapshot | None = None) -> str:
    """`value` with every reference replaced by its secret, for use now and
    never for storing or showing. MissingSecret names the first secret that
    is not there, and `where` says what was asking for it."""
    if not isinstance(value, str) or "{{" not in value:
        return value
    snapshot = snapshot or current()
    target = Target.of(target)

    def secret(match: re.Match) -> str:
        name = match.group(1)
        entry = snapshot.secret(name, target)
        if entry is None:
            raise MissingSecret(f"{where} refers to the secret {name}, which does not exist. "
                                "Add it under Settings, Variables & secrets")
        if entry.value is None:
            raise MissingSecret(f"{where} refers to the secret {name}, which cannot be read: "
                                f"{snapshot.unreadable.get(entry.id, 'it does not decrypt')}")
        if received is not None:
            received.refer(entry)
        return entry.value

    return REFERENCE.sub(secret, value)


# ─── The environment a task or service starts with ──────────────────────

#: What a program needs to start at all, by platform. With the clean task
#: environment on, these are all RunRail passes on from its own environment.
POSIX_BASICS = frozenset({"PATH", "HOME", "USER", "LOGNAME", "SHELL", "TMPDIR", "TMP", "TEMP",
                          "LANG", "LANGUAGE", "TZ", "TERM"})
WINDOWS_BASICS = frozenset({
    "PATH", "PATHEXT", "COMSPEC", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "TEMP", "TMP",
    "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "USERNAME", "USERDOMAIN", "COMPUTERNAME",
    "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "ALLUSERSPROFILE", "PUBLIC",
    "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432",
    "COMMONPROGRAMFILES", "COMMONPROGRAMFILES(X86)", "COMMONPROGRAMW6432",
    "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "OS", "LANG", "TZ",
})
#: Locale settings come in a family: LC_ALL, LC_CTYPE and so on.
_BASIC_PREFIX = "LC_"


def basics(base: Mapping[str, str], pass_through: Iterable[str] = (), *,
           windows: bool | None = None) -> dict[str, str]:
    """Only the names a program needs to start, and the ones listed to pass
    through. Windows names are matched whatever their case, as Windows does."""
    windows = os.name == "nt" if windows is None else windows
    if windows:
        wanted = WINDOWS_BASICS | {name.upper() for name in pass_through}
        return {name: value for name, value in base.items()
                if name.upper() in wanted or name.upper().startswith(_BASIC_PREFIX)}
    wanted = POSIX_BASICS | set(pass_through)
    return {name: value for name, value in base.items()
            if name in wanted or name.startswith(_BASIC_PREFIX)}


def start_environment(target: "Workflow | Service | Target | None" = None,
                      base: dict[str, str] | None = None) -> tuple[dict[str, str], Received]:
    """The environment a task or service starts from, and the names of what
    it was given: RunRail's own environment (only the basics when the clean
    task environment is on), minus the secrets key and the sign-in token,
    plus the variables and secrets available to this target."""
    env = dict(os.environ if base is None else base)
    if runtime_settings.current("clean_task_env"):
        env = basics(env, runtime_settings.current("task_env_pass_through") or ())
    for name in list(env):
        if name.upper() in WITHHELD_ENV:
            del env[name]
    received = Received()
    for entry in current().chosen(Target.of(target)):
        overlay(env, {entry.name: entry.value}, received)
        received.add(entry)  # after the overlay, which dropped a global one of this name
    return env, received


def child_environment(base: dict[str, str] | None = None,
                      target: "Workflow | Service | Target | None" = None) -> dict[str, str]:
    return start_environment(target, base)[0]


def overlay(env: dict[str, str], values: Mapping[str, Any] | None, received: Received,
            target: "Workflow | Service | Target | None" = None, where: str | None = None) -> None:
    """Lay more specific values over `env`: an environment's, then a
    service's. A name they set is no longer the variable of that name, so it
    leaves `received`; a secret one of them refers to joins it. With `where`,
    references are resolved; without, the values are used as they are."""
    for name, value in (values or {}).items():
        name, value = str(name), str(value)
        for held in [n for n in env if n != name
                     and _as_the_system_sees(n) == _as_the_system_sees(name)]:
            del env[held]
        received.drop(name)
        env[name] = resolve(value, target, f"{where}, {name}", received) if where else value


def record_received(db: Session, received: Received, run_id: int | None = None) -> None:
    """Note on each variable that something was just started with it. The
    caller commits."""
    if received.ids:
        db.execute(sql_update(Variable).where(Variable.id.in_(received.ids)).values(
            last_received_at=now(), last_received_run_id=run_id, updated_at=Variable.updated_at))
