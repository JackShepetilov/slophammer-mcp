"""CLI wrapper for the verbatim Human-vs-AI Local MCP Bridge."""
from __future__ import annotations

import slophammer_mcp_bridge as _bridge


def main() -> int:
    return _bridge.main()


if __name__ == "__main__":
    raise SystemExit(main())
