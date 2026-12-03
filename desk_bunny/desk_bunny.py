#!/usr/bin/env python3
"""
desk_bunny.py — 마우스/키보드를 그대로 따라 하는 데스크톱 토끼 (Ubuntu용)

  * 마우스를 움직이면 → 토끼 오른손이 책상 위 마우스를 같이 움직임
  * 클릭하면        → 책상 위 마우스 버튼이 눌림
  * 키보드를 치면   → 토끼 왼손이 키보드를 탕탕 치고, 친 키가 말풍선에 뜸

입력 백엔드
  - pynput : X11 세션(“Ubuntu on Xorg”)에서 동작. 권한 필요 없음.
  - evdev  : Wayland 세션에서도 동작. /dev/input 읽기 권한(input 그룹) 필요.
  - demo   : 실제 입력 없이 자동으로 타이핑/마우스 흉내 (테스트용)

실행 예)
  python3 desk_bunny.py                 # 세션 보고 백엔드 자동 선택
  python3 desk_bunny.py --backend evdev # Wayland
  python3 desk_bunny.py --demo          # 데모

조작: 토끼를 왼쪽 드래그 → 창 이동 / 우클릭 → 메뉴(크기, 말풍선, 종료)
"""
from __future__ import annotations

import argparse
import math
import os
import random
import sys
import threading
import time

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QAction, QBrush, QColor, QFont, QFontMetricsF,
                           QGuiApplication, QPainter, QPainterPath, QPen)
from PySide6.QtWidgets import QApplication, QMenu, QWidget

# ──────────────────────────────────────────────────────────────
# 키 이름 → 화면 표시용 라벨
# ──────────────────────────────────────────────────────────────
SPECIAL_LABELS = {
    "space": " ", "enter": "⏎", "return": "⏎", "kpenter": "⏎",
    "backspace": "⌫", "tab": "Tab", "esc": "Esc", "escape": "Esc",
    "shift": "Shift", "shift_l": "Shift", "shift_r": "Shift",
    "leftshift": "Shift", "rightshift": "Shift",
    "ctrl": "Ctrl", "ctrl_l": "Ctrl", "ctrl_r": "Ctrl",
    "leftctrl": "Ctrl", "rightctrl": "Ctrl",
    "alt": "Alt", "alt_l": "Alt", "alt_r": "Alt", "alt_gr": "AltGr",
    "leftalt": "Alt", "rightalt": "Alt",
    "cmd": "Super", "cmd_l": "Super", "cmd_r": "Super",
    "leftmeta": "Super", "rightmeta": "Super",
    "caps_lock": "Caps", "capslock": "Caps",
    "delete": "Del", "up": "↑", "down": "↓", "left": "←", "right": "→",
    "hangeul": "한/영", "hanja": "한자",
}
MODIFIERS = {"Shift", "Ctrl", "Alt", "AltGr", "Super", "Caps"}


def label_from_name(name: str) -> str:
    """'a' -> 'a', 'space' -> ' ', 'KEY_LEFTSHIFT' -> 'Shift', 'f5' -> 'F5'"""
    n = name.lower()
    if n.startswith("key_"):
        n = n[4:]
    if n in SPECIAL_LABELS:
        return SPECIAL_LABELS[n]
    if len(n) == 1:
        return n
    return n.upper() if n.startswith("f") and n[1:].isdigit() else n.capitalize()


# ──────────────────────────────────────────────────────────────
# 입력 브리지: 백엔드 스레드 → Qt 메인 스레드 (시그널은 자동으로 queued 연결)
# ──────────────────────────────────────────────────────────────
class InputBridge(QObject):
    key_down = Signal(str)          # 표시용 라벨
    key_up = Signal()
    mouse_abs = Signal(float, float)  # 절대 좌표(px)
    mouse_rel = Signal(float, float)  # 상대 이동량(px) — evdev
    mouse_button = Signal(int, bool)  # 0=좌, 1=우, 2=휠/기타 / pressed


