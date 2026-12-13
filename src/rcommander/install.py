"""`rsync-commander install-app`: a launcher with a proper name and icon.

macOS: ~/Applications/rsync-commander.app, a small bundle whose executable is a
       shell script that runs this checkout through uv. It can go in Spotlight,
       the Dock and Launchpad.
Linux: ~/.local/share/applications/rsync-commander.desktop plus a hicolor icon.
Windows: %APPDATA%\\Microsoft\\Windows\\Start Menu\\Programs\\rsync-commander.lnk
         plus %LOCALAPPDATA%\\rsync-commander\\rsync-commander.ico.

The launcher runs `uv run --project <this checkout>` (or the installed tool),
so it always uses the current code. Run install-app again if the checkout moves.
"""

import os
import plistlib
import shlex
import shutil
import struct
import subprocess
import sys
from pathlib import Path

from . import __version__

NAME = "rsync-commander"
BUNDLE_ID = "io.github.2bitoperations.rsync-commander"
ASSETS = Path(__file__).resolve().parent / "assets"
LSREGISTER = ("/System/Library/Frameworks/CoreServices.framework/Frameworks/"
              "LaunchServices.framework/Support/lsregister")


def _project_root():
    root = Path(__file__).resolve().parents[2]
    if not (root / "pyproject.toml").exists():
        raise SystemExit("install-app must be run from a source checkout")
    return root


def _launch_cmd():
    if getattr(sys, "frozen", False):   # AppImage / bundled binary: launch it directly
        return [os.environ.get("APPIMAGE") or sys.executable]
    uv = shutil.which("uv")
    if not uv:
        raise SystemExit("uv not found on PATH")
    return [uv, "run", "--project", str(_project_root()), NAME]


def install_macos(dest=None):
    if getattr(sys, "frozen", False):
        raise SystemExit("this is already the standalone app; drag it to /Applications "
                         "(use `install-cli` to put the command on your PATH)")
    app = Path(dest or Path.home() / "Applications") / f"{NAME}.app"
    if app.exists():
        shutil.rmtree(app)
    (app / "Contents" / "MacOS").mkdir(parents=True)
    (app / "Contents" / "Resources").mkdir()
    shutil.copy(ASSETS / "icon.icns", app / "Contents" / "Resources" / "icon.icns")
    exe = app / "Contents" / "MacOS" / NAME
    # Finder-launched apps get a minimal PATH: give ssh/zstd the usual places.
    exe.write_text(
        "#!/bin/sh\n"
        'export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"\n'
        f"exec {shlex.join(_launch_cmd())} \"$@\"\n")
    exe.chmod(0o755)
    with open(app / "Contents" / "Info.plist", "wb") as f:
        plistlib.dump({
            "CFBundleName": NAME,
            "CFBundleDisplayName": NAME,
            "CFBundleIdentifier": BUNDLE_ID,
            "CFBundleExecutable": NAME,
            "CFBundleIconFile": "icon",
            "CFBundlePackageType": "APPL",
            "CFBundleShortVersionString": __version__,
            "CFBundleVersion": __version__,
            "LSMinimumSystemVersion": "11.0",
            "NSHighResolutionCapable": True,
        }, f)
    if os.path.exists(LSREGISTER):
        subprocess.run([LSREGISTER, "-f", str(app)], check=False)
    return app


def install_linux():
    from PySide6.QtGui import QGuiApplication
    from .gui.icon import render
    _app = QGuiApplication.instance() or QGuiApplication([NAME])  # noqa: F841
    share = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    for s in (32, 64, 128, 256, 512):
        d = share / "icons" / "hicolor" / f"{s}x{s}" / "apps"
        d.mkdir(parents=True, exist_ok=True)
        render(s).save(str(d / f"{NAME}.png"))
    desk = share / "applications" / f"{NAME}.desktop"
    desk.parent.mkdir(parents=True, exist_ok=True)
    desk.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={NAME}\n"
        "Comment=Dual-panel file commander with block-level ssh sync\n"
        f"Exec={shlex.join(_launch_cmd())}\n"
        f"Icon={NAME}\n"
        f"StartupWMClass={NAME}\n"
        "Categories=Utility;FileTransfer;Network;\n"
        "Terminal=false\n")
    for tool in (["update-desktop-database", str(desk.parent)],
                 ["gtk-update-icon-cache", "-q", str(share / "icons" / "hicolor")]):
        if shutil.which(tool[0]):
            subprocess.run(tool, check=False)
    return desk


