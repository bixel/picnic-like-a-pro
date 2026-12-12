"""Check every prerequisite for running the bot locally, before starting it.

Each misconfiguration otherwise surfaces one at a time, mid-walkthrough: the
bot starts, you send ``/plan``, and only then does an invalid API key turn up
as a 401. This checks the lot up front and says which one is wrong.

Usage:
    uv run python scripts/preflight.py          # config + live API checks
                                                #   (OpenRouter, Telegram, Picnic)
    uv run python scripts/preflight.py --offline  # skip network calls

Secrets are never printed — only their length, first/last characters, and
whether they look malformed; for the Picnic password, only its length. The Telegram bot's @username *is* printed, so you
can confirm you are about to run your test bot rather than the production one.
"""

from __future__ import annotations

import asyncio
import os
import sys

from dotenv import dotenv_values, find_dotenv, load_dotenv

# Placeholders shipped in this repo's env templates. Copying one into .env and
# forgetting to replace it is the single most common cause of a 401 / 404 here.
PLACEHOLDERS = {
    "sk-or-v1-...",
    "sk-or-test-key-not-real",
    "sk-ant-...",
    "REPLACE_WITH_API_KEY",
    "sk-ant-test-key-not-real",
    "123456:ABC-...",
    "REPLACE_WITH_MOCK_BOT_TOKEN",
    "0000000000:test-token-not-real",
    "your@email.com",
    "yourpassword",
}

# Countries python-picnic-api2 has a storefront for; the host name is built
# from this code, so anything else fails as a DNS error rather than a 4xx.
PICNIC_COUNTRIES = {"NL", "DE", "BE"}

OK, WARN, FAIL = "PASS", "WARN", "FAIL"
_results: list[tuple[str, str, str]] = []


def record(status: str, check: str, detail: str) -> None:
    _results.append((status, check, detail))
    print(f"{status:4}  {check:<26} {detail}")


def shape(value: str | None) -> str:
    """Describe a secret without revealing it."""
    if value is None:
        return "<unset>"
    clean = value.strip().strip('"').strip("'")
    notes = []
    if value != clean:
        notes.append("surrounding whitespace/quotes")
    if "\n" in value or "\r" in value:
        notes.append("contains a newline")
    if clean in PLACEHOLDERS:
        notes.append("PLACEHOLDER from a repo template")
    head = clean[:10]
    tail = clean[-4:] if len(clean) > 14 else ""
    return f"len={len(clean)} {head}...{tail}" + (
        "  <-- " + "; ".join(notes) if notes else ""
    )


def source_of(name: str, shell_snapshot: dict[str, str], dotenv_path: str) -> str:
    """Say where the effective value came from: the shell wins over the file."""
    if name in shell_snapshot:
        return "shell export"
    if dotenv_path and name in dotenv_values(dotenv_path):
        return f"{os.path.basename(dotenv_path)}"
    return "unset"


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------


def check_env_sources(shell: dict[str, str], dotenv_path: str) -> None:
    record(
        OK if dotenv_path else WARN,
        "dotenv file",
        dotenv_path or "none found — relying entirely on shell exports",
    )
    for name in ("TELEGRAM_BOT_TOKEN", "OPENROUTER_API_KEY"):
        src = source_of(name, shell, dotenv_path)
        value = os.environ.get(name)
        status = FAIL if value is None else OK
        clean = (value or "").strip().strip('"').strip("'")
        if clean in PLACEHOLDERS:
            status = FAIL
        record(status, f"{name}", f"from {src}: {shape(value)}")


def check_auth_config() -> None:
    if os.getenv("ALLOW_ALL_USERS", "").lower() == "true":
        record(WARN, "authorisation", "ALLOW_ALL_USERS=true — anyone can use this bot")
        return
    raw = os.getenv("ALLOWED_TELEGRAM_USER_IDS", "").strip()
    if not raw:
        record(
            FAIL,
            "authorisation",
            "ALLOWED_TELEGRAM_USER_IDS is empty — this DENIES everyone",
        )
        return
    try:
        ids = {int(uid.strip()) for uid in raw.split(",") if uid.strip()}
    except ValueError:
        record(
            FAIL, "authorisation", f"ALLOWED_TELEGRAM_USER_IDS is not numeric: {raw!r}"
        )
        return
    record(OK, "authorisation", f"{len(ids)} allowed user id(s)")


