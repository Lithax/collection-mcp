"""Serve the built page against the test suite's fake router, to look at it (screenshots, manual checks).

    python3 -B tests/preview_web.py [--port N] [--seconds N]

Not a test (the name does not match test*.py). It prints `READY <address>` and keeps serving until the time is up or stdin
is closed. The router behind it is the fake from tests/fakes.py with three saved profiles (`local` with a user token, `admin` with an
admin token, `other` with a token the router refuses), so nothing real is touched.
"""
from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from routerctl.settings import ConfigStore  # noqa: E402
from routerctl.views.web import make_server  # noqa: E402
from tests.fakes import FakeRouter  # noqa: E402

KEY = "preview-key"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--port", type=int, default=0, help="port to listen on (default: a free one)")
    parser.add_argument("--seconds", type=float, default=300, help="stop after this long (default: 300)")
    parser.add_argument("--read-budget", type=int, default=None,
                        help="cut every file read at this many bytes, as the real server does for a long file")
    args = parser.parse_args(argv)

    fake = FakeRouter()
    fake.read_budget = args.read_budget
    url = fake.start()
    folder = Path(tempfile.mkdtemp(prefix="routerctl-preview-"))
    try:
        store = ConfigStore(folder / "config.json", env={})
        store.save_profile("local", url=url, token=FakeRouter().token, make_default=True)
        store.save_profile("other", url=url, token="mcpr_not_accepted")
        store.save_profile("admin", url=url, token=fake.admin_token)
        env = {"ROUTERCTL_CONFIG": str(folder / "config.json"), "ROUTERCTL_TIMEOUT": "5"}
        server = make_server(store, env, {}, port=args.port, key=KEY)
        threading.Thread(target=lambda: server.serve_forever(poll_interval=0.05), daemon=True).start()
        print(f"READY {server.url}", flush=True)
        closed = threading.Event()
        threading.Thread(target=lambda: (sys.stdin.read(), closed.set()), daemon=True).start()
        closed.wait(args.seconds)
        server.shutdown()
        server.server_close()
    finally:
        fake.stop()
        shutil.rmtree(folder, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
