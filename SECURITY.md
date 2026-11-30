# Security

## Reporting a vulnerability

Please report security problems privately, not in a public issue or pull
request. Use **Report a vulnerability** on the repository's
[Security tab](https://github.com/rutr-labs/runrail/security), which opens a
private advisory only the maintainers can see, or email
therutr@outlook.com.

Say what you found, how to reproduce it, and what it lets someone do. You can
expect an answer within a week. Fixes are released as soon as they are ready,
and the reporter is credited in the advisory unless they would rather not be.

## Supported versions

Fixes go into the latest release. Upgrading to it is the way to get them:

```bash
pip install --upgrade runrail
```

## How RunRail is meant to be run

RunRail runs the commands you give it, on the machine it runs on, as the user
it runs as. What keeps that safe is who can reach it and what they may do.

**Sign-in.** Every request to the API has to be signed in, apart from the
health check and sign-in itself.

- The owner signs in with a link that carries a token. The token is in the
  link's fragment, which browsers do not send to servers, so it does not
  reach access logs, proxies or Referer headers. The page trades it for a
  session cookie (HttpOnly, SameSite=Lax, and Secure over HTTPS) and removes
  it from the address bar. A session lasts 30 days from its last use.
- Scripts and other people get named tokens with a scope: `read`, `run` or
  `full`. Tokens and sessions are 32 random bytes and are stored only as
  SHA-256 digests. A token is shown once, can expire, and can be revoked.
- The owner's token is kept in the data folder, in a file only RunRail's user
  can read (sealed with DPAPI on Windows), or supplied as `RUNRAIL_TOKEN`.
  Tasks and services are never started with it.
- One table (`src/runrail/api/access.py`) states the scope every route
  needs. A route missing from it needs `full`, and a test fails until it is
  listed.
- Sign-in can be turned off only while RunRail listens on the machine
  itself. It refuses to start on a network address without it.

**The network.** RunRail listens on `127.0.0.1` by default, and
`docker compose` publishes its port on `127.0.0.1` only. It refuses requests
that a page on another website makes from your browser, and answers only to
loopback names, IP addresses and the names you configure with
`RUNRAIL_PUBLIC_URL` or `RUNRAIL_ALLOWED_HOSTS`. To open it to other
machines, serve HTTPS: pass `--ssl-certfile` and `--ssl-keyfile`, or put an
HTTPS proxy in front. RunRail warns when it is reachable over plain HTTP.

**Secrets.** Secrets are encrypted at rest and masked in logs, notebooks
and reports. Below `full` access, webhook addresses and the values of
environment variables are not shown.

**The change log.** Changes to workflows, tasks, services, environments,
projects, variables, settings and tokens are recorded with who made them
(the owner, a token's name, or the OS account for the CLI), when, and the
fields before and after. So are approvals, pauses, applied files, restored
backups and failed sign-ins. Values of variables and secrets, environment
values, webhook addresses past the host and tokens are not written to it.
Reading it needs `full` access, and no route edits or deletes an entry;
entries older than the keep time (a year by default) are pruned. It is a
record for the people who share a RunRail, not tamper-proof evidence:
someone with write access to the data folder can edit the database directly,
and requests refused for a missing or wrong API token are not logged.

**What sign-in does not do.**

- A `full` token can edit a workflow, so it can run any command as RunRail's
  user. Treat it like shell access to that account.
- Tasks run as the same user that owns the data folder. A task can read that
  folder, including the database and the secrets key. RunRail does not
  sandbox tasks; run it as a dedicated user with only the access your
  workflows need.
- A `read` token can see task commands and logs. Keep credentials in secrets,
  not in commands.
- The container image runs as an unprivileged user, not root.

RunRail makes no outbound connections of its own. The only ones are those
you configure: a webhook, or installing the packages of an environment you
define.
