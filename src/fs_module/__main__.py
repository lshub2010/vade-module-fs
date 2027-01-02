"""`python -m fs_module` — the only entry point."""

from __future__ import annotations

from .server import main


def run_public_profile(raw: bytes) -> int:
    """Private D112 hook, invoked once before IK registration. No CLI option."""
    from . import tools
    from .workspace import PrivateWorkspace

    if tools._managed is not None:
        raise ValueError("FS workspace already selected")
    workspace = PrivateWorkspace(raw)
    tools._managed = workspace
    try:
        return main([])
    finally:
        # Leave a closed sentinel. Never fall back to environment roots.
        workspace.close()


if __name__ == "__main__":
    raise SystemExit(main())