def start_pynput(bridge: InputBridge) -> None:
    from pynput import keyboard, mouse

    def on_press(key):
        char = getattr(key, "char", None)
        if char:
            bridge.key_down.emit(char)
        else:
            bridge.key_down.emit(label_from_name(getattr(key, "name", None) or "?"))

    def on_release(_key):
        bridge.key_up.emit()

    def on_move(x, y):
        bridge.mouse_abs.emit(float(x), float(y))

    def on_click(_x, _y, button, pressed):
        idx = {mouse.Button.left: 0, mouse.Button.right: 1}.get(button, 2)
        bridge.mouse_button.emit(idx, pressed)

    keyboard.Listener(on_press=on_press, on_release=on_release, daemon=True).start()
    mouse.Listener(on_move=on_move, on_click=on_click, daemon=True).start()


def start_evdev(bridge: InputBridge) -> None:
    import evdev
    from evdev import ecodes

    devices = []
    for path in evdev.list_devices():
        try:
            dev = evdev.InputDevice(path)
        except PermissionError:
            continue
        caps = dev.capabilities()
        keys = caps.get(ecodes.EV_KEY, [])
        is_kbd = ecodes.KEY_A in keys and ecodes.KEY_SPACE in keys
        is_mouse = ecodes.BTN_LEFT in keys and ecodes.EV_REL in caps
        if is_kbd or is_mouse:
            devices.append(dev)
    if not devices:
        raise PermissionError(
            "/dev/input 장치를 읽을 수 없습니다. "
            "`sudo usermod -aG input $USER` 후 재로그인하세요.")

    btn_map = {ecodes.BTN_LEFT: 0, ecodes.BTN_RIGHT: 1, ecodes.BTN_MIDDLE: 2}

    def loop(dev):
        try:
            for ev in dev.read_loop():
                if ev.type == ecodes.EV_KEY:
                    if ev.code in btn_map:
                        bridge.mouse_button.emit(btn_map[ev.code], ev.value != 0)
                    elif ev.value == 1:               # 1=press, 2=repeat, 0=release
                        name = ecodes.KEY.get(ev.code, "?")
                        if isinstance(name, list):
                            name = name[0]
                        bridge.key_down.emit(label_from_name(name))
                    elif ev.value == 0:
                        bridge.key_up.emit()
                elif ev.type == ecodes.EV_REL:
                    if ev.code == ecodes.REL_X:
                        bridge.mouse_rel.emit(float(ev.value), 0.0)
                    elif ev.code == ecodes.REL_Y:
                        bridge.mouse_rel.emit(0.0, float(ev.value))
        except OSError:
            pass  # 장치 분리됨

    for d in devices:
        threading.Thread(target=loop, args=(d,), daemon=True).start()
    print(f"[evdev] {len(devices)}개 장치 감시: " + ", ".join(d.name for d in devices))


# ──────────────────────────────────────────────────────────────
# 그리기 상수 (논리 좌표 400 x 330 캔버스 기준)
# ──────────────────────────────────────────────────────────────
W, H = 400, 330
OUTLINE = QColor(70, 55, 60)
FUR = QColor(255, 253, 247)
PINK = QColor(255, 184, 198)
CHEEK = QColor(255, 140, 165, 130)
DESK = QColor(226, 190, 145)
DESK_EDGE = QColor(185, 145, 100)
KBD = QColor(246, 246, 252)
KEYCAP = QColor(214, 220, 232)
KEY_HIT = QColor(255, 160, 185)
PAD = QColor(170, 200, 230)

KBD_ROWS, KBD_COLS = 3, 10


def round_pen(color, width):
    return QPen(color, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)


