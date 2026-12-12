"""Print a one-time login link for the reporting UI, without the bot.

The same link the bot's ``/report`` command sends: it logs one Telegram user
in once, within 5 minutes.  The user comes from ``ALLOWED_TELEGRAM_USER_IDS``
— taken as is when it holds one id, chosen at a prompt when it holds several.

Usage:
    uv run python scripts/web_login.py              # the only allowed user, or a prompt
    uv run python scripts/web_login.py --user 1234  # a given allowed user, no prompt

Run it with the same ``.env`` (``DB_PATH``, ``WEB_BASE_URL``) as ``uv run web``:
the token is handed over through the database.  Like ``picnic_login.py``, it
never creates or alters the schema, so a typo in ``DB_PATH`` cannot store the
token where the web app never looks.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

# Ensure the src package is importable when run as a script
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from dotenv import load_dotenv

load_dotenv()

from sqlalchemy import inspect  # noqa: E402

from picnic_meal_planner import access  # noqa: E402
from picnic_meal_planner.db.engine import get_engine  # noqa: E402
from picnic_meal_planner.web import login  # noqa: E402

UPGRADE_HINT = "run `uv run alembic upgrade head`"


async def _schema_problem() -> str | None:
    db_path = os.getenv("DB_PATH", "data/picnic.db")
    if not os.path.isfile(db_path):
        return f"no database at DB_PATH={db_path!r} — check the path, or {UPGRADE_HINT}"
    async with get_engine().connect() as conn:
        tables = set(await conn.run_sync(lambda c: inspect(c).get_table_names()))
    if "web_login_tokens" not in tables:
        return f"no web_login_tokens table — {UPGRADE_HINT}"
    return None


def _choose(ids: list[int], read=input) -> int | None:
    """Ask which of several allowed users to log in; ``None`` if no answer fits."""
    print("ALLOWED_TELEGRAM_USER_IDS lists several users:")
    for number, user_id in enumerate(ids, start=1):
        print(f"  {number}. {user_id}")
    try:
        answer = read(f"Log in which user? [1-{len(ids)} or the id] ").strip()
    except EOFError:
        return None
    if answer.isdigit():
        value = int(answer)
        if 1 <= value <= len(ids):
            return ids[value - 1]
        if value in ids:
            return value
    return None


def _pick_user(requested: int | None, read=input) -> int | str:
    """The user id to log in, or an error message."""
    if requested is not None:
        if not access.is_allowed(requested):
            return f"user {requested} is not in ALLOWED_TELEGRAM_USER_IDS"
        return requested
    ids = sorted(access.allowed_user_ids())
    if not ids:
        return "ALLOWED_TELEGRAM_USER_IDS is empty — add your Telegram user id, or pass --user"
    if len(ids) == 1:
        return ids[0]
    chosen = _choose(ids, read)
    if chosen is None:
        return "no user chosen — answer with a number from the list, or pass --user"
    return chosen


async def _main(requested: int | None) -> int:
    problem = await _schema_problem()
    if problem:
        print(f"Error: {problem}", file=sys.stderr)
        return 1
    user = _pick_user(requested)
    if isinstance(user, str):
        print(f"Error: {user}", file=sys.stderr)
        return 1
    link = await login.create_login_link(user)
    token = link.partition("#token=")[2]
    minutes = int(login.LOGIN_TOKEN_TTL.total_seconds() // 60)
    print(f"Login link for user {user} (works once, for {minutes} minutes):")
    print(link)
    print(f"Token, for a UI at another address: open /login#token={token} there.")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--user", type=int, help="Telegram user id to log in (must be allowed)"
    )
    args = parser.parse_args()
    sys.exit(asyncio.run(_main(args.user)))


if __name__ == "__main__":
    main()
