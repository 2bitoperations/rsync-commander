"""Main window: two panels on top, transfers below, NC-style function keys."""

import dataclasses
import os
import sys
import threading

from PySide6.QtCore import QLoggingCategory, QObject, QSettings, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog,
                               QDialogButtonBox, QFormLayout, QHBoxLayout, QInputDialog,
                               QLabel, QLineEdit, QMainWindow, QMessageBox, QProgressDialog,
                               QPushButton,
                               QSpinBox, QSplitter, QVBoxLayout, QWidget)

from .. import engine
from ..endpoint import LocalEndpoint, RemoteEndpoint, browse_call, ssh_config_hosts
from . import theme
from .panel import LOCAL, Panel
from .transfers import JobManager, TransfersPane
from .util import run_async


class PromptBridge(QObject):
    """Shows ssh prompts (relayed by askpass from another thread) as dialogs on
    the UI thread and hands the answer back."""
    _ask = Signal(str, str, object)

    def __init__(self, parent):
        super().__init__(parent)
        self.parent_widget = parent
        self._ask.connect(self._show, Qt.QueuedConnection)

    def ask_blocking(self, prompt, kind):
        box = {"ev": threading.Event()}
        self._ask.emit(prompt, kind, box)
        box["ev"].wait()
        return box.get("v")

    def _show(self, prompt, kind, box):
        w, text = self.parent_widget, prompt.strip()
        try:
            if kind in ("secret", "text"):
                v, ok = QInputDialog.getText(
                    w, "ssh", text,
                    QLineEdit.Password if kind == "secret" else QLineEdit.Normal)
                box["v"] = v if ok else None
            elif kind == "confirm":
                r = QMessageBox.question(w, "ssh", text)
                box["v"] = "yes" if r == QMessageBox.Yes else None
            else:
                QMessageBox.information(w, "ssh", text)
                box["v"] = "ok"
        finally:
            box["ev"].set()


