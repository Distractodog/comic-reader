"""Light and dark palettes and the shared app-level stylesheet generator."""
from __future__ import annotations

import sys
from pathlib import Path

from PyQt6.QtCore import QPoint, Qt, QVariantAnimation
from PyQt6.QtGui import QColor, QFont, QPalette, QPixmap, QRegion
from PyQt6.QtWidgets import QMenu, QMessageBox, QProxyStyle, QStyle

import motion
from app_info import windows_has_font

LIGHT: dict = {
    "app_bg":           "#faf4f4",  # content area — near white with warmth
    "rail_hover":       "#a88888", "rail_pressed": "#987878",
    "rail_on_hover":    "#a52f2f", "rail_on_pressed": "#bb4545",
    "hamburger_hover":  "#a52f2f", "hamburger_pressed": "#bb4545",
    "sidebar_bg":       "#b89898",  # sidebar — distinctly darker rose-grey
    "header_bg":        "#b89898",  # header bar — matches sidebar (unified chrome)
    "border":           "#a88080",
    "accent":           "#8f1d1d",
    "accent_dark":      "#8f1d1d",
    "text":             "#2a1818",
    "text_secondary":   "#6a4040",
    "tile_bg":          "#faf4f4",
    "cover_bg":         "#e4d4d4",
    "hover_overlay":    (100, 30, 30, 25),
    "progress_track":   "#c8aaaa",
    "progress_fill":    "#7a2020",
    "placeholder_fg":   "#c0a8a8",
    "hover_bg":         "#c0a0a0",
    "btn_color":        "#faf4f4",   # light text on darker sidebar
    "btn_hover_bg":     "#a07878",
    "btn_hover_color":  "#ffffff",
    "btn_pressed":      "#7a2020",
    "btn_disabled":     "#c8b0b0",
    "logo_bg":          "#7a2020",
    "logo_color":       "#ffffff",
    "reader_bar_bg":    "#b89898",
    "scrollbar_bg":     "#b89898",
    "scrollbar_handle": "#906060",
    "scrollbar_hover":  "#7a4848",
    "input_bg":         "#ffffff",
    "selection_bg":     "#7a2020",
}

DARK: dict = {
    "app_bg":           "#000000",
    "rail_hover":       "#404040", "rail_pressed": "#606060",
    "rail_on_hover":    "#ab2020", "rail_on_pressed": "#cb4040",
    "hamburger_hover":  "#333333", "hamburger_pressed": "#666666",
    "sidebar_bg":       "#000000",
    "header_bg":        "#000000",
    "border":           "#333333",
    "accent":           "#c10606",
    "accent_dark":      "#8b0000",  # the rail item you are on
    "text":             "#ffffff",
    "text_secondary":   "#999999",
    "tile_bg":          "#000000",
    "cover_bg":         "#1a1a1a",
    "hover_overlay":    (255, 255, 255, 22),
    "progress_track":   "#6b6b6b",
    "progress_fill":    "#c10606",
    "placeholder_fg":   "#777777",
    "hover_bg":         "#3d3d3d",
    "btn_color":        "#ffffff",
    "btn_hover_bg":     "#3d3d3d",
    "btn_hover_color":  "#ffffff",
    "btn_pressed":      "#c10606",
    "btn_disabled":     "#5c5c5c",
    "logo_bg":          "#c10606",
    "logo_color":       "#ffffff",
    "reader_bar_bg":    "#000000",
    "scrollbar_bg":     "#000000",
    "scrollbar_handle": "#5a5a5a",
    "scrollbar_hover":  "#8a8a8a",
    "input_bg":         "#2b2b2b",
    "selection_bg":     "#c10606",
}

