"""Docker HEALTHCHECK: exit 0 when the local HTTP server answers /healthz."""

import os
import sys
import urllib.request


def main() -> int:
    url = f"http://127.0.0.1:{os.environ.get('PORT', '8099')}/healthz"
    try:
        with urllib.request.urlopen(url, timeout=2) as resp:
            return 0 if resp.status == 200 else 1
    except OSError:  # connection refused, timeout, HTTP error
        return 1


if __name__ == "__main__":
    sys.exit(main())
