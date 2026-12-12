"""End-to-end tests for scripts/web_login.py, run as a real subprocess.

Synchronous on purpose, like test_chat_model_script.py: Alembic's env.py
calls ``asyncio.run()``, which cannot nest inside a running loop.
"""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from alembic.config import Config

from alembic import command

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "web_login.py"


def _run(
    db_file: Path, allowed: str, *args: str, stdin: str = ""
) -> subprocess.CompletedProcess:
    env = {
        **os.environ,
        "DB_PATH": str(db_file),
        "ALLOWED_TELEGRAM_USER_IDS": allowed,
        "WEB_BASE_URL": "https://reports.example",
    }
    env.pop("ALLOW_ALL_USERS", None)
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        input=stdin,
        capture_output=True,
        text=True,
        env=env,
        cwd=ROOT,
        timeout=60,
        check=False,
    )


@pytest.fixture
def db_file(tmp_path, monkeypatch) -> Path:
    db_file = tmp_path / "head.db"
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "alembic"))
    monkeypatch.setenv("DB_PATH", str(db_file))
    command.upgrade(cfg, "head")
    return db_file


def _stored_user(db_file: Path, stdout: str) -> int | None:
    """The user id stored for the token in the printed link."""
    token = re.search(r"https://reports\.example/login#token=(\S+)", stdout).group(1)
    with sqlite3.connect(db_file) as conn:
        row = conn.execute(
            "SELECT user_id FROM web_login_tokens WHERE token_hash = ?",
            (hashlib.sha256(token.encode()).hexdigest(),),
        ).fetchone()
    return row[0] if row else None


def test_uses_the_only_allowed_user(db_file):
    result = _run(db_file, "42")
    assert result.returncode == 0, result.stderr
    assert _stored_user(db_file, result.stdout) == 42


@pytest.mark.parametrize("answer, expected", [("1\n", 7), ("2\n", 42), ("42\n", 42)])
def test_asks_when_several_users_are_allowed(db_file, answer, expected):
    result = _run(db_file, "42,7", stdin=answer)
    assert result.returncode == 0, result.stderr
    assert "1. 7" in result.stdout and "2. 42" in result.stdout
    assert _stored_user(db_file, result.stdout) == expected


@pytest.mark.parametrize("answer", ["3\n", "99\n", "x\n", ""])
def test_refuses_an_answer_off_the_list(db_file, answer):
    result = _run(db_file, "42,7", stdin=answer)
    assert result.returncode == 1
    assert "no user chosen" in result.stderr
    with sqlite3.connect(db_file) as conn:
        assert conn.execute("SELECT COUNT(*) FROM web_login_tokens").fetchone()[0] == 0


def test_user_flag_skips_the_prompt_but_must_be_allowed(db_file):
    result = _run(db_file, "42,7", "--user", "7")
    assert result.returncode == 0, result.stderr
    assert _stored_user(db_file, result.stdout) == 7

    refused = _run(db_file, "42,7", "--user", "8")
    assert refused.returncode == 1
    assert "not in ALLOWED_TELEGRAM_USER_IDS" in refused.stderr


def test_refuses_an_empty_allowlist(db_file):
    result = _run(db_file, "")
    assert result.returncode == 1
    assert "ALLOWED_TELEGRAM_USER_IDS is empty" in result.stderr


def test_does_not_create_a_database_at_a_mistyped_path(tmp_path):
    db_file = tmp_path / "typo.db"
    result = _run(db_file, "42")
    assert result.returncode == 1
    assert "no database" in result.stderr
    assert not db_file.exists()