# The app's own font, best match first: Windows, then Mac, then Linux.
UI_FONTS = ["Segoe UI", "Helvetica Neue", "Noto Sans", "Arial"]
if sys.platform == "win32":
    # Smooth fonts for the letters Segoe UI lacks. Left to itself, Windows picks
    # an old bitmap font for Japanese.
    UI_FONTS = ["Segoe UI", *(name for name, file in (
        ("Yu Gothic UI", "YuGothR.ttc"), ("Meiryo", "meiryo.ttc"), ("Microsoft YaHei UI", "msyh.ttc"),
        ("Malgun Gothic", "malgun.ttf")) if windows_has_font(file)), "Arial"]


def ui_font(px: int = 14, weight=QFont.Weight.Normal) -> QFont:
    font = QFont()
    font.setFamilies(UI_FONTS)
    font.setPixelSize(px)
    font.setWeight(weight)
    return font


class AppStyle(QProxyStyle):
    """Fusion without the underlined letters (they show with Alt on Windows)."""

    def __init__(self):
        super().__init__("Fusion")

    def styleHint(self, hint, option=None, widget=None, returnData=None):
        if hint == QStyle.StyleHint.SH_UnderlineShortcut and sys.platform == "win32":
            return 0
        return super().styleHint(hint, option, widget, returnData)


def menu_text(name: str) -> str:
    """A name as a menu shows it: a single & would become a shortcut mark."""
    return name.replace("&", "&&")


def fit_pixmap(pixmap: QPixmap, w: int, h: int, widget) -> QPixmap:
    """Scale to fit w x h of the widget, in real screen pixels so it is sharp at
    125% and other Windows scalings."""
    dpr = widget.devicePixelRatioF()
    out = pixmap.scaled(
        max(1, round(w * dpr)), max(1, round(h * dpr)),
        Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation,
    )
    out.setDevicePixelRatio(dpr)
    return out


def dress_window(window) -> None:
    """Just before a window or dialog appears: a title bar in the app's colour,
    and no bright system picture beside a message."""
    if sys.platform != "win32":
        return
    from windows_titlebar import apply_titlebar
    apply_titlebar(window, _active["header_bg"])
    if isinstance(window, QMessageBox):
        window.setIcon(QMessageBox.Icon.NoIcon)


def _picture(name: str) -> str:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
    return f"url('{(base / 'assets' / name).as_posix()}')"


_active: dict = DARK


def set_active(c: dict) -> None:
    """Remember the palette used for per-widget styling (e.g. popup menus)."""
    global _active
    _active = c


def active() -> dict:
    """The palette in use."""
    return _active


def _menu_stylesheet(c: dict, left: int = 12) -> str:
    return (
        f"QMenu {{ background-color: {c['input_bg']}; color: {c['text']};"
        f" border: 1px solid {c['border']}; padding: 6px 0; }}"
        f"QMenu::item {{ padding: 7px 24px 7px {left}px; min-height: 18px; border: none;"
        f" background-color: transparent; }}"
        f"QMenu::item:selected {{ background-color: {c['hover_bg']}; color: {c['text']}; }}"
        f"QMenu::item:disabled {{ color: {c['text_secondary']}; }}"
        f"QMenu::separator {{ height: 1px; background: {c['border']}; margin: 6px 12px; }}"
        f"QMenu::indicator {{ width: 14px; height: 14px; left: 9px; }}"
        f"QMenu::indicator:checked {{ image: {_picture('ui-check.png')}; }}"
        f"QMenu::right-arrow {{ width: 8px; height: 8px; padding-right: 8px; }}"
    )


