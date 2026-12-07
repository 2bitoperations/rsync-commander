"""Light/dark appearance: follow the desktop's color scheme, and pick colors
that read well on whichever palette is in effect.

On GNOME, Qt's gtk3 platform theme copies GTK3's colours. GNOME's dark-style
switch (org.gnome.desktop.interface color-scheme) leaves the GTK3 theme
("Adwaita") alone, so Qt keeps a light palette and reports Light. The XDG
desktop portal publishes the real preference, so on Linux we read it and,
when Qt's palette doesn't match, request that scheme and install Fusion's
palette for it; changes are followed live. Elsewhere (macOS, Windows, or no
portal) Qt's own detection is left alone.

Colour rules for the rest of the GUI:
  * prefer palette roles (Text, PlaceholderText for de-emphasised text,
    Highlight, ...) so the platform decides;
  * status hues (error, done, active, ...) come from ``status_color()``,
    with darker shades on light backgrounds so text keeps its contrast;
  * look colours up when painting / in ``data()``, never cache them at
    import time, so a scheme change mid-session repaints correctly;
  * no colours in style sheets: they bypass the palette and never update.
"""

import sys
import weakref

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Slot
from PySide6.QtGui import QColor, QGuiApplication, QPalette

from .. import engine

PORTAL = "org.freedesktop.portal.Desktop"
PORTAL_PATH = "/org/freedesktop/portal/desktop"
SETTINGS = "org.freedesktop.portal.Settings"
APPEARANCE = "org.freedesktop.appearance"


def portal_scheme(value):
    """Map the portal's color-scheme value (org.freedesktop.appearance:
    0 no preference, 1 dark, 2 light) to Dark or Light. "No preference" is
    what GNOME reports for its default style, which is light. Anything
    unreadable gives None."""
    try:
        v = int(value)
    except (TypeError, ValueError):
        return None
    return Qt.ColorScheme.Dark if v == 1 else Qt.ColorScheme.Light


def _unwrap(v):
    """Portal replies nest variants (Read wraps twice, ReadOne once)."""
    while hasattr(v, "variant"):
        v = v.variant()
    return v


class _PortalWatcher(QObject):
    SETTLE_MS = 750   # give the platform theme a moment to follow by itself

    def __init__(self, app):
        super().__init__(app)
        from PySide6.QtDBus import QDBusConnection, QDBusInterface
        self.app = app
        self.overriding = False   # our palette is installed, not the platform's
        self.ok = False
        bus = QDBusConnection.sessionBus()
        if not bus.isConnected():
            return
        iface = QDBusInterface(PORTAL, PORTAL_PATH, SETTINGS, bus)
        if not iface.isValid():
            return
        reply = None
        for method in ("ReadOne", "Read"):   # ReadOne: portal >= 1.15 (2022)
            r = iface.call(method, APPEARANCE, "color-scheme")
            if not r.errorName() and r.arguments():
                reply = _unwrap(r.arguments()[0])
                break
        if reply is None:
            return
        self.ok = True
        self.apply(portal_scheme(reply))
        from PySide6.QtCore import SLOT
        bus.connect(PORTAL, PORTAL_PATH, SETTINGS, "SettingChanged",
                    self, SLOT("changed(QDBusMessage)"))

    def apply(self, scheme):
        """Make the app's palette match `scheme`, stepping in only if the
        platform theme hasn't (so e.g. KDE keeps its own native palette)."""
        hints = self.app.styleHints()
        if scheme is None or not hasattr(hints, "setColorScheme"):   # Qt < 6.8
            return
        want_dark = scheme == Qt.ColorScheme.Dark
        if is_dark(self.app.palette()) == want_dark and not self.overriding:
            return
        # Requesting the scheme alone is not enough under the gtk3 theme: it
        # flips the palette and then reverts to GTK's (light) one. So install
        # Fusion's palette for the scheme explicitly; an application palette
        # wins over the platform theme's.
        hints.setColorScheme(scheme)
        if want_dark:
            self.app.setPalette(self.app.style().standardPalette())
        else:
            self.app.setPalette(QPalette())   # back to the platform's palette
        self.overriding = want_dark

    @Slot("QDBusMessage")
    def changed(self, msg):
        args = msg.arguments()
        if len(args) == 3 and args[0] == APPEARANCE and args[1] == "color-scheme":
            scheme = portal_scheme(_unwrap(args[2]))
            QTimer.singleShot(self.SETTLE_MS, self, lambda: self.apply(scheme))


def follow_system_scheme(app):
    """Call once after QApplication exists. Linux/BSD only; a no-op without a
    session bus or portal."""
    if sys.platform in ("darwin", "win32"):
        return None
    if QGuiApplication.platformName() in ("offscreen", "minimal"):
        return None
    try:
        w = _PortalWatcher(app)
    except ImportError:                       # PySide6 built without QtDBus
        return None
    return w if w.ok else None


# -- colours -------------------------------------------------------------------

