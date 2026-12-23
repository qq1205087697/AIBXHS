#!/usr/bin/env python3
"""Probe a local bxhs HTTP route until it answers.

A 401/403 response counts as alive: the process and route exist, the request
was just rejected by auth. Used after restarting the FastAPI backend on :8002.
Standard library only so it runs with the system Python.
"""
import argparse
import sys
import time
import urllib.error
import urllib.request


def main() -> int:
    ap = argparse.ArgumentParser(description="Probe bxhs backend route until alive.")
    ap.add_argument("--port", type=int, default=8002)
    ap.add_argument("--path", default="/api/oa/tea-orders/overview")
    ap.add_argument("--timeout", type=int, default=40, help="max seconds to wait")
    args = ap.parse_args()

    url = f"http://127.0.0.1:{args.port}{args.path}"
    deadline = time.time() + args.timeout
    last: object = None

    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=3) as resp:
                print(f"ALIVE STATUS={resp.status}")
                return 0
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                print(f"ALIVE STATUS={e.code} (auth required, route exists)")
                return 0
            last = f"HTTP {e.code}"
        except Exception as e:  # connection refused / timeout while booting
            last = repr(e)
        time.sleep(2)

    print(f"NOT_UP after {args.timeout}s: {url} last={last}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
