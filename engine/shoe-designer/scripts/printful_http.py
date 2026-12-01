"""Printful HTTP helper. Reads the token from the environment or .env."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

API_ROOT = "https://api.printful.com"

# A refused call for sending too fast (HTTP 429) is asked again after the wait Printful names,
# up to this many times. Lantern Alley (2026-12-01): three of five photo requests were refused,
# and Printful asked for 15 seconds where the old code waited 2 and tried once.
RATE_LIMIT_TRIES = 4
DEFAULT_WAIT_S = 15.0
LONGEST_WAIT_S = 65.0
_sleep = time.sleep  # replaced in the step 39 check, so it waits for nothing


class PrintfulError(SystemExit):
    """A Printful call failed. status is the HTTP status, or 0 when it never reached the API.

    The message stays in SystemExit's code, so a script that stops on it prints the message and
    exits 1. (status used to be stored as code, which made a 429 exit as 173 with nothing printed.)
    """

    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


def wait_seconds(headers, detail: str) -> float:
    """How long Printful asked us to wait: the Retry-After header, else "after N seconds" in the body."""
    named = None
    try:
        named = float((headers or {}).get("Retry-After") or "")
    except (TypeError, ValueError):
        named = None
    if named is None:
        found = re.search(r"after\s+(\d+(?:\.\d+)?)\s*second", detail or "", re.IGNORECASE)
        named = float(found.group(1)) if found else DEFAULT_WAIT_S
    return min(max(named, 1.0), LONGEST_WAIT_S)


def repo_root() -> Path:
    return Path(__file__).resolve().parents[4]


def load_env() -> None:
    """Load repo-root .env without overriding variables already set."""
    path = repo_root() / ".env"
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def auth_headers() -> dict[str, str]:
    load_env()
    token = os.environ.get("PRINTFUL_API_TOKEN", "").strip()
    if not token:
        raise SystemExit(
            "Printful account and API token are not configured. "
            "Create a Printful account, create a private token, and set "
            "PRINTFUL_API_TOKEN in the environment or in .env at the repo root. "
            "If the token is account-level, also set PRINTFUL_STORE_ID. "
            "Do not paste the token into the chat."
        )
    headers = {
        "Authorization": f"Bearer {token}",
        "User-Agent": "shoe-designer",
    }
    store_id = os.environ.get("PRINTFUL_STORE_ID", "").strip()
    if store_id:
        headers["X-PF-Store-Id"] = store_id
    return headers


def _fake_request(method: str, path: str, body: dict | None) -> dict:
    handler = os.environ.get("STEPWEAVE_PRINTFUL_HANDLER", "").strip()
    spec = importlib.util.spec_from_file_location("stepweave_printful_fake", handler)
    if spec is None or spec.loader is None:
        raise PrintfulError("STEPWEAVE_PRINTFUL_HANDLER is not a Python file.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.handle(method, path, body)


def request_json(method: str, path: str, body: dict | None = None) -> dict:
    """Call Printful and return parsed JSON. A 429 is asked again after the wait Printful names."""
    if os.environ.get("STEPWEAVE_PRINTFUL_HANDLER", "").strip():
        return _fake_request(method, path, body)
    url = path if path.startswith("https://") else f"{API_ROOT}{path}"
    data = None if body is None else json.dumps(body).encode("utf-8")
    headers = auth_headers()
    if body is not None:
        headers["Content-Type"] = "application/json"
    waited = 0.0
    for attempt in range(RATE_LIMIT_TRIES + 1):
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=60) as response:
                raw = response.read().decode("utf-8")
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", errors="replace")
            if error.code == 429:
                if attempt < RATE_LIMIT_TRIES:
                    pause = wait_seconds(error.headers, detail)
                    print(f"Printful is busy ({method} {path}). Waiting {pause:.0f} s and asking again.", flush=True)
                    _sleep(pause)
                    waited += pause
                    continue
                raise PrintfulError(
                    f"Printful refused {method} {path} for sending too fast, {RATE_LIMIT_TRIES + 1} times over "
                    f"about {waited:.0f} s. Nothing is lost: wait a minute and run the same command again. "
                    f"Printful said: {detail}",
                    status=429,
                ) from error
            raise PrintfulError(
                f"Printful {method} {path} failed ({error.code}): {detail}",
                status=error.code,
            ) from error
        except urllib.error.URLError as error:
            raise PrintfulError(f"Printful {method} {path} could not connect: {error.reason}") from error
    raise PrintfulError(f"Printful {method} {path} gave no answer.")  # not reached
