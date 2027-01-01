"""Disposable, local-only FS profile tests. No live Core, key or SDK required."""
import os
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from fs_module import __main__ as entry, tools
from fs_module.workspace import PROFILE, PrivateWorkspace


@pytest.fixture
def home(tmp_path, monkeypatch):
    if os.name != "posix" or not os.geteuid():
        pytest.skip("D112 requires an ordinary POSIX service account")
    base = tmp_path / "path:with:colons" / "local-modules"
    base.mkdir(mode=0o700, parents=True)
    root = base / "com.example.fs"
    root.mkdir(mode=0o700)
    monkeypatch.chdir(root)
    monkeypatch.setenv("HOME", str(root))
    monkeypatch.setenv("VADE_DATA_DIR", str(root))
    monkeypatch.setenv("MODULE_KEY_PATH", str(root / "module.key"))
    monkeypatch.delenv("FS_DATA_DIR", raising=False)
    monkeypatch.delenv("FS_ROOTS", raising=False)
    monkeypatch.setattr(tools, "_managed", None)
    return root


@pytest.mark.parametrize("raw", [None, b"", b"{}", b'{"format":true,"workspace":"private"}',
                                 b'{"format":1,"workspace":"elsewhere"}', PROFILE + b" ",
                                 PROFILE[:-1] + b',"workspace":"private"}', b"X" * 1025])
def test_only_one_canonical_profile_before_creation(home, raw):
    with pytest.raises(ValueError):
        entry.run_public_profile(raw)
    assert tools.configured_roots() == ()
    assert not list(home.iterdir())


@pytest.mark.parametrize("field", ["FS_DATA_DIR", "FS_ROOTS", "MODULE_KEY_PATH", "HOME", "VADE_DATA_DIR"])
def test_mixed_ambient_configuration_is_not_accepted(home, monkeypatch, field):
    monkeypatch.setenv(field, "conflict")
    with pytest.raises(ValueError):
        PrivateWorkspace(PROFILE)
    assert not list(home.iterdir())


def test_exactly_one_root_and_restart(home, monkeypatch):
    root = home / "workspace"

    def fake_sdk(argv):
        assert argv == []
        assert tools.configured_roots() == (root,)
        assert list(home.iterdir()) == [root]
        assert root.stat().st_mode & 0o777 == 0o700
        monkeypatch.setenv("FS_ROOTS", str(home))
        assert tools.configured_roots() == (root,)
        with pytest.raises(ValueError):
            entry.run_public_profile(PROFILE)
        with pytest.raises(tools.ToolFailure, match="PERMISSION_DENIED"):
            tools.fs_list(str(root))
        with pytest.raises(tools.ToolFailure, match="PERMISSION_DENIED"):
            tools.fs_write(".env", "inert")
        with pytest.raises(tools.ToolFailure, match="PERMISSION_DENIED"):
            tools.fs_list("..")
        assert tools.fs_list(".")["entries"] == []
        assert tools.fs_write("sample.txt", "你好") == {"bytes": 6, "created": True}
        assert tools.fs_read("sample.txt")["text"] == "你好"
        return 0

    monkeypatch.setattr(entry, "main", fake_sdk)
    old = os.umask(0o077)  # D112 launch contract
    try:
        assert entry.run_public_profile(PROFILE + b"\n") == 0
    finally:
        os.umask(old)
    assert not tools.configured_roots()  # no ambient fallback after exit
    monkeypatch.delenv("FS_ROOTS")
    monkeypatch.setattr(tools, "_managed", None)
    again = PrivateWorkspace(PROFILE)
    try:
        monkeypatch.setattr(tools, "_managed", again)
        assert tools.fs_read("sample.txt")["text"] == "你好"
        assert tools.fs_search("*.txt")["matches"] == ["sample.txt"]
        assert tools.fs_stat("sample.txt")["size"] == 6
        assert tools.fs_delete("sample.txt") == {"deleted": True}
        root.rename(home / "old")
        root.mkdir(mode=0o700)
        assert not tools.configured_roots()
    finally:
        again.close()


def test_private_permissions_required(home):
    root = home / "workspace"
    root.mkdir(mode=0o700)
    root.chmod(0o750)
    with pytest.raises(ValueError):
        PrivateWorkspace(PROFILE)
    assert not list(root.iterdir())


def test_no_link_input(home, monkeypatch):
    workspace = PrivateWorkspace(PROFILE)
    try:
        item = workspace.root / "example.txt"
        item.touch(mode=0o600)
        assert workspace.permits(Path("example.txt"))
        (workspace.root / "copy.txt").hardlink_to(item)
        assert not workspace.permits(Path("example.txt"))
        (workspace.root / "alias").symlink_to(item.name)
        assert not workspace.permits(Path("alias"))
        monkeypatch.setattr(tools, "_managed", workspace)
        assert tools.fs_search("*") == {"matches": [], "truncated": True}
        assert tools.fs_list(".") == {"entries": [], "truncated": True}
    finally:
        workspace.close()


def test_standard_launch_preserved(home, monkeypatch):
    assert tools.configured_roots() == ()
    monkeypatch.setenv("FS_ROOTS", "non-managed")
    assert tools.configured_roots() == (home / "non-managed",)
    assert not list(home.iterdir())