def is_dark(palette=None):
    p = palette or QGuiApplication.palette()
    return p.color(QPalette.Window).lightness() < 128


# Status hues: (on light background, on dark background). The light-side
# shades are dark enough to stay legible as text on white; the dark-side ones
# are the brighter originals.
_STATUS = {
    "error":   ("#b91c1c", "#ef4444"),
    "done":    ("#15803d", "#22c55e"),
    "skipped": ("#047857", "#2f9f6f"),
    "active":  ("#b45309", "#f59e0b"),
    "hashing": ("#6d28d9", "#a78bfa"),
}


def status_color(kind, palette=None):
    light, dark = _STATUS[kind]
    return QColor(dark if is_dark(palette) else light)


def muted_color(palette=None):
    """De-emphasised text (hidden files, idle workers, field labels): the
    palette's PlaceholderText, unless that is barely different from Text
    (Fusion's dark palette makes them equal), then Text blended halfway
    toward the window colour."""
    p = palette or QGuiApplication.palette()
    text, ph = p.color(QPalette.Text), p.color(QPalette.PlaceholderText)
    if abs(text.lightness() - ph.lightness()) >= 48:
        return ph
    return mix(text, p.color(QPalette.Window), 0.45)


# Block-map / progress-bar fills. These are areas, not text; on a light
# background "unchecked"/"pending" need to be light greys (dark slabs read as
# "something is here"), and "identical" a light green so it still differs
# from "sent".
_BLOCKS_DARK = {
    engine.B_UNKNOWN: "#3a3f47", engine.B_PENDING: "#6b7280",
    engine.B_HASHING: "#a78bfa", engine.B_SAME: "#2f6f4f",
    engine.B_ACTIVE: "#f59e0b", engine.B_DONE: "#22c55e",
    engine.B_FAILED: "#ef4444",
}
_BLOCKS_LIGHT = {
    engine.B_UNKNOWN: "#d1d5db", engine.B_PENDING: "#9ca3af",
    engine.B_HASHING: "#a78bfa", engine.B_SAME: "#6ee7b7",
    engine.B_ACTIVE: "#f59e0b", engine.B_DONE: "#16a34a",
    engine.B_FAILED: "#ef4444",
}


def block_color(state, palette=None):
    return QColor((_BLOCKS_DARK if is_dark(palette) else _BLOCKS_LIGHT)[state])


# -- widgets whose colours must be re-applied when the palette changes --------

_tracked = weakref.WeakKeyDictionary()   # widget -> callable(widget)


class _Refresher(QObject):
    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.ApplicationPaletteChange and obj is QGuiApplication.instance():
            for w, fn in list(_tracked.items()):
                try:
                    fn(w)
                except RuntimeError:          # C++ side already gone
                    _tracked.pop(w, None)
        return False


_refresher = None


def _track(widget, fn):
    global _refresher
    app = QGuiApplication.instance()
    if _refresher is None and app is not None:
        _refresher = _Refresher(app)
        app.installEventFilter(_refresher)
    _tracked[widget] = fn
    fn(widget)


def set_text_kind(widget, kind):
    """Colour a label's text: None (normal), "muted", or a status kind
    ("error", ...). Follows palette changes."""
    if widget.property("rcTextKind") == (kind or ""):
        return                                    # unchanged: avoid palette churn
    widget.setProperty("rcTextKind", kind or "")
    _tracked.pop(widget, None)
    if kind is None:
        widget.setForegroundRole(QPalette.WindowText)
        widget.setPalette(QPalette())             # drop any earlier override
        return
    def apply(w):
        p = QPalette()                            # fresh: inherits the app palette
        c = muted_color() if kind == "muted" else status_color(kind)
        p.setColor(QPalette.WindowText, c)
        p.setColor(QPalette.Text, c)
        w.setPalette(p)
    widget.setForegroundRole(QPalette.WindowText)
    _track(widget, apply)


def mix(a, b, t):
    """Blend colour a toward b by t (0..1)."""
    return QColor.fromRgbF(a.redF() + (b.redF() - a.redF()) * t,
                           a.greenF() + (b.greenF() - a.greenF()) * t,
                           a.blueF() + (b.blueF() - a.blueF()) * t)


def set_dim_selection(view, dim):
    """Show a view's selection subdued (the inactive panel) or normally."""
    if view.property("rcDimSelection") == dim:
        return
    view.setProperty("rcDimSelection", dim)
    _tracked.pop(view, None)
    if not dim:
        view.setPalette(QPalette())
        return

    def apply(v):
        app_p = QGuiApplication.palette()
        p = QPalette()
        soft = mix(app_p.color(QPalette.Highlight), app_p.color(QPalette.Base), 0.55)
        for group in (QPalette.Active, QPalette.Inactive):
            p.setColor(group, QPalette.Highlight, soft)
            p.setColor(group, QPalette.HighlightedText, app_p.color(QPalette.Text))
        v.setPalette(p)
    _track(view, apply)
