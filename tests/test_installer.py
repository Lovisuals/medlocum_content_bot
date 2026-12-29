import importlib.util
import os
from pathlib import Path

import pytest

file = Path(__file__).resolve().parents[1] / "scripts" / "setup_instance.py"
spec = importlib.util.spec_from_file_location("fd_setup_instance", file)
setup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(setup)


def sample_token():
    # Never use a live BotFather credential in a test.
    return "100000001:" + "SYNTHETIC_ONLY_NOT_A_REAL_BOT_TOKEN"


def test_prepare_is_private_and_repeat_safe(tmp_path):
    src = tmp_path / "source.json"
    src.write_text('{"brand": "Example"}')
    project, env = setup.prepare(tmp_path, src, "example", sample_token(), "12345", "-10001, -10002")
    assert project.startswith("fd_example_")
    assert (env.stat().st_mode & 0o777) == 0o600
    assert "CHAT_IDS=-10001,-10002\n" in env.read_text()
    assert (tmp_path/"client.json").read_bytes() == src.read_bytes()
    unchanged = env.read_bytes()
    with pytest.raises(ValueError, match="overwrite"):
        setup.prepare(tmp_path, src, "example", sample_token(), "100", "-10003")
    assert env.read_bytes() == unchanged


def test_client_installations_get_distinct_projects_and_database_secrets(tmp_path):
    src = tmp_path / "source.json"
    src.write_text("{}")
    instances = []
    for x in ("one", "two"):
        dest = tmp_path / x
        dest.mkdir()
        project, env = setup.prepare(dest, src, "client", sample_token(), "1", "-1")
        vals = dict(line.split("=", 1) for line in env.read_text().splitlines())
        instances.append((project, vals))
    (p1,a), (p2,b) = instances
    assert p1 != p2
    for k in ("POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD"):
        assert a[k] != b[k]


@pytest.mark.parametrize("owner,chats", [("0", "-10"), ("3", "4"), ("3", "-1,-1"),
                                        ("3", "-1,\nx=1"), ("x", "-4"), ("3", "-")])
def test_reject_bad_ids(owner, chats):
    with pytest.raises(ValueError):
        setup.validate("client", sample_token(), owner, chats)


def test_reject_unsafe_inputs():
    for slug, token in (("Client Name", sample_token()), ("client", "not-a-token")):
        with pytest.raises(ValueError):
            setup.validate(slug, token, "2", "-2")


def test_parent_environment_cannot_substitute_another_bot(monkeypatch):
    for key in setup.KEYS:
        monkeypatch.setenv(key, "wrong-project")
    assert not setup.KEYS.intersection(setup.docker_env())
