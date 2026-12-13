"""Windows path normalization, virtual drives root, and Panel navigation tests."""
import ntpath
import os
import sys
import time
from pathlib import Path

import pytest

from rcommander.endpoint import Endpoint, LocalEndpoint, LocalSession


class _WinEndpoint(Endpoint):
    name = "win"
    pathmod = ntpath
    is_local = True

    def home(self):
        return r"C:\Users\alice"


def test_windows_endpoint_normalization_and_hierarchy():
    ep = _WinEndpoint()
    assert ep.is_windows is True
    assert ep.normpath(r"/C:/Users/2bito/Downloads") == r"C:\Users\2bito\Downloads"
    assert ep.normpath(r"\C:\Users\2bito\Downloads") == r"C:\Users\2bito\Downloads"
    assert ep.normpath("C:") == "C:\\"
    assert ep.normpath("/") == "/"
    assert ep.normpath("\\") == "/"

    assert ep.resolve_input(r' "C:\Users\2bito\Downloads" ') == r"C:\Users\2bito\Downloads"
    assert ep.resolve_input(r"'/C:/Users/2bito/Downloads'") == r"C:\Users\2bito\Downloads"
    assert ep.resolve_input("Downloads", r"C:\Users\2bito") == r"C:\Users\2bito\Downloads"
    assert ep.resolve_input("", r"C:\Users\2bito") == ep.home()

    # Preserve filesystem dirname at drive roots while letting UI go_up reach '/'.
    assert ep.dirname("C:\\") == "C:\\"
    assert ep.is_root("C:\\") is False
    assert ep.parent("C:\\") == "/"
    assert ep.is_root("/") is True
    assert ep.parent("/") == "/"
    assert ep.parent(r"C:\Users\2bito") == r"C:\Users"
    assert ep.join("/", "C:\\") == "C:\\"
    assert ep.join("/", r"C:\Users\2bito") == r"C:\Users\2bito"

    assert ep.isabs("/") is True
    assert ep.isabs(r"/C:/Users") is True
    assert ep.isabs("~") is True
    assert ep.isabs("Downloads") is False


@pytest.mark.skipif(sys.platform != "win32", reason="Windows LocalSession drive/path behavior")
def test_native_windows_local_session_listdir(tmp_path):
    ep = LocalEndpoint()
    assert ep.is_windows is True
    s = LocalSession()

    drives = s.listdir("/")
    assert drives["path"] == "/"
    drive_names = [e["name"].lower() for e in drives["entries"]]
    assert any(n.endswith(":\\") for n in drive_names)
    assert "c:\\" in drive_names

    (tmp_path / "hello.txt").write_text("hi", encoding="utf-8")
    p = str(tmp_path)
    for variant in ("/" + p.replace("\\", "/"), "\\" + p, f'"{p}"', f" {p} "):
        resolved = ep.resolve_input(variant)
        res = s.listdir(resolved)
        assert os.path.normcase(res["path"]) == os.path.normcase(p)
        assert any(e["name"] == "hello.txt" for e in res["entries"])

    assert ep.resolve_input("~") == os.path.normpath(str(Path.home()))


@pytest.mark.skipif(sys.platform != "win32", reason="Windows GUI panel navigation")
def test_gui_panel_windows_navigation(tmp_path):
    PySide6 = pytest.importorskip("PySide6")
    assert PySide6 is not None
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    from PySide6.QtCore import QCoreApplication
    from PySide6.QtWidgets import QApplication
    from rcommander.gui.panel import LOCAL, Panel

    app = QApplication.instance() or QApplication([])
    QCoreApplication.setOrganizationName("rcommander-test")
    QCoreApplication.setApplicationName("test-win-paths")

    ep = LocalEndpoint()
    panel = Panel("test", lambda k: ep, [])
    try:
        sub = tmp_path / "sub"
        sub.mkdir()
        (sub / "f.fit").write_bytes(b"data")

        def wait_cwd(expected):
            deadline = time.time() + 5
            while time.time() < deadline:
                app.processEvents()
                if expected(panel.cwd):
                    return
                time.sleep(0.01)
            raise AssertionError(f"timed out waiting for cwd (got {panel.cwd!r})")

        # Simulate leading-slash Windows path and Explorer-quoted input.
        panel.navigate("/" + str(sub).replace("\\", "/"))
        wait_cwd(lambda c: os.path.normcase(c) == os.path.normcase(str(sub)))

        panel.navigate(f' "{tmp_path}" ')
        wait_cwd(lambda c: os.path.normcase(c) == os.path.normcase(str(tmp_path)))

        # Drive root must allow going up to the virtual '/' drives root.
        drive_root = os.path.splitdrive(str(tmp_path))[0] + "\\"
        panel.navigate(drive_root)
        wait_cwd(lambda c: os.path.normcase(c) == os.path.normcase(drive_root))
        assert ep.is_root(panel.cwd) is False
        assert panel.model.entries[0]["type"] == "up"

        panel.go_up()
        wait_cwd(lambda c: c == "/")
        assert panel.ep_key == LOCAL
        assert ep.is_root(panel.cwd) is True
        assert any(e["name"].lower() == drive_root.lower() for e in panel.model.entries)
        assert panel.model.data(panel.model.index(0, 2)) == ""
    finally:
        panel.deleteLater()
        app.processEvents()


