APP_STYLESHEET = """
QWidget {
    color: #e7edf7;
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: 13px;
}
QMainWindow, QWidget#AppRoot { background: #0a0f1a; }
QFrame#Panel, QFrame#LoginCard, QFrame#MetricCard, QFrame#GpuCard {
    background: #111827;
    border: 1px solid #243047;
    border-radius: 12px;
}
QLabel#BrandMark {
    color: #7dd3fc;
    font-size: 16px;
    font-weight: 700;
    letter-spacing: 1px;
}
QLabel#PageTitle { color: #f8fafc; font-size: 26px; font-weight: 700; }
QLabel#SectionTitle { color: #f1f5f9; font-size: 17px; font-weight: 600; }
QLabel#CardTitle { color: #94a3b8; font-size: 12px; font-weight: 600; }
QLabel#MetricValue { color: #f8fafc; font-size: 27px; font-weight: 700; }
QLabel#Muted { color: #8b9bb3; }
QLabel#ErrorText { color: #fca5a5; }
QLabel#WarningBanner {
    color: #fde68a;
    background: #2b2110;
    border: 1px solid #854d0e;
    border-radius: 7px;
    padding: 8px 10px;
}
QLabel#StatusChip {
    color: #dbeafe;
    background: #172554;
    border: 1px solid #1d4ed8;
    border-radius: 10px;
    padding: 4px 10px;
    font-weight: 600;
}
QLabel#StatusChip[state="connected"] { color: #bbf7d0; background: #10271e; border-color: #166534; }
QLabel#StatusChip[state="refreshing"] { color: #bae6fd; background: #10253a; border-color: #0369a1; }
QLabel#StatusChip[state="reconnecting"], QLabel#StatusChip[state="warning"] {
    color: #fde68a; background: #2b2110; border-color: #854d0e;
}
QLabel#StatusChip[state="disconnected"] { color: #fecaca; background: #321717; border-color: #991b1b; }
QLineEdit, QSpinBox, QComboBox {
    color: #f8fafc;
    background: #0b1220;
    border: 1px solid #334155;
    border-radius: 7px;
    padding: 8px 10px;
    min-height: 20px;
    selection-background-color: #2563eb;
}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus { border-color: #38bdf8; }
QLineEdit:disabled, QSpinBox:disabled, QComboBox:disabled { color: #64748b; background: #111827; }
QComboBox::drop-down { border: 0; width: 25px; }
QComboBox QAbstractItemView {
    color: #f8fafc; background: #111827; border: 1px solid #334155;
    selection-background-color: #1d4ed8; padding: 4px;
}
QPushButton {
    color: #e2e8f0;
    background: #1e293b;
    border: 1px solid #334155;
    border-radius: 7px;
    padding: 8px 14px;
    font-weight: 600;
}
QPushButton:hover { background: #27364d; border-color: #475569; }
QPushButton:focus { border: 2px solid #7dd3fc; padding: 7px 13px; }
QPushButton:pressed { background: #172033; }
QPushButton:disabled { color: #64748b; background: #172033; border-color: #263247; }
QPushButton#PrimaryButton { color: #07111e; background: #38bdf8; border-color: #38bdf8; }
QPushButton#PrimaryButton:hover { background: #7dd3fc; border-color: #7dd3fc; }
QPushButton#DangerButton { color: #fecaca; background: transparent; border-color: #7f1d1d; }
QCheckBox { spacing: 8px; color: #cbd5e1; }
QCheckBox::indicator { width: 17px; height: 17px; }
QProgressBar {
    color: transparent;
    background: #1e293b;
    border: 0;
    border-radius: 4px;
    height: 8px;
}
QProgressBar::chunk { background: #38bdf8; border-radius: 4px; }
QProgressBar[severity="warm"]::chunk { background: #f59e0b; }
QProgressBar[severity="hot"]::chunk { background: #ef4444; }
QTableView {
    color: #dbe5f4;
    background: #0d1422;
    alternate-background-color: #111b2b;
    border: 1px solid #243047;
    border-radius: 8px;
    gridline-color: #1d293c;
    selection-background-color: #1e3a5f;
    selection-color: #f8fafc;
}
QHeaderView::section {
    color: #9fb0c8;
    background: #111827;
    border: 0;
    border-bottom: 1px solid #2a3850;
    padding: 9px 8px;
    font-weight: 600;
}
QTableView::item { padding: 7px; border-bottom: 1px solid #182337; }
QScrollArea, QScrollArea > QWidget, QScrollArea > QWidget > QWidget {
    background: transparent;
    border: 0;
}
QScrollBar:vertical { background: #0d1422; width: 11px; margin: 0; }
QScrollBar::handle:vertical { background: #334155; border-radius: 5px; min-height: 28px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QToolTip { color: #e2e8f0; background: #1e293b; border: 1px solid #475569; padding: 6px; }
"""
