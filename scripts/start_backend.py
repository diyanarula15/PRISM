"""Load local TBO settings only in the backend started by start.sh."""

import os
import sys
from pathlib import Path

from dotenv import dotenv_values


_LOCAL_SETTINGS = {
    "PRISM_ENABLE_LIVE_CONNECTORS",
    "TBO_AIR_AUTH_URL",
    "TBO_AIR_USERNAME",
    "TBO_AIR_PASSWORD",
    "PRISM_TBO_STAGING_BASE_URL",
    "PRISM_TBO_STAGING_API_KEY",
    "PRISM_TBO_STAGING_USERNAME",
    "PRISM_TBO_STAGING_PASSWORD",
    "PRISM_TBO_STAGING_AUTH_MODE",
    "PRISM_TBO_CITY_LIST_PATH",
    "PRISM_TBO_HOTEL_STATIC_PATH",
    "PRISM_TBO_HOTEL_SEARCH_PATH",
    "PRISM_TBO_DAILY_CALL_LIMIT",
    "PRISM_TBO_FINALE_RESERVE",
    "PRISM_TBO_STATIC_TTL_SEC",
    "PRISM_TBO_SEARCH_TTL_SEC",
}
_BASE_URL = "PRISM_TBO_STAGING_BASE_URL"


def load_settings(path: Path) -> None:
    try:
        with path.open(encoding="utf-8") as stream:
            settings = dotenv_values(stream=stream, interpolate=False)
    except FileNotFoundError:
        settings = {}
    except (OSError, UnicodeError):
        print("start: Could not read local TBO settings.", file=sys.stderr)
        settings = {}
    for key in _LOCAL_SETTINGS:
        value = settings.get(key)
        if value is not None and "\0" not in value:
            os.environ.setdefault(key, value)

    base = os.environ.get(_BASE_URL, "").strip()
    if base.lower().startswith("http://"):
        # The connector validates the resulting URL before any live request.
        os.environ[_BASE_URL] = "https://" + base[len("http://"):]


def main() -> None:
    load_settings(Path(__file__).resolve().parents[1] / ".env.tbo.local")
    os.execv(
        sys.executable,
        [sys.executable, "-m", "uvicorn", "app.main:app", "--app-dir", "backend",
         "--port", sys.argv[1]],
    )


if __name__ == "__main__":
    main()
