"""Container and process healthcheck for the divvy UI server."""
from __future__ import annotations

import json
import os
import sys
from urllib.error import URLError
from urllib.request import urlopen

DEFAULT_PORT = 8765
DEFAULT_TIMEOUT = 3.0


def check_health(url: str, timeout: float = DEFAULT_TIMEOUT) -> bool:
    """Return True when /api/health responds 200 with ok=True and ready storage."""
    try:
        with urlopen(url, timeout=timeout) as response:
            if response.status != 200:
                return False
            payload = json.loads(response.read().decode("utf-8"))
    except (OSError, URLError, ValueError):
        return False
    if not isinstance(payload, dict) or payload.get("ok") is not True:
        return False
    return payload.get("data_dir_ready", True) is True


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args:
        url = args[0]
    else:
        port_raw = os.environ.get("DIVVY_PORT", str(DEFAULT_PORT))
        try:
            port = int(port_raw)
        except ValueError:
            return 1
        if not (1 <= port <= 65535):
            return 1
        url = f"http://127.0.0.1:{port}/api/health"
    return 0 if check_health(url) else 1


if __name__ == "__main__":
    raise SystemExit(main())
