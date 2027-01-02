from __future__ import annotations

import unittest
from types import SimpleNamespace

from tests.qt_support import qt_available, qt_app

if qt_available():
    from PySide6 import QtCore, QtGui, QtWidgets

    from mod_manager.ui.theme import colors
    from mod_manager.ui.widgets.item_feedback import AnimatedItemDelegate


@unittest.skipUnless(qt_available(), "PySide6 is not installed")
class AnimatedItemDelegateTests(unittest.TestCase):
    def test_selection_fade_keeps_the_theme_overlay_translucent(self):
        qt_app()
        theme = colors.build_palette("dark")
        window = QtWidgets.QMainWindow()
        window.theme = SimpleNamespace(palette=theme)
        view = QtWidgets.QTableView(window)
        view.motion = SimpleNamespace(window=window)
        model = QtGui.QStandardItemModel(1, 1, view)
        view.setModel(model)
        view.setItemDelegate(AnimatedItemDelegate(view))
        view._item_feedback = SimpleNamespace(value=lambda _index, kind, default: 0.5 if kind == "selection" else default)

        option = QtWidgets.QStyleOptionViewItem()
        option.initFrom(view)
        option.widget = view
        option.rect = QtCore.QRect(0, 0, 80, 32)
        option.palette.setColor(QtGui.QPalette.Base, QtGui.QColor(0, 0, 0, 0))
        image = QtGui.QImage(option.rect.size(), QtGui.QImage.Format_ARGB32_Premultiplied)
        image.fill(QtGui.QColor(0, 0, 0, 0))

        painter = QtGui.QPainter(image)
        view.itemDelegate().paint(painter, option, model.index(0, 0))
        painter.end()

        pixel = image.pixelColor(40, 16)
        overlay = QtGui.QColor(*colors.color_channels(theme.accent_fill))
        self.assertEqual(pixel.alpha(), round(overlay.alpha() * 0.5))
        for actual, expected in zip((pixel.red(), pixel.green(), pixel.blue()), (overlay.red(), overlay.green(), overlay.blue())):
            self.assertLessEqual(abs(actual - expected), 3)


if __name__ == "__main__":
    unittest.main()