class OpaqueMenu(QMenu):
    """QMenu that stays solid on macOS even over bookshelf background images."""

    def __init__(self, title: str = "", parent=None):
        super().__init__(title, parent)
        self._apply_opaque()
        self.aboutToShow.connect(self._ensure_popup_opaque)

    def _apply_opaque(self) -> None:
        c = _active
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
        self.setAutoFillBackground(True)
        palette = self.palette()
        bg = QColor(c["input_bg"])
        palette.setColor(QPalette.ColorRole.Window, bg)
        palette.setColor(QPalette.ColorRole.Base, bg)
        self.setPalette(palette)
        self.setStyleSheet(_menu_stylesheet(c))

    def _ensure_popup_opaque(self) -> None:
        if any(action.isCheckable() for action in self.actions()):
            self.setStyleSheet(_menu_stylesheet(_active, left=30))
        for widget in (self, self.window()):
            if widget is None:
                continue
            widget.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
            widget.setAutoFillBackground(True)

    def addMenu(self, menu):  # type: ignore[override]
        if isinstance(menu, str):
            submenu = OpaqueMenu(menu, self)
            self.addAction(submenu.menuAction())
            return submenu
        if isinstance(menu, OpaqueMenu):
            self.addAction(menu.menuAction())
            return menu
        self._apply_opaque_to(menu)
        self.addAction(menu.menuAction())
        return menu

    def showEvent(self, event):
        """Unfold from half its height, like the menus of Cover."""
        super().showEvent(event)
        self._unfold = unfold = QVariantAnimation(self)
        unfold.setDuration(290)
        unfold.setEasingCurve(motion.unfold())
        unfold.setStartValue(0.5)
        unfold.setEndValue(1.0)
        unfold.valueChanged.connect(
            lambda part: self.setMask(QRegion(0, 0, self.width(), max(1, round(self.height() * (part or 1))))))
        unfold.finished.connect(self.clearMask)
        unfold.start()

    @staticmethod
    def _apply_opaque_to(menu: QMenu) -> None:
        menu.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
        menu.setAutoFillBackground(True)
        menu.setStyleSheet(_menu_stylesheet(_active))


