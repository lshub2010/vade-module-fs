"""One opt-in D112 public profile. Never interprets a path or changes FS_ROOTS.

This worker is sole writer, including while a tool runs. This is not an OS
sandbox against other software running as the same service user. No external
edits, link farms, bind mounts or untrusted local writers in this workspace.
"""
from __future__ import annotations

import os
from pathlib import Path
import stat


PROFILE = b'{"format":1,"workspace":"private"}'


def _require(ok: bool) -> None:
    if not ok:
        raise ValueError("invalid managed FS workspace")


def _private(info: os.stat_result) -> bool:
    return (stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid()
            and stat.S_IMODE(info.st_mode) == 0o700)


class PrivateWorkspace:
    """Hold the root open until the managed worker exits; never follow a replacement."""

    def __init__(self, raw: bytes):
        # One canonical public literal only. Not an extensible settings object.
        _require(type(raw) is bytes and raw in (PROFILE, PROFILE + b"\n"))
        _require(os.name == "posix" and os.getuid() == os.geteuid() != 0)
        _require("FS_ROOTS" not in os.environ and "FS_DATA_DIR" not in os.environ)
        home = Path.cwd()
        _require(home.name == "com.example.fs" and home.parent.name == "local-modules")
        _require(os.environ.get("HOME") == os.environ.get("VADE_DATA_DIR") == str(home))
        _require(os.environ.get("MODULE_KEY_PATH") == str(home / "module.key"))
        _require(_private(home.lstat()) and _private(home.parent.lstat()))
        self.root = home / "workspace"
        try:
            self.root.mkdir(mode=0o700)
        except FileExistsError:
            pass
        self._fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            _require(self.current())
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        if self._fd != -1:
            fd, self._fd = self._fd, -1
            os.close(fd)

    def current(self) -> bool:
        try:
            info = self.root.lstat()
            return (self._fd != -1 and _private(info)
                    and os.path.samestat(info, os.fstat(self._fd)))
        except OSError:
            return False

    @staticmethod
    def ordinary(info: os.stat_result) -> bool:
        return (info.st_uid == os.geteuid() and not info.st_mode & 0o077
                and (stat.S_ISDIR(info.st_mode)
                     or (stat.S_ISREG(info.st_mode) and info.st_nlink == 1)))

    def permits(self, relative: Path) -> bool:
        """Only private, workspace-relative, ordinary entries; never resolve a link."""
        if not self.current() or relative.is_absolute():
            return False
        if any(part.startswith(".") for part in relative.parts):
            return False
        current = self.root
        for part in relative.parts:
            current /= part
            try:
                info = current.lstat()
            except FileNotFoundError:
                # Normal creation; no remaining component can exist yet.
                return True
            except OSError:
                return False
            if not self.ordinary(info):
                return False
            if not stat.S_ISDIR(info.st_mode):
                return current == self.root / relative
        return True
