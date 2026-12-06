# Changelog

Notable changes to RunRail. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow [Semantic Versioning](https://semver.org/).

Until 1.0, a version reads as follows. The last number (0.8.**2**) moves for any release that is safe to upgrade into without doing anything: new features that are opt-in, fixes, migrations that only add. The middle one (0.**9**.0) moves only when upgrading asks something of you or changes results: a setting, CLI flag or API field renamed or removed, or behaviour that changes what a run produces. 1.0 is when RunRail declares that stable, after which these follow semver's usual meaning.

## [Unreleased]

## [0.10.0] — 2026-12-06

Sign-in and tokens, a change log, secrets limited to where they are needed,
safer run forms, Apprise alerts, and a published Docker image.

RunRail now asks you to sign in. **After upgrading, open the link that
`runrail serve` prints** (or run `runrail token` for it); the browser stays
signed in after that. Scripts that call the API need a token from Settings →
Access. The CLI is unchanged. Two migrations add three tables and one
column.

Secrets and variables can now be limited to the places that need them. Nothing
to do on upgrade: everything you have saved stays available to every task and
service, as before. A third migration adds columns to three tables.

Three more things to check, if they apply to you, each explained under
Changed below: a run form text value that carries `;`, `|`, quotes and the
like into a shell command is now refused; Docker Compose now uses SQLite and
runs as an ordinary user, so an existing compose setup needs one extra file
and one `chown`; and `.env` is read from the data folder.

### Added
- **A published Docker image.** Each release now puts an image at
  `ghcr.io/rutr-labs/runrail` (tagged `0.10.0`, `0.10` and `latest`), for
  Intel/AMD and ARM machines. The compose file uses it, so `docker compose
  up -d` no longer builds anything; `--build` still builds from a checkout.
- **Apprise as a notification target.** An alert address can be an
  [Apprise](https://github.com/caronc/apprise) URL — `discord://`, `tgram://`,
  `ntfy://`, `pover://`, `mailto://` and more — in the default webhook or a
  workflow's or service's own. It is an optional extra
  (`pip install 'runrail[apprise]'`, not in the container image); without it
  a delivery says how to install it. Settings and forms check the URL on
  save, and a test message names the service rather than echoing a token.
  Contributed by @brunomgalmeida (#28).
  - **Which services** is a list in Settings → Notifications
    (`RUNRAIL_APPRISE_SERVICES`): common chat, push and email services by
    default. Services that act on the machine itself, such as desktop
    notifications and syslog, are left out unless you add them, and `*`
    allows all.
  - **An Apprise URL carries its token**, so it is kept like a webhook's: it
    can be written `{{ secrets.NAME }}`, the form offers to move it into a
    secret, a narrower token and the change log see only `discord://…`, and
    error messages do not repeat it.
- **Choose where a secret or variable is available:** everything, or chosen
  projects, workflows and services. Adding a secret in Settings asks you to
  choose, with "Everything" one click away. A secret is still hidden in all
  output wherever it is available. This guards against accidental exposure,
  such as a script that prints its environment. It is not a wall between
  workflows, because tasks run as the user who owns RunRail's data folder;
  SECURITY.md says so in full.
- **Project variables.** A project can have its own variables and secrets,
  which only its workflows and services get. The order is global, then the
  project's, then the environment's, then the service's, and the list in
  Settings says where a value is overridden.
- **Secret references.** A value in an environment's or a service's
  variables, and a webhook address (a workflow's, a service's or the
  default), can be written `{{ secrets.NAME }}`. RunRail stores and shows
  the reference and reads the secret when it is used. A missing secret stops
  the start, or the alert, with a message that names it.
- **Move to a secret.** Where a plain value looks like a credential (any
  webhook address, or a variable called something like `API_TOKEN`), the
  form offers to save it as a secret and leave a reference in its place.
- **"Received" on a run.** Each task lists the names of the variables and
  secrets it was started with; values are never recorded. Each secret in
  Settings shows where it is available, where it is referred to, and when
  something last received it.
- **Exports say what they need.** Each workflow and service in an exported
  YAML file lists the names of the variables and secrets it uses under
  `needs`. `runrail apply` and a restore from Settings report the ones the
  machine does not have, as `missing:` lines, and apply the rest.
- **Clean task environment**, in Settings or `RUNRAIL_CLEAN_TASK_ENV=true`:
  tasks and services start with only `PATH`, home, temp and locale (and the
  Windows system variables), your variables and secrets, and the names in
  `RUNRAIL_TASK_ENV_PASS_THROUGH`. Off by default; on in the Docker image.
- **Sign-in, with no passwords.** `runrail serve` prints a link that signs
  your browser in and opens it for you; `runrail token` prints it again and
  `runrail token --reset` replaces it, signing every browser out. The token
  is traded for a cookie and taken out of the address bar. A browser stays
  signed in for 30 days after its last visit.
- **Named tokens with scopes**, in Settings → Access: `read` (look), `run`
  (also start, retry, cancel, approve, pause and restart) and `full`
  (everything). Each has a name, an optional expiry and a last-used time, is
  shown once when made, and can be revoked. Scripts send one as
  `Authorization: Bearer <token>`. RunRail stores only a digest of each.
- **The interface follows the token.** A button that would be refused is
  not drawn: a `read` token sees no Run, Edit, New or Delete anywhere, and a
  `run` token sees the controls that start and stop things but not the
  editors. The dock says "Read only" or "Run access", so it is clear why.
- **Pause schedule / Resume schedule** on a workflow's page, for `run`
  access and above, without opening the editor.
- **A change log.** Settings → Change log lists who changed what and when:
  workflows, tasks, services, environments, projects, variables and secrets,
  settings, tokens, approvals, pauses, applied YAML files, restored backups
  and failed sign-ins. Each entry names the owner or the token that made the
  change, or the OS account for the `runrail` command, and keeps the fields
  that changed as they were and as they are. A workflow's page has a History
  panel with the same entries for it and its tasks. Values of variables and
  secrets, environment values and tokens are never written to it, and a
  webhook is kept as its host. Where a variable or secret is available, and
  the project it belongs to, are recorded by name, and a value that is a
  reference to a secret is shown as the reference. Entries cannot be edited, are read with
  `full` access (`GET /api/change-log`,
  `GET /api/workflows/{id}/history`), and are kept for a year; Settings or
  `RUNRAIL_CHANGE_LOG_DAYS` changes that.
- **Runs say who started them.** A run started from the browser, the API or
  `runrail run` shows the owner, the token's name or the OS account next to
  its trigger, and `started_by` is on the run in the API. Scheduled and
  chained runs are unchanged.
- **HTTPS without a proxy.** `runrail serve` and `runrail api` take
  `--ssl-certfile` and `--ssl-keyfile` (or `RUNRAIL_SSL_CERTFILE` and
  `RUNRAIL_SSL_KEYFILE`).
- **Pause or resume a workflow without editing it:**
  `POST /api/workflows/{id}/schedule` with `{"enabled": false}`, which a
  `run` token may call.

### Changed
- **A text value with shell characters is refused where a command uses
  it.** A shell command such as `load.sh --region {{ region }}` used to take
  whatever was typed into the run form, so a value like `eu; rm -rf ~` ran as
  two commands. A run started with a text value containing `;` `|` `&` `$`
  `` ` `` `(` `)` `<` `>`, a quote, a backslash or a line break (on Windows
  also `%` `^` `!`) is now refused when a shell command uses that value, with
  a message naming it. **Check your workflows if** a text parameter is
  meant to carry such characters into a command: read it from
  `RUNRAIL_PARAM_<NAME>` in the script instead, or mark it **raw** in the
  run form. Numbers, dates, choices, yes/no, a form's own defaults, and
  values no command uses are not affected.
- **The API answers 401 without sign-in.** Everything except the health
  check needs a signed-in browser or a token, including report pages opened
  from a link and the generated API documentation. Sign-in can be turned off
  with `RUNRAIL_SIGN_IN=false`, but only while RunRail listens on this
  machine: it will not start on a network address that way.
- **Below full access, webhook addresses and environment values are not
  shown.** A `read` or `run` token sees a webhook as its host only and
  environment variable names without their values.
- **Below full access, the values of plain variables are not shown
  either**, in `GET /api/variables`. Names still are.
- **A reference to a secret is refused in a task's or a service's
  command**, paths and parameters, when saved and again when started: a
  command line is visible in the machine's process list. Read the secret
  from the environment there.
- **In the Docker image, tasks no longer inherit the container's whole
  environment.** If a task relied on a variable passed to the container
  (a proxy setting, say), name it in `RUNRAIL_TASK_ENV_PASS_THROUGH`, save
  it as a variable in Settings, or set `RUNRAIL_CLEAN_TASK_ENV=false`.
- **A test message to a webhook kept in a secret says "Delivered"** without
  naming the host, and `url_host` in the API's answer is null.
- **`docker compose up` now uses SQLite**, like every other install. **If
  you already run RunRail with compose, your data is in PostgreSQL:** keep
  using it by adding the new file to each command,
  `docker compose -f docker-compose.yml -f docker-compose.postgres.yml up -d`.
  Without it RunRail starts on a new, empty SQLite database; nothing is
  deleted, and the PostgreSQL volume is still there.
- **The container runs as an ordinary user**, not root, with a health check.
  A data volume made by an earlier image belongs to root; hand it over once
  with
  `docker compose run --rm --user root runrail chown -R runrail:runrail /data`.
  RunRail says so if it finds it cannot write there. Get the sign-in link
  with `docker compose exec runrail runrail token`.
- **`.env` is read from the data folder, not the current folder.** RunRail
  used to read a `.env` from wherever it was started, so a checked-out
  repository could change where its data lives or how it listens. It now
  reads `$RUNRAIL_HOME/.env` only. If the folder you start it in has a `.env`
  with `RUNRAIL_` values, RunRail says so at start and names where to move
  them.
- **Listening on a network over plain HTTP is warned about**, at start and
  in Settings → Access, in place of the old "RunRail has no sign-in" warning.
  In a container, where RunRail cannot see how its port is published, it
  warns only when `RUNRAIL_PUBLIC_URL` is an address other machines use.

### Security
- The interface's JavaScript packages are updated to releases with their
  published fixes: react-router, which is part of the interface, and vite,
  vitest and their dependencies, which are only used to build and test it.
- Tasks and services are no longer started with `RUNRAIL_TOKEN` in their
  environment, as was already true of `RUNRAIL_SECRETS_KEY`.

### Fixed
- **The interface holds together on a phone, a tablet and a wide screen.**
  A review at five widths in both themes found and fixed: the service log
  was hard to read in the light theme; a long token name broke one letter
  per line on a phone; the change-log filters, a timezone and several
  status lines were cut off; the approval panel, the Reject confirmation,
  the Resume and Share dialogs and the run-form editor were cramped on a
  phone; workflow names on the timetable and timeline were cut to a few
  letters; the snooze popover was see-through and could run off the screen;
  list headers and dialog buttons did not line up; heatmaps sat small in
  wide cards; and wallboard tiles left cards alone on a row. Picking where a
  secret goes now has a filter once there are many places.
- **A wrong token never blocks a right one.** After ten wrong tokens from
  one address, RunRail turned away every sign-in from it for five minutes,
  right ones included. Behind a reverse proxy everyone arrives from the
  proxy's address, so one person's typos signed everyone else out. Now only
  further wrong tokens wait.
- **The change log records a run of wrong tokens as one event.** It wrote a
  row per attempt; it now writes one when an address first gets it wrong and
  one if it reaches the limit.
- **The Docker image builds from a folder where the frontend was built.**
  With no `.dockerignore`, a local `node_modules` replaced the one the image
  had just installed and the build failed.
- **Popups keep the keyboard.** A dialog is now announced as one to screen
  readers, takes focus when it opens, keeps Tab inside it, and gives focus
  back to the button that opened it.
- **The service log's run picker matches the dark theme** instead of showing
  the browser's white box.
- **`runrail api` is a command again.** In 0.9.0 and 0.9.1 it was missing, so
  running the API apart from `runrail worker` and `runrail scheduler` failed
  with "No such command". `runrail serve` was not affected.

## [0.9.1] — 2026-11-23

A fix for upgrading to 0.9.0 with an older workflow webhook. Nothing to do on
upgrade, and no migrations.

### Fixed
- **Workflows saved with a webhook that is not an http(s) URL list again.**
  Before 0.9.0 a workflow's webhook field took any text; 0.9.0 checks it, and
  also checked it when reading a workflow back, so one such workflow (often a
  Slack URL pasted without `https://`) made the workflows list and the home
  screen fail to load. It is now shown as stored. Alerts to it are refused
  with a reason on the workflow's page, and the next save asks for a full URL.
  Applying a file or restoring a backup that carries one says which workflow
  and field to fix, in one line.

## [0.9.0] — 2026-11-23

A new interface, live updates, and workflows that start after other
workflows. One thing to check before upgrading: **if you open RunRail by a
domain name** rather than localhost or an IP address, set
`RUNRAIL_PUBLIC_URL` to that address or add the name to
`RUNRAIL_ALLOWED_HOSTS` (see Security below). Two migrations run on first
start (new tables, a nullable column and an enum value); on SQLite a restore
point is taken first.

### Changed
- **The interface is redesigned from the ground up.** A dock across the top
  replaces the sidebar. The home screen is now **Now**: a headline with the
  one thing that matters most, the timetable (the last few hours of every
  busy workflow on one clock, the next ninety minutes ahead), then three
  bands: *Needs you* (a service down, a run waiting for approval, a failing
  workflow, each with its Restart, Review or Retry), *In motion* (running
  runs against how long that workflow usually takes, the queue, what just
  finished, services) and *Over time*. Run and workflow pages state their
  verdict in a sentence, with the facts in a rail beside it. A run page is
  one panel: the pipeline lit by the run, and a console under it that opens
  on the task that matters. Every page from Settings to Environments is
  rebuilt to match. Nothing about workflows, runs or the API changes.
- **Pages update live.** The server pushes changes to the browser over a
  WebSocket instead of each page polling for them: runs, tasks, services,
  approvals, settings. Events from a separate `runrail worker` or
  `runrail scheduler` reach the browser through a small table the API reads
  (one migration; rows are kept ten minutes). If the connection drops, the
  page catches up when it is back and polls until then.

### Added
- **A run timeline for any stretch of time.** Runs has a Timeline view beside
  the list: every run over six hours, a day, three days or a week, a lane per
  workflow, stepped back and forward, with the page's filters applied and a
  link that keeps the view. The chart of the last fourteen days leads the
  page and picks a day. `GET /runs` takes `since` and `until`.
- **Run peek.** A run clicked on the timetable or in a list opens beside the
  page, with its tasks and the end of its log.
- **Run a workflow after other workflows.** Under **Starts**, a workflow can
  now run *after other workflows* instead of on a schedule (or `after:` in
  YAML, by name). It starts once every workflow it runs after has succeeded
  since it last started: after each success of a single upstream, or once all
  of several have succeeded. While a run of it is queued, further upstream
  successes add nothing, so a fast upstream never piles up runs behind a slow
  downstream. A failure starts nothing. A schedule and a chain are one or the
  other, and loops are refused when saving. Chained runs show the run that
  started them ("after ingest-sales #812"), the workflow page shows each
  upstream's last result and what runs next, and the runs list can filter on
  the new `after` trigger. One migration adds a table and a nullable column.


### Fixed
- **Picking a day in the Runs list uses your time zone.** It read the day as a
  UTC day, so anywhere else the list and the chart disagreed by the offset.
  A single day is also loaded whole instead of stopping at 500 runs.
- **Notebooks on Windows no longer run their kernel over plain-text TCP.**
  Every notebook run there printed ipykernel's "Kernel is running over TCP
  without encryption" warning, and meant it: ZeroMQ has no IPC sockets on
  Windows, so the kernel's channels were open on loopback to any local
  process. The kernel manager now gives each kernel CurveZMQ keys, which
  encrypts the channels and ends the warning. Managed environments now
  install `jupyter_client>=8.10`, the first that can do this; an environment
  built before this picks it up the next time its packages are saved. macOS
  and Linux already used IPC sockets and are unchanged.
- **Retry attempts no longer overlap on a run's timeline.** A task that failed
  in a fraction of a second and retried straight away had its attempts drawn
  on top of each other, because each bar's minimum width ran over the next
  attempt, and bars near the end of the axis were all held at the same spot.
  A lane's bars are now placed together: each keeps its true start where it
  can, is at least 10px wide, and moves only as far as it needs to so it
  neither covers its neighbour nor leaves the track. Hovering still shows
  the true times.

### Security
- **RunRail answers only to the host names it expects.** A request must name
  a loopback address, an IP address, the host in `RUNRAIL_PUBLIC_URL`, or one
  listed in the new `RUNRAIL_ALLOWED_HOSTS` (comma-separated; `*` turns the
  check off). This closes a way for a web page to reach a local RunRail
  through a DNS name pointed at 127.0.0.1. **If you open RunRail by a domain
  name, set one of those two**; any other name gets a 403 that says what to
  set.
- **Live streams check where a connection comes from.** The log and event
  WebSockets now apply the same origin check as the rest of the API.
- `docker compose` publishes port 8080 on 127.0.0.1 only. RunRail has no
  accounts, so expose it more widely only behind a proxy that handles sign-in.
- The API answers a read only to RunRail's own pages and to tools such as
  curl and the CLI, not to another website's scripts. Report links opened
  from a wiki or a chat work as before.
- RunRail's pages ask browsers not to let other sites frame them.
- Webhook URLs must be `http://` or `https://`, both when saved and when sent.
- On macOS and Linux, RunRail's log, artifact, environment and backup
  folders and its SQLite database are now readable only by the user who runs
  it.
- `runrail serve` and `runrail api` print a warning when listening on an
  address other than 127.0.0.1.

## [0.8.2] — 2026-10-20

Secrets, run forms, and a comparison with the last good run. Everything here
is opt-in, and upgrading asks nothing of you. Three migrations run on first
start (new tables and nullable columns only); on SQLite a restore point is
taken first. New dependency: `cryptography`, for encrypting secrets.

### Added
- **Variables and secrets.** Settings has a list of variables and secrets that
  every task and service gets as environment variables; an environment's or a
  service's own variables still win. A secret is stored encrypted (with a key
  in `$RUNRAIL_HOME/secrets.key`, locked to your account on Windows, or from
  `RUNRAIL_SECRETS_KEY`) and is never shown again once saved.
- **Secrets are masked everywhere RunRail writes or shows output**: task and
  service logs as they are written, the notebooks papermill writes, rendered
  reports and notebook downloads, the live notebook view, recorded commands and
  errors, log search and run exports. Logs from before a secret existed are
  masked when read.
- Backups can carry the secrets key (`--include-secrets-key`, or a checkbox on
  Settings); `runrail restore` installs it, and says which secrets will not
  open when it is missing. `runrail secrets-key` prints the current key.
- Exports and backups carry plain variables in the YAML; secrets never.
- A secret's value typed in as a run parameter is refused: parameters are
  shown and stored as typed, and secrets reach tasks as environment variables.
- **Run forms.** A workflow can list the parameters a run takes — text,
  number, date, choice or yes/no, each with a default and a line of help —
  and "Run with…" shows them as a form. Every way a run starts checks and
  fills them the same way, so a scheduled run records the defaults it used;
  date defaults can be `today` or `yesterday`. Run forms travel in YAML as
  `run_parameters`.
- **What changed since the last good run.** A failed run opens with a
  comparison against the last successful run of its workflow (any finished
  run can be compared with any earlier one): parameters, code file by file
  (the files the task uses first), package and Python versions, commands,
  new/gone/changed log lines, and notebook cells whose code or output
  changed or that failed or slowed down. Each task attempt now records the
  code it ran — its whole project, or a loose script and the files it
  imports — and its environment's packages; each file version is stored
  once and kept as long as a run that used it. Runs from before the upgrade
  are compared on what they recorded. Read-only and light: environments
  (found by `pyvenv.cfg` / `conda-meta`, whatever their name), caches and
  secret files are skipped; on a network drive only the files a task runs
  are checked; cloud placeholders are never opened. Settings → Code
  tracking turns it down to the files a task runs, or off.
- A shared (exported) failed run carries the same "what changed" section.
- Tasks get their run's parameters in the environment too: `RUNRAIL_PARAMS`
  (JSON) and `RUNRAIL_PARAM_<NAME>`, so a script run by path can read them.

### Fixed
- A retention cleanup was marked finished a moment before its record was
  saved, so Settings could briefly show a finished pass with nothing on record.
- **Advanced cron schedules read in full.** The schedule builder's preview
  understood only the shapes its dropdowns make, so lists, ranges, steps over
  ranges, names and months (`0 9,17 * * 1-5`, `*/15 9-17 * * MON-FRI`,
  `0 6 1 */3 *`) showed "Unrecognized expression" though the server took
  them. They now get a label and next-run times that match the scheduler, and
  a real mistake is named under the box ("hour: 25 is outside 0-23").
- Restoring a backup on Windows waits out a file lock that passes (an
  antivirus scan, the search indexer) and explains one that does not.

## [0.8.1] — 2026-10-18

A repair release from the third audit pass: the worker, the scheduler and its
watchdogs, and the remaining loose ends from 0.8.0. Two small migrations run
on first start (new columns and tables only); on SQLite a restore point is
taken first.

### Changed
- **`ds` is the date on the workflow's own calendar.** It was the UTC date,
  so a workflow scheduled for 18:00 in Los Angeles rendered the next day's
  date for every run, while a backfill of the same day used the day itself —
  two partitions for one day. Only workflows with a non-UTC timezone whose
  runs fire when the local and UTC dates differ are affected; UTC workflows,
  the default, see no change. The old value is available as `{{ ds_utc }}`.
  `ts` and `ts_nodash` are unchanged (UTC).
- **Shutdown lets runs finish before services stop.** Services stayed up
  only until shutdown began, so a run calling the model server it was
  written against failed in its last minutes. They now stop once the runs
  have drained, and nothing new starts meanwhile.
- A new cron expression that restricts both day-of-month and day-of-week is
  refused: cron runs on either day, RunRail ran only when both matched, so
  `0 9 1 * 1` fired once or twice a year. Schedules already saved keep
  running exactly as before.
- Settings shows what the last retention cleanup did, even after a restart.

### Fixed
- Starting a second worker (`serve` beside `runrail worker`) failed the
  first one's running runs and let the next run of the same workflow in
  beside them. Each worker now marks the runs it claims and says it is
  alive; only runs whose worker has stopped are recovered — at startup and
  every half minute, by any worker.
- A gate approved or rejected while another branch of the run was still
  executing left the run waiting forever, holding its slot and lock.
- Resuming a run right after cancelling it could run the same task twice at
  once. Resume now waits until the cancel has landed, and a cancel cuts the
  retry delay short instead of sleeping through it.
- One database error (a locked SQLite file, a PostgreSQL restart) stopped the
  worker for good while the UI kept working. It now logs the error and
  carries on; dropped connections are replaced before use.
- A cancel no longer starts the tasks still waiting for a free slot.
- Approving a gate no longer re-runs tasks that had already failed in that
  run.
- A template error in a script or notebook path fails that task instead of
  leaving it "running".
- A run cancelled mid-claim, or whose worker died after the cancel, gets a
  finish time (retention could never delete it, and it could not be resumed).
- Runs waiting on an environment build no longer hide other workflows' runs
  from the worker.
- Run parameters can no longer override `run_id`, `task_run_id` or
  `artifacts_dir`.
- A backlog that had just finished no longer raised a "missed schedule"
  alert.
- Deadline alerts are checked for every run in progress, not only a
  workflow's oldest.
- The schedule history no longer shows phantom misses on clock-change days.
- An auto-paused workflow's paused stretch in the schedule history starts at
  the pause.
- Services: when the system clock is set back, restarts and forced stops no
  longer wait for it to catch up.
- PostgreSQL: two workers could briefly both start a run of the same
  workflow past its concurrency limit.

## [0.8.0] — 2026-10-18

Settings you can change without a restart, an operator panel to go with
them, and a full audit of services. Two migrations run on first start; on
SQLite, RunRail now takes a restore point of the database before any schema
upgrade, so this is the first upgrade with one.

### Added
- **Settings that apply without a restart.** Concurrent runs, tasks per run,
  how long finished runs are kept, the default webhook, which alerts go out,
  and quiet hours, saved from the Settings page. An environment variable
  still wins: the page shows that setting locked and names the variable, so a
  deployment configured in a unit file or `.env` stays exactly that.
- **Retention you can see before it deletes.** Choosing how long to keep runs
  shows how many would be deleted and how much space that frees, before it
  can be saved. Saving starts the cleanup straight away (it used to wait for
  the six-hourly pass) and the page follows it to the end.
- **Pause everything new.** One switch on Settings stops new runs from being
  claimed and services from being started, and holds the missed-schedule and
  deadline alerts, while what is already executing finishes. Resume picks up
  where it left off.
- **Backups.** `runrail backup` (or the button on Settings) writes a zip with
  the configuration as YAML, a consistent snapshot of the SQLite database and
  a manifest. The configuration can be restored from the page while RunRail
  runs; the database is restored with `runrail restore <zip>` while it is
  stopped, keeping the database it replaces.
- **Restore points before schema upgrades** under `$RUNRAIL_HOME/backups/`
  (the newest three are kept), so going back to the previous version has
  something to return to.
- An operator view on Settings: the system's state, worker slots, services,
  the next scheduled run, the database and what the home folder holds.
- **Services show CPU and memory**: the share of the machine and the cores
  it amounts to, resident memory (Activity Monitor's figure on macOS),
  processes and threads.
- A webhook test button on the workflow form and on Settings, and a warning
  on a workflow whose alerts are not being delivered.
- Full YAML exports carry projects and environments, so an export can be
  applied to a fresh home.
- An alert for a service in a crash loop (`service_crash_loop`).

### Changed
- **Requests from other websites are refused.** RunRail has no accounts, so
  any page open in your browser could send it a request; state-changing
  requests whose `Origin` is another site now get a 403. The UI, the CLI,
  `curl` and the Vite dev proxy are unaffected.
- Deleting a service is refused while it is running; stop it first.
- A run waiting for approval is amber everywhere: the dashboard, the run page
  and the wallboard, where it also opens the run. The run timeline draws an
  approval wait apart from the run and labels the two separately.

### Fixed
- Editing any field of a service from the UI dropped a Start or Stop you had
  pressed, stopping a service you had started by hand.
- A shared service waiting for its lock and an exclusive run waiting behind
  it could wait for each other forever; whoever began waiting first now goes
  first. An always-on shared service no longer holds back every shared run.
- A restart released the service's lock for a moment, long enough for a
  queued run to take the GPU.
- A service whose environment was still being built went into a crash loop;
  it now waits for the build. Pressing Start after a crash loop gives it a
  fresh run of attempts.
- After a takeover, a service whose shell ignored the stop was taken for
  gone and started a second time beside itself.
- A deleted service's id could be reused, and the new service inherited the
  old one's process.
- A window starting inside a spring-forward gap opened an hour late.
- A full disk or a deleted log folder could make a service hang once its
  output pipe filled.
- On PostgreSQL, a service and a run could both take an exclusive resource.
- A service's CPU figure left out its child processes.

## [0.7.1] — 2026-10-17

A repair release from the second audit pass: backfills, imports, log search,
file serving, the shared export, and alerts. Nothing new to learn; several
things that were quietly wrong are now right. One small migration runs on
first start (new columns only).

### Changed
- **Run parameters override task parameters.** It was the other way round: a
  task that happened to define `ds` made every run of a 30-day backfill
  process the same day. The "Run with…" form always described its values as
  one-off overrides, and now they are. A backfill's `ts` names its date rather
  than the moment the range was queued.
- **The schedule takes its turn ahead of a queued backfill.** A month of
  backfill rows queued ahead of the 09:00 iteration used to hold it for the
  hours they took to drain — and every fire meanwhile was dropped, hours the
  schedule never produced and could not replay.
- **Alerts are decided once, where they happen.** Failure and recovery alerts,
  auto-pause and the notification panel's view of them were reconstructed from
  run ids after the fact; now each is decided and recorded at the moment it
  happens (see Fixed). One visible change: a failed run that is resumed and
  recovers shows once in the panel, as "recovered".
- A backfill covers at most 366 days per request.
- Only a run the schedule produced ends a missed-schedule alert, and not while
  the workflow is paused. Removing the schedule or the watch clears one.
- A resumed run measures its deadline from the resume, not from the day it was
  first created.

### Added
- `POST /api/workflows/{id}/notify-test` sends a test message to the
  workflow's webhook and reports what happened. Delivery failures are now
  logged and recorded on the workflow (`webhook_error`) instead of vanishing.
- The README covers services, with new screenshots and a new demo GIF, and
  the demo seeder makes a home that really runs when served.

### Fixed
- **Fixing a task and resuming the failed run never closed the failure
  alert.** Two runs finishing together could alert zero times. A run killed
  with its worker failed silently, so the next success posted a "recovered"
  nobody had seen a failure for. A workflow switched back on after an
  auto-pause was paused again by the very next failure.
- **One pathological regex in log search could stall the whole server for
  hours**: the time budget was checked only between files, lines were matched
  at full length, and Python holds the GIL while it matches. The budget is
  checked inside files, lines are matched on their first 8 KB, and total bytes
  read are capped.
- **Only log search checked that a file path from the database was inside
  RunRail's own folders.** The run page, artifact download, live log tail,
  shared export and service log opened whatever the row said. All go through
  one check now.
- **On Windows, the file browser resolved a path before checking it**, so a
  UNC path sent the user's credentials to whatever host it named — from a
  request any web page could make. Network, device and other-drive paths are
  refused before they are touched.
- **An import that failed part-way left a home with a database and no logs**,
  which the next start accepted as real and a retry refused to overwrite.
  Imports are assembled in a staging directory and moved into place only once
  complete. Imported rows kept the old home's absolute paths — unreadable once
  it was gone, and deleted *there* by the new home's retention; they are
  re-pointed, and retention never deletes outside the home's own trees. A
  database from a newer RunRail, or a stale WAL file in the destination, is
  refused. `runrail import <dir>` with `RUNRAIL_DB_URL` set no longer reports
  success for a database the app never opens.
- A backfill hid a dead schedule from the missed-run alert for as long as it
  took to drain, and starting one announced a "recovery".
- A finished task's log was read whole into memory (three copies of a
  multi-gigabyte file) and decoded in the platform's default encoding; it is
  streamed as UTF-8. The live log tail read the whole file on first connect,
  on the event loop; it starts 256 KB from the end, off the loop.
- Exports overshot the size they promised: a notebook report grows 1.7× once
  escaped, not the 2% assumed. The size is measured now. Without
  `RUNRAIL_PUBLIC_URL` the footer no longer links to a loopback address.
- A service's log tail could not reach rotated files; deleting a service
  left its logs behind.
- Webhook delivery blocked the worker thread, the gate-rejection request and
  the watchdog tick; it runs on its own thread.
- Case-insensitive log search folded ASCII only ("ärger" never matched
  "Ärger"); the search highlighter duplicated text around an empty match.
- Eight frontend packages were pinned to `"latest"`, so a fresh install on
  the day a new major shipped could break the build; they are pinned.

## [0.7.0] — 2026-10-17

Services: long-running processes RunRail keeps up — a model server like
llama.cpp or ollama, a script that syncs folders — alongside the workflows it
runs to completion. One database migration runs on first start (three new
tables; nothing existing changes).

**Upgrading:** services are supervised by `runrail serve` or `runrail worker`.
`runrail api` on its own shows them but starts and stops nothing, and the
Services page says so.

### Added
- **Services.** A command RunRail keeps running, started with RunRail, inside
  weekly windows, or on demand. Start, Stop, Restart and Resume schedule work
  at any time; a click lasts until the service's next scheduled change, and the
  card always says until when.
  - **Schedules** are any number of weekly windows in the service's own time
    zone, overnight windows included, exact across DST. The week editor shows
    them as a grid you can drag across to add a window, with rows for precise
    times and presets for the common shapes.
  - **Stopping** is polite first (SIGTERM; Ctrl+Break on Windows) and forced
    at the service's stop timeout, so a model server can finish the request
    it is serving.
  - **Restarts** back off from 1 second to 5 minutes. Five unexpected exits
    in ten minutes is a crash loop: the service is held stopped and a webhook
    notification is sent until a person acts.
  - **Shared resources.** A service can lock a named resource, in the same
    namespace as workflows. Two model servers on an exclusive `gpu` take turns
    — the next waits until the first has fully exited — a GPU workflow waits
    for a running model and the other way round, and nothing is ever
    interrupted. A service waiting for its turn stops new runs overtaking it.
  - **Live logs** per run of the service, rotated at 10 MB, and a history of
    every start: how long it ran and why it ended.
  - **One supervisor.** With `serve` and a separate `worker` both running,
    only one manages services. If RunRail dies, the next start stops whatever
    it left running (matched by process id and start time, never the id
    alone) and starts the services fresh, so there are never two copies.
  - Services are included in YAML export and apply, matched by key like
    workflows.
- **Services on the dashboard and the wallboard.** The dashboard counts them
  in its status line and lists them in a panel, any that need a person first,
  each with a one-click Start/Stop. The wallboard has a Services section with
  live uptime, countdowns to the next start, and a handover line per shared
  resource — `gpu: llama-day → llama-night at 22:00`.

### Changed
- The dashboard's headline says what needs a person — a service down, a run
  waiting for approval, failures today — and only "Everything on track." when
  nothing does. It used to say that regardless.
- "Live now" is "Live runs", on the dashboard and the Runs page: a running
  service is live too.
- The wallboard is split into Services and Workflows sections with headings.
- An environment a running service uses counts as in use: rebuilding or
  deleting it waits for the service to stop.
- New dependency: `psutil`.

## [0.6.0] — 2026-10-17

Cancel now stops the work, Windows is tested on every change, and an audit of
environments, retention and the scheduler fixed defects that cost data or ran
things twice. Two database migrations run on first start.

**Upgrading:** managed environments built by 0.5.1 or earlier are rebuilt
automatically on first start, because every command-line tool inside them is
broken (see Fixed). The rebuild waits for runs using the environment and needs
network access to reinstall packages; if it fails, the environment is marked
degraded, keeps working exactly as before, and the next start tries again.

### Added
- **Notebook reports stay out of the way, and running notebooks are live.**
  Reports are collapsed rows instead of rendering inline, with a pill per
  attempt. A notebook task that is executing shows its progress — cells done,
  the cell running, its latest output — refreshed every few seconds.
- **One card per task on the run page.** A retried task was listed once per
  attempt under the same name; it is one card with an attempt switcher now, and
  every report surface (run page, `?task=`, the shared export) defaults to the
  final attempt instead of the first. Each attempt has its own `?task_run=` link.
- **Windows is tested on every change**, as is real notebook execution on Linux
  and Windows, and the main flows run in a browser against the real server.
- **YAML apply survives renames.** Exports carry a stable `key` per workflow
  and apply matches it before the name, so re-applying a file after renaming a
  workflow in the UI updates that workflow instead of creating a duplicate that
  fires alongside it. The file is the source of truth: the workflow takes the
  file's name back. Files without a key still match by name.

### Changed
- **A run uses the task definitions it started with.** Edits made while a run
  is executing apply from the next run, and deleting a task whose workflow is
  executing is refused (409).
- **Disabling, auto-pausing or a pause-runs snooze also drops the scheduled
  iteration already queued**, which used to run anyway — including one more run
  of a pipeline that had just been auto-paused for failing. Manual runs,
  retries and resumes still go ahead.
- **Retention goes by when a run finished, not when it was created**, and
  always keeps each workflow's newest successful run. `RUNRAIL_RETENTION_DAYS`
  refuses negative values.
- Deleting an environment that a running task is using is refused (409).
- The home page's workflow list is ordered by recent activity, filterable and
  scrollable, and the run timeline keeps retries and failures legible.

### Fixed
- **Cancelling a run left its task running.** Cancel only relabelled the run;
  the process carried on, possibly for hours, and then retried. The running
  task's whole process tree is killed within about a second now, and a
  cancelled attempt is never retried. Deleting a workflow mid-run stops its task
  the same way.
- **Every command-line tool in a managed environment was broken.** Builds were
  made in a staging directory and renamed into place, and pip writes the
  interpreter's absolute path into each script it installs — so `pytest`,
  `dbt`, `papermill` and any CLI a shell task called failed with "bad
  interpreter". Each build now goes into a directory it never leaves.
- **A rebuild requested during a run failed the rest of that run**, and one run
  waiting on a build held up every other workflow behind it. A build
  interrupted by a restart no longer locks the environment for 30 minutes.
- **Retention could delete runs that had just finished** — a month-old run
  resumed and completed today — and its pass deleted all files before one final
  commit, holding SQLite's write lock throughout and orphaning any file it could
  not delete. Rows now go first in small batches, files after, and orphaned
  directories are swept.
- **A daily job at a time the autumn clock change repeats ran twice.** It runs
  once, at the earlier instant, as the schedule preview always said; hourly
  jobs still run in both hours.
- **An edited schedule could fire on the old and the new time**, during the 30
  seconds before the scheduler picked the edit up.
- **Timeouts and cancels could leave child processes running** when the shell
  exited first, and a force quit (a second Ctrl+C) left every task running.
  SQL tasks now honour their timeout and Cancel too.
- **SQLite reused the ids of deleted runs**, so an old link to a run or its
  report could open a different one. Ids are never handed out twice now.
- YAML apply accepted workflow settings the API refuses, such as
  `max_concurrent_runs: 0` or an unknown time zone.
- The settings page scrolled sideways on phones, and pages overflowed between
  roughly 1100 and 1350px wide.
- Windows: `tzdata` is a declared dependency, since Windows has no time zone
  database of its own.

## [0.5.1] — 2026-09-01

A repair release. Almost everything here is a defect in 0.5.0, and two of them
are serious enough to be the reason to upgrade: deleting an environment made
every workflow that used it permanently unrunnable, and editing a task in the
UI silently removed its approval gate.

### Changed
- **Days are now the viewer's calendar days, not UTC.** A run at 9pm in Toronto
  is 1am UTC the next day, so the activity heatmap filed it under tomorrow —
  and every count on that heatmap was drawn on a boundary nobody outside UTC
  recognises. The heatmap, the missed-run marks drawn on it and the run list a
  square opens all bucket by the browser's zone now, exactly and including DST.
  **Existing daily counts will shift on upgrade** if you are not in UTC; they
  are moving to the days you would have said they happened. The API keeps its
  old behaviour when the new `tz` parameter is omitted.

### Fixed
- **Deleting an environment made every workflow that used it unrunnable, and
  deleting a project silently moved where tasks executed.** `workflows.project_id`
  and `workflows.default_environment_id` never had foreign keys: the migration
  that added the columns used a bare `add_column`, so the `ON DELETE SET NULL`
  the model declares existed only in Python, on SQLite and PostgreSQL alike. A
  deleted environment left the workflow pointing at a dead id, and `/run`,
  `/backfill` and `/resume` all answered 404 "Environment not found" while the
  scheduler and worker — which never re-validate — carried on enqueueing and
  executing it. A deleted project was quieter and worse: tasks stopped resolving
  against the project root and started running in whatever directory RunRail
  was launched from, so every relative path read and wrote the wrong tree. This
  release adds the constraints and clears ids that are already dangling, which
  rebuilds the `workflows` table on SQLite.
- **Editing a task in the UI removed its approval gate, without saying so.**
  Every update endpoint wrote pydantic's defaults for fields the client left
  out, so a form that did not know about a field reset it — and the task modal
  did not know about approval. Changing a retry count on a gated task turned a
  task that waits for a person into one that runs unattended. An omitted field
  is now left alone; only an explicit value changes anything.
- **Deleting a task a run was parked on wedged that run forever.** The gate row
  cascaded away with the task while the run stayed `waiting_approval` — a state
  whose only exits were approve and reject, both now impossible — holding its
  concurrency slot and its resource lock. The held slot then made every later
  scheduled fire coalesce into nothing, so the workflow's schedule died
  silently and the watchdog stayed quiet because a parked run reads as
  in-flight. Deleting the task now releases the run first.
- A queued backfill suppressed the workflow's schedule entirely until it
  drained: coalescing counted every queued run, so scheduled fires were dropped
  rather than deferred, with no alert and no record. Backfilling a month of an
  hourly workflow lost every hourly fire in the meantime.
- `/retry` skipped the runnable check that `/run` and `/resume` both apply, so
  retrying a workflow whose tasks or environment had since gone produced a run
  that failed with no task rows — and that phantom failure counted toward
  auto-pause, disabling the schedule off one click.
- Opening the notification panel put the API into an unthrottled request loop,
  measured at roughly nineteen requests a second for as long as it stayed open,
  each one five database scans. The panel stamps itself read with the feed's
  own timestamp, which is different in every response, and that stamp triggered
  a reload.
- A notebook report grew a few pixels at a time, forever, after it had finished
  rendering. The frame asked the document for its height, and a document inside
  a frame reports at least the frame's own height — so past a certain point it
  was measuring the frame, which the parent then grew.
- Sharing a run showed "Building the file" for a fixed eight seconds however
  long the export took, which is normally about seven milliseconds. The
  transfer is tracked properly now, with a real percentage.
- An approval gate drew at the very start of its task's lane on the run
  timeline, because a gate row has no start time. It now spans from parked to
  decided, which fills the gap where the waiting actually happened.
- Switching a task's type left the previous file path behind.
- A resource lock could be silently cleared by an unrelated workflow update,
  and a lock mode could survive without a resource to apply to.
- Skips, cancellations and executor failures in a resumed run were filed under
  the original attempt rather than the segment that produced them.
- A run cancelled while a task was executing could keep that task row `running`
  forever if the worker was killed before it could settle it.
- Log tabs fetched the same log twice per click with no guard against a slow
  response overwriting a newer one, and following a running task's output
  stopped permanently after any burst longer than about six lines.
- The dashboard scrolled sideways between 1101px and roughly 1350px, and the
  metric cards were clipped at the right edge from 1101px up. Both were a `1fr`
  grid track refusing to shrink below its content.
- The activity heatmap keyed its own cells by UTC date while drawing them on
  local-midnight boundaries, and stepped the grid by a fixed 24 hours — which
  drifts at every DST change and, on a 25-hour day, repeats one date and skips
  another.
- Metric counters jumped back to their starting value when they changed twice
  inside one animation, and the notification bell's arrival nudge played once
  per session and then never again.
- `runrail` reported the version recorded when it was installed rather than the
  version it is, so a source checkout stamped a stale number into every
  exported run and into the OpenAPI schema. Exports were saying 0.1.0.
- The screenshots and demo in this README did not render on PyPI, which has no
  repository context for a relative path.

### Added
- Approval gates can be created and edited from the UI. The gate columns, the
  worker parking on them and the approve/reject card all shipped in 0.5.0, but
  no control anywhere in the app could switch one on — every gate that existed
  was made through the YAML file or the API. There is now a "Wait for approval"
  toggle with its prompt on both the create-task and edit-task forms, and a
  test that fails if any other configurable field ever becomes unreachable the
  same way.
- Clicking a day on the activity heatmap opens that day's runs. `GET /api/runs`
  takes a `day` filter, and `/stats/daily`, `/schedule-gaps` and `/runs` all
  take an optional `tz`.
- The timeline shows how long a run waited for approval, rather than leaving a
  gap.
- RunRail has a logo. It appears in the sidebar, on the wallboard, as the
  browser tab icon — there was none before — and on shared run exports.

## [0.5.0] — 2026-08-31

### Added
- **Missed runs are visible history, not just an alert.** A schedule that came due while RunRail was stopped, restarting, or the machine was asleep now shows up on the workflow page and in the activity heatmap alongside successes and failures. Gaps are computed from the cron on read rather than written as placeholder rows, so they can never corrupt success rates or averages and they recalculate themselves when a schedule changes. Fires the scheduler deliberately skipped (a run was already queued) and fires during a pause or snooze are shown as their own states — calling those failures would be a lie, and would paint most of a frequent workflow's history red.
- **A notification centre.** A bell in the topbar with an unread count, opening a panel of recent events — failed, recovered, waiting for approval, auto-paused, SLA breached, schedule missed — each clicking through to the run it concerns. Until now the app only had transient toasts: miss one and it was gone. The feed is derived from existing data (no event table to grow or prune) and unread state lives in the browser, since there is exactly one user.
- **Resource locks between workflows.** A workflow can name a resource — a database, a licence, a mounted share — and declare whether it needs it *alone* or can *share* it. A heavy monthly validation marked exclusive runs by itself while everything else on that resource queues and waits; shared workflows overlap each other freely. A queued exclusive run also bars new shared runs from starting, or a steady drip of hourly jobs would mean the monthly job never got its turn. Enforced in the same atomic claim that already enforces per-workflow concurrency, so two workers racing cannot both acquire.
- Resource locks are released automatically after a crash: a run left mid-flight by a killed server or a machine restart is recovered as failed on the next start, which frees both its concurrency slot and its lock. A run parked on an approval gate deliberately survives a restart instead — nobody has decided yet — and keeps its lock until it is approved, rejected or cancelled. Both behaviours are now covered by tests, so the interaction cannot regress silently.
- A queued run now explains **why** it is waiting — at its workflow's concurrency limit, behind a resource lock, or behind the exclusive barrier — naming and linking the run that is blocking it.

- **Resume from the failed task.** A failed run picks up in place — same run id, same `ds`, same artifacts folder — re-executing only what did not succeed plus everything downstream. A dialog shows the plan first: which tasks are reused, how much time that saves, and why each remaining task will run again.
- **Manual approval gates.** Any task can require a human before it runs. The run parks, releases its worker thread (so a gate left open overnight cannot starve the pool) and waits; the run page shows the author's prompt, the exact command about to run, and what already succeeded, with approve and reject. A waiting run is surfaced on the dashboard, and cancelling one is allowed — approve and reject are otherwise its only exits.
- **Snooze a workflow** until a chosen time, optionally pausing its scheduled runs too. It expires by the clock, so there is nothing to re-enable and nothing to forget.
- **Missed-run alerts (a dead man's switch)** — opt-in per workflow, alerting when a schedule goes silent because the scheduler stopped, the host slept, or someone paused it and forgot. Expected fire times come from the scheduler's own trigger, so the watchdog can never disagree with it about a DST boundary.
- **"Must finish by" SLAs** — alert while a run is still going once it passes its deadline, measured from creation so queue wait counts.
- **Notebook reports.** Executed notebooks render as HTML inline on the run page — charts, tables and markdown — cached on first view, with the original `.ipynb` a click away. Requires the `notebook` extra; without it the UI says so instead of failing.
- **A stable `/latest` report URL** per workflow, resolving to the newest successful run that produced a report, and saying how stale it is rather than quietly showing month-old numbers.
- **Share a run** as one self-contained HTML file — status, timeline, logs and the embedded report — that opens from an email with no RunRail and no login.
- **Log search across runs**, answering "when did this error first appear?" without opening runs one at a time. Every scan is bounded, and the result says which bound stopped it: a partial window is never presented as a full history.
- **Run notes** — annotate a run ("bad upstream file, ignore") so the reason a failure was dismissed outlives the person who dismissed it. Annotated runs are flagged in run tables.
- **Per-task duration trends** with a sparkline and a "slower than usual" flag, computed from a median and a robust spread so one pathological run cannot poison the baseline, and never flagged without enough history.

- Frontend tests (Vitest): 143 covering the timezone-aware cron engine, the schedule builder's round-trip, formatting helpers, and the lock/gap/trend logic. The cron tests assert against fire times generated by the backend's own scheduler, so a divergence between what the UI promises and what actually runs fails the build.
- Backend cross-feature tests: resume, approval gates, resource locks, crash recovery, concurrency and the watchdogs are now tested in combination rather than only in isolation — which is how five of the defects under Fixed were found.
- `scripts/seed_demo.py` fills a database with a realistic large history for demos and performance work. Failures arrive as day-clustered incidents rather than a uniform sprinkle, and the live tail starts at believable progress, so the heatmap and wallboard read like a real install.

### Changed
- The README opens with the live demo and a sixty-second quick start, both re-captured from the seeded demo home at retina resolution. The wallboard GIF films real runs: two workflows complete on camera, one crosses its median and turns amber, and an approval gate sits parked.
- README rewritten against what the code actually does. It had drifted badly: the roadmap still promised authentication and API tokens, which have since been deliberately ruled out; "that's the whole setup" skipped the interactive import prompt the first `runrail serve` actually shows; the notebook extra was described backwards (it renders reports, it does not run notebooks); and none of the last fourteen features were mentioned. Adds screenshots, three required config variables that were documented nowhere, and honest notes on what the tool does not do.
- `__version__` now reads from package metadata instead of being hand-maintained. Three copies had drifted to 0.1.0, 0.3.1 and 0.4.0, and the stalest of them was stamped into every exported run file.

- Five indexes added after measuring against a seeded database of ~35k runs: the dashboard summary went 32ms → 3ms, a filtered run list 14ms → 3ms, deleting a task 58ms → 3ms, and retention cleanup of 500 runs 98ms → effectively free. Two of them replace narrower single-column indexes, so writes pay for one extra entry, not three.
- CI now runs the suite against PostgreSQL as well as SQLite, and runs the new frontend test suite.

- Notes and approval decisions no longer ask who you are. RunRail is a single-user tool on your own machine, so a name field — and the disclaimer explaining that the name is unverified — added ceremony without adding meaning. The content stays: a note still has a body, and an approval still records why it was made and when.

### Fixed
- A fresh PostgreSQL database failed during its very first migration: a legacy-environment cleanup compared the native `environmenttype` enum column against a varchar bind, an operator PostgreSQL refuses at parse time. SQLite spells enums as text and never noticed; the comparison now goes through a text cast on both backends. Caught by the new PostgreSQL CI job on its first ever run.
- **Weekly schedules fired one day late.** APScheduler numbers days of the week `0=Mon`, while standard cron — and RunRail's own UI — numbers them `0=Sun`, and nothing translated between the two. Every weekly workflow ran a day after the day it was configured for: picking "Sunday" in the schedule builder ran it on Monday. A day-of-week field of `7` (valid crontab for Sunday) made the scheduler reject the expression outright, so those workflows never ran at all and said nothing. All three places that build a trigger now go through one helper that translates the field, and the frontend's occurrence engine is pinned against fire times generated by the real scheduler so the two can never drift apart again. **On upgrade, existing weekly workflows move to the day they always claimed** — if you built something downstream around the day it actually ran, check it.
- An invalid cron was accepted, previewed confidently, and then never ran: `60 9 * * *` was labelled "daily at 10:00" while the scheduler silently skipped it forever. Expressions are now validated where they are saved — through the API and through `runrail apply` — and rejected with a message naming the offending field.
- A run parked on an approval gate past its deadline raised no SLA alert, while the run queued behind it — which had never started — was reported instead. The run blocked on a human is now the one named, and only the oldest in-flight run of a workflow can breach, so the two cannot both alert.
- Approving a gate briefly released the workflow's resource lock, in the window between the click and the worker picking the run back up; a queued exclusive run could take the resource while the approved run's half-finished state waited. Occupancy is now derived from whether a run has started rather than from its status, so a run mid-flight holds its lock continuously.
- A gate left open by a crash or a cancellation could wedge a resumed run permanently — it held its concurrency slot and its resource lock with no way out but approving a phantom gate from a dead attempt. Gate rows are now settled whenever a run reaches a terminal state, by every path that can end one, and the open-gate count is scoped to the current attempt.
- Shutting down `runrail serve` while a run was in flight crashed the summary on PostgreSQL (naive and aware timestamps subtracted), and PostgreSQL connections now pin their session to UTC so day-bucketed stats and the activity heatmap cannot shift with the server's timezone. The README's PostgreSQL connection URL was also wrong: RunRail ships psycopg 3, so the URL needs the `+psycopg` driver.

- Progress-bar comets animate correctly in Chromium-based browsers (Edge, Chrome), where they could appear to shift without animating. Two independent causes, both fixed:
  - **Blanked frames.** Resizing a canvas clears it, and per the HTML spec ResizeObserver callbacks run *after* `requestAnimationFrame` but *before* paint — so on a bar whose width animates every frame (wallboard fills, growing Gantt bars) the observer wiped the frame that had just been drawn, before it was ever shown. Measured at 86% blank frames in Chromium; every resize now repaints immediately, measured at 0%.
  - **Reduced motion drew moving particles.** With the OS motion preference on — which on Windows is the general Settings → Accessibility → Visual effects → "Animation effects" toggle, not a motion-specific one — the engine parks on a static frame. But embers are stored as a fraction of the bar's width, so re-laying that frozen field on a widening bar slid and stretched the whole cloud: maximum apparent movement in the mode that asks for none. The static frame is now anchored to the frontier in absolute pixels, and the engine reacts to the preference being toggled instead of requiring a reload.
- Notebook kernels no longer warn "running over TCP without encryption": the worker launches papermill through a small shim that puts the Jupyter kernel on IPC transport (Unix domain sockets, protected by file permissions) instead of loopback TCP. Besides silencing ipykernel's warning, this closes the kernel's TCP ports entirely on shared machines. Windows keeps TCP-on-loopback (ZeroMQ has no ipc:// there).


## [0.4.0] — 2026-08-04

### Changed
- The built frontend bundle (`src/runrail/web/static/`) is no longer committed to git — the repo is source-only. Release builds are unaffected: CI rebuilds the UI before packaging and the wheel still ships it via hatch's `artifacts` config. Running from a raw clone now requires `cd frontend && npm run build` once (the API responds with exactly that hint if the bundle is missing).
- Typography is now bundled and identical on every OS: Inter Variable for the UI and JetBrains Mono Variable for code surfaces (run ids, commands, the log viewer) ship with the app as subsetted woff2. Previously Windows fell back to Segoe UI — and to Courier New in several mono spots — which read noticeably cheaper than the macOS rendering.
- Windows/Edge polish: native `<select>` controls are de-natived (custom chevron, no system chrome), the modal close button uses a real icon instead of a text glyph, text selection is theme-tinted instead of OS blue, and the shared inner-highlight shadow no longer uses a half-pixel inset (which rendered patchy at 100% DPI).

### Added
- Timezone-aware schedules: each workflow's cron now evaluates in its own IANA timezone (`schedule_timezone`; unset keeps the old UTC behavior, so nothing changes on upgrade). DST follows APScheduler semantics — a time skipped by spring-forward doesn't fire, a repeated fall-back time fires once. The timezone round-trips through `runrail export`/`apply`, and the API rejects unknown zone names.
- Schedule builder: workflow modals replace the raw cron field with dropdowns — every few minutes, hourly, daily, weekly (day chips), or monthly — plus a timezone picker defaulting to your browser's zone and a live preview of the next two runs. Raw cron remains available as the "Advanced" mode, and existing expressions parse back into the dropdowns when they can. Schedule labels across the app (workflow cards, upcoming lists, wallboard) now render in the workflow's zone, tagged with the offset (e.g. "daily at 09:00 GMT+4") when it differs from yours.
- Motion pass in the comet's design language, all compositor-friendly and reduced-motion-aware: a sliding sidebar active indicator, boot choreography (logo rails light up, nav rises in), staggered entrances for tables, panels, list rows, and command-palette items, a topological left-to-right reveal for dependency graphs, Gantt bars that sweep open, an activity-heatmap column wave, status chips that "land" on state change, modal exit choreography (dismissals animate out instead of blinking), workflow-card-to-detail title morphs via view transitions, arrival glows on newly live runs, and a one-shot specular sweep on primary buttons.

### Fixed
- Microsoft Teams notifications work with Power Automate workflow webhooks — the current Microsoft-recommended path after the Office 365 connector retirement. RunRail now detects Teams-shaped URLs (`*.logic.azure.com`, `*.powerplatform.com`, legacy `*.webhook.office.com`) and posts the `type: message` / Adaptive Card `attachments` envelope the standard "when a webhook request is received" flow template requires; the previous flat `text` payload rendered nothing through that template. Slack and custom receivers keep the existing flat payload.
- Long task and workflow names no longer truncate or overflow across the UI — 23 surfaces audited and fixed, including Gantt lane labels (previously cut at ~13 characters; the name column now sizes to the longest name up to 240px via grid subgrid), dependency-graph nodes (previously hard-cut at 18 characters with no tooltip; nodes now size to their names with glyph-aware measurement and carry native SVG tooltips), dashboard sparkline rows, wallboard tiles and tickers, run tables, task cards, summary strips, modal form selects, and the command palette. Everywhere a name can still ellipsize at extreme lengths, a hover tooltip carries the full name.
- The status chip in run/workflow summary strips rendered with dim gray uppercase text: the strip's label selector (`.summary-strip > div > span`) also matched the `StatusBadge` span and clobbered its ink. Now scoped to `:first-child`.
- Contrast pass on muted text: `--text-3` was ~2.8:1 in dark (`#475569`) and ~2.2:1 in light (`#94a3b8`) — both now `#64748b`, lifting every label, table header, timestamp, and metadata line past ~4:1. Dark-theme card borders brightened (0.07→0.095, strong 0.11→0.15), summary-strip labels bumped to weight 600, and the log viewer's placeholder/loading text raised from 25–30% to 45% alpha.
- Running progress bars redesigned again, this time as a real particle comet: a shared canvas engine (`frontend/src/comet.ts`) streams fine embers into a bright pulsing core at the progress frontier, with sparks shedding off the head. One rAF loop drives every bar (wallboard fills, running Gantt bars, and the indeterminate `LoadingBar` for env builds and queued runs); glow sprites are pre-rendered, canvases are DPR-aware (capped at 2×), and the loop parks when the tab is hidden or no bars are mounted. The `--over-ratio` overrun contract is unchanged — embers amberize ahead of the head as a run passes its median duration — and reduced-motion renders a single static frame.
- Finished Gantt bars joined the same design language as a comet at rest: instead of flat green/red fills, a one-time static render draws an evenly spaced dot rail ending in a solid cooled endcap orb, tinted by outcome (success green, failure red). Stillness is deliberate — uniform spacing and a flat tint read as "landed", in contrast to the live comet's chaotic embers. Finished bars cost nothing per frame; they repaint only on resize or theme change.

## [0.3.1] — 2026-07-15

### Packaging
- Available on PyPI — `pipx install runrail`. The wheel bundles the prebuilt web UI, so no Node is needed at runtime, and `pyproject.toml` now carries full metadata (description, Rutr Labs authors, keywords, trove classifiers, and project URLs).
- Releases publish to PyPI via Trusted Publishing (OIDC) from CI when a release is published; a manual dispatch can dry-run to TestPyPI.
- Data now lives in a stable per-user application-data directory by default — `~/Library/Application Support/RunRail` (macOS), `~/.local/share/RunRail` (Linux, honouring `$XDG_DATA_HOME`), `%LOCALAPPDATA%\RunRail` (Windows) — instead of `./.runrail` in the current directory. Override with `RUNRAIL_HOME` (e.g. `RUNRAIL_HOME=./.runrail`). `runrail serve` creates the directory and database on first run, so a fresh install needs only `pipx install runrail && runrail serve`.

### Added
- Aggregated stats endpoints: `GET /api/stats/summary` computes the dashboard and run-history metrics (live counts, 24-hour totals, 7-day success rate, average duration) in SQL, so the numbers stay accurate no matter how much history the browser has loaded.
- Activity heatmap range selector: 4, 8, or 16 weeks or 6 months on the dashboard and workflow pages, remembered across sessions. The grid runs Monday through Sunday with every weekday labelled.
- Task timeouts can be entered in seconds, minutes, hours, or days; values are stored as seconds and shown in the friendliest unit.
- First-run import: when `runrail serve` targets a brand-new home from an interactive terminal, it offers to bring over an existing setup — either a previous RunRail data directory (database, logs, artifacts, and environments are copied after an integrity check, then upgraded by the normal startup migrations) or a workflows YAML from `runrail export`. Also available any time as `runrail import <path>`; it never overwrites an existing database.

### Changed
- Running progress bars redesigned as a comet: the fill grows with progress behind a bright twinkling head and leaves a dimmer, still-lit dot trail. Past the median duration the trail gradually shifts toward amber — fully amber at 135% — while the head holds its color until it catches up. One reusable treatment covers the wallboard, the run timeline, and indeterminate loaders.
- The run timeline renders while a run is executing; running bars grow against the wall clock instead of the timeline appearing only after the run finishes.
- Wallboard tiles are larger and clickable — each tile links to its workflow page.
- Scheduled runs no longer record a `ds` parameter they never used; `{{ ds }}` still renders (defaulting to the run date) and backfills still set it explicitly.
- Legibility pass: status chips use full-strength status colors, project cards match the workflow-card layout, and dependency-graph nodes got larger type.

### Docs
- Clarified the concurrency model to remove a wording contradiction: different workflows and independent tasks run concurrently on one machine, runs of the same workflow serialize by `max_concurrent_runs`, and distributed/remote workers are not supported yet.

## [0.3.0] — 2026-07-09

### Added
- Live dependency graph: workflow pages render the task DAG, and run pages overlay live statuses — nodes highlight while running, edges trace as branches execute.
- Gantt timeline v2: one lane per task with retry attempts as separate bars, a time axis, and detailed hover tooltips; parallel execution is visible at a glance, and running bars grow live against the wall clock.
- ANSI color rendering in the log viewer (16-color, 256-color, and truecolor), plus in-log search with match navigation and tail-follow.
- Daily activity heatmap on the dashboard and per workflow, backed by a new `GET /api/stats/daily` aggregation endpoint.
- Wallboard: a full-screen, auto-refreshing status view at `/wallboard` for a team TV — health verdict, live-run cards with ETA, urgency-sorted tiles, failure streaks, overdue-schedule detection, and a failures strip.
- Sparkle-fill progress indicator: running progress bars render as a dot-matrix that fills left-to-right with a scattered sparkle as a run advances toward its median duration; reused as a shared `LoadingBar` for environment builds and queued runs.
- Graceful shutdown: `runrail serve` reports which runs are still executing (with a median-based ETA) on the first Ctrl+C and force-quits on the second; interrupted runs are recovered as failed on the next start so a killed worker never leaves a phantom run holding a concurrency slot.

### Changed
- Dashboard reorganized: the activity heatmap moved into the hero beside the headline, removing a large half-empty panel.
- Run and dashboard views refresh reliably while live — a polling regression (the interval was torn down every render) is fixed, so the Gantt and statuses update without a manual reload.

### Fixed
- Removed a heavy visual-effects pass (film grain, cursor-tracked specular wash, and a modal depth-of-field blur) that desaturated content and hurt readability; surfaces are flat and legible again in both themes.
- WebSocket log streams close promptly instead of hanging graceful shutdown, and no longer emit `CancelledError` tracebacks on exit.

## [0.2.0] — 2026-07-08

### Added
- Failure notifications: per-workflow or global webhook (`RUNRAIL_NOTIFY_WEBHOOK_URL`), posting on the first failure after a success and again on recovery. Slack and Teams incoming webhooks work without configuration.
- Auto-pause: workflows can disable themselves after N consecutive failures, with a webhook notice.
- Run retry: `POST /api/runs/{id}/retry` and a Retry button on the run page re-queue any finished run with identical parameters.
- Workflows as code: `runrail export` and `runrail apply` round-trip workflow and task definitions through YAML, referencing projects and environments by name for portability across machines.
- GitHub Actions CI: lint and tests on Python 3.11/3.12 plus a frontend typecheck and build.
- Live log tailing follows output as it streams, with a terminal-style caret while a task is running.

### Fixed
- Windows: managed environment builds no longer fail with `WinError 5` when OneDrive or antivirus briefly locks the build directory; directory promotion now retries and falls back to copy.
- Hourly cron schedules (`30 * * * *`) were displayed as daily; schedule previews and the Upcoming list now interpret them correctly.
- Schedule labels now render in the viewer's local timezone, matching the timestamps shown beside them.
- Dark mode: native dropdown options and the date-picker icon are now legible on all platforms.
- Reduced-motion environments (including Windows with animation effects off) keep functional indicators: running spinners continue, entrances fall back to fades instead of disappearing.

## [0.1.0] — 2026-07-06

Initial public release: projects, managed Python environments, workflows with dependency-ordered tasks (shell, Python, notebook, SQL), cron scheduling with coalescing, parallel task execution, backfills, retries, live logs, artifacts with retention cleanup, and the bundled web UI.

[0.3.1]: https://github.com/rutr-labs/runrail/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/rutr-labs/runrail/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/rutr-labs/runrail/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/rutr-labs/runrail/releases/tag/v0.1.0