class Bunny(QWidget):
    def __init__(self, bridge: InputBridge, scale: float = 0.8, show_text: bool = True):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle("desk bunny")
        self.scale_ = scale
        self.show_text = show_text
        self._apply_size()

        geo = QGuiApplication.primaryScreen().virtualGeometry()
        self.screen_rect = (geo.x(), geo.y(), geo.width(), geo.height())
        self.cursor = [geo.x() + geo.width() / 2, geo.y() + geo.height() / 2]

        # 애니메이션 상태
        self.mouse_n = [0.0, 0.0]      # 목표 (-1..1)
        self.mouse_d = [0.0, 0.0]      # 화면에 그려지는 값 (스무딩)
        self.buttons = [False, False, False]
        self.keys_held = 0
        self.last_key_t = -10.0
        self.paw_t = 0.0                # 0=들림, 1=키보드 내려침
        self.paw_side = 0               # 키보드 칠 때 손 위치 좌/우 번갈아
        self.hit_key = -1
        self.ears = [[0.0, 0.0], [0.0, 0.0]]   # [각도, 각속도]
        self.energy = 0.0
        self.tokens: list[str] = []
        self.next_blink = time.monotonic() + 2.5
        self.blink_until = 0.0
        self._drag_off = None

        bridge.key_down.connect(self.on_key_down)
        bridge.key_up.connect(self.on_key_up)
        bridge.mouse_abs.connect(self.on_mouse_abs)
        bridge.mouse_rel.connect(self.on_mouse_rel)
        bridge.mouse_button.connect(self.on_mouse_button)

        self._last = time.monotonic()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(16)

        # 화면 오른쪽 아래에 배치
        avail = QGuiApplication.primaryScreen().availableGeometry()
        self.move(avail.right() - self.width() - 20, avail.bottom() - self.height() - 20)

    def _apply_size(self):
        self.setFixedSize(int(W * self.scale_), int(H * self.scale_))

    # ── 입력 이벤트 ─────────────────────────────────────────
    def on_key_down(self, label: str):
        now = time.monotonic()
        self.keys_held = min(self.keys_held + 1, 10)
        self.last_key_t = now
        self.paw_side ^= 1
        self.hit_key = (hash(label) + self.paw_side * 3) % (KBD_ROWS * KBD_COLS)
        self.energy = min(1.0, self.energy + 0.12)
        for ear in self.ears:
            ear[1] += random.uniform(-160, 160)

        if label == "⌫":
            if self.tokens:
                self.tokens.pop()
        elif label in MODIFIERS:
            pass
        else:
            self.tokens.append(label if len(label) == 1 else f"[{label}]")
            self.tokens = self.tokens[-40:]

    def on_key_up(self):
        self.keys_held = max(0, self.keys_held - 1)

    def _set_norm(self):
        x0, y0, w, h = self.screen_rect
        self.mouse_n[0] = max(-1.0, min(1.0, (self.cursor[0] - x0) / w * 2 - 1))
        self.mouse_n[1] = max(-1.0, min(1.0, (self.cursor[1] - y0) / h * 2 - 1))

    def on_mouse_abs(self, x, y):
        self.cursor = [x, y]
        self._set_norm()

    def on_mouse_rel(self, dx, dy):
        x0, y0, w, h = self.screen_rect
        self.cursor[0] = max(x0, min(x0 + w, self.cursor[0] + dx))
        self.cursor[1] = max(y0, min(y0 + h, self.cursor[1] + dy))
        self._set_norm()

    def on_mouse_button(self, idx, pressed):
        self.buttons[idx] = pressed

    # ── 물리/애니메이션 ──────────────────────────────────────
    def tick(self):
        now = time.monotonic()
        dt = min(0.05, now - self._last)
        self._last = now

        down = self.keys_held > 0 or (now - self.last_key_t) < 0.09
        self.paw_t += ((1.0 if down else 0.0) - self.paw_t) * min(1.0, dt * 40)
        for i in range(2):
            self.mouse_d[i] += (self.mouse_n[i] - self.mouse_d[i]) * min(1.0, dt * 18)
        for ear in self.ears:                     # 감쇠 스프링
            acc = -90 * ear[0] - 9 * ear[1]
            ear[1] += acc * dt
            ear[0] += ear[1] * dt
            ear[0] = max(-25.0, min(25.0, ear[0]))
        self.energy = max(0.0, self.energy - dt * 0.6)
        if now > self.next_blink:
            self.blink_until = now + 0.13
            self.next_blink = now + random.uniform(2.0, 5.0)
        if now - self.last_key_t > 2.5 and self.tokens:
            self.tokens.clear()
        self.update()

    # ── 그리기 ──────────────────────────────────────────────
    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(self.width() / W, self.height() / H)
        now = time.monotonic()
        mx, my = self.mouse_d

        p.save()
        p.translate(0, 30)
        self.draw_ear(p, QPointF(168, 82), -14 + self.ears[0][0])
        self.draw_ear(p, QPointF(232, 82), 14 + self.ears[1][0])
        self.outline_fill(p, FUR)
        p.drawEllipse(QPointF(200, 212), 72, 56)            # 몸
        p.drawEllipse(QPointF(200, 130), 90, 72)            # 머리
        self.draw_face(p, now, mx, my)

        # 책상 + 키보드 + 마우스패드
        p.setPen(QPen(DESK_EDGE, 3))
        p.setBrush(DESK)
        p.drawRoundedRect(QRectF(-10, 232, W + 20, 80), 10, 10)
        self.draw_keyboard(p)
        mouse_pos = self.draw_mouse(p, mx, my)

        # 팔 (책상 위에 올라오게 마지막에)
        side_dx = -18 if self.paw_side else 10
        up = QPointF(122, 205)
        down = QPointF(100 + side_dx, 248)
        paw = up + (down - up) * self.paw_t
        self.draw_arm(p, QPointF(158, 196), paw)
        self.draw_arm(p, QPointF(242, 196), mouse_pos + QPointF(0, -10))
        p.restore()

        if self.show_text and self.tokens:
            self.draw_bubble(p, "".join(self.tokens))
        p.end()

    @staticmethod
    def outline_fill(p, color, width=3.0):
        p.setPen(QPen(OUTLINE, width))
        p.setBrush(color)

    def draw_ear(self, p, base, angle):
        p.save()
        p.translate(base)
        p.rotate(angle)
        self.outline_fill(p, FUR)
        p.drawEllipse(QRectF(-18, -100, 36, 112))
        p.setPen(Qt.NoPen)
        p.setBrush(PINK)
        p.drawEllipse(QRectF(-8, -86, 16, 82))
        p.restore()

    def draw_face(self, p, now, mx, my):
        typing = (now - self.last_key_t) < 0.4
        excited = self.energy > 0.55
        ox, oy = mx * 4, my * 3                             # 눈동자가 커서 쪽을 봄
        p.setPen(Qt.NoPen)
        p.setBrush(CHEEK)
        p.drawEllipse(QPointF(150, 150), 16, 9)
        p.drawEllipse(QPointF(250, 150), 16, 9)

        for ex in (168, 232):
            c = QPointF(ex + ox, 128 + oy)
            if now < self.blink_until:
                p.setPen(round_pen(OUTLINE, 3))
                p.drawLine(c + QPointF(-7, 0), c + QPointF(7, 0))
            elif excited:                                    # ^ ^
                p.setPen(round_pen(OUTLINE, 3.5))
                path = QPainterPath(c + QPointF(-8, 4))
                path.lineTo(c + QPointF(0, -5))
                path.lineTo(c + QPointF(8, 4))
                p.setBrush(Qt.NoBrush)
                p.drawPath(path)
            else:
                p.setPen(Qt.NoPen)
                p.setBrush(OUTLINE)
                p.drawEllipse(c, 7, 9)
                p.setBrush(Qt.white)
                p.drawEllipse(c + QPointF(-2.5, -3.5), 2.6, 2.6)

        p.setPen(Qt.NoPen)
        p.setBrush(PINK)
        p.drawEllipse(QPointF(200, 140), 5, 3.5)
        p.setPen(round_pen(OUTLINE, 2.5))
        if typing:                                           # 입 벌림
            p.setBrush(QColor(230, 100, 120))
            p.drawEllipse(QPointF(200, 153), 7, 6 + 3 * self.paw_t)
        else:                                                # ω
            p.setBrush(Qt.NoBrush)
            path = QPainterPath(QPointF(190, 146))
            path.quadTo(QPointF(195, 156), QPointF(200, 147))
            path.quadTo(QPointF(205, 156), QPointF(210, 146))
            p.drawPath(path)

    def draw_keyboard(self, p):
        rect = QRectF(30, 240, 150, 40)
        p.setPen(QPen(OUTLINE, 2.5))
        p.setBrush(KBD)
        p.drawRoundedRect(rect, 6, 6)
        kw, kh = (rect.width() - 12) / KBD_COLS, (rect.height() - 10) / KBD_ROWS
        flash = (time.monotonic() - self.last_key_t) < 0.12
        p.setPen(Qt.NoPen)
        for r in range(KBD_ROWS):
            for c in range(KBD_COLS):
                idx = r * KBD_COLS + c
                p.setBrush(KEY_HIT if flash and idx == self.hit_key else KEYCAP)
                p.drawRoundedRect(QRectF(rect.x() + 6 + c * kw + 1, rect.y() + 5 + r * kh + 1,
                                         kw - 2, kh - 2), 2, 2)

    def draw_mouse(self, p, mx, my):
        p.setPen(QPen(OUTLINE, 2))
        p.setBrush(PAD)
        p.drawRoundedRect(QRectF(250, 240, 120, 44), 8, 8)
        c = QPointF(310 + mx * 42, 264 + my * 11)
        body = QRectF(c.x() - 13, c.y() - 17, 26, 34)
        self.outline_fill(p, Qt.white, 2.5)
        p.drawRoundedRect(body, 13, 13)
        for i, (x0, x1) in enumerate(((body.left(), c.x()), (c.x(), body.right()))):
            if self.buttons[i]:
                p.setPen(Qt.NoPen)
                p.setBrush(KEY_HIT)
                p.drawRect(QRectF(x0 + 2, body.top() + 3, x1 - x0 - 4, 11))
        p.setPen(QPen(OUTLINE, 1.8))
        p.drawLine(QPointF(c.x(), body.top() + 1), QPointF(c.x(), body.top() + 14))
        p.drawLine(QPointF(body.left() + 1, body.top() + 14), QPointF(body.right() - 1, body.top() + 14))
        return c

    def draw_arm(self, p, shoulder, paw):
        p.setPen(round_pen(OUTLINE, 27))
        p.drawLine(shoulder, paw)
        p.setPen(round_pen(FUR, 21))
        p.drawLine(shoulder, paw)
        self.outline_fill(p, FUR, 2.5)
        p.drawEllipse(paw, 15, 12)
        p.setPen(Qt.NoPen)
        p.setBrush(PINK)
        for dx in (-6, 0, 6):
            p.drawEllipse(paw + QPointF(dx, 3), 2.6, 2.6)

    def draw_bubble(self, p, text):
        font = QFont()
        font.setPixelSize(17)
        font.setBold(True)
        p.setFont(font)
        fm = QFontMetricsF(font)
        while text and fm.horizontalAdvance(text) > 150:
            text = text[1:]
        tw = max(30.0, fm.horizontalAdvance(text))
        box = QRectF(8, 8, tw + 22, 34)
        self.outline_fill(p, Qt.white, 2.5)
        p.drawRoundedRect(box, 14, 14)
        tail = QPainterPath(QPointF(box.right() - 22, box.bottom() - 1))
        tail.lineTo(QPointF(box.right() - 4, box.bottom() + 14))
        tail.lineTo(QPointF(box.right() - 10, box.bottom() - 1))
        p.drawPath(tail)
        p.setPen(Qt.NoPen)
        p.drawRect(QRectF(box.right() - 21, box.bottom() - 4, 10, 4))
        p.setPen(OUTLINE)
        p.drawText(box, Qt.AlignCenter, text)

    # ── 창 조작 ─────────────────────────────────────────────
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._drag_off = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        if self._drag_off is not None:
            self.move(e.globalPosition().toPoint() - self._drag_off)

    def mouseReleaseEvent(self, _e):
        self._drag_off = None

    def contextMenuEvent(self, e):
        menu = QMenu(self)
        bigger, smaller = QAction("크게", menu), QAction("작게", menu)
        text = QAction("친 글자 말풍선 표시", menu, checkable=True, checked=self.show_text)
        quit_ = QAction("종료", menu)
        bigger.triggered.connect(lambda: self._resize(1.15))
        smaller.triggered.connect(lambda: self._resize(1 / 1.15))
        text.toggled.connect(lambda v: setattr(self, "show_text", v))
        quit_.triggered.connect(QApplication.quit)
        for a in (bigger, smaller, text):
            menu.addAction(a)
        menu.addSeparator()
        menu.addAction(quit_)
        menu.exec(e.globalPos())

    def _resize(self, k):
        self.scale_ = max(0.4, min(2.5, self.scale_ * k))
        self._apply_size()


