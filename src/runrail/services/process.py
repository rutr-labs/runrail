"""Launching, signalling and logging a service's process.

A service is a shell command, run the way a shell task is: in its project's
folder (or its own cwd), with its environment's interpreter first on PATH, so
`python sync.py` or `llama-server -m model.gguf` resolve inside the chosen
environment. The process gets a process group of its own, so a stop reaches
whatever the shell started, not just the shell.
"""

import ctypes
import ctypes.util
import os
import shutil
import signal
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path

import psutil
from sqlalchemy.orm import Session

from runrail import variables
from runrail.config import get_settings
from runrail.environments import (
    environment_python,
    environment_usable_now,
    managed_environment_path,
)
from runrail.masking import StreamMasker
from runrail.models import Environment, EnvironmentType, Project, Service

#: Size at which a service's log rolls over, and how many old files are kept.
#: A service writes for weeks; a task-style single file would fill the disk.
LOG_MAX_BYTES = 10 * 1024 * 1024
LOG_BACKUPS = 3


@dataclass
class LaunchSpec:
    #: A list on POSIX; on Windows a ready-made command line (see _shell).
    argv: list[str] | str
    cwd: Path
    env: dict[str, str]
    display: str
    #: The variables and secrets it starts with (names and rows, no values).
    received: variables.Received = field(default_factory=variables.Received)


def _shell(command: str) -> list[str] | str:
    if os.name == "nt":
        # A string, not a list: Popen would quote a list element containing
        # quotes with backslashes, which cmd.exe does not understand, so any
        # command with a quoted path in it arrived garbled. /s strips exactly
        # the outer pair of quotes and keeps everything inside as written —
        # the same command line a shell task gets from shell=True.
        return f'"{os.environ.get("COMSPEC", "cmd.exe")}" /d /s /c "{command}"'
    return ["/bin/sh", "-c", command]


def launch_spec(db: Session, service: Service) -> LaunchSpec:
    """How to start this service now, or RuntimeError saying why it cannot."""
    settings = get_settings()
    project = db.get(Project, service.project_id) if service.project_id else None
    environment = db.get(Environment, service.environment_id) if service.environment_id else None
    # The variables and secrets available to this service and its project,
    # then the environment's, then the service's own: the most specific wins.
    # The last two may refer to a secret; one that is missing stops the start
    # with a message that names it.
    if variables.refers_to_secret(service.command):
        raise RuntimeError(f"The command: {variables.NOT_IN_COMMANDS}")
    env, received = variables.start_environment(service)
    # Output reaches the log as it is written, not when a buffer fills.
    env["PYTHONUNBUFFERED"] = "1"
    argv = _shell(service.command)
    if environment is not None:
        if not environment_usable_now(environment):
            raise RuntimeError(f"Environment '{environment.name}' is not ready: "
                               f"{environment.last_error or environment.status.value}")
        try:
            variables.overlay(env, environment.env_vars_json, received, service,
                              f"Environment '{environment.name}'")
        except variables.MissingSecret as exc:
            raise RuntimeError(str(exc)) from None
        if environment.env_type == EnvironmentType.conda:
            conda = environment.executable or shutil.which("conda")
            if not conda or not environment.conda_env:
                raise RuntimeError(f"Conda environment '{environment.name}' is incomplete")
            prefix = [conda, "run", "--no-capture-output", "-n", environment.conda_env]
            argv = (subprocess.list2cmdline(prefix) + " " + argv if isinstance(argv, str)
                    else [*prefix, *argv])
        else:
            python = (environment_python(managed_environment_path(environment))
                      if environment.managed else
                      Path(environment.executable).expanduser() if environment.executable else None)
            if python is not None:
                env["PATH"] = str(python.parent) + os.pathsep + env.get("PATH", "")
                if python.parent.name in {"bin", "Scripts"}:
                    env["VIRTUAL_ENV"] = str(python.parent.parent)
                    env.pop("PYTHONHOME", None)
    try:
        variables.overlay(env, service.env_vars_json, received, service, "This service's variables")
    except variables.MissingSecret as exc:
        raise RuntimeError(str(exc)) from None
    cwd = Path(service.cwd or (project.root_path if project else settings.home)).expanduser()
    if not cwd.is_dir():
        raise RuntimeError(f"Working directory does not exist: {cwd}")
    return LaunchSpec(argv, cwd, env, service.command, received)


