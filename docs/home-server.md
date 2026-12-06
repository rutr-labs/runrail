# RunRail on a home server

If you have a machine at home that stays on, RunRail is a nice home for the scripts you already have. It might be a Raspberry Pi, a NAS or a mini PC, or a workstation with a GPU that you use for local models. The nightly backup, the market-data pull after the close, the model server that should stay up: you get schedules, retries, logs and a history for all of them, so you can see that last night's job ran, or why it didn't.

It runs on that one machine, works without an internet connection, and sends nothing anywhere.

This page uses Docker Compose. Without Docker, `pipx install runrail` and `runrail serve` do the same job on anything with Python 3.11 or newer.

The examples use `10.0.0.12` as the server's address. Use your own.

## Start it

Make a folder for it, put the compose file in it, and start it:

```bash
mkdir runrail && cd runrail
curl -fsSLO https://raw.githubusercontent.com/rutr-labs/runrail/main/docker-compose.yml
docker compose up -d
```

That pulls the published image, which runs on Intel and AMD machines and on ARM ones such as a Raspberry Pi. Everything RunRail keeps goes into one Docker volume, with the database as a single SQLite file inside it.

To build the image yourself instead, clone the repository and run `docker compose up --build -d` in it.

## Sign in

There are no passwords. Ask RunRail for your sign-in link:

```bash
docker compose exec runrail runrail token
```

Open it and your browser stays signed in.

## Open it from your phone and other devices

Out of the box it only answers on the server itself. To reach it from the rest of your home network, change two lines in the compose file:

```yaml
    ports: ["8080:8080"]
    environment:
      RUNRAIL_HOME: /data
      RUNRAIL_PUBLIC_URL: http://10.0.0.12:8080
```

Then `docker compose up -d`, and ask for the sign-in link again so it has the new address. If you use a name such as `runrail.home.arpa`, put that in `RUNRAIL_PUBLIC_URL`.

RunRail will mention that it is being served over plain HTTP. On your own home network that is usually fine. If you would like HTTPS, the [Signing in](../README.md#signing-in) section of the README shows how.

To use it away from home, connect to your home network with a VPN and open the same address. That is simpler and safer than opening a port on your router.

## Your scripts

The compose file mounts the folder it is in at `/workspace`. To use a scripts folder from somewhere else on the server, add it under `volumes`:

```yaml
    volumes:
      - runrail-data:/data
      - .:/workspace
      - /srv/scripts:/scripts
```

Then make a project in RunRail that points at `/scripts`.

Since RunRail runs in a container, your scripts do too. They can use the shell and Python that come with the image, plus any packages you add through an environment in RunRail, and they can see the folders you mount. If a script needs a program that only exists on the host, running RunRail with `pipx` on the host is the easier route.

One detail: in the container, scripts get the variables and secrets you set in RunRail, not the ones you passed to the container. If a script needs one of those, name it in `RUNRAIL_TASK_ENV_PASS_THROUGH`.

## A few things to run

Each example can be built in the UI, or saved as `home.yml` in the repository folder and applied:

```bash
docker compose exec -T runrail runrail apply /workspace/home.yml
```

**A nightly backup.**

```yaml
workflows:
  - name: nightly-backup
    schedule_cron: "30 2 * * *"
    tasks:
      - name: copy-photos
        task_type: shell
        command: sh /scripts/backup_photos.sh
        retries: 2
        retry_delay_seconds: 300
```

**Market data after the close.** Three steps that run in order on weekdays, on New York time. `{{ ds }}` is the run's date, so each script knows which day it is working on.

```yaml
workflows:
  - name: after-the-close
    schedule_cron: "30 16 * * 1-5"
    schedule_timezone: America/New_York
    tasks:
      - name: sync-orderflow
        task_type: shell
        command: python3 /scripts/sync_orderflow.py --date {{ ds }}
        retries: 3
        retry_delay_seconds: 120
      - name: build-bars
        task_type: shell
        command: python3 /scripts/build_bars.py --date {{ ds }}
        depends_on: [sync-orderflow]
      - name: daily-report
        task_type: shell
        command: python3 /scripts/daily_report.py --date {{ ds }}
        depends_on: [build-bars]
```

If the data source is down, the sync retries and the later steps wait for it. If you miss a few days, a backfill runs the same workflow once for each date in a range. And a step that should wait for you can be marked as needing approval, so the run pauses there until you press Approve.

RunRail starts things on the minute, which suits end-of-day and intraday batch work. It is not built for anything where milliseconds matter.

**A recorder that runs during market hours, and a local model that shares the GPU.** Services are commands RunRail keeps running. Each one can have weekly windows, and RunRail starts and stops it on that clock.

```yaml
services:
  - name: tick-recorder
    command: python3 /scripts/record_ticks.py
    start_mode: schedule
    timezone: America/New_York
    windows:
      - {days: [mon, tue, wed, thu, fri], start: "09:25", end: "16:05"}

  - name: local-model
    command: llama-server -m /models/qwen2.5-7b-q5.gguf --port 8081
    start_mode: schedule
    windows:
      - {days: [mon, tue, wed, thu, fri, sat, sun], start: "08:00", end: "23:00"}
    lock_resource: gpu
```

Give a workflow the same `lock_resource: gpu` and it waits for the model's window to close before it starts, so a nightly training or embedding job and the model server take turns on the card without you juggling them. For GPU work, run RunRail on the host with `pipx` and not in this container: the compose file here does not pass a GPU through.

## A screen on the wall

Under **Settings → Access**, make a token with Read access and call it something like `game room display`. On the display, sign in with that token and open `/wallboard`. It shows what is running and what ran recently, and it can't change anything.

If you want to approve or restart things from your phone, make a token with Run access for it.

## Back it up

```bash
docker compose exec -T runrail runrail backup --out /data/backups/nightly.zip
docker compose cp runrail:/data/backups/nightly.zip ./nightly.zip
```

The zip has your workflows and the run history. Secrets are in it, still encrypted. Add `--include-secrets-key` if you want the key in there too, and then keep the zip somewhere private.

To restore, stop RunRail and run:

```bash
docker compose stop runrail
docker compose run --rm runrail runrail restore /data/backups/nightly.zip
docker compose up -d
```

## Upgrading

```bash
docker compose pull
docker compose up -d
```

`latest` follows each release. To stay on one version, put it in the compose file instead, for example `ghcr.io/rutr-labs/runrail:0.10`, which gets fixes but not the next version up. If you built the image from a clone, `git pull` and `docker compose up --build -d` instead.

If you would rather use PostgreSQL than SQLite, download [`docker-compose.postgres.yml`](../docker-compose.postgres.yml) into the same folder; the comment at the top of that file has the command.

If RunRail says it cannot write to its data folder after an upgrade from a version before 0.10, run this once. Newer images no longer run as root, and the old volume needs handing over:

```bash
docker compose run --rm --user root runrail chown -R runrail:runrail /data
```
