#!/usr/bin/env python3
"""Compatibility entrypoint for sana2api.

The implementation is split under the sana2api_app package.
This file intentionally re-exports the public helpers used by local tests and
older scripts that import `server` directly.
"""

from sana2api_app.core import *  # noqa: F401,F403
from sana2api_app.http import OpenAIProxyHandler, assert_port_available, main, run_server, startup_payload


if __name__ == "__main__":
    raise SystemExit(main())