def picnic_mocked() -> bool:
    return os.getenv("PICNIC_MOCK", "").lower() == "true"


def picnic_country() -> str:
    # The library lowercases the code for the host name, so "nl" works too.
    return os.getenv("PICNIC_COUNTRY_CODE", "NL").strip().upper()


def check_picnic_config(shell: dict[str, str], dotenv_path: str) -> bool:
    """Report the Picnic settings; return whether a password login is possible.

    False whenever a credential is missing or a placeholder, or the country
    code FAILed here, so a placeholder is never sent to the real storefront.
    """
    if picnic_mocked():
        record(OK, "picnic", "PICNIC_MOCK=true — no real Picnic calls, no checkout")
        return True
    ok = True
    record(
        WARN,
        "picnic",
        "PICNIC_MOCK is not true — this will hit the REAL Picnic account",
    )
    for name in ("PICNIC_USERNAME", "PICNIC_PASSWORD"):
        value = os.environ.get(name)
        clean = (value or "").strip().strip('"').strip("'")
        # Only WARN: a stored session needs no password, so whether this
        # blocks is check_picnic_session's call.
        status = WARN if not clean or clean in PLACEHOLDERS else OK
        ok = ok and status == OK
        src = source_of(name, shell, dotenv_path)
        if name == "PICNIC_PASSWORD" and status == OK:
            # shape() shows a prefix, which is harmless for a token's fixed
            # "sk-ant-" start but would reveal most of a human password.
            detail = f"len={len(clean)}"
        else:
            detail = shape(value)
        record(status, name, f"from {src}: {detail}")

    country = picnic_country()
    valid_country = country in PICNIC_COUNTRIES
    record(
        OK if valid_country else FAIL,
        "PICNIC_COUNTRY_CODE",
        country
        if valid_country
        else f"{country!r} — must be one of {', '.join(sorted(PICNIC_COUNTRIES))}",
    )
    return ok and valid_country


def check_history_config() -> None:
    raw = os.getenv("MAX_HISTORY_TURNS", "20")
    try:
        turns = int(raw)
    except ValueError:
        record(
            FAIL,
            "MAX_HISTORY_TURNS",
            f"not an integer: {raw!r} (bot will crash at import)",
        )
        return
    if turns <= 0:
        record(WARN, "MAX_HISTORY_TURNS", f"{turns} — effectively disables context")
    else:
        record(
            OK,
            "MAX_HISTORY_TURNS",
            f"{turns} turns = {turns * 2} messages sent to the API",
        )

    persist = os.getenv("PERSIST_CONVERSATIONS", "true").strip().lower()
    on = persist not in ("false", "0", "no")
    record(
        OK if on else WARN,
        "persistence",
        "on" if on else "OFF via PERSIST_CONVERSATIONS — nothing will be stored",
    )


async def check_database() -> None:
    db_path = os.getenv("DB_PATH", "data/picnic.db")
    record(OK, "DB_PATH", os.path.abspath(db_path))

    parent = os.path.dirname(os.path.abspath(db_path)) or "."
    if not os.path.isdir(parent):
        record(FAIL, "database dir", f"{parent} does not exist")
        return

    from sqlalchemy import inspect

    from picnic_meal_planner.db import engine as engine_mod

    try:
        async with engine_mod.get_engine().connect() as conn:
            tables = set(await conn.run_sync(lambda c: inspect(c).get_table_names()))
    except Exception as exc:  # noqa: BLE001
        record(FAIL, "database", f"cannot open: {type(exc).__name__}")
        return

    needed = {"conversation_messages", "chat_settings", "picnic_auth", "api_requests"}
    missing = needed - tables
    if missing:
        record(
            FAIL,
            "tables",
            f"missing {sorted(missing)} — run: uv run alembic upgrade head",
        )
    else:
        record(OK, "tables", ", ".join(sorted(needed)) + " present")

    missing_cols = await engine_mod.missing_columns()
    if missing_cols:
        record(
            FAIL,
            "schema",
            f"missing columns {missing_cols} — run: uv run alembic upgrade head",
        )

    if "alembic_version" in tables:
        record(OK, "alembic", "schema is under migration control")
    else:
        record(
            WARN,
            "alembic",
            "no alembic_version table — created by init_db(); stamp it at the "
            "revision it matches (see MIGRATION_OPENROUTER.md), then upgrade",
        )


