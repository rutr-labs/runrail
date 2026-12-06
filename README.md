<p align="center">
  <img src="https://raw.githubusercontent.com/rutr-labs/runrail/main/docs/brand/runrail-favicon.svg" width="72" height="72" alt="RunRail" />
</p>

# RunRail

Give the scripts, notebooks and queries you already have schedules, retries, approvals and a full run history. One process, one SQLite file, no rewrites. It runs on one machine, whether that is your laptop, a home server, or a box your team shares.

[![CI](https://github.com/rutr-labs/runrail/actions/workflows/ci.yml/badge.svg)](https://github.com/rutr-labs/runrail/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/runrail.svg)](https://pypi.org/project/runrail/)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](https://github.com/rutr-labs/runrail/blob/main/LICENSE)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)

![Live wallboard](https://raw.githubusercontent.com/rutr-labs/runrail/main/docs/img/demo.gif)

*The wallboard, for a screen on the wall: services along the top, then the timetable — the last few hours of every busy workflow on one clock, the next ninety minutes ahead of it. Runs appear the moment they start; nothing on the page polls.*

A task in RunRail is a command:

```bash
python scripts/refresh_sales.py --date {{ ds }}
```

That is the whole configuration. Nothing is imported into your code, and there is no DAG file to keep in sync with it. RunRail runs that command on a schedule, in a Python environment you declare, and keeps the logs, the timings and the history.

A service is a command RunRail keeps running instead:

```bash
llama-server -m models/qwen2.5-7b-q5.gguf --port 8081
```

Started with RunRail, inside weekly windows, or by hand; restarted if it crashes; stopped politely when its window closes; and able to take turns with your workflows on a shared GPU.

## Who it is for

People with a handful of scripts that should run on their own and leave a trace. At home that might be a nightly backup, a market-data pull after the close, or a local model server on the machine with the GPU. At work it is usually the reports and data jobs a small team keeps on one machine.

It installs with pip, needs no admin rights and no internet connection, and sends nothing anywhere.

## Sixty seconds to a first run

```bash
pipx install runrail     # or: pip install runrail
runrail serve            # first launch asks about importing; press Enter to start fresh
```

Then, in a second terminal:

```bash
cat > hello.yml <<'YAML'
workflows:
  - name: hello
    schedule_cron: "*/5 * * * *"
    tasks:
      - name: say-hello
        task_type: shell
        command: echo "hello from RunRail at {{ ts }}"
YAML

runrail apply hello.yml
runrail run hello
```

`runrail serve` prints a sign-in link and opens it in your browser; the browser stays signed in after that. The run is in the history with its logs, and the schedule fires again inside five minutes. The YAML is optional, by the way: everything in that file can be done in the UI, and most things are easier there.

A few workflows later, the Now page looks like this. Its headline is the one thing that matters most right now, and below it the page answers three questions in order: what needs you (a service down, a run waiting for approval, a workflow that keeps failing, each with the button that deals with it), what is in motion (every running run against how long that workflow usually takes), and how it has been going.

![RunRail's Now page](https://raw.githubusercontent.com/rutr-labs/runrail/main/docs/img/01-dashboard.webp)

## The parts that matter

**Your code doesn't change.** Point RunRail at a folder. Shell commands, Python scripts, notebooks and SQL files run as they are, each in its own subprocess with its own logs and timeout. Your dependencies are installed into an environment you declare, never into RunRail's own.

**Nothing quietly disappears.** Every run keeps its logs, its timings and its place in the history, with independent tasks laid out in parallel on a timeline. You can search the logs of every run at once, which is usually how you find out when something actually started going wrong. And a schedule that came due while the machine was asleep is recorded as missed, because a run that never happened is more interesting than one that did.

**A failed run picks up where it stopped.** Resume re-executes the task that broke and everything downstream, keeping what already succeeded. A three-hour first step doesn't run again because the fourth one failed.

**Some things should wait for a person.** Mark a task as needing approval and the run parks there, showing the prompt and the exact command it is about to run. It gives up its worker thread while it waits, so a gate left open overnight holds nothing else up.

**Some things should stay up rather than finish.** A model server, a folder sync, a dashboard. A service runs on RunRail's startup, inside weekly windows (any number, overnight included), or on demand, with a live log and a history of every start and stop. A crashing one is restarted with a growing delay and held after five crashes in ten minutes, with a notification. Two model servers on an exclusive `gpu` lock take turns, and a GPU workflow waits for whichever one is running, because nothing in RunRail interrupts anything else.

**Notebooks come out the other end as reports.** An executed notebook renders to HTML on the run page, charts and tables included. `/reports/<workflow>/latest` always resolves to the newest successful run, so a link you shared last month still shows this morning's numbers.

**It's live.** Pages change the moment something happens — a run starts, a task fails, a service comes up — because the server pushes it to them. That holds when the worker runs as a separate process, too.

Also in the box: retries and backfills, per-workflow concurrency, resource locks so two jobs never enter the same database at once, snooze, auto-pause after repeated failures, deadlines that alert while a run is still going, per-task duration trends, notes on a run, webhooks for Slack, Microsoft Teams and Apprise, YAML export and apply, and a REST API with live docs at `/docs`.

## A look around

A finished run. The pipeline is lit by this run; select a task to read its output, with every attempt's log kept apart. The strip under the name steps through the workflow's runs before and after this one.

![Run detail](https://raw.githubusercontent.com/rutr-labs/runrail/main/docs/img/02-run-detail.webp)

A run waiting on approval, showing the prompt from whoever built the workflow, the command about to execute, and what has already succeeded.

![Approval gate](https://raw.githubusercontent.com/rutr-labs/runrail/main/docs/img/05-approval.webp)

Every run of a day, a lane per workflow. Six hours, a day, three days or a week, stepped back as far as the history goes; the chart above it picks a day.

![Run timeline](https://raw.githubusercontent.com/rutr-labs/runrail/main/docs/img/12-timeline.webp)

Services, each against its week. Each row says what the process is doing and why, in the supervisor's own words: up and until when, waiting for a resource and who holds it, stopped by you and when its schedule takes over again.

![Services](https://raw.githubusercontent.com/rutr-labs/runrail/main/docs/img/06-services.webp)

One service, with its schedule as a week, its live log, and every start and stop it has had.

![A service](https://raw.githubusercontent.com/rutr-labs/runrail/main/docs/img/07-service.webp)

## Install

One package with the web UI already built into it. Python 3.11 or newer, nothing else. Startup takes about 0.6 seconds, including creating the database and applying migrations, and the whole thing settles at roughly 96 MB as a single process.

Data lives in a per-user directory:

| OS | Location |
|---|---|
| macOS | `~/Library/Application Support/RunRail` |
| Linux | `~/.local/share/RunRail` (honours `$XDG_DATA_HOME`) |
| Windows | `%LOCALAPPDATA%\RunRail` |

`RUNRAIL_HOME` moves it, for example `RUNRAIL_HOME=./.runrail` to keep it beside a project. RunRail reads a `.env` from that data folder (`$RUNRAIL_HOME/.env`), not from the directory you start it in.

Rendering notebooks as HTML reports needs an extra: `pipx install "runrail[notebook]"`. Running notebooks does not; papermill goes into the task's own environment for that.

### Guides

- [RunRail on a home server](docs/home-server.md): Docker Compose on whatever stays on at home, opening it from your other devices, and a few things to run: backups, market data after the close, a local model that shares the GPU.
- [SECURITY.md](SECURITY.md): how sign-in works, and how to report a problem.

## How it fits together

**Projects** point at the directories your code lives in. **Environments** say how Python runs: a managed virtualenv built from pip requirements, an interpreter you already have, or a Conda environment. **Workflows** group **tasks** into a dependency graph with an optional schedule. **Services** are single commands kept running, using the same projects and environments.

Environments resolve per task, then per workflow, then per project. Python and notebook tasks will not fall back to RunRail's own interpreter. That is deliberate: your dependencies are not its dependencies.

For most setups, *Environments → New environment → Managed Python* is the one to use. Declare `pandas==2.3.0` and RunRail builds an isolated virtualenv, records the build log and Python version, and rebuilds atomically when the requirements change. A failed rebuild keeps the last working one. Every managed environment also carries papermill and ipykernel so notebook tasks work, which is about 127 MB before your own packages.

## Templating

Commands and paths are Jinja templates. Every run gets:

| Variable | Meaning |
|---|---|
| `ds` | Logical date (`2026-07-08`) on the workflow's own calendar: an 18:00 Los Angeles run is that day's run. Set per-date during backfills |
| `ds_utc` | The same date in UTC (what `ds` meant before 0.8.1) |
| `ts` / `ts_nodash` | Run timestamp in UTC, ISO and compact (`20260708T141005`) |
| `run_id`, `task_run_id` | Identifiers for this execution |
| `project_root`, `artifacts_dir` | Resolved paths for the run |
| *your parameters* | Run and per-task parameters, merged |

Tasks also get the parameters in their environment, for scripts that are not templated: all of them as JSON in `RUNRAIL_PARAMS`, and each as `RUNRAIL_PARAM_<NAME>` (`RUNRAIL_PARAM_REGION=EU`, yes/no as `true`/`false`). Notebooks get them as papermill parameters.

### Run forms

A workflow can say which parameters a run takes. Under **Edit → Run form**, give each one a name, a type (text, number, date, choice, yes/no), an optional default, a label and a line of help. **Run with…** then shows a form instead of a JSON box: a date picker, a dropdown, a switch. Values are checked before anything is queued.

![A run form](https://raw.githubusercontent.com/rutr-labs/runrail/main/docs/img/10-run-form.webp)

Every way a run starts goes through the same form — the button, the API, `runrail run --param`, a backfill, the schedule — so a run always records exactly what it ran with. Missing values take their default; a date default can be `today` or `yesterday`, counted on the workflow's calendar (in a backfill, from each backfilled day). A required parameter with no default makes **Run now** ask first, and a scheduled workflow must give one a default, since nobody is there to ask. Parameters the form does not list still pass through as before.

```yaml
run_parameters:
  - {name: report_date, type: date, default: yesterday, label: Report date}
  - {name: region, type: choice, choices: [EU, US, APAC], default: EU}
  - {name: dry_run, type: bool, default: false}
```

**Values and shell commands.** A command is a template, so `load.sh --region {{ region }}` puts what was typed straight into a command line. To keep a value from running as a command of its own, RunRail refuses a text value that has a character the shell acts on (`;` `|` `&` `$` `` ` `` `(` `)` `<` `>` quotes and backslash; on Windows also `%` `^` `!`) wherever a shell command uses it, and says so when the run is started. Numbers, dates, choices and yes/no are already checked against what they can be, and a form's own default is yours, so none of those are affected. For free text there are two ways through:

- Read it from the environment. Every task gets each value as `RUNRAIL_PARAM_<NAME>` and all of them as JSON in `RUNRAIL_PARAMS`, whatever characters they hold: `load.sh --region "$RUNRAIL_PARAM_REGION"`.
- Mark the parameter **raw** in the run form (`raw: true` in YAML), for a command written to take anything.

## One workflow after another

A workflow starts in one of three ways: on a schedule, after other workflows, or only when you run it. Pick **After other workflows** under **Starts** and tick the ones it follows:

```yaml
- name: transform
  after: [ingest-sales, ingest-crm]
```

The rule is one sentence: **once every workflow it runs after has succeeded since it last started, it starts.** With one upstream that is "each time it succeeds". With several it waits for all of them, so it never runs on inputs only half refreshed.

- **One run waits, never a pile.** If an upstream succeeds again while the downstream is still running, one run is queued and the rest add nothing. Built for pipelines that keep their own place (a tracking table, "everything since the last success"): the queued run picks up whatever is new.
- **A failure starts nothing.** The upstream's own alert covers it, and the downstream's page says what it is waiting for: "Waiting for ingest-crm (its last run failed)".
- **Any success counts**: scheduled, by hand, resumed or backfilled. Fix an upstream by hand and what follows it runs.
- **No gaps to guess.** Instead of scheduling the transform for 02:30 because ingest is usually done by then, it starts the moment ingest finishes, and never while ingest is still writing.

It is a schedule *or* a chain, never both, and loops are refused when you save. A chained run says which run started it ("after ingest-sales #812"), the workflow page shows each upstream's last result and what runs next, and `export` / `apply` carry `after` by name. Like a schedule, a chained workflow that is switched off or snoozed with "pause runs" does not start, and a run that starts on its own needs a default for every required parameter in its run form.

## What changed since the last good run

A failed run opens with a **What changed** panel, comparing it with the last run of the same workflow that succeeded. Any finished run can be compared with any earlier one. It shows only what differs:

![What changed since the last good run](https://raw.githubusercontent.com/rutr-labs/runrail/main/docs/img/09-what-changed.webp)


- **Parameters** that changed.
- **Code**, file by file, the files the task uses first. When a task starts, RunRail records the code it is about to run:
  - in a **project** (a RunRail project, a git repository, or a folder with `pyproject.toml` / `setup.py`), every code and config file in it, so a fix in a helper or a config shows up too. In a git repository it uses git's own file list and shows the commit, e.g. "commit 3c5e757 → 967bc4f, with uncommitted edits";
  - for a **loose script** in a shared folder, the script and the local files it imports or opens, not its neighbours.

  Each version of a file is stored once (compressed), and a project nobody touched costs nothing. Stored code is kept exactly as long as a run that used it is kept.

  It only reads, never writes, and it stays out of what isn't your code. Virtualenvs and conda environments are skipped whatever they're called (by their `pyvenv.cfg` / `conda-meta`), as are caches, build output, and `.env` files, keys and credentials. It is light where reading is costly. On a network drive, only the files the task runs are checked. A OneDrive placeholder is never opened (that would download it). A project that's slow to list isn't listed again for an hour. After the first run, an unchanged file costs one look at its size and date. **Settings → Code tracking** turns it down to only the files a task runs, or off.
- **Packages and Python version** of the task's environment (from `pip freeze`, listed in the background so it never slows a task).
- **Commands as run**, ignoring the run's own dates and ids.
- **Log lines** that are new, gone, or changed. Timestamps, durations and ids are ignored, but counts are not, so `loaded 48210 rows` → `loaded 0 rows` shows as one changed line.
- **Notebook cells** whose code or output changed, the cell that failed, and cells that got much slower.

It doesn't guess at causes. When nothing differs, it says so: the cause is then likely outside RunRail (the data, a database, the network). Secrets stay masked here as everywhere else.

## CLI

```bash
runrail serve                                    # API, UI, scheduler and worker together
runrail run daily-refresh --param region=ca      # queue a run now
runrail backfill daily-refresh --from 2026-06-01 --to 2026-06-30
runrail export -o workflows.yml                  # workflows as YAML you can commit
runrail apply workflows.yml                      # declarative upsert (survives renames)
runrail import ~/old/.runrail                    # bring an existing setup into this home
runrail backup --out tonight.zip                 # configuration + database snapshot + manifest
runrail restore tonight.zip                      # put that database back (with the server stopped)
runrail cleanup --older-than-days 30 --dry-run   # prune old runs, logs and artifacts
runrail status
runrail token                                    # the sign-in link again; --reset makes a new one

# or split the process up
runrail api
runrail scheduler
runrail worker --concurrency 8
```

## Signing in

RunRail runs commands, so it asks who is calling. There are no passwords to set up:

- **You** sign in with a link. `runrail serve` prints it and opens it; `runrail token` prints it again. The browser trades the token in the link for a cookie, the token leaves the address bar, and you stay signed in for 30 days after your last visit. `runrail token --reset` makes a new link and signs every browser out.
- **Everything else** gets a token of its own, made in Settings → Access with a name, an expiry and one of three scopes:

| Scope | Can |
|---|---|
| `read` | See workflows, runs and logs. Webhook addresses and environment values are hidden. |
| `run` | The same, plus start, retry, cancel, approve, pause and restart. |
| `full` | Everything, including editing workflows, secrets, settings and tokens. |

A script sends its token in a header:

```bash
curl -X POST http://127.0.0.1:8080/api/workflows/12/run \
  -H "Authorization: Bearer $RUNRAIL_API_TOKEN" -H "Content-Type: application/json" -d '{"parameters": {}}'
```

A token is shown once, when it is made, and RunRail keeps only a digest of it. The Access list shows when each was last used, and revoking one takes effect at once.

![Access: tokens with a scope, an expiry and when each was last used](https://raw.githubusercontent.com/rutr-labs/runrail/main/docs/img/13-access.webp)

The CLI needs no token. It works on the data folder directly, and whoever can read that folder already has everything in it.

**On a server other people open**, serve HTTPS, so tokens are not readable on the network. Either give RunRail a certificate:

```bash
runrail serve --host 0.0.0.0 --ssl-certfile runrail.pem --ssl-keyfile runrail.key
```

or put an HTTPS proxy in front and set `RUNRAIL_PUBLIC_URL` to its `https://` address. RunRail warns at start, and in Settings → Access, when it is reachable over plain HTTP. Sign-in can be turned off with `RUNRAIL_SIGN_IN=false` only while RunRail listens on the machine itself; it will not start that way on a network address.

In Docker, get the link with `docker compose exec runrail runrail token`.

## Change log

RunRail keeps a record of who changed what: Settings → Change log, and a History panel on each workflow's page. An entry says who made the change (you, or the token's name), when, and each field as it was and as it is now, so "who changed this command, and what was it before" has an answer.

![The change log in Settings](https://raw.githubusercontent.com/rutr-labs/runrail/main/docs/img/14-change-log.webp)

It covers workflows, tasks, services, environments and projects; variables and secrets; settings; tokens made and revoked; approvals and rejections with their note; pausing and resuming; a YAML file applied or a backup restored; and sign-in attempts that failed. Changes made with the `runrail` command are recorded under the OS account that ran it. Each run started by hand also says who started it.

Values are kept out of it. A variable or secret is recorded by name, with a note that its value changed; environment values are blanked; a webhook is kept as its host; tokens are never written. Where a variable or secret is available is recorded by name, and a value or address written as `{{ secrets.NAME }}` is shown as that reference, since it names the secret and holds none of it. Reading the change log takes `full` access, and nothing in RunRail edits or deletes an entry. Entries are kept for a year unless Settings → Change log says otherwise.

```bash
curl "http://127.0.0.1:8080/api/change-log?kind=workflow&who=Deploy%20script" \
  -H "Authorization: Bearer $RUNRAIL_API_TOKEN"
```

## Notifications

Set a default webhook on the Settings page (or `RUNRAIL_NOTIFY_WEBHOOK_URL`), or a webhook per workflow. RunRail posts on the first failure after a success, and again when it recovers. A schedule that breaks at midnight sends one message, not three hundred. Ten event kinds go out in all, covering failures, recoveries, auto-pause, approvals, missed schedules, deadlines and services in a crash loop; Settings lets you switch kinds off and set quiet hours, during which nothing is posted — what happened overnight is under the bell in the morning.

Slack and custom receivers get JSON whose `text` field renders directly. For Microsoft Teams, make a Workflow from the "when a webhook request is received" template (Teams → channel → Workflows) and paste the URL. RunRail recognises Teams URLs and sends the Adaptive Card envelope that flow expects.

Any other Apprise URL — `discord://`, `tgram://`, `pover://`, `mailto://` and the rest of Apprise's services — is delivered through [Apprise](https://github.com/caronc/apprise), which is an optional extra: `pip install 'runrail[apprise]'`. The same URL works in the default webhook, a workflow's or a service's own; Apprise URL options such as `?priority=1` travel in the URL.

Which Apprise services RunRail sends to is a list under Settings → Notifications (or `RUNRAIL_APPRISE_SERVICES`, comma-separated). The default covers the common chat, push and email services; services that act on the machine itself, such as desktop notifications and syslog, are left out until you add them, and `*` allows every one. An Apprise URL holds its token, so keep it in a secret and write `{{ secrets.NAME }}` in the address, as with a webhook.

## Architecture

FastAPI serves the API and the prebuilt React UI. APScheduler is used purely as a clock, writing due runs into the database. While a run executes, the next scheduled iteration collapses into a single queued run rather than stacking up or vanishing, and a 60-second watchdog looks for schedules that have gone quiet and runs that have missed a deadline.

A bounded worker pool (`RUNRAIL_WORKER_CONCURRENCY`) claims queued runs atomically, so different workflows execute at the same time and a long job never blocks a frequent one. Runs of the same workflow are serialised by its `max_concurrent_runs`. Inside a run, the task graph executes with real parallelism (`RUNRAIL_TASK_PARALLELISM`).

Services have a supervisor of their own, beside the worker. Once a second it compares each service's process with what the service should be doing (its mode, its windows, any Start or Stop you pressed) and starts, stops, restarts or waits accordingly. It holds a lease in the database, so with `serve` and a separate `worker` running only one of them manages services, and a supervisor taking over from one that died first stops whatever that one left running.

The browser is told about changes over one WebSocket rather than asking for them: runs, tasks, services, approvals, settings. A `runrail worker` or `runrail scheduler` started as a separate process has no browser to talk to, so it writes its events to a small table that the API reads twice a second and passes on; rows older than ten minutes are pruned. If the socket drops, the page catches up when it reconnects and falls back to polling until then.

All of it happens on one machine, using threads and subprocesses. There are no remote workers.

SQLite in WAL mode is the default. For PostgreSQL, set `RUNRAIL_DB_URL=postgresql+psycopg://user:password@host:5432/runrail`; the `+psycopg` matters, because a bare `postgresql://` looks for psycopg2, which isn't installed. CI runs the whole suite against both. Logs live under `$RUNRAIL_HOME/logs/`, artifacts under `$RUNRAIL_HOME/artifacts/<id>/`, timestamped so retries never overwrite each other.

Docker is available and entirely optional. Each release publishes an image, `ghcr.io/rutr-labs/runrail`, for Intel/AMD and ARM machines, and `docker compose up -d` with the compose file in this repository starts it on port 8080 with its SQLite file in a volume, reachable from this machine only. Adding `-f docker-compose.postgres.yml` puts a PostgreSQL database beside it; `--build` builds the image from a checkout instead.

## Configuration

Most of what you would tune lives on the **Settings** page and applies without a restart: the default webhook and which alerts go out, quiet hours, how long runs are kept (with a preview of what that would delete before it does), and how many runs and tasks execute at once. The same page shows the machine — version, uptime, database and disk, what the worker and the supervisor are doing — and has the operator controls: **pause everything new** while what is executing finishes, **download a backup**, and restore one.

![Settings](https://raw.githubusercontent.com/rutr-labs/runrail/main/docs/img/08-settings.webp)

An environment variable pins a setting: the page shows it locked and names the variable, so a deployment that configures RunRail in a unit file or `.env` stays exactly what that file says. A `.env` file is read from RunRail's data folder (`$RUNRAIL_HOME/.env`), not from the folder you start it in, so a repository you happen to be standing in cannot change RunRail's settings.

| Variable | Default |
|---|---|
| `RUNRAIL_HOME` | Per-user data directory (see [Install](#install)) |
| `RUNRAIL_DB_URL` | SQLite at `$RUNRAIL_HOME/runrail.db` |
| `RUNRAIL_HOST` / `RUNRAIL_PORT` | `127.0.0.1` / `8080` |
| `RUNRAIL_WORKER_CONCURRENCY` | `4` concurrent runs |
| `RUNRAIL_TASK_PARALLELISM` | `4` concurrent tasks per run |
| `RUNRAIL_WORKER_POLL_SECONDS` | `1.0` |
| `RUNRAIL_RETENTION_DAYS` | unset; when set, finished runs older than this are deleted with their logs and artifacts |
| `RUNRAIL_CHANGE_LOG_DAYS` | `365`; change-log entries older than this are deleted, `0` keeps them all |
| `RUNRAIL_NOTIFY_WEBHOOK_URL` | unset; default webhook |
| `RUNRAIL_PUBLIC_URL` | unset; base URL for links inside exported files and reports, and a name RunRail answers to |
| `RUNRAIL_ALLOWED_HOSTS` | unset; more names RunRail answers to, comma-separated (loopback names and IP addresses always work) |
| `RUNRAIL_BROWSE_ROOT` | user home; limits the UI file picker |
| `RUNRAIL_SQLITE_DB_PATH` | unset; the database SQL tasks run against, unless the task sets `sqlite_db_path` |
| `RUNRAIL_SIGN_IN` | on; `false` is accepted only while listening on this machine |
| `RUNRAIL_TOKEN` | unset; your sign-in token (32 characters or more), instead of `$RUNRAIL_HOME/sign-in.token` |
| `RUNRAIL_SSL_CERTFILE` / `RUNRAIL_SSL_KEYFILE` | unset; a certificate and its key, to serve HTTPS directly |
| `RUNRAIL_SECRETS_KEY` | unset; the key secrets are encrypted with, instead of `$RUNRAIL_HOME/secrets.key` |
| `RUNRAIL_CODE_TRACKING` | unset (the Settings choice, `auto` by default); `auto`, `files` or `off` |
| `RUNRAIL_CLEAN_TASK_ENV` | unset (the Settings choice, off by default; on in the Docker image); `true` starts tasks and services with only the basics, your variables and secrets |
| `RUNRAIL_TASK_ENV_PASS_THROUGH` | unset; names tasks still inherit when the clean task environment is on, comma-separated |

Schedules evaluate in each workflow's own timezone, so "daily at 9:00" stays 9:00 on that workflow's clock across DST. The UI shows occurrences in yours.

### Variables and secrets

Settings also holds **variables and secrets** that tasks and services get as environment variables: a database host, a folder, an API token. Your scripts read them the usual way — `$NAME` in a shell, `%NAME%` in a Windows command, `os.environ["NAME"]` in Python or a notebook — so nothing in them changes.

![Variables and secrets](https://raw.githubusercontent.com/rutr-labs/runrail/main/docs/img/11-variables.webp)

A secret is shown only while you type it. It is stored encrypted, and its value is replaced with `••••••` wherever RunRail writes or shows output: task and service logs, the notebooks papermill writes, rendered reports, recorded commands and errors, log search. Logs written before a secret was added are masked when they are read. Masking catches the exact value (and its JSON-escaped form), not a piece or an encoding of it.

The key lives in `$RUNRAIL_HOME/secrets.key`, readable only by your user; on Windows it is also locked to your Windows account. `RUNRAIL_SECRETS_KEY` supplies it instead (`runrail secrets-key` prints the current one). The encryption protects the database file and its backups. It does not protect against code running as your user, which can read the key just as RunRail does.

**Where each one goes.** A variable or secret is available to everything, or only to the projects, workflows and services you choose. Adding a secret asks you to choose; "Everything" is one click. Ones saved before 0.10.0 stay available to everything. This keeps a secret out of environments that have no use for it, so a script that prints its environment, or a dependency that collects it, cannot leak what it was never given. It is a guard against accidents, not a wall between workflows: tasks run as the user who owns RunRail's data folder, and a task that sets out to read the database and the key can. Masking does not depend on it. Every secret is hidden in all output, wherever it is available.

**Project variables.** A project can have variables and secrets of its own, which only its workflows and services get. When the same name is set in more than one place, the most specific wins: global, then the project's, then the environment's, then the service's. The list in Settings says where a value is overridden.

**Referring to a secret.** A value in an environment's or a service's variables, and a webhook address (a workflow's, a service's, or the default), can take its value from a secret:

```
PGPASSWORD={{ secrets.DB_PASSWORD }}
DATABASE_URL=postgres://app:{{ secrets.DB_PASSWORD }}@db.internal/app
```

RunRail stores and shows the reference, and reads the secret when the task or service starts or the alert goes out. If the secret is missing, the start fails and says which one. A reference works wherever it is written, whatever the secret's own "available to" says, so a secret that is only ever referred to can be available to nothing on its own. Where a plain value looks like a credential (any webhook address, or a variable called something like `API_TOKEN`), the form offers **Move to a secret**, which saves the secret and leaves a reference in its place. References are refused in task and service commands, because a command line is visible in the machine's process list; read the secret from the environment there.

**What a run received.** Each task on a run's page lists the names of the variables and secrets it was started with. Names only; values are never recorded. Each secret in Settings shows where it is available, where it is referred to, and when something last received it.

**Exports.** `runrail export` writes, for each workflow and service, the names it needs under `needs`. A secret's value never goes into a file. `runrail apply` and a restore from Settings report the names this machine does not have, and apply the rest:

```
created: nightly
missing: workflow nightly needs the secret DB_PASSWORD, which is not set on this machine
```

**A clean task environment.** By default a task inherits everything in the environment RunRail was started in. Turn on **Clean task environment** in Settings (or set `RUNRAIL_CLEAN_TASK_ENV=true`) and tasks and services get only what a program needs to start (`PATH`, home, temp and locale; on Windows the system variables too), your variables and secrets, and the names you list to pass through (`RUNRAIL_TASK_ENV_PASS_THROUGH=HTTPS_PROXY,SSL_CERT_FILE`). The Docker image has it on.

### Backups

`runrail backup` (or the button on Settings) writes a zip holding the configuration as YAML, a consistent snapshot of the SQLite database and a manifest. Logs and artifacts are not in it — they are the bulk of a home and sit in plain folders under `$RUNRAIL_HOME`; copy that folder for a full copy. Restoring the configuration (workflows, services, projects, environments) works from the page while RunRail runs, as an upsert that deletes nothing. Restoring the database is `runrail restore <zip>` with the server stopped; it refuses while one is alive and keeps the database it replaces. Before every schema upgrade RunRail also takes a restore point of its own under `$RUNRAIL_HOME/backups/` (the newest three are kept), so a downgrade to the previous version has something to return to. On PostgreSQL the backup holds configuration only; use `pg_dump` for the database.

Secrets travel inside the database, encrypted; the key stays out of a backup unless you tick **Include the secrets key** (or pass `--include-secrets-key`). Without it the secrets open only on the machine that made them, and a restore elsewhere lists them for you to enter again. With it, `runrail restore` puts the key in place — keep that zip like a password.

## Worth knowing

- It's built for one person, a household or a small team on one machine. There is one owner and there are tokens with scopes, not user accounts. Full access includes editing the commands RunRail runs, so hand it out as you would a login on that machine; Read or Run is enough for most people. If you open it up beyond your own computer, serve HTTPS (see [Signing in](#signing-in)).
- RunRail answers only to `localhost`, IP addresses and the names you give it, which is what stops a website from reaching it through DNS rebinding. If you reach it by a domain name (`runrail.mycompany.com`), set `RUNRAIL_PUBLIC_URL` to that address or add the name to `RUNRAIL_ALLOWED_HOSTS`.
- Work runs on a single machine. Plenty happens in parallel there, but there are no remote workers.
- SQL tasks run against SQLite only.
- Services are managed by `runrail serve` or `runrail worker`. `runrail api` on its own shows them but starts and stops nothing, and the Services page says so.
- Variables set on an environment or a service are stored as plain text. Keep anything secret in Settings → Variables & secrets, where it is encrypted and masked, and refer to it as `{{ secrets.NAME }}`.
- Choosing where a secret is available guards against accidental exposure. It does not stop a task that goes looking: tasks run as the user who owns the data folder.
- Log search is a bounded grep rather than an index. Every limit is capped and the response says which cap it hit, so a partial answer never looks like a complete one.
- Missed-run history is recomputed from the current schedule, so editing a cron expression redraws the past under the new one.

## Development

```bash
pip install -e '.[dev,notebook]'
pytest                                        # 621 backend tests
ruff check src tests

cd frontend
npm install
npm run build     # needed from a clone; the built UI is gitignored, not committed
npm test          # 322 frontend tests
npm run test:e2e  # browser tests against a real `runrail serve` (needs the build above)
```

The frontend tests check cron previews against fire times generated by the backend's own scheduler, so if the UI ever promises a run time the scheduler wouldn't produce, the build fails. `scripts/seed_demo.py` fills a throwaway home with a realistic history if you want something to look at; `scripts/capture_demo.mjs` says how the screenshots in this README are made from it.

Licensed under [Apache-2.0](https://github.com/rutr-labs/runrail/blob/main/LICENSE).