def app_stylesheet(c: dict) -> str:
    return (
        f"QMainWindow, QWidget {{ background-color: {c['app_bg']}; color: {c['text']}; }}"
        f"QMenuBar {{ background: {c['header_bg']}; color: {c['text']};"
        f" border-bottom: 1px solid {c['border']}; }}"
        f"QMenuBar::item {{ background: transparent; padding: 4px 10px; }}"
        f"QMenuBar::item:selected {{ background: {c['hover_bg']}; color: {c['text']}; }}"
        f"QMenu {{ background: {c['input_bg']}; color: {c['text']};"
        f" border: 1px solid {c['border']}; padding: 6px 0; }}"
        f"QMenu::item {{ padding: 8px 32px 8px 30px; border: none; }}"
        f"QMenu::item:selected {{ background: {c['hover_bg']}; color: {c['text']}; }}"
        f"QMenu::item:disabled {{ color: {c['text_secondary']}; }}"
        f"QMenu::separator {{ height: 1px; background: {c['border']}; margin: 6px 12px; }}"
        f"QMenu::indicator {{ width: 14px; height: 14px; left: 9px; }}"
        f"QMenu::indicator:checked {{ image: {_picture('ui-check.png')}; }}"
        f"QMenu::right-arrow {{ width: 8px; height: 8px; padding-right: 8px; }}"
        f"QStatusBar {{ background: {c['sidebar_bg']}; color: {c['text_secondary']};"
        f" border-top: 1px solid {c['border']}; }}"
        f"QScrollBar:vertical {{ background: {c['scrollbar_bg']}; width: 10px; border: none; margin: 0; }}"
        f"QScrollBar::handle:vertical {{ background: {c['scrollbar_handle']};"
        f" border-radius: 0; min-height: 40px; margin: 0 2px; }}"
        f"QScrollBar::handle:vertical:hover {{ background: {c['scrollbar_hover']}; }}"
        f"QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}"
        f"QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: none; }}"
        f"QToolTip {{ background: {c['app_bg']}; color: {c['text']};"
        f" border: 1px solid {c['border']}; padding: 4px 6px; }}"
        f"QPushButton {{ background: {c['input_bg']}; color: {c['text']}; border: 1px solid {c['border']};"
        f" border-radius: 2px; padding: 7px 16px; }}"
        f"QPushButton:hover {{ background: {c['hover_bg']}; color: {c['text']};"
        f" border-color: {c['text_secondary']}; }}"
        f"QPushButton:pressed {{ background: {c['border']}; }}"
        f"QLineEdit {{ background: {c['input_bg']}; color: {c['text']}; border: 1px solid {c['border']};"
        f" border-radius: 2px; padding: 5px 8px; selection-background-color: {c['selection_bg']}; }}"
        f"QLineEdit:focus {{ border-color: {c['accent']}; }}"
        f"QComboBox {{ background: {c['input_bg']}; color: {c['text']}; border: 1px solid {c['border']};"
        f" border-radius: 4px; padding: 4px 8px; }}"
        f"QComboBox::drop-down {{ border: none; width: 26px; }}"
        f"QComboBox::down-arrow {{ image: {_picture('ui-down.png')}; width: 12px; height: 12px; }}"
        f"QSpinBox::up-button, QSpinBox::down-button {{ border: none; width: 22px; background: transparent; }}"
        f"QSpinBox::up-arrow {{ image: {_picture('ui-up.png')}; width: 10px; height: 10px; }}"
        f"QSpinBox::down-arrow {{ image: {_picture('ui-down.png')}; width: 10px; height: 10px; }}"
        f"QRadioButton::indicator {{ width: 16px; height: 16px; border: 2px solid {c['text']};"
        f" border-radius: 10px; background: transparent; }}"
        f"QRadioButton::indicator:checked {{ background: qradialgradient(cx:0.5, cy:0.5, radius:0.5,"
        f" fx:0.5, fy:0.5, stop:0 {c['accent']}, stop:0.55 {c['accent']}, stop:0.62 {c['input_bg']}, stop:1 {c['input_bg']}); }}"
        f"QSlider::groove:horizontal {{ height: 2px; background: {c['text_secondary']}; }}"
        f"QSlider::sub-page:horizontal {{ height: 2px; background: {c['accent']}; }}"
        f"QSlider::handle:horizontal {{ width: 8px; height: 24px; margin: -11px 0; border-radius: 4px;"
        f" background: {c['accent']}; }}"
        f"QCheckBox::indicator {{ width: 18px; height: 18px; border: 1px solid {c['text_secondary']};"
        f" background: transparent; }}"
        f"QCheckBox::indicator:hover {{ border-color: {c['text']}; }}"
        f"QCheckBox::indicator:checked {{ background: {c['accent']}; border-color: {c['accent']};"
        f" image: {_picture('ui-check.png')}; }}"
        f"QComboBox QAbstractItemView {{ background: {c['app_bg']}; color: {c['text']};"
        f" selection-background-color: {c['hover_bg']}; border: 1px solid {c['border']}; outline: none; }}"
        f"QProgressDialog QLabel {{ color: {c['text']}; }}"
        f"QMessageBox QLabel {{ color: {c['text']}; }}"
    )


class TileMenu(OpaqueMenu):
    """The right-click menu of a tile: light, as Windows draws it for Cover, and
    above the pointer."""

    _LOOK = {"input_bg": "#f2f2f2", "text": "#000000", "border": "#d6d6d6", "hover_bg": "#e2e2e2",
             "text_secondary": "#7a7a7a"}

    def _apply_opaque(self) -> None:
        self.setStyleSheet(_menu_stylesheet(self._LOOK) + "QMenu { min-width: 142px; }")

    def _ensure_popup_opaque(self) -> None:
        pass

    def showEvent(self, event):
        QMenu.showEvent(self, event)

    def addMenu(self, menu):  # type: ignore[override]
        submenu = TileMenu(menu, self)
        self.addAction(submenu.menuAction())
        return submenu

    def pop_up(self, x: int, y: int) -> None:
        size = self.sizeHint()
        self.exec(QPoint(x - size.width() // 2, y - size.height()))


def make_menu(parent=None) -> OpaqueMenu:
    """Create a context/popup menu with a solid background."""
    return OpaqueMenu(parent=parent)