# ──────────────────────────────────────────────────────────────
# 데모 입력 (실제 입력 없이 동작 확인)
# ──────────────────────────────────────────────────────────────
def start_demo(bridge: InputBridge, app: QApplication) -> None:
    text = "hello bunny! typing~ "
    state = {"i": 0, "t0": time.monotonic()}
    geo = QGuiApplication.primaryScreen().virtualGeometry()

    def type_one():
        ch = text[state["i"] % len(text)]
        state["i"] += 1
        bridge.key_down.emit(ch)
        QTimer.singleShot(60, bridge.key_up.emit)

    def move():
        t = time.monotonic() - state["t0"]
        bridge.mouse_abs.emit(geo.x() + geo.width() * (0.5 + 0.45 * math.cos(t * 1.3)),
                              geo.y() + geo.height() * (0.5 + 0.45 * math.sin(t * 2.1)))
        bridge.mouse_button.emit(0, int(t * 1.5) % 4 == 0)

    t1, t2 = QTimer(app), QTimer(app)
    t1.timeout.connect(type_one)
    t2.timeout.connect(move)
    t1.start(140)
    t2.start(16)


def pick_backend(name: str) -> str:
    if name != "auto":
        return name
    session = os.environ.get("XDG_SESSION_TYPE", "").lower()
    return "evdev" if session == "wayland" else "pynput"