def _write_ico_fallback(png_path, dest):
    """Stdlib-only PNG-in-ICO wrapper for CLI-only installs without PySide6."""
    data = Path(png_path).read_bytes()
    header = struct.pack("<HHH", 0, 1, 1)
    entry = struct.pack("<BBBBHHII", 0, 0, 0, 0, 1, 32, len(data), 22)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(header + entry + data)


def install_windows():
    data_dir = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")) / NAME
    data_dir.mkdir(parents=True, exist_ok=True)
    ico = data_dir / f"{NAME}.ico"
    try:
        from PySide6.QtGui import QGuiApplication
        from .gui.icon import write_ico
        _app = QGuiApplication.instance() or QGuiApplication([NAME])  # noqa: F841
        write_ico(ico)
    except ImportError:
        _write_ico_fallback(ASSETS / "icon.png", ico)

    if getattr(sys, "frozen", False):
        target = sys.executable
        args = ""
    else:
        exe = shutil.which(NAME)
        if exe:
            target = exe
            args = ""
        else:
            cmd = _launch_cmd()
            target = cmd[0]
            args = subprocess.list2cmdline(cmd[1:])

    start_menu = (Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
                  / "Microsoft" / "Windows" / "Start Menu" / "Programs")
    start_menu.mkdir(parents=True, exist_ok=True)
    lnk = start_menu / f"{NAME}.lnk"

    def ps_q(s):
        return "'" + str(s).replace("'", "''") + "'"

    ps = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$sc = $ws.CreateShortcut({ps_q(lnk)}); "
        f"$sc.TargetPath = {ps_q(target)}; "
        f"$sc.Arguments = {ps_q(args)}; "
        f"$sc.IconLocation = {ps_q(f'{ico},0')}; "
        "$sc.Description = 'Dual-panel file commander with block-level ssh sync'; "
        "$sc.Save()"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True)
    return lnk


def install_app():
    if sys.platform == "darwin":
        return install_macos()
    if sys.platform.startswith("linux"):
        return install_linux()
    if sys.platform == "win32":
        return install_windows()
    raise SystemExit(f"unsupported platform {sys.platform}")


def install_cli(bindir="~/.local/bin"):
    """Symlink the running binary into bindir. Meant for frozen builds (the .app or
    AppImage). In a checkout, `uv tool install .` is the better option."""
    if sys.platform == "win32":
        if getattr(sys, "frozen", False):
            d = Path(bindir).expanduser()
            d.mkdir(parents=True, exist_ok=True)
            shim = d / f"{NAME}.cmd"
            shim.write_text(f'@echo off\r\n"{sys.executable}" %*\r\n', encoding="utf-8")
            return f"installed {shim} -> {sys.executable}"
        raise SystemExit("on Windows from a checkout, run .\\install.ps1 (or `uv tool install -e .[gui]`)")
    if getattr(sys, "frozen", False):
        target = Path(os.environ.get("APPIMAGE") or sys.executable)
    else:
        target = shutil.which(NAME)
        if not target:
            raise SystemExit("not a frozen build and rsync-commander is not on PATH; "
                             "in a checkout use `uv tool install .`")
        target = Path(target)
    d = Path(bindir).expanduser()
    d.mkdir(parents=True, exist_ok=True)
    link = d / NAME
    if link.is_symlink() or link.exists():
        link.unlink()
    link.symlink_to(target)
    on_path = str(d) in os.environ.get("PATH", "").split(os.pathsep)
    return f"linked {link} -> {target}" + ("" if on_path else f"\n(add {d} to your PATH)")
