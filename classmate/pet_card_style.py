"""Stylesheet for the pet ask card.

Kept in its own module so ``pet_card.py`` stays under the code-audit line
budget; the sheet is pure data and carries no widget state.
"""

CARD_STYLE_SHEET = """
QFrame#card { background-color:#FFFBF4; border:1px solid #E8DAC8; border-radius:24px; }
QLabel#title { color:#33271F; font-family:'Microsoft YaHei'; font-size:16px; font-weight:700; }
QLabel#subtitle { color:#9B8A78; font-family:'Microsoft YaHei'; font-size:11px; }
QPushButton#ghost { background:transparent; border:1px solid transparent; border-radius:9px;
    color:#7D6B5C; font-family:'Microsoft YaHei'; font-size:12px; padding:5px 6px; }
QPushButton#ghost:hover { background:#F5EBDF; color:#3A2D24; }
QPushButton#ghost:pressed { background:#E8D6C2; border-color:#D9B99C; color:#2F221A; }
QPushButton#ghost:focus { border-color:#D9B99C; }
QFrame#context { background:#FFF5E9; border:1px solid #F1E0CC; border-radius:16px; }
QLabel#eyebrow { color:#C45B35; font-family:'Microsoft YaHei'; font-size:11px; font-weight:700; }
QLabel#timechip { background:#FBE2D3; color:#B44C29; border-radius:9px; padding:2px 8px;
    font-family:'Microsoft YaHei'; font-size:11px; font-weight:600; }
QLabel#focuschip { background:#E8F3EE; color:#256E68; border-radius:9px; padding:2px 8px;
    font-family:'Microsoft YaHei'; font-size:11px; font-weight:700; }
QPushButton#tab { background:transparent; border:none; border-bottom:2px solid transparent;
    color:#8A7968; font-family:'Microsoft YaHei'; font-size:12px; padding:4px 8px; border-radius:8px 8px 0 0; }
QPushButton#tab:hover { color:#B84B29; background:#FBEEE2; }
QPushButton#tab:pressed { color:#8F3A1E; background:#F3DAC5; }
QPushButton#tab[active="true"] { color:#B84B29; font-weight:700; border-bottom:2px solid #CE5B35; background:#FFF5E9; }
QPushButton#tab[active="true"]:pressed { background:#F3DAC5; }
QWidget#page { background:transparent; }
QComboBox#practicePick { background:#FFFDF9; border:1px solid #E5D5C2; border-radius:9px;
    padding:4px 8px; color:#3B2E26; font-family:'Microsoft YaHei'; font-size:12px; }
QComboBox#practicePick:hover { border-color:#D9B99C; background:#FFFFFF; }
QComboBox#practicePick:on { border-color:#CE5B35; background:#FFF5E9; }
QComboBox#practicePick:disabled { color:#B7A999; background:#FAF4EC; }
QComboBox#practicePick QAbstractItemView { background:#FFFBF4; color:#3B2E26;
    selection-background-color:#FBE7D8; font-family:'Microsoft YaHei'; font-size:12px; }
QLabel#practiceMeta { color:#9B8A78; font-family:'Microsoft YaHei'; font-size:11px; }
QLabel#practiceTitle { color:#6B5443; font-family:'Microsoft YaHei'; font-size:11px; }
QLabel#practiceLabel { color:#9B8A78; font-family:'Microsoft YaHei'; font-size:11px; }
QRadioButton#quizOption { color:#3B2E26; font-family:'Microsoft YaHei'; font-size:12px; spacing:6px; padding:1px 2px; border-radius:7px; }
QRadioButton#quizOption:hover { background:#FBEBDB; color:#A74727; }
QRadioButton#quizOption:pressed { background:#F3DAC5; }
QRadioButton#quizOption:checked { color:#B84B29; font-weight:700; background:#F9E3D2; }
QRadioButton#quizOption:checked:pressed { background:#F3DAC5; }
QRadioButton#quizOption::indicator { width:12px; height:12px; }
QPlainTextEdit#practiceBox { background:#FFFDF9; border:1px solid #EFE2D1; border-radius:10px;
    padding:5px 7px; color:#3B2E26; font-family:'Microsoft YaHei'; font-size:12px; }
QPlainTextEdit#practiceCode { background:#FFFDF9; border:1px solid #E5D5C2; border-radius:10px;
    padding:5px 7px; color:#2E241D; selection-background-color:#F6D6C3; }
QTextBrowser#practiceResult { background:#FFFDF9; border:1px solid #EFE2D1; border-radius:10px;
    padding:5px 7px; color:#3B2E26; font-family:'Microsoft YaHei'; font-size:12px;
    selection-background-color:#F6D6C3; }
QTextBrowser#practiceResult QScrollBar:vertical { background:transparent; width:7px; margin:4px 1px; }
QTextBrowser#practiceResult QScrollBar::handle:vertical { background:#DCCAB7; border-radius:3px; min-height:22px; }
QTextBrowser#practiceResult QScrollBar::add-line:vertical, QTextBrowser#practiceResult QScrollBar::sub-line:vertical { height:0; }
QLabel#course { color:#2F241D; font-family:'Microsoft YaHei'; font-size:15px; font-weight:700; }
QLabel#meta { color:#8A7968; font-family:'Microsoft YaHei'; font-size:11px; }
QPushButton#chip { background:#FFF7EE; border:1px solid #EEDFCB; border-radius:13px;
    color:#6B5443; font-family:'Microsoft YaHei'; font-size:12px; padding:6px 4px; }
QPushButton#chip:hover { background:#FBEBDB; border-color:#E4C7A9; color:#A74727; }
QPushButton#chip:pressed { background:#F2D8C2; border-color:#D8AF8B; color:#8F3A1E; }
QPushButton#chip:disabled { color:#C5B8AA; background:#FAF4EC; border-color:#F0E7DC; }
QTextBrowser#chat { background:#FFFDF9; border:1px solid #EFE2D1; border-radius:14px;
    padding:6px; color:#3B2E26; selection-background-color:#F6D6C3; }
QTextBrowser#chat QScrollBar:vertical { background:transparent; width:7px; margin:4px 1px; }
QTextBrowser#chat QScrollBar::handle:vertical { background:#DCCAB7; border-radius:3px; min-height:26px; }
QTextBrowser#chat QScrollBar::add-line:vertical, QTextBrowser#chat QScrollBar::sub-line:vertical { height:0; }
QTextBrowser#chat QScrollBar::add-page:vertical, QTextBrowser#chat QScrollBar::sub-page:vertical { background:transparent; }
QLabel#status { color:#8D7D6E; font-family:'Microsoft YaHei'; font-size:11px; }
QLabel#hint { color:#B0A192; font-family:'Microsoft YaHei'; font-size:10px; }
QLineEdit#input { background:#FFFDF9; border:1px solid #E5D5C2; border-radius:13px;
    padding:8px 11px; color:#35291F; font-family:'Microsoft YaHei'; font-size:13px; }
QLineEdit#input:focus { border:1px solid #D96A43; background:#FFFFFF; }
QPushButton#primary { background:#CE5B35; color:white; border:none; border-radius:13px;
    font-family:'Microsoft YaHei'; font-size:13px; font-weight:700; padding:8px 12px; }
QPushButton#primary:hover { background:#B84B29; }
QPushButton#primary:pressed { background:#983B1D; }
QPushButton#primary:disabled { background:#D9C4B7; }
QPushButton#voice { background:#FFF7EE; color:#465E58; border:1px solid #CFDCD6; border-radius:13px;
    font-family:'Microsoft YaHei'; font-size:13px; padding:8px 10px; }
QPushButton#voice:hover { background:#EAF4F0; border-color:#AFCBC2; }
QPushButton#voice:pressed { background:#D3E8E1; border-color:#8FB8AD; }
QPushButton#voice:disabled { color:#B7C4BF; background:#FAF6F0; border-color:#E5E0D8; }
QPushButton#voice[recording="true"] { background:#2E8B84; color:white; border:1px solid #2E8B84; }
QPushButton#voice[recording="true"]:hover { background:#267B75; border-color:#267B75; }
QPushButton#voice[recording="true"]:pressed { background:#1F6964; border-color:#1F6964; }
QPushButton#voice[recording="true"]:disabled { color:#B7C4BF; background:#FAF6F0; border:1px solid #E5E0D8; }
QPushButton#point { background:#FFF0DC; color:#9C4A21; border:1px solid #E8B982; border-radius:13px;
    font-family:'Microsoft YaHei'; font-size:12px; font-weight:700; padding:8px 4px; }
QPushButton#point:hover { background:#FFE3C4; border-color:#D99A57; }
QPushButton#point:pressed { background:#F6CFA6; border-color:#C48543; color:#7A3616; }
QPushButton#point:disabled { color:#C9B8A6; background:#FAF3EA; border-color:#EDE2D5; }
QFrame#focusPanel { background:#FFF7EE; border:1px solid #EEDFCB; border-radius:14px; }
QLabel#focusTitle { color:#8A7968; font-family:'Microsoft YaHei'; font-size:11px; font-weight:700; }
QPlainTextEdit#focusEditor { background:#FFFFFF; border:1px solid #E5D5C2; border-radius:10px; color:#3B2E26; font-family:'Microsoft YaHei'; font-size:12px; padding:5px 6px; }
QLabel#focusLoading { color:#8A7968; font-family:'Microsoft YaHei'; font-size:12px; padding:2px 2px; }
QLabel#focusError { color:#B44C29; font-family:'Microsoft YaHei'; font-size:11px; }
QPushButton#focusCancel { background:#FFF7EE; border:1px solid #EEDFCB; border-radius:10px; color:#6B5443; font-family:'Microsoft YaHei'; font-size:11px; padding:3px 8px; }
QPushButton#focusCancel:hover { background:#FBEBDB; border-color:#E4C7A9; color:#A74727; }
QPlainTextEdit#practiceCodeZoom { background:#FFFDF9; border:1px solid #E5D5C2; border-radius:10px; padding:6px 8px; color:#2E241D; selection-background-color:#F6D6C3; }
QPushButton#strategyBtn { background:#FFFFFF; border:1px solid #E5D5C2; border-radius:11px;
    color:#6B5443; font-family:'Microsoft YaHei'; font-size:11px; padding:5px 6px; }
QPushButton#strategyBtn:hover { background:#FBEBDB; border-color:#E4C7A9; color:#A74727; }
QPushButton#strategyBtn:disabled { color:#C5B8AA; background:#FAF4EC; border-color:#F0E7DC; }
QFrame#levelBar { background:#F3F8F6; border:1px solid #DCEAE5; border-radius:12px; }
QLabel#levelLabel { color:#256E68; font-family:'Microsoft YaHei'; font-size:11px; font-weight:700; }
QPushButton#levelBtn { background:#FFFFFF; border:1px solid #DCEAE5; border-radius:10px;
    color:#35665F; font-family:'Microsoft YaHei'; font-size:11px; padding:4px 8px; }
QPushButton#levelBtn:hover { background:#EAF4F0; border-color:#AFCBC2; }
QPushButton#levelBtn:disabled { color:#B7C4BF; background:#FAF6F0; border-color:#E5E0D8; }
QFrame#actionBar { background:#FFF5E9; border:1px solid #F1E0CC; border-radius:12px; }
QLabel#actionLabel { color:#7D6B5C; font-family:'Microsoft YaHei'; font-size:12px; }
QLabel#feedbackLabel { color:#8D7D6E; font-family:'Microsoft YaHei'; font-size:11px; }
QPushButton#feedbackBtn { background:#FFF7EE; border:1px solid #EEDFCB; border-radius:10px;
    color:#6B5443; font-family:'Microsoft YaHei'; font-size:11px; padding:3px 8px; }
QPushButton#feedbackBtn:hover { background:#FBEBDB; border-color:#E4C7A9; color:#A74727; }
QPushButton#feedbackBtn:pressed { background:#F2D8C2; border-color:#D8AF8B; color:#8F3A1E; }
QPushButton#feedbackBtn:disabled { color:#B7A999; background:#FAF4EC; border-color:#F0E7DC; }
/* P6.3 A1: custom-drawn "指哪问" popup */
QFrame#pointMenu { background-color:#FFFBF4; border:1px solid #E8DAC8; border-radius:16px; }
QFrame#pointRow { background:transparent; border-radius:12px; }
QFrame#pointRow[hover="true"] { background:#FBEEE2; }
QFrame#pointRow[current="true"] { background:#FBEBDB; }
QFrame#pointRow[pressed="true"] { background:#F2D8C2; }
QLabel#pointIcon { font-family:'Microsoft YaHei'; font-size:15px; }
QLabel#pointTitle { color:#33271F; font-family:'Microsoft YaHei'; font-size:13px; font-weight:700; }
QLabel#pointSubtitle { color:#9B8A78; font-family:'Microsoft YaHei'; font-size:11px; }
/* P6.3 A2/A3: focus source chip + screenshot thumbnail */
QLabel#sourceChip { background:#FFF1E2; color:#A74727; border:1px solid #F0D6BC; border-radius:10px;
    padding:3px 9px; font-family:'Microsoft YaHei'; font-size:11px; font-weight:600; }
QLabel#focusPreview { background:#FFFFFF; border:1px solid #E5D5C2; border-radius:10px; padding:3px; }
QLabel#focusPreviewCaption { color:#8A7968; font-family:'Microsoft YaHei'; font-size:11px; }
QLabel#focusBottomNote { color:#B0A192; font-family:'Microsoft YaHei'; font-size:10px; }
/* P6.3 G2: lightweight auto-focus marker */
QLabel#autoFocusChip { background:#E8F3EE; color:#256E68; border-radius:9px; padding:2px 8px;
    font-family:'Microsoft YaHei'; font-size:11px; font-weight:700; }
"""
