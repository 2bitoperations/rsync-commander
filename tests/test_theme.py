"""GUI colours follow light/dark: portal mapping, palette-derived colours, and
widgets that re-colour when the application palette changes."""
import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QColor, QPalette  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QTreeView  # noqa: E402

from rcommander import engine  # noqa: E402
from rcommander.gui import theme  # noqa: E402


@pytest.fixture(scope="module")
def app():
    a = QApplication.instance() or QApplication([])
    a.setStyle("Fusion")
    yield a
    a.setPalette(QPalette())


def _light(app):
    app.setPalette(_pal("#f5f5f5", "#000000"))
    app.processEvents()


def _dark(app):
    app.setPalette(_pal("#323232", "#f0f0f0"))
    app.processEvents()


def _pal(window, text):
    p = QPalette(QColor(window))   # derives the other roles from the window colour
    p.setColor(QPalette.Window, QColor(window))
    p.setColor(QPalette.Base, QColor(window))
    p.setColor(QPalette.Text, QColor(text))
    p.setColor(QPalette.WindowText, QColor(text))
    p.setColor(QPalette.PlaceholderText, QColor(text))   # like Fusion's dark palette
    return p


def test_portal_scheme_mapping():
    assert theme.portal_scheme(1) == Qt.ColorScheme.Dark
    assert theme.portal_scheme(2) == Qt.ColorScheme.Light
    assert theme.portal_scheme(0) == Qt.ColorScheme.Light   # GNOME "default"
    assert theme.portal_scheme(None) is None
    assert theme.portal_scheme("junk") is None


def test_unwrap_nested_variants():
    class V:
        def __init__(self, v):
            self.v = v

        def variant(self):
            return self.v
    assert theme._unwrap(V(V(1))) == 1
    assert theme._unwrap(2) == 2


def test_no_portal_offscreen(app):
    assert theme.follow_system_scheme(app) is None


def test_status_and_block_colors_follow_palette(app):
    _light(app)
    assert not theme.is_dark()
    light_err = theme.status_color("error")
    light_unknown = theme.block_color(engine.B_UNKNOWN)
    _dark(app)
    assert theme.is_dark()
    assert theme.status_color("error") != light_err
    # light scheme: darker text shades; unchecked blocks are light grey there
    assert light_err.lightness() < theme.status_color("error").lightness()
    assert light_unknown.lightness() > theme.block_color(engine.B_UNKNOWN).lightness()


def test_muted_differs_from_text_even_if_placeholder_equals_text(app):
    for setup in (_light, _dark):
        setup(app)
        p = app.palette()
        assert abs(theme.muted_color().lightness() - p.color(QPalette.Text).lightness()) > 40


def test_labels_and_views_recolor_on_palette_change(app):
    lab, plain, view = QLabel("e"), QLabel("p"), QTreeView()
    theme.set_text_kind(lab, "error")
    theme.set_text_kind(plain, "muted")
    theme.set_dim_selection(view, True)
    _light(app)
    l_err = lab.palette().color(QPalette.WindowText)
    l_muted = plain.palette().color(QPalette.WindowText)
    l_sel = view.palette().color(QPalette.Highlight)
    _dark(app)
    assert lab.palette().color(QPalette.WindowText) == theme.status_color("error") != l_err
    assert plain.palette().color(QPalette.WindowText) == theme.muted_color() != l_muted
    assert view.palette().color(QPalette.Highlight) != l_sel
    # back to normal: the override is dropped and the widget follows the app
    theme.set_text_kind(lab, None)
    theme.set_dim_selection(view, False)
    assert lab.palette().color(QPalette.WindowText) == app.palette().color(QPalette.WindowText)
    assert view.palette().color(QPalette.Highlight) == app.palette().color(QPalette.Highlight)


def test_files_model_state_color_tracks_scheme(app):
    from rcommander.gui.transfers import FilesModel
    assert set(FilesModel.STATE_COLORS.values()) <= set(theme._STATUS)
