"""Provision one private Docker Compose project, or run a disposable offline check."""
import argparse
import getpass
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KEYS = {"BOT_TOKEN", "OWNER_ID", "CHAT_IDS", "DATABASE_URL", "CLIENT_CONFIG",
        "CLIENT_CONFIG_FILE", "COMPOSE_PROJECT_NAME", "COMPOSE_FILE", "COMPOSE_PROFILES",
        "POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD"}


def validate(slug, token, owner, chats):
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,23}", slug):
        raise ValueError("Client label: use 1–24 lowercase letters, digits or hyphens; start with a letter.")
    if not re.fullmatch(r"[1-9][0-9]{3,15}:[A-Za-z0-9_-]{30,128}", token):
        raise ValueError("Bot token format is invalid. Nothing was saved.")
    if not re.fullmatch(r"[1-9][0-9]{0,18}", owner) or int(owner) >= 2**53:
        raise ValueError("Owner ID must be a positive numeric Telegram ID.")
    ids = [s.strip() for s in chats.split(",")]
    if not ids or len(ids) > 50 or not all(re.fullmatch(r"-[1-9][0-9]{0,18}", s) and int(s) > -(2**53) for s in ids):
        raise ValueError("Use the negative numeric IDs of the groups/channels, comma-separated.")
    if len(set(ids)) != len(ids):
        raise ValueError("A group/channel ID is listed more than once.")
    return ",".join(ids)


def exclusive_write(path, payload, mode):
    # O_EXCL protects against overwrite, including symlink targets.
    with open(os.open(path, os.O_WRONLY | os.O_EXCL | os.O_CREAT, mode), "wb") as file:
        file.write(payload)
        file.flush()
        os.fsync(file.fileno())


def prepare(directory, source, slug, token, owner, chats, smoke=False):
    chats = validate(slug, token, owner, chats)
    env, config = directory / ".env", directory / "client.json"
    if env.exists() or config.exists() or env.is_symlink() or config.is_symlink():
        raise ValueError("This directory already has a setup; refusing to overwrite it. Use INSTALL.md to restart.")
    payload = source.read_bytes()
    if not isinstance(json.loads(payload), dict):
        raise ValueError("The client config must be a JSON object.")
    uid = secrets.token_hex(8)
    project = ("fdsmoke_" if smoke else "fd_") + slug + "_" + uid
    values = {
        "COMPOSE_PROJECT_NAME": project, "POSTGRES_USER": "desk_" + uid,
        "POSTGRES_DB": "community_" + uid, "POSTGRES_PASSWORD": secrets.token_hex(32),
        "BOT_TOKEN": token, "OWNER_ID": owner, "CHAT_IDS": chats,
        "CLIENT_CONFIG_FILE": str(config) if smoke else "./client.json",
    }
    # The bind-mounted JSON is deliberately non-secret and readable by UID 10001.
    # Write config first; if environment creation fails, remove only our own file.
    exclusive_write(config, payload, 0o644)
    try:
        os.chmod(config, 0o644)
        exclusive_write(env, "".join(k+"="+v+"\n" for k,v in values.items()).encode(), 0o600)
    except BaseException:
        config.unlink(missing_ok=True)
        raise
    return project, env


def docker_env():
    return {k:v for k,v in os.environ.items() if k not in KEYS}


def compose(project, env, *args, smoke=False, check=True):
    cmd = ["docker", "compose", "--project-directory", str(ROOT), "--env-file", str(env),
           "-p", project, "-f", str(ROOT/"compose.yaml")]
    if smoke:
        cmd += ["-f", str(ROOT/"compose.smoke.yaml")]
    return subprocess.run(cmd + list(args), env=docker_env(), check=check)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--client", help="short installation label")
    parser.add_argument("--config", type=Path, default=ROOT/"configs"/"neutral.json")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--prepare-only", action="store_true", help="write local settings without starting Docker")
    modes.add_argument("--smoke", action="store_true", help="test the complete container stack offline with fake inputs")
    args = parser.parse_args()
    if not args.config.is_file():
        raise ValueError("Config file is missing. Supply --config with the path to an approved JSON file.")
    if not args.prepare_only:
        if not shutil.which("docker"):
            raise ValueError("Docker Engine + Compose v2 required; see INSTALL.md.")
        subprocess.run(["docker", "compose", "version"], check=True, env=docker_env())
    if args.smoke:
        with tempfile.TemporaryDirectory(prefix="fd-community-smoke-", dir="/tmp") as td:
            p, env = prepare(Path(td), args.config, "check", "100000001:"+secrets.token_urlsafe(32),
                             "100000002", "-100000000003", smoke=True)
            try:
                compose(p, env, "config", "--quiet", smoke=True)
                compose(p, env, "build", "bot", smoke=True)
                compose(p, env, "up", "-d", "--wait", "db", smoke=True)
                compose(p, env, "run", "--rm", "--no-deps", "-T", "bot", "python", "-m", "desk.smoke", smoke=True)
            finally:
                # p is generated here, never supplied by a caller or loaded from a real installation.
                compose(p, env, "down", "--volumes", smoke=True)
            print("Offline container and database smoke check passed. Disposable test data removed.")
        return
    if not sys.stdin.isatty():
        raise ValueError("Run setup in an interactive terminal. No bot token is accepted in command-line arguments.")
    if (ROOT/".env").exists() or (ROOT/"client.json").exists():
        raise ValueError("Instance already prepared. Use INSTALL.md to restart, or use a separate checkout.")
    slug = args.client or input("Short client label: ").strip()
    token = getpass.getpass("New client's BotFather token (hidden): ").strip()
    owner = input("Owner's numeric Telegram ID: ").strip()
    chats = input("Authorized group/channel numeric IDs, comma-separated: ").strip()
    p, env = prepare(ROOT, args.config, slug, token, owner, chats)
    print("Created private .env and client.json. Keep the token and database password off Git.")
    if args.prepare_only:
        print("No services started. Review client.json, then follow INSTALL.md.")
        return
    compose(p, env, "config", "--quiet")
    compose(p, env, "up", "-d", "--build", "--wait")
    print("Compose services started. Use the private owner/group acceptance checks in INSTALL.md.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError, KeyboardInterrupt) as error:
        # Validation and process arguments never include a secret. No environment dump.
        print("Setup stopped: " + str(error), file=sys.stderr)
        sys.exit(1)