def log_directory(service_id: int) -> Path:
    return get_settings().logs_dir.resolve() / "services" / str(service_id)


def start(spec: LaunchSpec, log_path: Path) -> tuple[subprocess.Popen, threading.Thread]:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    process = subprocess.Popen(
        spec.argv, cwd=spec.cwd, env=spec.env, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        start_new_session=os.name != "nt",
        creationflags=(subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0),
    )
    pump = threading.Thread(target=_pump, args=(process.stdout, log_path), daemon=True,
                            name=f"runrail-service-log-{process.pid}")
    pump.start()
    return process, pump


def _pump(stream, path: Path) -> None:
    """Copy a process's output to its log, rolling the file over by size.

    The pipe is drained whatever happens to the file: a full disk or a log
    directory that has gone must not stop the reads, or the service blocks on
    its next write once the pipe fills, still showing as running. Output is
    dropped until the file can be opened again.

    Secrets are masked on the way through; one added while the service runs
    is masked from then on."""
    out = None
    written = 0
    masker = StreamMasker(variables.masker)
    try:
        for chunk in iter(lambda: stream.read1(65536), b""):
            chunk = masker.feed(chunk)
            if not chunk:
                continue
            try:
                if out is None:
                    out = path.open("ab")
                    written = out.tell()
                if written + len(chunk) > LOG_MAX_BYTES and written:
                    out.close()
                    _rotate(path)
                    out = path.open("ab")
                    written = 0
                out.write(chunk)
                out.flush()
                written += len(chunk)
            except OSError:
                if out is not None:
                    try:
                        out.close()
                    except OSError:
                        pass
                out = None
    except (OSError, ValueError):
        pass  # the pipe closed: the process is gone, or the supervisor let go
    finally:
        tail = masker.flush()
        try:
            if tail:
                if out is None:
                    out = path.open("ab")
                out.write(tail)
        except OSError:
            pass
        if out is not None:
            out.close()


def _rotate(path: Path) -> None:
    for index in range(LOG_BACKUPS, 0, -1):
        older = path.with_name(f"{path.name}.{index}")
        newer = path.with_name(f"{path.name}.{index - 1}") if index > 1 else path
        if newer.exists():
            try:
                os.replace(newer, older)
            except OSError:
                pass