def test_msix_askpass_staging_uses_non_vfs_user_dir(tmp_path, monkeypatch):
    import sys as _sys
    from rcommander import askpass

    monkeypatch.setattr(_sys, "platform", "win32")
    monkeypatch.setattr(askpass, "_is_msix", lambda: True)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))

    srv = askpass.AskpassServer(lambda prompt, kind: "ok")
    try:
        expected_parent = os.path.normcase(str(tmp_path / ".rcommander" / "tmp"))
        assert os.path.normcase(os.path.dirname(srv.dir)) == expected_parent
        assert srv.script.endswith("askpass.cmd")
        assert os.path.isfile(srv.script)
    finally:
        srv.close()
    assert not os.path.exists(srv.dir)


def test_msix_assets_and_manifest_template(tmp_path):
    PySide6 = pytest.importorskip("PySide6")
    assert PySide6 is not None
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    import xml.etree.ElementTree as ET
    from PySide6.QtGui import QGuiApplication, QImage
    from rcommander.gui.icon import write_msix_assets

    _app = QGuiApplication.instance() or QGuiApplication([])
    out = write_msix_assets(tmp_path / "assets")
    expected = {
        "StoreLogo.png": (50, 50),
        "Square44x44Logo.png": (44, 44),
        "Square150x150Logo.png": (150, 150),
        "Wide310x150Logo.png": (310, 150),
    }
    for name, (w, h) in expected.items():
        p = out / name
        assert p.is_file(), f"missing {p}"
        img = QImage(str(p))
        assert (img.width(), img.height()) == (w, h)

    tpl = Path(__file__).resolve().parents[1] / "packaging" / "windows" / "AppxManifest.xml.in"
    rendered = (tpl.read_text(encoding="utf-8")
                .replace("@PUBLISHER@", "CN=2bitoperations")
                .replace("@MSIX_VERSION@", "0.2.0.0"))
    root = ET.fromstring(rendered)
    xml_text = ET.tostring(root, encoding="unicode")
    assert "Microsoft.VCLibs.140.00.UWPDesktop" in xml_text
    assert "rsync-commander.exe" in xml_text


def test_bump_version_updates_pyproject_and_init(tmp_path):
    import sys as _sys
    pkg_dir = Path(__file__).resolve().parents[1] / "packaging"
    if str(pkg_dir) not in _sys.path:
        _sys.path.insert(0, str(pkg_dir))
    import bump_version

    (tmp_path / "src" / "rcommander").mkdir(parents=True)
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "rsync-commander"\nversion = "0.2.0"\n',
        encoding="utf-8",
    )
    (tmp_path / "src" / "rcommander" / "__init__.py").write_text(
        '__version__ = "0.2.0"\n',
        encoding="utf-8",
    )

    bump_version.bump_files(tmp_path, "0.2.7")
    assert 'version = "0.2.7"' in (tmp_path / "pyproject.toml").read_text(encoding="utf-8")
    assert '__version__ = "0.2.7"' in (tmp_path / "src" / "rcommander" / "__init__.py").read_text(encoding="utf-8")

    with pytest.raises(ValueError):
        bump_version.bump_files(tmp_path, "0.2.7-dev")
