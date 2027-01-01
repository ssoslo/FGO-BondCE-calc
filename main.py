"""페그오 인연 보너스 계산기 - PySide6 UI (심플 버전).

상단 바: 실시간 캡처 / 창 선택 / 순위 / 컴팩트 / 기본 인연 포인트.
카드 6장: 초상화, 서번트, 예장, 풀돌/프렌드/인연15/관위 토글, 받는 효과, 합계.
관위 서번트는 보상 예장 슬롯(추가 인연 예장)을 따로 고를 수 있다.
인연 15 패시브 '몽화의 인도'(아군 인연 +25%)를 계산에 포함한다.
컴팩트 창: 이름과 합계만 보여주는 작은 항상-위 창.
"""
import io
import json
import os
import sys
import threading

from PIL import Image
from PySide6.QtCore import Qt, QTimer, QUrl, Signal, QObject
from PySide6.QtGui import QDesktopServices, QIcon, QPixmap, QImage
from PySide6.QtWidgets import (
    QStyle,
    QApplication, QCheckBox, QComboBox, QCompleter, QDialog, QFrame,
    QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QPushButton,
    QButtonGroup, QRadioButton, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

import core
import version
from core import (
    BOND_CES, CE_BY_NAME, CLASS_KO, NON_PLAYABLE, SERVANTS, SERVANT_BY_NAME, TEMPLATES,
    AtlasFaces, capture_game_area, class_ko, crop_slots, detect_empty_ce,
    detect_friend, detect_mlb, fmt_pct, image_hash, list_visible_windows,
    party_bonuses, ranking,
)

STYLE = """
QWidget { background: #12141c; color: #e8eaf2; font-family: "Malgun Gothic"; font-size: 13px; }
QPushButton { background: #23273a; border: 1px solid #3a4060; border-radius: 6px; padding: 6px 14px; }
QPushButton:hover { background: #2c3150; }
QPushButton:checked { background: #2e5e3a; border-color: #4a9e5f; }
QComboBox, QLineEdit { background: #1a1d29; border: 1px solid #3a4060; border-radius: 5px; padding: 4px; }
QComboBox QAbstractItemView { background: #1a1d29; selection-background-color: #3a4a7a; }
QFrame#card { background: #1a1d29; border: 1px solid #2c3150; border-radius: 10px; }
QCheckBox, QRadioButton { spacing: 5px; padding: 2px 4px; border-radius: 4px; }
QRadioButton:checked, QCheckBox:checked { color: #ffd76a; font-weight: bold; background: #2c3150; }
QRadioButton::indicator, QCheckBox::indicator { width: 14px; height: 14px; border: 2px solid #5a6285; border-radius: 7px; background: #1a1d29; }
QCheckBox::indicator { border-radius: 3px; }
QRadioButton::indicator:checked, QCheckBox::indicator:checked { background: #ffd76a; border-color: #ffd76a; }
QTableWidget { background: #1a1d29; gridline-color: #2c3150; }
QHeaderView::section { background: #23273a; padding: 4px; border: none; }
"""


def servant_labels():
    """이름이 같은 서번트를 구분하는 라벨. (라벨 -> 서번트)

    클래스까지 같으면(BB, 키시나미 하쿠노) 레어도, 성별, 도감 번호 순으로
    실제로 구분되는 정보를 덧붙인다.
    """
    from collections import defaultdict
    by_name, by_class = defaultdict(list), defaultdict(list)
    for sv in SERVANTS:
        by_name[sv["name"]].append(sv)
        by_class[sv["name"], sv["className"]].append(sv)

    def gender(sv):
        return "남" if "genderMale" in sv["traits"] else \
            "여" if "genderFemale" in sv["traits"] else "?"

    labels = {}
    for sv in SERVANTS:
        label = sv["name"]
        if len(by_name[label]) > 1:
            same, extra = by_class[sv["name"], sv["className"]], ""
            if len(same) > 1:
                for tag in (lambda s: f"{s['rarity']}성", gender,
                            lambda s: f"No.{s['collectionNo']}"):
                    if len({tag(s) for s in same}) == len(same):
                        extra = f" {tag(sv)}"
                        break
            label = f"{label} ({class_ko(sv['className'])}{extra})"
        labels[label] = sv
    return labels


SERVANT_LABELS = servant_labels()


def label_for_no(no):
    for label, sv in SERVANT_LABELS.items():
        if sv["collectionNo"] == no:
            return label
    return None


def make_searchable(combo, items):
    """콤보박스에 부분 일치 검색(자동완성)을 붙인다."""
    combo.setEditable(True)
    combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
    completer = QCompleter(items, combo)
    completer.setFilterMode(Qt.MatchFlag.MatchContains)
    completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
    completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
    combo.setCompleter(completer)
    # 긴 이름이 카드 폭을 밀어내지 않게 하고, 목록은 이름이 다 보이게 넓힌다
    combo.setSizeAdjustPolicy(
        QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(6)
    width = combo.view().sizeHintForColumn(0) + 30
    combo.view().setMinimumWidth(width)
    completer.popup().setMinimumWidth(width)

    def _show_matches(text):
        if text:
            completer.setCompletionPrefix(text)
            completer.complete()

    def _show_start(_text):
        if not combo.lineEdit().isModified():  # 입력 중에는 커서를 옮기지 않는다
            combo.lineEdit().setCursorPosition(0)

    combo.lineEdit().textEdited.connect(_show_matches)
    combo.currentTextChanged.connect(_show_start)


def white_icon(kind):
    """하얀 재생/정지 아이콘을 직접 그린다."""
    from PySide6.QtGui import QPainter, QPolygon, QColor
    from PySide6.QtCore import QPoint
    pix = QPixmap(48, 48)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor("#ffffff"))
    painter.setPen(Qt.PenStyle.NoPen)
    if kind == "play":
        painter.drawPolygon(QPolygon([QPoint(16, 10), QPoint(16, 38),
                                      QPoint(38, 24)]))
    else:
        painter.drawRoundedRect(13, 13, 22, 22, 3, 3)
    painter.end()
    return QIcon(pix)


def pil_to_pixmap(img, width):
    img = img.resize((width, int(img.height * width / img.width)))
    data = img.convert("RGB").tobytes()
    qimg = QImage(data, img.width, img.height, img.width * 3,
                  QImage.Format.Format_RGB888)
    return QPixmap.fromImage(qimg.copy())


class Signals(QObject):
    status = Signal(str)
    data_updated = Signal(str)
    capture_done = Signal(object)
    face_ready = Signal(object, int)
    update_found = Signal(str)


class Card(QFrame):
    def __init__(self, index, on_change):
        super().__init__()
        self.setObjectName("card")
        self.index = index
        self.on_change = on_change
        self.servant_no = None
        # 사용자가 직접 고친 항목. 그 칸의 그림이 바뀔 때까지 자동 인식이 덮어쓰지 않는다
        self.manual = set()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(5)

        pos = "전열" if index < 3 else "후열"
        self.pos_lbl = QLabel(f"{index + 1}번 · {pos}")
        self.pos_lbl.setStyleSheet("color:#8b93b8; font-weight:bold;")
        lay.addWidget(self.pos_lbl)

        self.portrait = QLabel()
        self.portrait.setFixedHeight(100)
        self.portrait.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.portrait.setStyleSheet("background:#23273a; border-radius:6px;")
        lay.addWidget(self.portrait)
        self.ce_img = QLabel()
        self.ce_img.setFixedHeight(64)
        self.ce_img.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.ce_img.setStyleSheet("background:#23273a; border-radius:6px;")
        lay.addWidget(self.ce_img)

        self.servant_box = QComboBox()
        self.servant_box.addItems(list(SERVANT_LABELS))
        self.servant_box.setCurrentIndex(-1)
        make_searchable(self.servant_box, list(SERVANT_LABELS))
        self.servant_box.lineEdit().setPlaceholderText("서번트 검색")
        self.servant_box.currentTextChanged.connect(lambda _: on_change())
        lay.addWidget(self.servant_box)

        self.ce_box = QComboBox()
        self.ce_box.addItems([c["name"] for c in BOND_CES])
        make_searchable(self.ce_box, [c["name"] for c in BOND_CES])
        self.ce_box.lineEdit().setPlaceholderText("예장 검색")
        self.ce_box.currentTextChanged.connect(lambda _: on_change())
        lay.addWidget(self.ce_box)

        toggles = QGridLayout()
        self.mlb = QCheckBox("풀돌")
        self.friend = QCheckBox("프렌드")
        self.bond15 = QCheckBox("인연15")
        self.grand = QCheckBox("관위")
        for n, cb in enumerate((self.mlb, self.friend, self.bond15, self.grand)):
            cb.stateChanged.connect(lambda _: on_change())
            toggles.addWidget(cb, n // 2, n % 2)
        lay.addLayout(toggles)

        # 관위 보상 예장 슬롯 (관위 체크 시에만 표시)
        self.grand_row = QWidget()
        grow = QHBoxLayout(self.grand_row)
        grow.setContentsMargins(0, 0, 0, 0)
        self.grand_ce_box = QComboBox()
        self.grand_ce_box.addItems([c["name"] for c in BOND_CES])
        make_searchable(self.grand_ce_box, [c["name"] for c in BOND_CES])
        self.grand_ce_box.lineEdit().setPlaceholderText("보상 예장 검색")
        self.grand_ce_box.currentTextChanged.connect(lambda _: on_change())
        self.grand_mlb = QCheckBox("풀돌")
        self.grand_mlb.stateChanged.connect(lambda _: on_change())
        grow.addWidget(QLabel("보상"))
        grow.addWidget(self.grand_ce_box, 1)
        grow.addWidget(self.grand_mlb)
        self.grand_row.hide()
        self.grand.stateChanged.connect(
            lambda s: self.grand_row.setVisible(bool(s)))
        lay.addWidget(self.grand_row)

        self.detail = QLabel()
        self.detail.setWordWrap(True)
        self.detail.setTextFormat(Qt.TextFormat.RichText)
        self.detail.setMinimumHeight(96)
        self.detail.setAlignment(Qt.AlignmentFlag.AlignTop)
        lay.addWidget(self.detail, 1)

        self.total = QLabel("—")
        self.total.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.total.setStyleSheet("font-size:22px; font-weight:bold; color:#ffd76a;")
        lay.addWidget(self.total)

        # clicked/activated는 사용자가 조작했을 때만 발생한다 (코드로 바꾸면 안 불림)
        for field, signal in (("servant", self.servant_box.activated),
                              ("ce", self.ce_box.activated),
                              ("mlb", self.mlb.clicked),
                              ("friend", self.friend.clicked),
                              ("grand", self.grand.clicked)):
            signal.connect(lambda _=None, f=field: self.manual.add(f))

    def servant(self):
        label = self.servant_box.currentText()
        if label in SERVANT_LABELS:
            return SERVANT_LABELS[label]
        return SERVANT_BY_NAME.get(label)

    def party_entry(self):
        entry = {
            "servant": self.servant(),
            "ce": CE_BY_NAME.get(self.ce_box.currentText(), BOND_CES[0]),
            "mlb": self.mlb.isChecked(),
            "friend": self.friend.isChecked(),
            "bond15": self.bond15.isChecked(),
        }
        if self.grand.isChecked():
            entry["grand_ce"] = {
                "ce": CE_BY_NAME.get(self.grand_ce_box.currentText(), BOND_CES[0]),
                "mlb": self.grand_mlb.isChecked(),
            }
        return entry



class CompactWindow(QWidget):
    """표 형식 컴팩트 창: 서번트 | 받는 효과(작게) | 합계(색상)."""

    def __init__(self, main):
        super().__init__()
        self.main = main
        self.setWindowTitle("인연 보너스")
        self.resize(500, 530)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        self.table = QTableWidget(6, 3)
        self.table.setHorizontalHeaderLabels(["서번트", "받는 효과", "합계"])
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, header.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, header.ResizeMode.Stretch)
        header.setSectionResizeMode(2, header.ResizeMode.ResizeToContents)
        for i in range(6):
            self.table.setRowHeight(i, 74)
            for c in range(3):
                lbl = QLabel()
                lbl.setWordWrap(True)
                lbl.setTextFormat(Qt.TextFormat.RichText)
                lbl.setContentsMargins(6, 2, 6, 2)
                self.table.setCellWidget(i, c, lbl)
        lay.addWidget(self.table, 1)
        btn = QPushButton("닫기")
        btn.clicked.connect(self.expand)
        lay.addWidget(btn)

    def expand(self):
        self.hide()

    def update_rows(self, party, results):
        for i, (slot, res) in enumerate(zip(party, results)):
            name = slot["servant"]["name"] if slot["servant"] else "?"
            pos = "전열" if i < 3 else "후열"
            name_lbl = self.table.cellWidget(i, 0)
            name_lbl.setText(
                f'<span style="font-size:14px"><b>{i + 1}번 {name}</b></span><br>'
                f'<span style="color:#8b93b8; font-size:11px">{pos}'
                f'{" · 프렌드" if slot["friend"] else ""}</span>')
            parts = []
            for cname, pct, fl, applies, owner_friend, mlb, uncertain in res["breakdown"]:
                short = (cname.replace("칼데아 ", "").replace(" (전 종류)", "")
                         .replace("NFF에서 사랑을 담아", "NFF")
                         .replace("몽화의 인도 (인연15 패시브)", "몽화의 인도"))
                val = f"+{fl}" if fl else fmt_pct(pct)
                src = "프렌드 " if owner_friend else ""
                if uncertain:
                    parts.append(f'<span style="color:#ffd76a">⚠{src}{short} {val}</span>')
                elif applies:
                    parts.append(f'<span style="color:#7ee787">{src}{short} {val}</span>')
                else:
                    parts.append(f'<span style="color:#ff7b72">{src}{short} ✕</span>')
            if res["position"]:
                parts.append(f'<span style="color:#ffd76a">위치 x'
                             f'{1 + res["position"] / 100:.2f}</span>')
            detail_lbl = self.table.cellWidget(i, 1)
            detail_lbl.setText(
                '<span style="font-size:11px">' +
                " · ".join(parts) + "</span>" if parts else
                '<span style="color:#8b93b8; font-size:11px">받는 효과 없음</span>')
            total_lbl = self.table.cellWidget(i, 2)
            total_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            if slot["friend"]:
                total_lbl.setText('<span style="color:#8b93b8; font-size:14px">프렌드</span>')
            elif slot["servant"] is None:
                total_lbl.setText('<span style="color:#8b93b8; font-size:14px">—</span>')
            elif res["percent_min"] != res["percent"]:
                total_lbl.setText(
                    f'<span style="color:#ffd76a; font-size:15px"><b>'
                    f'{fmt_pct(res["percent_min"])} or {fmt_pct(res["percent"])}'
                    f'</b></span>')
            else:
                flat = f' +{res["flat"]}' if res["flat"] else ""
                total_lbl.setText(
                    f'<span style="color:#7ee787; font-size:17px"><b>'
                    f'{fmt_pct(res["percent"])}{flat}</b></span>')


class MainWindow(QMainWindow):
    def __init__(self, online=True):
        super().__init__()
        self.online = online
        self.setWindowTitle("페그오 인연 보너스")
        self.resize(1320, 640)
        self.atlas = AtlasFaces()
        self.selected_hwnd = None
        self.last_slots = [None] * 6   # 칸별 마지막 자동 인식 결과
        self.last_game_hash = None
        self.servant_prefs = {}        # 서번트별로 기억하는 인연15/보상 예장
        self._applying = False
        self.signals = Signals()
        self.signals.status.connect(self.set_status)
        self.signals.data_updated.connect(self.on_data_updated)
        self.signals.capture_done.connect(self.apply_recognition)
        self.signals.face_ready.connect(self.on_face_ready)
        self.signals.update_found.connect(self.show_update)
        self.capture_busy = False

        central = QWidget()
        self.setCentralWidget(central)
        root = QHBoxLayout(central)

        side = QVBoxLayout()
        side.setSpacing(8)
        live_row = QHBoxLayout()
        live_row.addWidget(QLabel("실시간 캡처"))
        live_row.addStretch(1)
        self.play_btn = QPushButton()
        self.play_btn.setCheckable(True)
        self.play_btn.setFixedSize(44, 34)
        self.play_btn.setIconSize(self.play_btn.size() * 0.55)
        self.play_btn.setToolTip("실시간 캡처 시작/중지")
        self.play_btn.setIcon(white_icon("play"))
        self.play_btn.toggled.connect(self.toggle_live)
        live_row.addWidget(self.play_btn)
        side.addLayout(live_row)
        pick = QPushButton("캡처 창 선택")
        pick.clicked.connect(self.pick_window)
        side.addWidget(pick)
        rank = QPushButton("서번트 목록")
        rank.clicked.connect(self.show_ranking)
        side.addWidget(rank)
        compact = QPushButton("간단히")
        compact.clicked.connect(self.show_compact)
        side.addWidget(compact)
        side.addSpacing(14)
        side.addWidget(QLabel("획득 인연 포인트"))
        self.base_input = QLineEdit()
        self.base_input.setPlaceholderText("예: 1000")
        self.base_input.textChanged.connect(lambda _: self.recalculate())
        side.addWidget(self.base_input)
        side.addStretch(1)
        self.status_lbl = QLabel("실시간 캡처를 켜거나\n캡처 창을 선택하세요")
        self.status_lbl.setWordWrap(True)
        self.status_lbl.setStyleSheet("color:#8b93b8;")
        side.addWidget(self.status_lbl)
        self.update_btn = QPushButton()
        self.update_btn.setStyleSheet(
            "background:#2e5e3a; border-color:#4a9e5f; font-weight:bold; padding:6px;")
        self.update_btn.clicked.connect(self.open_update)
        self.update_btn.hide()
        side.addWidget(self.update_btn)
        version_lbl = QLabel(f"v{version.VERSION}")
        version_lbl.setStyleSheet("color:#5a6285; font-size:11px;")
        side.addWidget(version_lbl)
        side_widget = QWidget()
        side_widget.setFixedWidth(178)
        side_widget.setLayout(side)
        root.addWidget(side_widget)

        cards = QHBoxLayout()
        self.cards = [Card(i, self.recalculate) for i in range(6)]
        for i, card in enumerate(self.cards):
            cards.addWidget(card, 1)
            # 직접 고른 서번트의 얼굴로 바꿔 보여준다
            card.servant_box.activated.connect(
                lambda _idx, i=i: self.on_servant_picked(i))
            card.ce_box.currentTextChanged.connect(
                lambda _t, c=card: self.show_ce_image(c))
        root.addLayout(cards, 1)

        self.compact = CompactWindow(self)
        self.timer = QTimer(self)
        self.timer.setInterval(1200)
        self.timer.timeout.connect(self.capture_tick)

        count = self.atlas.load_signatures()
        if count:
            self.set_status(f"미리 받아둔 얼굴 {count}장으로 자동 인식 중")
        self.load_sample()
        if online:
            threading.Thread(target=self.daily_update, daemon=True).start()
            threading.Thread(target=self.check_update, daemon=True).start()

    # ---------- 상태/계산 ----------
    def set_status(self, text):
        text = text.replace(" · ", "\n").replace(" (", "\n(", 1)
        self.status_lbl.setText(text)

    def current_party(self):
        return [c.party_entry() for c in self.cards]

    def recalculate(self):
        if self._applying:
            return  # 인식 결과를 한꺼번에 반영한 뒤 한 번만 계산한다
        party = self.current_party()
        results = party_bonuses(party)
        try:
            base = float(self.base_input.text().replace(",", ""))
        except ValueError:
            base = 0
        for i, (card, slot, res) in enumerate(zip(self.cards, party, results)):
            pos = "전열" if i < 3 else "후열"
            if slot["servant"]:
                cls = class_ko(slot["servant"]["className"])
                card.pos_lbl.setText(f"{i + 1}번 · {pos} · {cls}"
                                     + (" · 프렌드" if slot["friend"] else ""))
            else:
                card.pos_lbl.setText(f"{i + 1}번 · {pos}")
            lines = []
            for name, pct, fl, applies, owner_friend, mlb, uncertain in res["breakdown"]:
                short = (name.replace("칼데아 ", "").replace(" (전 종류)", "")
                         .replace("NFF에서 사랑을 담아", "NFF"))
                val = f"+{fl}" if fl else fmt_pct(pct)
                src = "프렌드 " if owner_friend else ""
                if uncertain:
                    lines.append(f'<span style="color:#ffd76a">⚠ {src}{short} {val}<br>'
                                 f'&nbsp;&nbsp;재림/영의 단계에 따라 다름</span>')
                elif applies:
                    lines.append(f'<span style="color:#7ee787">✓ {src}{short} {val}</span>')
                else:
                    lines.append(f'<span style="color:#ff7b72">✕ {src}{short} 미적용</span>')
            if res["position"]:
                lines.append(f'<span style="color:#ffd76a">위치 보정 '
                             f'x{1 + res["position"] / 100:.2f}</span>')
            card.detail.setText("<br>".join(lines) or
                                '<span style="color:#8b93b8">받는 효과 없음</span>')
            if slot["friend"]:
                card.total.setText("프렌드 제외")
            elif slot["servant"] is None:
                card.total.setText("—")
            else:
                if res["percent_min"] != res["percent"]:
                    text = f"{fmt_pct(res['percent_min'])} or {fmt_pct(res['percent'])}"
                else:
                    text = fmt_pct(res["percent"])
                if res["flat"]:
                    text += f" +{res['flat']}"
                if base:
                    final = base * (1 + res["percent"] / 100) * \
                        (1 + res["position"] / 100) + res["flat"]
                    if res["percent_min"] != res["percent"]:
                        final_min = base * (1 + res["percent_min"] / 100) * \
                            (1 + res["position"] / 100) + res["flat"]
                        text += f"\n{final_min:,.0f} or {final:,.0f}pt"
                    else:
                        text += f"\n{final:,.0f}pt"
                card.total.setText(text)
        self.compact.update_rows(party, results)

    # ---------- 캡처/인식 ----------
    def toggle_live(self, on):
        self.play_btn.setIcon(white_icon("stop" if on else "play"))
        if on:
            self.timer.start()
            self.capture_tick()
        else:
            self.timer.stop()
            self.set_status("실시간 캡처 꺼짐")

    def capture_tick(self):
        if self.capture_busy:
            return  # 이전 인식이 끝나기 전엔 새로 시작하지 않는다
        self.capture_busy = True
        threading.Thread(target=self._capture_worker, daemon=True).start()

    def _capture_worker(self):
        """캡처+인식은 백그라운드에서, 화면 갱신만 UI 스레드에서 한다."""
        try:
            game, msg = capture_game_area(self.selected_hwnd)
            if game is None:
                self.last_game_hash = None  # 복구되면 상태 문구를 다시 갱신한다
                self.signals.status.emit(msg)
                return
            result = self.recognize_game(game, msg)
            if result is not None:
                self.signals.capture_done.emit(result)
        except Exception as e:
            self.signals.status.emit(f"캡처 오류: {e}")
        finally:
            self.capture_busy = False

    def load_sample(self):
        path = core.SAMPLE
        if os.path.exists(path):
            self.apply_game_image(Image.open(path).convert("RGB"),
                                  "샘플 화면이에요. 실시간 캡처를 켜면 내 화면으로 바뀝니다")

    def recognize_game(self, game_img, status_text):
        """인식 계산만 수행 (백그라운드 스레드용). 화면이 그대로면 None."""
        digest = image_hash(game_img.resize((160, 90)))
        if digest == self.last_game_hash:
            return None
        crops = crop_slots(game_img)
        slots = []
        for i, (portrait, ce_img) in enumerate(crops):
            prev = self.last_slots[i]
            sig = core.region_sig(portrait, core.PORTRAIT_REGION)
            new = prev is None or not core.same_picture(sig, prev["portrait_sig"])
            match = self.atlas.match_servant(portrait) if new else prev["match"]
            slots.append({
                "portrait": portrait, "new_servant": new, "match": match,
                # 기준 그림은 인식한 시점의 것을 유지해야 조금씩 밀리지 않는다
                "portrait_sig": sig if new else prev["portrait_sig"],
                "friend": detect_friend(portrait),
                "grand": core.detect_grand(core.slot_image(game_img, i))})
        # 파티 화면이 아니면 무거운 예장 인식을 건너뛰고 마지막 결과를 지킨다
        if not core.is_party_screen(game_img, [s["match"] for s in slots]):
            return {"digest": None, "slots": None,
                    "status": "파티 확인 화면을 기다리는 중이에요. 마지막 결과를 유지합니다"}

        def recognize_ce(i):
            ce_img, prev = crops[i][1], self.last_slots[i]
            sig = core.region_sig(ce_img, core.CE_REGION)
            empty = detect_empty_ce(ce_img)
            new = prev is None or empty != prev["ce_empty"] or \
                not core.same_picture(sig, prev["ce_sig"])
            if not new:
                name = prev["ce"]
            elif empty:
                name = "없음"
            else:
                name = self.atlas.match_ce(ce_img) or "기타 예장 (인연 효과 없음)"
            return {"new_ce": new, "ce": name, "ce_empty": empty,
                    "ce_sig": sig if new else prev["ce_sig"],
                    "mlb": not empty and detect_mlb(ce_img)}

        # 칸 6개를 병렬로 인식한다 (numpy 연산이라 스레드로 빨라진다)
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=6) as pool:
            for slot, ce in zip(slots, pool.map(recognize_ce, range(6))):
                slot.update(ce)
        return {"digest": digest, "slots": slots, "status": status_text}

    def _align_game(self, game_img):
        """캡처 오프셋이 어긋나면 인식이 무너지므로, 위치를 조금씩 바꿔
        가장 잘 맞는 정렬을 찾는다. 이미 잘 맞으면 그대로 둔다."""
        def total(img):
            score = 0.0
            for portrait, _ce in crop_slots(img):
                _no, sc, _conf = self.atlas.match_servant(portrait)
                score += sc
            return score
        base = total(game_img)
        if base >= 4.2:  # 6칸 평균 0.7 이상이면 정렬 양호
            return game_img
        from PIL import Image as PILImage
        w, h = game_img.size
        best_img, best_score = game_img, base
        for dy in (-36, -24, -12, 12, 24, 36):
            for dx in (-24, -12, 0, 12, 24):
                shifted = PILImage.new("RGB", (w, h), (0, 0, 0))
                shifted.paste(game_img, (dx, dy))
                sc = total(shifted)
                if sc > best_score:
                    best_img, best_score = shifted, sc
        return best_img

    def on_servant_picked(self, i):
        card = self.cards[i]
        sv = card.servant()
        if sv:
            card.servant_no = sv["collectionNo"]
            card.servant_box.setStyleSheet("")
            self.show_servant_face(card, sv["collectionNo"])

    def apply_recognition(self, result):
        self.last_game_hash = result["digest"]
        if result["slots"] is None:
            self.set_status(result["status"])
            return
        guesses = []
        self._applying = True
        try:
            # 칸끼리 자리를 바꿔도 값을 잃지 않게, 먼저 모두 저장한 뒤 반영한다
            for card, slot in zip(self.cards, result["slots"]):
                sv = card.servant()
                if slot["new_servant"] and sv and not card.friend.isChecked():
                    self.servant_prefs[sv["collectionNo"]] = (
                        card.bond15.isChecked(), card.grand_ce_box.currentText(),
                        card.grand_mlb.isChecked())
            for i, slot in enumerate(result["slots"]):
                self._apply_slot(self.cards[i], slot, self.last_slots[i])
                self.last_slots[i] = slot
                if not slot["match"][2] and "servant" not in self.cards[i].manual:
                    guesses.append(f"{i + 1}번 서번트 추정")
        finally:
            self._applying = False
        status = result["status"]
        if guesses:
            status += f" · {', '.join(guesses)} (틀리면 직접 골라주세요)"
        self.set_status(status)
        self.recalculate()

    def _apply_slot(self, card, slot, prev):
        """자동 인식 값이 바뀐 항목만 반영하고, 직접 고친 항목은 건드리지 않는다."""
        if slot["new_servant"]:
            card.manual -= {"servant", "friend", "grand"}
        if slot["new_ce"]:
            card.manual -= {"ce", "mlb"}

        def changed(field, is_new):
            return field not in card.manual and (
                is_new or prev is None or slot[field] != prev[field])

        if slot["new_servant"]:
            self._set_recognized_servant(card, slot)
        for field, box, is_new in (("friend", card.friend, slot["new_servant"]),
                                   ("grand", card.grand, slot["new_servant"]),
                                   ("mlb", card.mlb, slot["new_ce"])):
            if changed(field, is_new):
                box.setChecked(slot[field])
        if changed("ce", slot["new_ce"]):
            card.ce_box.setCurrentText(slot["ce"])

    def _set_recognized_servant(self, card, slot):
        no, _score, confident = slot["match"]
        old = card.servant()
        old_no = old["collectionNo"] if old else None
        if old_no != no:
            # 인연15와 보상 예장은 서번트에 딸린 값이라 칸이 아니라 서번트별로 기억한다
            bond15, grand_ce, grand_mlb = self.servant_prefs.get(
                no, (False, BOND_CES[0]["name"], False))
            card.bond15.setChecked(bond15)
            card.grand_ce_box.setCurrentText(grand_ce)
            card.grand_mlb.setChecked(grand_mlb)
        card.servant_no = no
        card.portrait.setPixmap(pil_to_pixmap(slot["portrait"], 170))
        label = label_for_no(no)
        if label is None:
            card.servant_box.setCurrentIndex(-1)
            card.servant_box.lineEdit().setText("")
            card.servant_box.lineEdit().setPlaceholderText("⚠ 인식 실패 - 직접 선택")
            card.servant_box.setStyleSheet("QComboBox { border: 2px solid #e5484d; }")
            return
        card.servant_box.setCurrentText(label)
        card.servant_box.setStyleSheet(
            "" if confident else "QComboBox { border: 2px solid #e5c548; }")
        self.show_servant_face(card, no)

    def show_ce_image(self, card):
        """인식/선택된 예장의 얼굴 이미지를 카드에 보여준다."""
        name = card.ce_box.currentText()
        url = self.atlas.index["ces"].get(name)
        if not url:
            card.ce_img.clear()
            return
        path = os.path.join(core.DATA, "ce_faces", url.rsplit("/", 1)[-1])
        if os.path.exists(path):
            card.ce_img.setPixmap(QPixmap(path).scaledToHeight(
                64, Qt.TransformationMode.SmoothTransformation))
        else:
            card.ce_img.clear()

    def show_servant_face(self, card, no):
        """캡처 화면 대신 선택된 서번트의 얼굴 이미지를 보여준다."""
        cache = os.path.join(TEMPLATES, "faces")
        path = os.path.join(cache, f"{no}.png")
        pix = QPixmap(path)
        if not pix.isNull():
            card.portrait.setPixmap(pix.scaledToHeight(
                100, Qt.TransformationMode.SmoothTransformation))
            return
        sv = next((x for x in SERVANTS if x["collectionNo"] == no), None)
        if not self.online or not sv or not sv.get("face"):
            return

        def fetch():
            try:
                data = self._fetch(sv["face"])
                Image.open(io.BytesIO(data)).verify()
                core.atomic_write(path, data)
                self.signals.face_ready.emit(card, no)
            except Exception:
                pass

        threading.Thread(target=fetch, daemon=True).start()

    def on_face_ready(self, card, no):
        if card.servant_no == no:  # 받는 사이에 다른 서번트로 바뀌었으면 무시
            self.show_servant_face(card, no)

    def apply_game_image(self, game_img, status_text):
        result = self.recognize_game(game_img, status_text)
        if result is not None:
            self.apply_recognition(result)

    def pick_window(self):
        windows = list_visible_windows()
        dlg = QDialog(self)
        dlg.setWindowTitle("캡처할 창 선택")
        dlg.resize(640, 560)
        lay = QVBoxLayout(dlg)
        lay.addWidget(QLabel("캡처할 창을 고르세요. 고른 창만 계속 봅니다."))
        lst = QListWidget()
        lst.setIconSize(lst.iconSize().__class__(192, 108))
        for hwnd, title, w, h, left, top in windows[:20]:
            mark = "▶ " if hwnd == self.selected_hwnd else ""
            item = QListWidgetItem(f"{mark}{title}  ({w}x{h})")
            thumb = core.capture_window(hwnd) or core.capture_rect(left, top, w, h)
            if thumb is not None:
                item.setIcon(QIcon(pil_to_pixmap(thumb, 192)))
            lst.addItem(item)
        if not windows:
            lst.addItem("선택할 수 있는 창이 없어요 (Windows 전용)")
        lay.addWidget(lst, 1)
        btns = QHBoxLayout()
        choose = QPushButton("이 창 캡처")
        auto = QPushButton("자동 찾기 (MuMu)")
        cancel = QPushButton("취소")
        btns.addWidget(choose)
        btns.addWidget(auto)
        btns.addStretch(1)
        btns.addWidget(cancel)
        lay.addLayout(btns)

        def use_window(hwnd, status):
            self.selected_hwnd = hwnd
            self.last_slots = [None] * 6
            self.last_game_hash = None
            self.set_status(status)
            dlg.accept()
            self.capture_tick()

        def do_choose():
            row = lst.currentRow()
            if 0 <= row < len(windows):
                use_window(windows[row][0], f"선택한 창만 캡처해요: {windows[row][1]}")

        choose.clicked.connect(do_choose)
        lst.itemDoubleClicked.connect(lambda _: do_choose())
        auto.clicked.connect(
            lambda: use_window(None, "MuMu 창을 자동으로 찾아 캡처해요"))
        cancel.clicked.connect(dlg.reject)
        dlg.exec()

    # ---------- 순위/컴팩트 ----------

    def show_ranking(self):
        party = self.current_party()
        owners = [{"ce": p["ce"], "mlb": p["mlb"], "friend": p["friend"]}
                  for p in party]
        for p in party:
            if p.get("grand_ce"):
                owners.append({"ce": p["grand_ce"]["ce"],
                               "mlb": p["grand_ce"]["mlb"],
                               "friend": p["friend"]})
        rows = ranking(owners)
        dlg = QDialog(self)
        dlg.setWindowTitle("서번트 목록")
        dlg.resize(760, 620)
        lay = QVBoxLayout(dlg)
        search = QLineEdit()
        search.setPlaceholderText("서번트 이름 검색")
        lay.addWidget(search)

        # 클래스 필터 (라디오)
        # 비스트 계열(beast*)은 하나로 묶는다
        def class_key(class_name):
            return "beast" if class_name.startswith("beast") else class_name

        class_order = ["saber", "archer", "lancer", "rider", "caster",
                       "assassin", "berserker", "ruler", "avenger",
                       "alterEgo", "moonCancer", "foreigner", "pretender",
                       "shielder", "beast"]
        class_labels = dict(CLASS_KO, beast="비스트")
        present = {class_key(r["servant"]["className"]) for r in rows}
        class_group = QButtonGroup(dlg)
        class_radios = {}
        class_options = [("all", "전체")] + [
            (c, class_labels.get(c, c)) for c in class_order if c in present]
        half = (len(class_options) + 1) // 2
        for chunk in (class_options[:half], class_options[half:]):
            class_row = QHBoxLayout()
            class_row.addWidget(QLabel("클래스" if chunk is class_options[:half] else ""))
            for key, label in chunk:
                rb = QRadioButton(label)
                rb.setChecked(key == "all")
                class_group.addButton(rb)
                class_radios[key] = rb
                class_row.addWidget(rb)
            class_row.addStretch(1)
            lay.addLayout(class_row)

        # 코스트 필터 (라디오)
        cost_row = QHBoxLayout()
        cost_row.addWidget(QLabel("코스트"))
        cost_group = QButtonGroup(dlg)
        cost_radios = {}
        for key, label in [("all", "전체"), (16, "16 (5성)"), (12, "12 (4성)"),
                           (7, "7 (3성)"), (4, "4 (2성)"), (3, "3 (1성)"),
                           (0, "0")]:
            rb = QRadioButton(label)
            rb.setChecked(key == "all")
            cost_group.addButton(rb)
            cost_radios[key] = rb
            cost_row.addWidget(rb)
        cost_row.addStretch(1)
        lay.addLayout(cost_row)

        table = QTableWidget(0, 5)
        table.setHorizontalHeaderLabels(
            ["서번트", "클래스", "코스트", "예장 합계", "적용 예장"])
        table.horizontalHeader().setStretchLastSection(True)
        table.setColumnWidth(0, 230)
        table.setColumnWidth(2, 60)
        lay.addWidget(table, 1)

        label_by_no = {sv["collectionNo"]: label
                       for label, sv in SERVANT_LABELS.items()}

        def fill():
            query = search.text().strip().casefold()
            sel_class = next((k for k, rb in class_radios.items()
                              if rb.isChecked()), "all")
            sel_cost = next((k for k, rb in cost_radios.items()
                             if rb.isChecked()), "all")
            table.setRowCount(0)
            for row in rows:
                sv = row["servant"]
                if query and query not in sv["name"].casefold():
                    continue
                if sel_class != "all" and class_key(sv["className"]) != sel_class:
                    continue
                if sel_cost != "all" and sv.get("cost") != sel_cost:
                    continue
                r = table.rowCount()
                table.insertRow(r)
                vals = [label_by_no.get(sv["collectionNo"], sv["name"]),
                        class_ko(sv["className"]),
                        str(sv.get("cost", "")),
                        fmt_pct(row["percent"]) +
                        (f" +{row['flat']}" if row["flat"] else ""),
                        ", ".join(row["hits"])]
                for c, v in enumerate(vals):
                    table.setItem(r, c, QTableWidgetItem(v))

        search.textChanged.connect(lambda _: fill())
        class_group.buttonClicked.connect(lambda _: fill())
        cost_group.buttonClicked.connect(lambda _: fill())
        fill()
        dlg.exec()


    def show_compact(self):
        self.recalculate()
        self.compact.show()
        self.compact.raise_()  # 원래 창은 그대로 두고 간단히 창만 추가로 띄운다

    def closeEvent(self, event):
        self.timer.stop()
        self.compact.close()  # 간단히 창만 남아 앱이 계속 떠 있지 않게 한다
        super().closeEvent(event)

    # ---------- 새 버전 알림 ----------
    def check_update(self):
        """GitHub 최신 릴리즈를 확인한다. 실패하면 조용히 넘어간다 (다음 실행 때 재시도)."""
        try:
            tag = json.loads(self._fetch(version.LATEST_API))["tag_name"]
            if version.newer(tag):
                self.signals.update_found.emit(tag)
        except Exception:
            pass

    def show_update(self, tag):
        self.update_url = version.release_url(tag)
        self.update_btn.setText(f"새 버전 {tag} 받기")
        self.update_btn.setToolTip("브라우저에서 다운로드 페이지를 엽니다")
        self.update_btn.show()

    def open_update(self):
        QDesktopServices.openUrl(QUrl(self.update_url))

    # ---------- 매일 데이터 갱신 (Atlas 직접, 독자 동작) ----------
    def on_data_updated(self, msg):
        global SERVANT_LABELS
        SERVANT_LABELS = servant_labels()
        names = list(SERVANT_LABELS)
        for card in self.cards:
            # 이름이 바뀌었을 수 있으니 라벨이 아니라 번호로 선택을 되살린다
            sv = card.servant()
            box = card.servant_box
            text = box.currentText()
            box.blockSignals(True)
            box.clear()
            box.addItems(names)
            box.completer().model().setStringList(names)
            box.setCurrentIndex(-1)
            box.setEditText((label_for_no(sv["collectionNo"]) if sv else None) or text)
            box.blockSignals(False)
        self.set_status(msg)
        self.recalculate()

    @staticmethod
    def _fetch(url):
        import urllib.request
        from urllib.parse import urlsplit
        parts = urlsplit(url)
        # 받은 데이터 안의 주소도 여기로 들어오므로 정해진 곳 밖으로는 접속하지 않는다
        if url != version.LATEST_API and (
                parts.scheme != "https"
                or not (parts.hostname or "").endswith(".atlasacademy.io")):
            raise ValueError(f"허용되지 않은 주소: {url}")
        req = urllib.request.Request(url, headers={"User-Agent": "fgo-bond-app"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.read()

    def daily_update(self):
        import datetime
        today = datetime.date.today().isoformat()
        state_path = os.path.join(TEMPLATES, "update_state.json")
        try:
            with open(state_path, encoding="utf-8") as f:
                if json.load(f).get("date") == today:
                    return
        except Exception:
            pass
        try:
            basic = json.loads(self._fetch(
                "https://api.atlasacademy.io/export/KR/basic_servant.json"))
        except Exception:
            return
        by_no = {s["collectionNo"]: s for s in SERVANTS}
        new_servants, changed = [], 0
        for sv in basic:
            no = sv.get("collectionNo")
            if not no or no in NON_PLAYABLE or \
                    sv.get("type") == "enemyCollectionDetail":
                continue
            # basic traits에는 traitAdd 특성(옛 서번트의 짐승과 등)이
            # 빠져 있어서, 보정 특성을 합쳐야 갱신 후에도 NFF 대상이 맞다
            traits = [t["name"] if isinstance(t, dict) else t
                      for t in sv.get("traits", [])]
            for t in core.TRAIT_ALWAYS.get(str(no), []):
                if t not in traits:
                    traits.append(t)
            entry = {"collectionNo": no, "name": sv["name"],
                     "className": sv.get("className", ""),
                     "rarity": sv.get("rarity", 0),
                     "traits": traits,
                     "face": sv.get("face", ""), "id": sv.get("id"),
                     "cost": {5: 16, 4: 12, 3: 7, 2: 4, 1: 3, 0: 0}.get(sv.get("rarity", 0), 0)}
            if no in by_no:
                if by_no[no].get("traits") != entry["traits"] or \
                        by_no[no].get("name") != entry["name"]:
                    by_no[no].update(entry)
                    changed += 1
            else:
                SERVANTS.append(entry)
                by_no[no] = entry
                new_servants.append(entry)
        SERVANTS.sort(key=lambda s: s["collectionNo"])
        SERVANT_BY_NAME.clear()
        SERVANT_BY_NAME.update({s["name"]: s for s in SERVANTS})
        # 지난번에 그림을 못 받은 서번트도 템플릿이 생길 때까지 매일 다시 시도한다
        known = self.atlas.narrow_nos()
        added = self._fetch_narrow([
            s for s in basic if s.get("collectionNo") in by_no
            and s["collectionNo"] not in known])
        try:
            core.atomic_write(os.path.join(TEMPLATES, "servants_updated.json"),
                              json.dumps(SERVANTS, ensure_ascii=False).encode("utf-8"))
            core.atomic_write(state_path, json.dumps(
                {"date": today, "source": "Atlas Academy"}).encode("utf-8"))
        except OSError:
            pass  # 저장할 수 없는 환경이면 다음 실행 때 다시 받는다
        if new_servants or changed:
            msg = "데이터 갱신: "
            if new_servants:
                names = ", ".join(s["name"] for s in new_servants[:3])
                msg += f"새 서번트 {len(new_servants)}기 ({names}) 인식용 그림 {added}장 추가"
            if changed:
                msg += f" · 특성 변경 {changed}기 반영"
            self.signals.data_updated.emit(msg)
        else:
            self.signals.status.emit(
                f"데이터 최신 상태예요 (Atlas Academy, 서번트 {len(SERVANTS)}기)")

    def _fetch_narrow(self, servants):
        """새 서번트의 NarrowFigure를 받아 인식 템플릿에 추가하고 장수를 반환.

        servants는 Atlas basic 항목이다 (저장된 servants.json에는 id가 없다).
        """
        tpls, nos = [], []
        for sv in servants:
            try:
                nice = json.loads(self._fetch(
                    f"https://api.atlasacademy.io/nice/KR/servant/{sv['id']}"))
                groups = (nice.get("extraAssets") or {}).get("narrowFigure") or {}
                urls = {u for group in groups.values() for u in group.values()}
            except Exception:
                continue
            for url in sorted(urls):
                # KR 경로에 아직 그림이 없는 서번트는 JP 경로에서 받는다
                for candidate in (url, url.replace("/KR/", "/JP/")):
                    try:
                        img = Image.open(io.BytesIO(self._fetch(candidate)))
                        tpls.append(core.narrow_template(img))
                        nos.append(sv["collectionNo"])
                        break
                    except Exception:
                        continue
        if tpls:
            try:
                self.atlas.add_narrow(tpls, nos)
            except OSError:
                pass  # 저장은 못 해도 이번 실행에서는 인식에 쓴다
        return len(tpls)


def self_test():
    """빌드한 exe 점검용 (--self-test): 샘플 파티를 제대로 읽으면 0, 아니면 1."""
    try:
        app = QApplication(sys.argv)
        win = MainWindow(online=False)
        found = [slot and slot["match"][0] for slot in win.last_slots]
        ces = [card.ce_box.currentText() for card in win.cards]
        win.close()
        app.processEvents()
        return 0 if found == [355, 284, 441, 284, 440, 1] and \
            ces[3:] == ["칼데아 티타임", "지성의 한 땀", "없음"] else 1
    except Exception:
        return 1


def main():
    if "--self-test" in sys.argv:
        sys.exit(self_test())
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "fgo.bond.bonus")
        except Exception:
            pass
    app = QApplication(sys.argv)
    icon_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.png")
    if os.path.exists(icon_path):
        app.setWindowIcon(QIcon(icon_path))
    app.setStyleSheet(STYLE)
    win = MainWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