def main():
    ap = argparse.ArgumentParser(description="마우스/키보드를 따라 하는 데스크톱 토끼")
    ap.add_argument("--backend", choices=["auto", "pynput", "evdev"], default="auto")
    ap.add_argument("--demo", action="store_true", help="실제 입력 대신 자동 데모")
    ap.add_argument("--scale", type=float, default=0.8, help="창 크기 배율 (기본 0.8)")
    ap.add_argument("--no-text", action="store_true", help="친 글자 말풍선 숨김 (비번 입력/화면공유 시)")
    ap.add_argument("--snapshot", metavar="PNG", help="(개발용) 1.5초 후 화면을 PNG로 저장하고 종료")
    args = ap.parse_args()

    # Wayland에서는 창 위치 지정/항상 위가 무시되므로 XWayland로 띄움
    if os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland":
        os.environ.setdefault("QT_QPA_PLATFORM", "xcb")

    app = QApplication(sys.argv)
    bridge = InputBridge()
    bunny = Bunny(bridge, scale=args.scale, show_text=not args.no_text)

    if args.demo or args.snapshot:
        start_demo(bridge, app)
    else:
        backend = pick_backend(args.backend)
        try:
            (start_evdev if backend == "evdev" else start_pynput)(bridge)
            print(f"[desk_bunny] backend = {backend}")
        except Exception as ex:  # noqa: BLE001
            print(f"[desk_bunny] {backend} 백엔드 시작 실패: {ex}\n"
                  f"  → Wayland면 --backend evdev (input 그룹 필요), X11이면 --backend pynput",
                  file=sys.stderr)
            return 1

    bunny.show()
    if args.snapshot:
        QTimer.singleShot(1500, lambda: (bunny.grab().save(args.snapshot), app.quit()))
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