def note(log_path: Path, message: str) -> None:
    """A line from RunRail itself in a service's log."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as log:
        log.write(f"[runrail] {message}\n")


def created(pid: int) -> float | None:
    try:
        return psutil.Process(pid).create_time()
    except (psutil.Error, OSError):
        return None


def same_process(pid: int | None, created_at: float | None) -> bool:
    """Whether `pid` still names the process recorded at `created_at`. A pid is
    never signalled on the strength of its number alone: after a crash it may
    belong to something else entirely."""
    if not pid or created_at is None:
        return False
    try:
        process = psutil.Process(pid)
        return (abs(process.create_time() - created_at) < 1.0
                and process.status() != psutil.STATUS_ZOMBIE)
    except (psutil.Error, OSError):
        return False


@dataclass
class Usage:
    #: Per-core, as top reports it: 200 is two cores' worth of CPU time.
    cpu_percent: float
    rss_bytes: int
    processes: int
    threads: int


def _memory(member: psutil.Process) -> int:
    """Resident memory as the platform's own monitor would show it. On macOS
    that is the physical footprint (Activity Monitor's "Memory"), not RSS: the
    kernel compresses an idle process's pages within seconds, after which RSS
    reports a 400 MB cache as 15 MB while the footprint still says 400."""
    if sys.platform == "darwin" and _libproc is not None:
        buffer = ctypes.create_string_buffer(160)  # struct rusage_info_v2
        if _libproc.proc_pid_rusage(ctypes.c_int(member.pid), ctypes.c_int(2), buffer) == 0:
            return int.from_bytes(buffer.raw[72:80], sys.byteorder)  # ri_phys_footprint
    return member.memory_info().rss


def _load_libproc():
    if sys.platform != "darwin":
        return None
    try:
        return ctypes.CDLL(ctypes.util.find_library("proc"))
    except OSError:
        return None


_libproc = _load_libproc()


def usage(pid: int) -> Usage | None:
    """What the process and everything under it are using: CPU percent since
    the previous call, resident memory, and how many processes and threads
    the tree is. psutil's cpu_percent measures between calls on the SAME
    Process object, so the whole tree is kept between samples: a worker
    process looked up afresh each time read 0% forever."""
    try:
        tree = _tracked.setdefault(pid, {})
        root = tree.get(pid)
        if root is None or not root.is_running():
            tree.clear()
            root = tree[pid] = psutil.Process(pid)
            root.cpu_percent(None)  # prime; the first reading is always 0
        members = {pid: root}
        for child in root.children(recursive=True):
            known = tree.get(child.pid)
            if known is None or known != child:  # equal means same pid AND start time
                child.cpu_percent(None)
                known = child
            members[child.pid] = known
        _tracked[pid] = members
        cpu = 0.0
        rss = threads = processes = 0
        for member in members.values():
            try:
                cpu += member.cpu_percent(None)
                rss += _memory(member)
                threads += member.num_threads()
                processes += 1
            except (psutil.Error, OSError):
                continue
        return Usage(round(cpu, 1), rss, processes, threads)
    except (psutil.Error, OSError):
        _tracked.pop(pid, None)
        return None


def forget_usage(pid: int) -> None:
    _tracked.pop(pid, None)


#: Process objects kept between samples, per service pid, so cpu_percent has an
#: interval to measure — for the children as much as for the process itself.
_tracked: dict[int, dict[int, psutil.Process]] = {}


def descendants(pid: int) -> list[tuple[int, float]]:
    """Every process the service's process has started, as (pid, start time).
    Windows has no process groups: once cmd.exe exits, the program it started
    can no longer be found through it, so the supervisor keeps this snapshot."""
    try:
        return [(child.pid, child.create_time())
                for child in psutil.Process(pid).children(recursive=True)]
    except (psutil.Error, OSError):
        return []


def group_alive(pid: int) -> bool:
    """Whether anything in the process's group is still running (POSIX), or
    the process itself (Windows, where the tree is killed whole)."""
    if os.name == "nt":
        try:
            return psutil.Process(pid).is_running()
        except (psutil.Error, OSError):
            return False
    try:
        os.killpg(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass  # a group of only zombies answers this way on macOS
    # Something answered — but a zombie does too, and the group leader is one
    # until its parent reaps it. Only a member still running counts.
    for member in psutil.process_iter(["status"]):
        try:
            if os.getpgid(member.pid) == pid and member.info["status"] != psutil.STATUS_ZOMBIE:
                return True
        except (OSError, psutil.Error):
            continue
    return False


def ask_to_stop(pid: int) -> None:
    """The polite stop: SIGTERM to the group, or Ctrl+Break on Windows (the
    process was started in a group of its own, which is what lets it receive
    one). What the program does with it is up to the program — a model server
    finishes the request it is serving — hence the timeout behind it."""
    try:
        if os.name == "nt":
            os.kill(pid, signal.CTRL_BREAK_EVENT)
        else:
            os.killpg(pid, signal.SIGTERM)
    except (OSError, ValueError):
        pass


def kill(pid: int, known: list[tuple[int, float]] = ()) -> None:
    """The forced stop, for the whole group or tree — and, on Windows, for any
    process in the last snapshot of its descendants that is still the same
    process."""
    for child, started in known:
        if same_process(child, started):
            try:
                psutil.Process(child).kill()
            except (psutil.Error, OSError):
                pass
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                           capture_output=True, check=False, timeout=15)
        else:
            os.killpg(pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