def load_llm_config():
    """Import ``llm`` for its parsed settings, or record why that fails.

    Imported lazily, after ``load_dotenv()``, so preflight reads the same
    defaults the bot does instead of keeping its own copies. ``llm`` parses its
    settings at import, so a bad value here is a bot that crashes on start.
    """
    try:
        from picnic_meal_planner import llm
    except ValueError as exc:
        record(
            FAIL,
            "LLM_MAX_TOKENS",
            f"not an integer: {os.getenv('LLM_MAX_TOKENS')!r} (bot will crash at import: {exc})",
        )
        return None
    if llm.MAX_TOKENS <= 0:
        record(
            FAIL,
            "LLM_MAX_TOKENS",
            f"{llm.MAX_TOKENS} — every request would be rejected",
        )
    else:
        record(OK, "LLM_MAX_TOKENS", str(llm.MAX_TOKENS))
    allowed = llm.allowed_models()
    record(
        OK, "LLM_MODEL", f"{llm.DEFAULT_MODEL} (default for chats without their own)"
    )
    if allowed:
        record(OK, "LLM_ALLOWED_MODELS", ", ".join(sorted(allowed)))
    return llm


async def check_openrouter(llm) -> None:
    """Key validity via /key, then — independently — that the model id exists.

    Neither call generates tokens, so the check costs nothing. Any failure is
    a FAIL: if preflight cannot get an answer, neither can the bot.
    """
    import httpx

    key = os.environ.get("OPENROUTER_API_KEY")
    if not key:
        if os.environ.get("ANTHROPIC_API_KEY"):
            record(
                FAIL,
                "openrouter api",
                "ANTHROPIC_API_KEY is set but no longer used — set OPENROUTER_API_KEY "
                "(see MIGRATION_OPENROUTER.md)",
            )
        else:
            record(FAIL, "openrouter api", "no key to test")
    if llm is None:
        record(FAIL, "openrouter api", "skipped — fix the LLM settings above first")
        return

    base = llm.OPENROUTER_BASE_URL.rstrip("/")
    async with httpx.AsyncClient(timeout=15) as client:
        if key:
            await _check_key(client, base, key)
        await _check_model(client, base, llm.DEFAULT_MODEL)


async def _check_key(client, base: str, key: str) -> None:
    import httpx

    try:
        r = await client.get(f"{base}/key", headers={"Authorization": f"Bearer {key}"})
    except httpx.RequestError as exc:
        record(FAIL, "openrouter api", f"cannot reach {base}: {type(exc).__name__}")
        return
    if r.status_code == 401:
        record(
            FAIL,
            "openrouter api",
            "401 invalid key — this is what makes /plan fail. Mint a new one at "
            "openrouter.ai/settings/keys and export OPENROUTER_API_KEY",
        )
    elif r.status_code == 402:
        record(
            FAIL, "openrouter api", "402 — key is valid but the account has no credits"
        )
    elif r.is_error:
        record(FAIL, "openrouter api", f"HTTP {r.status_code} from {base}/key")
    else:
        data = r.json().get("data", {})
        remaining = data.get("limit_remaining")
        detail = "key accepted"
        if remaining is not None:
            detail += f", {remaining} credits left on this key"
        record(OK, "openrouter api", detail)


async def _check_model(client, base: str, model: str) -> None:
    import httpx

    try:
        r = await client.get(f"{base}/models")
        r.raise_for_status()
        ids = {m.get("id") for m in r.json().get("data", [])}
    except httpx.HTTPError as exc:
        record(FAIL, "llm model", f"cannot list models at {base}: {type(exc).__name__}")
        return
    if model in ids:
        record(OK, "llm model", f"{model} is available")
    else:
        record(FAIL, "llm model", f"LLM_MODEL={model!r} is not an OpenRouter model id")


