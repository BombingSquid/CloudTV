"""Desktop forms use the same charcoal and warm gold as the CloudTV web UI."""

STYLE = """
QWidget#shell, QScrollArea, QScrollArea > QWidget > QWidget, QListWidget, QTextEdit {
    background: #101113; border: none; color: #f5f5f7;
}
QWidget#shell * { font-size: 14px; }
QLabel { color: #f5f5f7; background: transparent; }
QLabel#title { font-size: 25px; font-weight: bold; }
QLabel#heading { font-size: 18px; font-weight: bold; }
QLabel#muted { color: #b5b7bf; font-size: 13px; }
QLabel#playingTitle { color: #f6d38e; font-weight: bold; }
QFrame#header { background: #141518; border-bottom: 1px solid #27282c; }
QFrame#banner { background: #282319; border-bottom: 1px solid #403729; }
QFrame#banner QLabel { color: #f6d38e; }
QFrame#playback { background: #1c1d21; border-top: 1px solid #37383d; }
QPushButton, QLineEdit, QComboBox, QDoubleSpinBox {
    background: #292a2f; color: #f5f5f7; padding: 6px 12px; border-radius: 8px;
    border: 1px solid #38393e; min-height: 21px;
}
QLineEdit { background: #202125; padding: 6px 12px; selection-background-color: #865f26; }
QDoubleSpinBox { padding: 6px; }
QPushButton#secondary { background: #202125; }
QPushButton#nav, QPushButton#link {
    background: transparent; border: 1px solid transparent; font-weight: bold; color: #c3c4cb;
}
QPushButton#link { color: #f6d38e; padding: 3px 8px; }
QPushButton#nav:checked { color: #f6d38e; background: #372e22; }
QPushButton#primary { background: #eab968; color: #251a0b; font-weight: bold; border-color: #eab968; }
QPushButton:hover, QPushButton#secondary:hover, QPushButton#nav:hover, QPushButton#link:hover {
    border-color: #966e36; background: #353436; color: #f6d38e;
}
QPushButton#primary:hover { background: #f6d38e; border-color: #f6d38e; }
QPushButton:pressed, QPushButton#primary:pressed { background: #c39855; color: #101113; }
QPushButton:disabled, QPushButton#primary:disabled { background: #1f2024; color: #83858d; border-color: #343539; }
QPushButton:focus, QPushButton#nav:focus, QPushButton#link:focus, QPushButton#primary:focus,
QLineEdit:focus, QComboBox:focus, QDoubleSpinBox:focus, QListWidget#sources:focus { border-color: #eab968; }
QComboBox { padding-right: 24px; }
QComboBox QAbstractItemView { color: #f5f5f7; background: #25262b; selection-background-color: #694b26; }
QTextEdit#description { color: #c3c4cb; font-size: 15px; }
QListWidget#sources { background: #17181c; border: 1px solid #2f3034; border-radius: 10px; padding: 4px; }
QListWidget#sources::item { padding: 8px 12px; border: 1px solid transparent; border-radius: 7px; }
QListWidget#sources::item:hover { background: #25262b; }
QListWidget#sources::item:selected { background: #372e22; color: #f6d38e; border-color: #6c5230; }
QSlider::groove:horizontal { height: 4px; border-radius: 2px; background: #434449; }
QSlider::handle:horizontal { background: #f6d38e; width: 12px; margin: -4px 0; border-radius: 6px; }
QSlider::sub-page:horizontal { background: #eab968; border-radius: 2px; }
QScrollBar:vertical { width: 9px; border: none; background: transparent; }
QScrollBar::handle:vertical { min-height: 30px; border-radius: 4px; background: #41434b; }
QScrollBar::handle:vertical:hover { background: #6a6b72; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
"""
