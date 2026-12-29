# Install Frontdesk Community on a Linux VPS

One installation serves **one client, with its own bot, owner, allowed chat IDs, PostgreSQL credentials, network and volume**. There is no Railway dependency or shared database. Start with a fresh checkout per client in a directory readable only by its operator. Never provision this kit with an existing production bot token, client database or group history.

## Before you start

Install Docker Engine and the **Docker Compose v2 plugin** (v2.20 or later), Git, Bash and Python 3.10+. Verify `docker info`, `docker compose version` and `python3 --version`. The operator must be allowed to run Docker (this is effectively root access). Image pulls and first-time dependency downloads need Internet access. The live bot will need outbound Telegram access; no public web port, reverse proxy or inbound database port is required.

Have your customer create a **new dedicated bot** with BotFather. Obtain their owner's numeric Telegram user ID and the negative numeric IDs of their authorized groups/channels. Have them add the bot as an administrator in those destinations. For request-to-join flows, grant **Invite Users/Add Subscribers** (`can_invite_users`) and use an invite link requiring administrator approval. Grant post permissions only to channels the bot is meant to publish to. Do not grant ownership, arbitrary promotion rights or access to unrelated groups. Use a disposable community for the first test. Never commit, email or paste a real token into an issue, PR or sales chat.

## One-command installation

From the checked-out **Community Kit branch/release**, run:

```sh
./setup.sh
```

Enter a short label, the new bot's token (hidden), owner ID and comma-separated destination IDs. The installer copies the neutral template to `client.json`, writes a private (0600) `.env` with a random database name, username, password and unique Compose project name, builds the image and starts the two services. Do not run a second poller with the same token. Separate directories, tokens, generated project names and volumes are required even when two clients share a VPS.

To use the trading-academy example instead, run `./setup.sh --client academy --config configs/trading-academy.json`. To customize before starting, copy a sample JSON file into a private, untracked location, edit its brand, contacts, content and timezone, and pass its path via `--config`. Client JSON is non-secret and bind-mounted read-only; bot credentials belong only in the private environment file. Keep the checkout/operator directory private as it may contain client-specific contacts.

For a staged install, `./setup.sh --prepare-only` writes configuration without starting any service. The installer refuses to replace either local settings file. After reviewing them, start or restart the installation from its directory in a clean shell without exported Compose, bot or database variables:

```sh
docker compose --env-file .env -f compose.yaml config --quiet
docker compose --env-file .env -f compose.yaml up -d --build --wait
docker compose --env-file .env -f compose.yaml ps
```

Use `config --quiet`. Full expanded configuration and unredacted diagnostics can expose credentials. An operator with host root or Docker access can inspect container environment variables: restrict those privileges. Keep the same generated project name in this directory on subsequent starts. A new project name gets a different volume.

## Clean smoke test without Telegram

```sh
./setup.sh --smoke
```

This builds the actual bot image, creates fresh PostgreSQL on an isolated internal Compose network, runs `python -m desk.smoke` inside the bot image and tears down **only** the randomly named smoke project and volume. Its synthetic token cannot reach Telegram; no live bot is started and no request is approved or sent. The test uses a private temporary settings file and never reads your instance's token. Compose must have a working Docker daemon. A failed or unavailable run is not a passing install. A smoke result does not verify BotFather permissions or real Telegram delivery.

## Acceptance before handover

1. Check both services are running. Privately open the **new** bot from the owner's test account; verify its configured brand, rules and destinations. A non-admin must not be able to administer it.
2. Using a **client-approved test group** with join requests enabled, submit a request from a volunteer account. Verify it appears in the panel only for the configured destination; owner approves it once. Use a different consenting test account for decline and confirm no repeated effect.
3. Test a draft and scheduled post to a designated private test channel only. Recheck after a restart. Do not promise delivery solely because a job shows “scheduled.”
4. Confirm the owner's support route, timezone and ten starter posts. Run any optional advertising flow with fictional evidence; manual approval is never bank settlement verification.

## Routine operations

- `docker compose --env-file .env -f compose.yaml stop` pauses the services and retains data. Do **not** remove volumes on a real deployment.
- For a configuration change, edit `client.json` and recreate the bot with `docker compose --env-file .env -f compose.yaml up -d --force-recreate bot`. Check the changed brand/rules privately.
- For upgrades, record the running commit or image, back up the DB, validate the new image against a disposable copy and then upgrade this one client's project. Do not upgrade all clients at once.
- Keep database dumps private and encrypted at rest. For a single-install logical backup, first set `umask 077`, then run `docker compose --env-file .env -f compose.yaml exec -T db sh -c 'exec pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > community-backup.dump`. Test restores on a **separate** disposable database, never on top of live data; confirm expected content, permissions and orders. Token rotation, database credentials and restore access stay with the authorized operator.
- If a bot token leaks, have its owner revoke it via BotFather and update the private local environment. Never share the token for troubleshooting.