async def check_telegram() -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        record(FAIL, "telegram api", "no token to test")
        return
    try:
        from telegram import Bot

        me = await Bot(token).get_me()
        record(
            OK,
            "telegram api",
            f"token valid — bot is @{me.username}  <-- confirm this is your TEST bot",
        )
    except Exception as exc:  # noqa: BLE001
        record(FAIL, "telegram api", f"{type(exc).__name__}: {str(exc)[:80]}")


async def check_picnic_session(config_ok: bool) -> bool:
    """Report the stored Picnic session; return whether a live login can work.

    A stored session needs no password, so missing credentials only block
    when there is no session either.  Reads the DB only, so it runs offline.
    """
    if picnic_mocked():
        return True
    if picnic_country() not in PICNIC_COUNTRIES:
        return False  # check_picnic_config already FAILed it

    from picnic_meal_planner.picnic import auth

    token = await auth.load_token()
    if token:
        record(OK, "picnic session", f"stored (len={len(token)})")
        return True
    if config_ok:
        record(
            WARN,
            "picnic session",
            "none stored — the bot will log in with the password",
        )
        return True
    record(
        FAIL,
        "picnic session",
        "none stored, and no usable PICNIC_USERNAME / PICNIC_PASSWORD to log in with",
    )
    return False


async def check_picnic(ready: bool = True) -> None:
    """Log in exactly as the bot will: stored session first, then password.

    A password login that succeeds stores its session, as the bot's would; one
    that needs 2FA sends no code — that only happens via picnic_login.
    """
    if picnic_mocked():
        return  # check_picnic_config already reported mock mode
    if not ready:
        record(FAIL, "picnic api", "skipped — fix the Picnic settings above first")
        return

    import requests
    from python_picnic_api2 import PicnicAuthError

    from picnic_meal_planner.picnic import client as picnic

    try:
        user = await picnic.get_user()
    except picnic.PicnicLoginRequired as exc:
        # 2FA needed, a stored session Picnic rejected, or no credentials.
        record(FAIL, "picnic api", str(exc))
        return
    except PicnicAuthError as exc:
        record(FAIL, "picnic api", f"login rejected: {str(exc)[:80]}")
        return
    except requests.ConnectionError:
        record(
            FAIL,
            "picnic api",
            "cannot reach the Picnic storefront — network down, or a wrong "
            "PICNIC_COUNTRY_CODE",
        )
        return
    except Exception as exc:  # noqa: BLE001
        record(FAIL, "picnic api", f"{type(exc).__name__}: {str(exc)[:80]}")
        return
    finally:
        picnic.reset_client()

    if not user.get("user_id"):
        # A request whose token Picnic does not accept comes back as an error
        # body, not an HTTP failure, and parses into an empty User.
        record(FAIL, "picnic api", "logged in, but /user returned no account")
        return
    record(
        OK,
        "picnic api",
        f"logged in as {user.get('firstname') or '?'} — "
        f"{user.get('completed_deliveries') or 0} completed deliveries  "
        "<-- confirm this is the right account",
    )


# ---------------------------------------------------------------------------


async def main() -> int:
    offline = "--offline" in sys.argv

    # Snapshot the shell before load_dotenv() so we can attribute each value.
    shell = {k: v for k, v in os.environ.items()}
    dotenv_path = find_dotenv(usecwd=True)
    load_dotenv()  # exactly what bot.py does; override=False, so exports win

    print("Preflight for `uv run bot`\n")
    check_env_sources(shell, dotenv_path)
    check_auth_config()
    picnic_ok = check_picnic_config(shell, dotenv_path)
    check_history_config()
    llm = load_llm_config()
    await check_database()
    picnic_ready = await check_picnic_session(picnic_ok)
    if offline:
        record(WARN, "live api checks", "skipped (--offline)")
    else:
        await check_openrouter(llm)
        await check_telegram()
        await check_picnic(picnic_ready)

    fails = [r for r in _results if r[0] == FAIL]
    warns = [r for r in _results if r[0] == WARN]
    print()
    if fails:
        print(f"{len(fails)} blocking problem(s). Fix these before `uv run bot`:")
        for _, check, detail in fails:
            print(f"  - {check}: {detail}")
        return 1
    print(
        f"All checks passed{f' ({len(warns)} warning(s))' if warns else ''}. "
        "Safe to run `uv run bot`."
    )
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