class CopyDialog(QDialog):
    def __init__(self, parent, count, src_label, dst_ep_key, dst_dir, opts):
        super().__init__(parent)
        self.setWindowTitle("Copy")
        what = f"{count} item{'s' if count != 1 else ''}"
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"Copy {what} from <b>{src_label}</b><br>into "
                             f"<b>{dst_ep_key}</b>:"))
        self.target = QLineEdit(dst_dir)
        self.target.setMinimumWidth(480)
        lay.addWidget(self.target)
        form = QFormLayout()
        self.checksum = QCheckBox("compare existing files block-by-block (SHA-1)")
        self.checksum.setChecked(opts.checksum)
        self.checksum.setToolTip("Off: files with identical size and mtime are skipped "
                                 "without reading them")
        self.workers = QSpinBox(minimum=1, maximum=32, value=opts.workers)
        self.workers.setToolTip("Parallel ssh streams. More streams help on high-latency links.")
        self.bs = QComboBox()
        for mb in (1, 2, 4, 8, 16, 32):
            self.bs.addItem(f"{mb} MiB", mb << 20)
        self.bs.setCurrentIndex(max(0, self.bs.findData(opts.block_size)))
        self.compress = QComboBox()
        self.compress.addItem("zstd", "zstd")
        self.compress.addItem("gzip", "gzip")
        self.compress.addItem("none", "none")
        self.compress.setCurrentIndex(max(0, self.compress.findData(opts.compression)))
        self.compress.setToolTip(
            "Compresses blocks on network legs only, and only when a block shrinks by over 8%.\n"
            "FITS subs typically go to 35-50%. zstd falls back to gzip on hosts without it\n"
            "(see `rsync-commander install-zstd HOST`).")
        self.level = QSpinBox(minimum=0, maximum=19, value=opts.level)
        self.level.setSpecialValueText("default")
        self.level.setToolTip("0 = default (gzip 1, zstd 3). gzip max 9, zstd max 19.\n"
                              "Higher squeezes a few % more but costs CPU on the sending side.")
        self.compress.currentIndexChanged.connect(
            lambda _i: self.level.setEnabled(self.compress.currentData() != "none"))
        self.level.setEnabled(opts.compression != "none")
        crow = QHBoxLayout()
        crow.addWidget(self.compress)
        crow.addWidget(QLabel("level"))
        crow.addWidget(self.level)
        crow.addStretch(1)
        form.addRow("Verify:", self.checksum)
        form.addRow("Streams:", self.workers)
        form.addRow("Block size:", self.bs)
        form.addRow("Compression:", crow)
        self.fwd = QCheckBox("box-to-box: forward my ssh agent to the source box")
        self.fwd.setChecked(opts.forward_agent)
        self.fwd.setToolTip(
            "NAS-to-NAS copies go straight from one box to the other. The source box\n"
            "needs to log in to the destination: with its own ssh key, or (if checked)\n"
            "with your forwarded agent, which root on that box could use meanwhile.\n"
            "If neither works the copy is relayed through this machine.")
        form.addRow("", self.fwd)
        self.inplace = QCheckBox("update existing files in place (no temp copy)")
        self.inplace.setChecked(opts.inplace)
        self.inplace.setToolTip("Update existing files by writing changed blocks straight into them,\ninstead of into a temp copy renamed over them. Saves copying the whole\nold file first where the disk can't clone (ext4, exFAT, HFS+; APFS and\nbtrfs clone for free). Until the copy finishes the file is part old,\npart new, and programs that have it open see it change.\nNew, small and hard-linked files still use a temp file.")
        form.addRow("", self.inplace)
        lay.addLayout(form)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Copy")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def options(self):
        return engine.Options(block_size=self.bs.currentData(), workers=self.workers.value(),
                              checksum=self.checksum.isChecked(),
                              compression=self.compress.currentData(),
                              level=self.level.value(),
                              forward_agent=self.fwd.isChecked(),
                              inplace=self.inplace.isChecked())


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("rsync-commander")
        self.settings = QSettings()
        self.endpoints = {LOCAL: LocalEndpoint()}
        hosts = ssh_config_hosts()
        self.opts = engine.Options(
            workers=int(self.settings.value("opts/workers", 4)),
            block_size=int(self.settings.value("opts/block_size", 4 << 20)),
            checksum=self.settings.value("opts/checksum", "true") in (True, "true"),
            compression=str(self.settings.value("opts/compression", "zstd")),
            level=int(self.settings.value("opts/level", 0)),
            inplace=self.settings.value("opts/inplace", "false") in (True, "true"))

        self._prompts = PromptBridge(self)
        self._zstd_declined = set()   # hosts the user chose gzip for (this session)
        self.left = Panel("left", self.endpoint, hosts, auth=self.authenticate)
        self.right = Panel("right", self.endpoint, hosts, auth=self.authenticate)
        self.active = self.left
        for p in (self.left, self.right):
            p.drop_requested.connect(lambda key, paths, dst, p=p: self.copy(key, paths, p, dst))
            p.focused.connect(self._set_active)

        top = QSplitter(Qt.Horizontal)
        top.addWidget(self.left)
        top.addWidget(self.right)
        max_conc = max(1, int(self.settings.value("queue/max_concurrent", 1)))
        self.mgr = JobManager(max_concurrent=max_conc)
        self.transfers = TransfersPane(self.mgr)
        self.transfers.spin_concurrent.valueChanged.connect(
            lambda v: self.settings.setValue("queue/max_concurrent", v))
        self.transfers.job_completed.connect(self._job_done)
        main = QSplitter(Qt.Vertical)
        main.addWidget(top)
        main.addWidget(self.transfers)
        main.setSizes([420, 380])

        keys = QHBoxLayout()
        keys.setContentsMargins(4, 0, 4, 2)
        for label, fn in (("F5 Copy", self.copy_selected), ("F6 Rename", self.rename),
                          ("F7 MkDir", self.mkdir), ("F8 Delete", self.delete),
                          ("Ctrl+R Refresh", lambda: self.active.refresh()),
                          ("Ctrl+U Swap", self.swap), ("Tab Switch panel", self.switch)):
            b = QPushButton(label)
            b.setFocusPolicy(Qt.NoFocus)
            b.clicked.connect(fn)
            keys.addWidget(b)
        keys.addStretch(1)
        central = QWidget()
        cl = QVBoxLayout(central)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.addWidget(main, 1)
        cl.addLayout(keys)
        self.setCentralWidget(central)

        for seq, fn in (("F5", self.copy_selected), ("F6", self.rename), ("F7", self.mkdir),
                        ("F8", self.delete), ("Ctrl+R", lambda: self.active.refresh()),
                        ("Ctrl+U", self.swap), ("F10", self.close)):
            sc = QShortcut(QKeySequence(seq), self)
            sc.setContext(Qt.WindowShortcut)
            sc.activated.connect(fn)
        # Keys that mean something else in text fields only act on the file lists.
        for p in (self.left, self.right):
            for seq, fn in (("Delete", self.delete), ("Tab", self.switch)):
                sc = QShortcut(QKeySequence(seq), p.view)
                sc.setContext(Qt.WidgetShortcut)
                sc.activated.connect(fn)

        geo = self.settings.value("geometry")
        if geo:
            self.restoreGeometry(geo)
        else:
            self.resize(1300, 900)
        self.left.restore()
        self.right.restore()
        self.left.view.setFocus()

    # -- endpoints -----------------------------------------------------------
    def endpoint(self, key):
        ep = self.endpoints.get(key)
        if ep is None:
            ep = self.endpoints[key] = RemoteEndpoint(key)
        return ep

    def authenticate(self, ep):
        """Worker thread: key auth if it works, else ONE master connection whose
        prompts appear as dialogs. No-op once done for this endpoint."""
        if isinstance(ep, RemoteEndpoint):
            ep.ensure_auth(prompter=self._prompts.ask_blocking)

    def other(self, panel):
        return self.right if panel is self.left else self.left

    def _set_active(self, p):
        self.active = p
        p.set_active(True)
        self.other(p).set_active(False)

    def switch(self):
        self.other(self.active).view.setFocus()

    def swap(self):
        lk, lp = self.left.ep_key, self.left.cwd
        rk, rp = self.right.ep_key, self.right.cwd
        self.left.history[rk] = rp
        self.right.history[lk] = lp
        self.left.set_endpoint(rk)
        self.right.set_endpoint(lk)

    # -- operations ----------------------------------------------------------
    def copy_selected(self):
        src = self.active
        paths = src.selected_paths()
        if paths:
            dst = self.other(src)
            self.copy(src.ep_key, paths, dst, dst.cwd)

    def copy(self, src_key, paths, dst_panel, dst_dir):
        src_ep, dst_ep = self.endpoint(src_key), self.endpoint(dst_panel.ep_key)
        dlg = CopyDialog(self, len(paths), src_key + ":" + src_ep.dirname(paths[0]),
                         dst_panel.ep_key, dst_dir, self.opts)
        if dlg.exec() != QDialog.Accepted:
            dlg.deleteLater()
            return
        opts = dlg.options()
        self.opts = opts
        for k, v in (("workers", opts.workers), ("block_size", opts.block_size),
                     ("checksum", opts.checksum), ("compression", opts.compression),
                     ("level", opts.level), ("inplace", opts.inplace)):
            self.settings.setValue(f"opts/{k}", v)
        target_raw = dlg.target.text()
        target = dst_ep.resolve_input(target_raw, dst_dir) if target_raw.strip() else dst_dir
        dlg.deleteLater()      # don't keep one dialog per copy alive until quit
        if dst_ep.is_windows and dst_ep.normpath(target) == "/":
            QMessageBox.warning(self, "Copy", "Select a drive or folder first.")
            return

        def start(o):
            job = engine.Job(src_ep, paths, dst_ep, target, o)
            job.dst_key = dst_panel.ep_key
            self.mgr.add(job)
        self._ensure_zstd(src_ep, dst_ep, opts, start)

    # -- zstd on the remote ends ----------------------------------------------
    def _ensure_zstd(self, src_ep, dst_ep, opts, start):
        """zstd asked for but a remote end lacks it: offer to install the helper
        there, or fall back to gzip. Then start(opts)."""
        from ..helpers import zstd_missing
        if opts.compression != "zstd":
            start(opts)
            return

        def checked(missing, ex):
            if ex or not missing:     # can't check (the job will report it) / all fine
                start(opts)
                return
            gzip = dataclasses.replace(opts, compression="gzip")
            missing = [e for e in missing if e.host not in self._zstd_declined]
            if not missing:           # already chose gzip for these hosts
                start(gzip)
                return
            hosts = ", ".join(e.host for e in missing)
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Question)
            box.setWindowTitle("zstd not available")
            box.setText(f"zstd compression was requested, but {hosts} can't do zstd.")
            box.setInformativeText(
                "rsync-commander can install it: it downloads the Python `zstandard` "
                f"package here and unpacks it into ~/.rcommander/lib on {hosts} "
                "(no root, no pip; remove with rm -rf ~/.rcommander).\n\n"
                "Or send this transfer with gzip (zlib) instead.")
            inst = box.addButton("Install zstd", QMessageBox.AcceptRole)
            fall = box.addButton("Fall back to gzip (zlib)", QMessageBox.DestructiveRole)
            box.addButton(QMessageBox.Cancel)
            box.setDefaultButton(inst)
            box.exec()
            clicked = box.clickedButton()
            box.deleteLater()
            if clicked is fall:
                self._zstd_declined.update(e.host for e in missing)
                start(gzip)
            elif clicked is inst:
                self._install_zstd(missing, lambda: start(opts), lambda: start(gzip))
        run_async(lambda: zstd_missing(src_ep, dst_ep, opts), checked)

    def _install_zstd(self, eps, on_ok, on_fallback):
        from ..helpers import install_zstd
        hosts = ", ".join(e.host for e in eps)
        prog = QProgressDialog(f"Installing zstd on {hosts}…", None, 0, 0, self)
        prog.setWindowTitle("rsync-commander")
        prog.setWindowModality(Qt.WindowModal)
        prog.setMinimumDuration(0)
        prog.show()

        def work():
            bad = [e.host for e in eps if not install_zstd(e, log=lambda m: None)]
            if bad:
                raise RuntimeError(f"zstd still not available on {', '.join(bad)}")

        def done(_r, ex):
            prog.close()
            prog.deleteLater()
            if ex is None:
                on_ok()
                return
            r = QMessageBox.warning(
                self, "zstd install failed", f"Installing zstd on {hosts} failed:\n{ex}\n\n"
                "Send this transfer with gzip (zlib) instead?",
                QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Yes)
            if r == QMessageBox.Yes:
                on_fallback()
        run_async(work, done)

    def _job_done(self, job):
        for p in (self.left, self.right):
            if p.ep_key == getattr(job, "dst_key", None):
                ep = p.endpoint
                cwd = ep.normpath(p.cwd)
                dst = ep.normpath(job.dst_dir)
                if cwd == dst or cwd.startswith(dst.rstrip("/\\") + ep.pathmod.sep):
                    p.refresh()

    def _run_op(self, panel, label, fn):
        ep = panel.endpoint
        panel._set_status(f"{label}…")

        def done(_r, ex):
            if ex:
                QMessageBox.warning(self, "rsync-commander", f"{label} failed:\n{ex}")
            panel.refresh()
        run_async(lambda: browse_call(ep, fn), done)

    def mkdir(self):
        p = self.active
        if p.endpoint.is_windows and p.endpoint.normpath(p.cwd) == "/":
            p._set_status("Select a drive or folder first.", error=True)
            return
        name, ok = QInputDialog.getText(self, "Make directory", f"New directory in {p.cwd}:")
        if ok and name.strip():
            path = p.join(name.strip())
            self._run_op(p, f"mkdir {path}", lambda s: s.mkdir(path))
            p.history[p.ep_key] = p.cwd

    def rename(self):
        p = self.active
        paths = p.selected_paths()
        if len(paths) != 1:
            return
        old = paths[0]
        ep = p.endpoint
        old_name = ep.basename(old)
        name, ok = QInputDialog.getText(self, "Rename", f"Rename {old_name} to:",
                                        text=old_name)
        if ok and name.strip() and name.strip() != old_name:
            new = ep.join(ep.dirname(old), name.strip())
            self._run_op(p, f"rename {old}", lambda s: s.rename(old, new))

    def delete(self):
        p = self.active
        paths = p.selected_paths()
        if not paths:
            return
        ep = p.endpoint
        names = "\n".join(ep.basename(x) for x in paths[:12])
        if len(paths) > 12:
            names += f"\n… and {len(paths) - 12} more"
        r = QMessageBox.question(
            self, "Delete",
            f"Permanently delete {len(paths)} item(s) on {p.ep_key}:{p.cwd}?\n\n{names}",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if r == QMessageBox.Yes:
            def fn(s):
                for x in paths:
                    s.delete(x)
            self._run_op(p, f"delete {len(paths)} item(s)", fn)

    def shutdown(self):
        """Quiesce before teardown: no timers, no job callbacks into widgets."""
        self.transfers.timer.stop()
        for j in self.mgr.jobs:
            j.on_finished = None
            if j.t_start is not None and j.state not in engine.J_TERMINAL:
                j.cancel()

    def closeEvent(self, ev):
        running = [j for j in self.mgr.jobs if j.t_start is not None and not j.cancelled
                   and j.state not in engine.J_TERMINAL]
        if running and confirm_quit():
            prompt = ("Transfers are running. Cancel them and quit?\n"
                      "(They can be resumed later: partial files are kept.)"
                      if len(running) > 1 else
                      "A transfer is running. Cancel it and quit?\n"
                      "(It can be resumed later: partial files are kept.)")
            r = QMessageBox.question(self, "Quit", prompt)
            if r != QMessageBox.Yes:
                ev.ignore()
                return
            for j in running:
                j.cancel()
        self.settings.setValue("geometry", self.saveGeometry())
        for ep in self.endpoints.values():
            ep.close()
        ev.accept()


APP_NAME = "rsync-commander"


def confirm_quit():
    """Ask before quitting with transfers running, except under automation
    (RC_NO_CONFIRM=1), where a modal dialog would just hang the run."""
    return os.environ.get("RC_NO_CONFIRM", "") in ("", "0")


def run():
    from . import macos
    from .icon import app_icon
    macos.set_bundle_name(APP_NAME)          # menu bar title (must precede QApplication)
    # The macOS accessibility bridge caches table row counts and, when an AX
    # client (VoiceOver, window managers, automation tools) asks before its
    # cache catches up, logs "Cell requested for row N is out of bounds ...
    # Resizing table model" and refreshes itself. Harmless; QT_LOGGING_RULES
    # can turn it back on.
    QLoggingCategory.setFilterRules("qt.accessibility.table.warning=false")
    app = QApplication.instance() or QApplication(sys.argv)
    app.setOrganizationName("2bitoperations")
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setDesktopFileName(APP_NAME)         # Linux: match rsync-commander.desktop
    app.setWindowIcon(app_icon())            # also the macOS Dock / Cmd-Tab icon
    app._scheme_watcher = theme.follow_system_scheme(app)   # Linux: dark mode via portal
    macos.set_display_name(APP_NAME)         # Dock / Cmd-Tab name instead of "python3.x"
    w = MainWindow()
    w.show()
    rc = app.exec()
    _teardown(app, w)
    return rc


def _teardown(app, w):
    """Destroy every widget while QApplication still exists, in Qt's own order.

    Otherwise PySide deletes leftover widget wrappers at interpreter exit
    (PySide::destroyQCoreApplication) in arbitrary order, and on quit that
    crashed with a double delete of a QComboBox (SIGSEGV in QObject::~QObject).
    Deleting the window from the C++ side takes all its children with it and
    invalidates their Python wrappers, so the exit-time sweep finds no widgets.
    """
    import shiboken6
    from . import util
    util.shutdown()
    if shiboken6.isValid(w):
        w.shutdown()
        shiboken6.delete(w)
    for tl in list(app.topLevelWidgets()):
        if shiboken6.isValid(tl):
            shiboken6.delete(tl)
    app.processEvents()
