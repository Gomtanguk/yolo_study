#!/usr/bin/env python3
"""
desk_bunny.py — 둥근 책상 앞에 앉아 내 키보드/마우스를 그대로 따라 치는 데스크톱 펫 (Ubuntu)

  * 키를 누르면   → 미니 키보드에서 "같은 위치의 키"에 불이 들어오고, 그쪽 손이 그 키를 내려침
                    (키보드 왼쪽 절반 = 왼손, 오른쪽 절반 = 오른손. 한글 자판도 같은 자리로 매핑)
  * 마우스 이동   → 오른손이 책상 위 마우스를 같은 방향으로 움직임 / 클릭하면 버튼이 눌림
  * 빠르게 연타   → 리액션 팝업 (reactions/ 폴더 이미지 중 랜덤, 없으면 기본 이펙트)
  * --skin DIR    → 캐릭터를 내가 준비한 PNG로 교체

입력 백엔드
  - pynput : X11 세션에서 동작 (권한 불필요)
  - evdev  : Wayland 세션에서도 동작 (/dev/input 읽기 → input 그룹 필요)
  - --demo : 실제 입력 없이 자동 데모

조작: 왼쪽 드래그 → 창 이동 / 우클릭 → 메뉴
"""
from __future__ import annotations

import argparse
import math
import os
import random
import sys
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QAction, QColor, QFont, QFontMetricsF, QGuiApplication,
                           QPainter, QPainterPath, QPen, QPixmap, QPolygonF)
from PySide6.QtWidgets import QApplication, QMenu, QWidget

HERE = Path(__file__).resolve().parent

# ──────────────────────────────────────────────────────────────
# 키 식별 (키보드 위 "물리적 자리") + 말풍선 라벨
# ──────────────────────────────────────────────────────────────
NAME_TO_ID = {
    "space": "space", "enter": "enter", "return": "enter", "kpenter": "enter",
    "backspace": "bksp", "tab": "tab", "caps_lock": "caps", "capslock": "caps",
    "shift": "lshift", "shift_l": "lshift", "leftshift": "lshift",
    "shift_r": "rshift", "rightshift": "rshift",
    "ctrl": "lctrl", "ctrl_l": "lctrl", "leftctrl": "lctrl",
    "ctrl_r": "rctrl", "rightctrl": "rctrl", "hanja": "rctrl",
    "alt": "lalt", "alt_l": "lalt", "leftalt": "lalt",
    "alt_r": "ralt", "alt_gr": "ralt", "rightalt": "ralt", "hangeul": "ralt",
    "cmd": "super", "cmd_l": "super", "cmd_r": "super", "leftmeta": "super", "rightmeta": "super",
    # evdev 기호 키 이름
    "grave": "`", "minus": "-", "equal": "=", "leftbrace": "[", "rightbrace": "]",
    "backslash": "\\", "semicolon": ";", "apostrophe": "'", "comma": ",", "dot": ".", "slash": "/",
}
ID_TO_LABEL = {
    "space": " ", "enter": "⏎", "bksp": "⌫", "tab": "Tab", "caps": "Caps",
    "lshift": "Shift", "rshift": "Shift", "lctrl": "Ctrl", "rctrl": "Ctrl",
    "lalt": "Alt", "ralt": "Alt", "super": "Super",
}
MODIFIER_IDS = {"lshift", "rshift", "lctrl", "rctrl", "lalt", "ralt", "super", "caps"}
SHIFT_SYMBOLS = dict(zip('~!@#$%^&*()_+{}|:"<>?', "`1234567890-=[]\\;',./"))
HANGUL_TO_KEY = dict(zip("ㅂㅈㄷㄱㅅㅛㅕㅑㅐㅔㅁㄴㅇㄹㅎㅗㅓㅏㅣㅋㅌㅊㅍㅠㅜㅡㅃㅉㄸㄲㅆㅒㅖ",
                         "qwertyuiopasdfghjklzxcvbnmqwertop"))


def key_from_char(ch: str) -> tuple[str, str]:
    """pynput char → (key_id, 말풍선 라벨)"""
    low = ch.lower()
    kid = HANGUL_TO_KEY.get(ch) or SHIFT_SYMBOLS.get(ch) or low
    return kid, ch


def key_from_name(name: str) -> tuple[str, str]:
    """'space' / 'KEY_LEFTSHIFT' / 'KEY_A' / 'f5' → (key_id, 라벨)"""
    n = name.lower()
    if n.startswith("key_"):
        n = n[4:]
    if len(n) == 1:
        return n, n
    kid = NAME_TO_ID.get(n, n)
    if len(kid) == 1:
        return kid, kid
    return kid, ID_TO_LABEL.get(kid, n.upper() if n[:1] == "f" and n[1:].isdigit() else n.capitalize())


# ──────────────────────────────────────────────────────────────
# 입력 브리지: 백엔드 스레드 → Qt 메인 스레드 (자동 queued 연결)
# ──────────────────────────────────────────────────────────────
class InputBridge(QObject):
    key_down = Signal(str, str)        # key_id, label
    key_up = Signal(str)               # key_id
    mouse_abs = Signal(float, float)
    mouse_rel = Signal(float, float)
    mouse_button = Signal(int, bool)   # 0=좌 1=우 2=기타


def start_pynput(bridge: InputBridge) -> None:
    from pynput import keyboard, mouse

    def ident(key):
        ch = getattr(key, "char", None)
        return key_from_char(ch) if ch else key_from_name(getattr(key, "name", None) or "?")

    keyboard.Listener(
        on_press=lambda k: bridge.key_down.emit(*ident(k)),
        on_release=lambda k: bridge.key_up.emit(ident(k)[0]),
        daemon=True).start()
    mouse.Listener(
        on_move=lambda x, y: bridge.mouse_abs.emit(float(x), float(y)),
        on_click=lambda _x, _y, b, pressed: bridge.mouse_button.emit(
            {mouse.Button.left: 0, mouse.Button.right: 1}.get(b, 2), pressed),
        daemon=True).start()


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
        if (ecodes.KEY_A in keys and ecodes.KEY_SPACE in keys) or \
           (ecodes.BTN_LEFT in keys and ecodes.EV_REL in caps):
            devices.append(dev)
    if not devices:
        raise PermissionError("/dev/input 장치를 읽을 수 없습니다. "
                              "`sudo usermod -aG input $USER` 후 재로그인하세요.")
    btn_map = {ecodes.BTN_LEFT: 0, ecodes.BTN_RIGHT: 1, ecodes.BTN_MIDDLE: 2}

    def loop(dev):
        try:
            for ev in dev.read_loop():
                if ev.type == ecodes.EV_KEY:
                    if ev.code in btn_map:
                        bridge.mouse_button.emit(btn_map[ev.code], ev.value != 0)
                        continue
                    name = ecodes.KEY.get(ev.code, "?")
                    name = name[0] if isinstance(name, list) else name
                    kid, label = key_from_name(name)
                    if ev.value == 1:            # 1=press 2=repeat 0=release
                        bridge.key_down.emit(kid, label)
                    elif ev.value == 0:
                        bridge.key_up.emit(kid)
                elif ev.type == ecodes.EV_REL:
                    if ev.code == ecodes.REL_X:
                        bridge.mouse_rel.emit(float(ev.value), 0.0)
                    elif ev.code == ecodes.REL_Y:
                        bridge.mouse_rel.emit(0.0, float(ev.value))
        except OSError:
            pass

    for d in devices:
        threading.Thread(target=loop, args=(d,), daemon=True).start()
    print(f"[evdev] {len(devices)}개 장치 감시: " + ", ".join(d.name for d in devices))


# ──────────────────────────────────────────────────────────────
# 그리기 상수 (논리 캔버스 440 x 380)
# ──────────────────────────────────────────────────────────────
W, H = 440, 380
CX = 220
OUTLINE = QColor(72, 56, 60)
FUR = QColor(255, 253, 248)
PINK = QColor(255, 182, 197)
CHEEK = QColor(255, 140, 165, 125)
TABLE = QColor(244, 178, 112)
TABLE_RIM = QColor(214, 140, 80)
KBD = QColor(250, 250, 253)
KEYCAP = QColor(222, 226, 236)
KEY_LIT = QColor(120, 220, 255)
KEY_TXT = QColor(120, 120, 140)
MOUSE_HIT = QColor(255, 160, 185)

KB_RECT = QRectF(100, 272, 240, 72)
KEY_ROWS = [
    [("`", "`", 1)] + [(c, c, 1) for c in "1234567890-="] + [("bksp", "", 2)],
    [("tab", "", 1.5)] + [(c, c.upper(), 1) for c in "qwertyuiop[]"] + [("\\", "\\", 1.5)],
    [("caps", "", 1.75)] + [(c, c.upper(), 1) for c in "asdfghjkl;'"] + [("enter", "", 2.25)],
    [("lshift", "", 2.25)] + [(c, c.upper(), 1) for c in "zxcvbnm,./"] + [("rshift", "", 2.75)],
    [("lctrl", "", 1.5), ("super", "", 1.25), ("lalt", "", 1.25), ("space", "", 7),
     ("ralt", "", 1.25), ("rctrl", "", 2.75)],
]


def build_keys():
    pad = 5
    unit = (KB_RECT.width() - 2 * pad) / 15
    rh = (KB_RECT.height() - 2 * pad) / len(KEY_ROWS)
    keys = {}
    for r, row in enumerate(KEY_ROWS):
        x = KB_RECT.x() + pad
        for kid, label, w in row:
            keys[kid] = (QRectF(x + 0.7, KB_RECT.y() + pad + r * rh + 0.7, w * unit - 1.4, rh - 1.4), label)
            x += w * unit
    return keys


def round_pen(color, width):
    return QPen(color, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)


def load_pixmaps(folder: Path) -> list[QPixmap]:
    if not folder.is_dir():
        return []
    out = []
    for f in sorted(folder.iterdir()):
        if f.suffix.lower() in {".png", ".jpg", ".jpeg", ".gif", ".webp"}:
            pm = QPixmap(str(f))
            if not pm.isNull():
                out.append(pm)
    return out


class Bunny(QWidget):
    def __init__(self, bridge: InputBridge, scale=0.75, show_text=True,
                 skin_dir: Path | None = None, reaction_dir: Path | None = None):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                         | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)   # 타이핑 중 포커스 안 뺏음
        self.setWindowTitle("desk bunny")
        self.scale_ = scale
        self.show_text = show_text
        self._apply_size()

        self.keys = build_keys()
        self.skin = {}
        if skin_dir:
            for name in ("character", "character_typing", "character_blink"):
                f = skin_dir / f"{name}.png"
                if f.exists():
                    self.skin[name] = QPixmap(str(f))
            if "character" not in self.skin:
                print(f"[skin] {skin_dir}/character.png 가 없어 기본 캐릭터를 씁니다.", file=sys.stderr)
        self.reactions = load_pixmaps(reaction_dir) if reaction_dir else []

        geo = QGuiApplication.primaryScreen().virtualGeometry()
        self.screen_rect = (geo.x(), geo.y(), geo.width(), geo.height())
        self.cursor = [geo.x() + geo.width() / 2, geo.y() + geo.height() / 2]

        now = time.monotonic()
        self.mouse_n = [0.0, 0.0]
        self.mouse_d = [0.0, 0.0]
        self.buttons = [False, False, False]
        self.held: dict[str, tuple[int, float]] = {}   # key_id → (손, 누른 시각)
        self.key_time: dict[str, float] = {}           # 마지막 눌린 시각 (불빛 페이드)
        self.last_key_t = -10.0
        # 손 상태: 위치, 목표 키 위치, 내려침 정도, 키 위에 머무는 시한, 마지막 타격 시각
        self.paw_pos = [QPointF(150, 268), QPointF(372, 292)]
        self.paw_key = [QPointF(150, 268), QPointF(372, 292)]
        self.paw_press = [0.0, 0.0]
        self.paw_until = [0.0, 0.0]
        self.paw_hit_t = [-10.0, -10.0]
        self.ears = [[0.0, 0.0], [0.0, 0.0]]
        self.energy = 0.0
        self.tokens: list[str] = []
        self.next_blink = now + 2.5
        self.blink_until = 0.0
        self.reaction_t = -10.0
        self.reaction_pm: QPixmap | None = None
        self._drag_off = None

        bridge.key_down.connect(self.on_key_down)
        bridge.key_up.connect(self.on_key_up)
        bridge.mouse_abs.connect(self.on_mouse_abs)
        bridge.mouse_rel.connect(self.on_mouse_rel)
        bridge.mouse_button.connect(self.on_mouse_button)

        self._last = now
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(16)

        avail = QGuiApplication.primaryScreen().availableGeometry()   # 작업표시줄 바로 위
        self.move(avail.right() - self.width() - 40, avail.bottom() - self.height() + 1)

    def _apply_size(self):
        self.setFixedSize(int(W * self.scale_), int(H * self.scale_))

    # ── 입력 ────────────────────────────────────────────────
    def on_key_down(self, kid: str, label: str):
        now = time.monotonic()
        self.last_key_t = now
        self.key_time[kid] = now
        if kid in self.keys:
            target = self.keys[kid][0].center()
        else:                                   # Esc/F키 등: 키보드 맨 윗줄 근처
            target = QPointF(KB_RECT.x() + 20 + (hash(kid) % 200), KB_RECT.y() + 8)
        side = 0 if (target.x() < CX or kid == "space") else 1
        self.held[kid] = (side, now)
        self.paw_key[side] = target
        self.paw_until[side] = now + 0.45
        self.paw_hit_t[side] = now
        self.energy = min(1.0, self.energy + 0.075)
        for ear in self.ears:
            ear[1] += random.uniform(-150, 150)
        if self.energy >= 1.0 and now - self.reaction_t > 4.0:
            self.trigger_reaction(now)

        if kid == "bksp":
            if self.tokens:
                self.tokens.pop()
        elif kid not in MODIFIER_IDS:
            self.tokens.append(label if len(label) == 1 else f"[{label}]")
            self.tokens = self.tokens[-40:]

    def on_key_up(self, kid: str):
        self.held.pop(kid, None)

    def trigger_reaction(self, now):
        self.reaction_t = now
        self.reaction_pm = random.choice(self.reactions) if self.reactions else None
        self.energy = 0.6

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

    # ── 애니메이션 ──────────────────────────────────────────
    def mouse_center(self):
        return QPointF(380 + self.mouse_d[0] * 18, 300 + self.mouse_d[1] * 9)

    def tick(self):
        now = time.monotonic()
        dt = min(0.05, now - self._last)
        self._last = now

        for kid, (_s, t) in list(self.held.items()):   # 릴리즈 유실 대비
            if now - t > 2.0:
                self.held.pop(kid)
        for i in range(2):
            self.mouse_d[i] += (self.mouse_n[i] - self.mouse_d[i]) * min(1.0, dt * 18)

        rests = [QPointF(150, 266), self.mouse_center() + QPointF(0, -8)]
        for s in range(2):
            on_key = now < self.paw_until[s] or any(v[0] == s for v in self.held.values())
            target = self.paw_key[s] if on_key else rests[s]
            k = min(1.0, dt * (38 if on_key else 14))
            self.paw_pos[s] = self.paw_pos[s] + (target - self.paw_pos[s]) * k
            pressing = any(v[0] == s for v in self.held.values()) or now - self.paw_hit_t[s] < 0.08
            self.paw_press[s] += ((1.0 if pressing else 0.0) - self.paw_press[s]) * min(1.0, dt * 45)

        for ear in self.ears:
            acc = -90 * ear[0] - 9 * ear[1]
            ear[1] += acc * dt
            ear[0] = max(-25.0, min(25.0, ear[0] + ear[1] * dt))
        self.energy = max(0.0, self.energy - dt * 0.45)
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
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.scale(self.width() / W, self.height() / H)
        now = time.monotonic()

        if "character" in self.skin:
            self.draw_skin(p, now)
        else:
            self.draw_character(p, now)
        self.draw_table(p)
        self.draw_props(p)
        self.draw_keyboard(p, now)
        self.draw_mouse(p)
        self.draw_arm(p, QPointF(176, 232), self.paw_pos[0], self.paw_press[0])
        self.draw_arm(p, QPointF(264, 232), self.paw_pos[1], self.paw_press[1])
        if self.show_text and self.tokens:
            self.draw_bubble(p, "".join(self.tokens))
        self.draw_reaction(p, now)
        p.end()

    @staticmethod
    def stroke(p, fill, width=3.0):
        p.setPen(QPen(OUTLINE, width))
        p.setBrush(fill)

    # 기본 캐릭터 (오리지널 흰 토끼)
    def draw_character(self, p, now):
        self.draw_ear(p, QPointF(188, 104), -13 + self.ears[0][0])
        self.draw_ear(p, QPointF(252, 104), 13 + self.ears[1][0])
        self.stroke(p, FUR)
        p.drawEllipse(QPointF(CX, 250), 78, 60)
        p.drawEllipse(QPointF(CX, 160), 94, 76)

        typing = now - self.last_key_t < 0.4
        excited = self.energy > 0.6
        ox, oy = self.mouse_d[0] * 4, self.mouse_d[1] * 3
        p.setPen(Qt.NoPen)
        p.setBrush(CHEEK)
        p.drawEllipse(QPointF(CX - 52, 182), 17, 9)
        p.drawEllipse(QPointF(CX + 52, 182), 17, 9)
        for ex in (CX - 33, CX + 33):
            c = QPointF(ex + ox, 158 + oy)
            if now < self.blink_until:
                p.setPen(round_pen(OUTLINE, 3))
                p.drawLine(c + QPointF(-7, 0), c + QPointF(7, 0))
            elif excited:
                p.setPen(round_pen(OUTLINE, 3.5))
                p.setBrush(Qt.NoBrush)
                path = QPainterPath(c + QPointF(-8, 4))
                path.lineTo(c + QPointF(0, -5))
                path.lineTo(c + QPointF(8, 4))
                p.drawPath(path)
            else:
                p.setPen(Qt.NoPen)
                p.setBrush(OUTLINE)
                p.drawEllipse(c, 7, 9)
                p.setBrush(Qt.white)
                p.drawEllipse(c + QPointF(-2.5, -3.5), 2.6, 2.6)
        p.setPen(Qt.NoPen)
        p.setBrush(PINK)
        p.drawEllipse(QPointF(CX, 172), 5, 3.5)
        p.setPen(round_pen(OUTLINE, 2.5))
        if typing:
            p.setBrush(QColor(230, 100, 120))
            p.drawEllipse(QPointF(CX, 186), 7, 5 + 3 * max(self.paw_press))
        else:
            p.setBrush(Qt.NoBrush)
            path = QPainterPath(QPointF(CX - 10, 178))
            path.quadTo(QPointF(CX - 5, 188), QPointF(CX, 179))
            path.quadTo(QPointF(CX + 5, 188), QPointF(CX + 10, 178))
            p.drawPath(path)

    def draw_ear(self, p, base, angle):
        p.save()
        p.translate(base)
        p.rotate(angle)
        self.stroke(p, FUR)
        p.drawEllipse(QRectF(-18, -100, 36, 112))
        p.setPen(Qt.NoPen)
        p.setBrush(PINK)
        p.drawEllipse(QRectF(-8, -86, 16, 82))
        p.restore()

    # 사용자 스킨 PNG (몸통 위쪽까지 그린 그림, 아래는 책상이 가림)
    def draw_skin(self, p, now):
        pm = self.skin["character"]
        if now < self.blink_until and "character_blink" in self.skin:
            pm = self.skin["character_blink"]
        elif now - self.last_key_t < 0.3 and "character_typing" in self.skin:
            pm = self.skin["character_typing"]
        box = QRectF(70, 0, 300, 300)             # 이 상자 안에 비율 유지해서 맞춤 (아래 정렬)
        s = min(box.width() / pm.width(), box.height() / pm.height())
        w, h = pm.width() * s, pm.height() * s
        bob = -2 * max(self.paw_press)             # 칠 때 살짝 들썩
        p.drawPixmap(QRectF(CX - w / 2, box.bottom() - h + bob, w, h), pm, QRectF(pm.rect()))

    def draw_table(self, p):
        p.setPen(QPen(OUTLINE, 3))
        p.setBrush(TABLE_RIM)
        p.drawEllipse(QPointF(CX, 322), 210, 52)
        p.setBrush(TABLE)
        p.drawEllipse(QPointF(CX, 312), 210, 52)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 210, 160))           # 하이라이트
        p.drawEllipse(QPointF(CX - 120, 296), 38, 9)

    def draw_props(self, p):
        # 연필꽂이
        for i, (dx, col) in enumerate(((-7, QColor(255, 214, 90)), (2, QColor(120, 190, 255)),
                                       (10, QColor(255, 150, 170)))):
            top = QPointF(58 + dx, 232 - i * 6)
            p.setPen(round_pen(OUTLINE, 7))
            p.drawLine(top, QPointF(58 + dx, 280))
            p.setPen(round_pen(col, 4))
            p.drawLine(top, QPointF(58 + dx, 280))
        self.stroke(p, QColor(255, 255, 255), 2.5)
        p.drawRoundedRect(QRectF(40, 258, 36, 40), 6, 6)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 190, 205))
        p.drawRect(QRectF(42, 272, 32, 8))
        # 우유병
        self.stroke(p, QColor(255, 255, 255), 2.5)
        p.drawRoundedRect(QRectF(398, 246, 26, 42), 7, 7)
        p.drawRoundedRect(QRectF(404, 236, 14, 12), 3, 3)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(120, 190, 255))
        p.drawRect(QRectF(400, 262, 22, 10))
        # 별 장식
        star = QPolygonF()
        for i in range(10):
            r = 17 if i % 2 == 0 else 7.5
            a = -math.pi / 2 + i * math.pi / 5
            star.append(QPointF(62 + r * math.cos(a), 328 + r * math.sin(a)))
        self.stroke(p, QColor(255, 220, 70), 2.5)
        p.drawPolygon(star)

    def draw_keyboard(self, p, now):
        self.stroke(p, KBD, 2.5)
        p.drawRoundedRect(KB_RECT, 7, 7)
        font = QFont()
        font.setPixelSize(6)
        font.setBold(True)
        p.setFont(font)
        for kid, (rect, label) in self.keys.items():
            lit = kid in self.held or now - self.key_time.get(kid, -10) < 0.18
            p.setPen(Qt.NoPen)
            p.setBrush(KEY_LIT if lit else KEYCAP)
            p.drawRoundedRect(rect, 2, 2)
            if label:
                p.setPen(Qt.white if lit else KEY_TXT)
                p.drawText(rect, Qt.AlignCenter, label)

    def draw_mouse(self, p):
        p.setPen(QPen(OUTLINE, 2))
        p.setBrush(QColor(190, 215, 240))
        p.drawRoundedRect(QRectF(350, 282, 62, 38), 8, 8)
        c = self.mouse_center()
        body = QRectF(c.x() - 11, c.y() - 14, 22, 28)
        self.stroke(p, Qt.white, 2.5)
        p.drawRoundedRect(body, 11, 11)
        for i, (x0, x1) in enumerate(((body.left(), c.x()), (c.x(), body.right()))):
            if self.buttons[i]:
                p.setPen(Qt.NoPen)
                p.setBrush(MOUSE_HIT)
                p.drawRect(QRectF(x0 + 2, body.top() + 3, x1 - x0 - 4, 9))
        p.setPen(QPen(OUTLINE, 1.6))
        p.drawLine(QPointF(c.x(), body.top() + 1), QPointF(c.x(), body.top() + 12))
        p.drawLine(QPointF(body.left() + 1, body.top() + 12), QPointF(body.right() - 1, body.top() + 12))
        return c

    def draw_arm(self, p, shoulder, paw, press):
        paw = paw + QPointF(0, -8 * (1 - press))     # 들었다가 → 내려침
        p.setPen(round_pen(OUTLINE, 26))
        p.drawLine(shoulder, paw)
        p.setPen(round_pen(FUR, 20))
        p.drawLine(shoulder, paw)
        self.stroke(p, FUR, 2.5)
        p.drawEllipse(paw, 14, 11 - 2 * press)
        p.setPen(Qt.NoPen)
        p.setBrush(PINK)
        for dx in (-5.5, 0, 5.5):
            p.drawEllipse(paw + QPointF(dx, 3), 2.4, 2.4)

    def draw_bubble(self, p, text):
        font = QFont()
        font.setPixelSize(18)
        font.setBold(True)
        p.setFont(font)
        fm = QFontMetricsF(font)
        while text and fm.horizontalAdvance(text) > 140:
            text = text[1:]
        box = QRectF(6, 40, max(30.0, fm.horizontalAdvance(text)) + 22, 36)
        self.stroke(p, Qt.white, 2.5)
        p.drawRoundedRect(box, 14, 14)
        tail = QPainterPath(QPointF(box.right() - 22, box.bottom() - 1))
        tail.lineTo(QPointF(box.right() - 2, box.bottom() + 14))
        tail.lineTo(QPointF(box.right() - 10, box.bottom() - 1))
        p.drawPath(tail)
        p.setPen(Qt.NoPen)
        p.drawRect(QRectF(box.right() - 21, box.bottom() - 4, 10, 4))
        p.setPen(OUTLINE)
        p.drawText(box, Qt.AlignCenter, text)

    def draw_reaction(self, p, now):
        t = now - self.reaction_t
        if t > 1.4:
            return
        pop = min(1.0, t / 0.12) * (1.0 + 0.15 * math.sin(min(t, 0.4) * 25) * max(0, 0.4 - t))
        fade = 1.0 if t < 1.1 else (1.4 - t) / 0.3
        p.save()
        p.setOpacity(max(0.0, fade))
        p.translate(QPointF(352, 92))
        p.scale(pop, pop)
        p.rotate(-6)
        if self.reaction_pm is not None:
            pm = self.reaction_pm
            s = min(150 / pm.width(), 130 / pm.height())
            w, h = pm.width() * s, pm.height() * s
            self.stroke(p, Qt.white, 3)
            p.drawRect(QRectF(-w / 2 - 4, -h / 2 - 4, w + 8, h + 8))
            p.drawPixmap(QRectF(-w / 2, -h / 2, w, h), pm, QRectF(pm.rect()))
        else:                                         # 기본 이펙트: 노란 폭발 + 텍스트
            burst = QPolygonF()
            for i in range(24):
                r = 62 if i % 2 == 0 else 40
                a = i * math.pi / 12
                burst.append(QPointF(r * math.cos(a), r * 0.8 * math.sin(a)))
            self.stroke(p, QColor(255, 230, 80), 3)
            p.drawPolygon(burst)
            font = QFont()
            font.setPixelSize(26)
            font.setBold(True)
            p.setFont(font)
            p.setPen(QColor(230, 70, 100))
            p.drawText(QRectF(-60, -30, 120, 60), Qt.AlignCenter, "타닥!!")
        p.restore()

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
        react = QAction("리액션 테스트", menu)
        quit_ = QAction("종료", menu)
        bigger.triggered.connect(lambda: self._resize(1.15))
        smaller.triggered.connect(lambda: self._resize(1 / 1.15))
        text.toggled.connect(lambda v: setattr(self, "show_text", v))
        react.triggered.connect(lambda: self.trigger_reaction(time.monotonic()))
        quit_.triggered.connect(QApplication.quit)
        for a in (bigger, smaller, text, react):
            menu.addAction(a)
        menu.addSeparator()
        menu.addAction(quit_)
        menu.exec(e.globalPos())

    def _resize(self, k):
        self.scale_ = max(0.4, min(2.5, self.scale_ * k))
        self._apply_size()


# ──────────────────────────────────────────────────────────────
def start_demo(bridge: InputBridge, app: QApplication) -> None:
    text = "hello bunny! ㅎㅇㅎㅇ "
    state = {"i": 0, "t0": time.monotonic()}
    geo = QGuiApplication.primaryScreen().virtualGeometry()

    def type_one():
        ch = text[state["i"] % len(text)]
        state["i"] += 1
        kid, label = key_from_name("space") if ch == " " else key_from_char(ch)
        bridge.key_down.emit(kid, label)
        QTimer.singleShot(70, lambda: bridge.key_up.emit(kid))

    def move():
        t = time.monotonic() - state["t0"]
        bridge.mouse_abs.emit(geo.x() + geo.width() * (0.5 + 0.45 * math.cos(t * 1.3)),
                              geo.y() + geo.height() * (0.5 + 0.45 * math.sin(t * 2.1)))
        bridge.mouse_button.emit(0, int(t * 1.5) % 4 == 0)

    t1, t2 = QTimer(app), QTimer(app)
    t1.timeout.connect(type_one)
    t2.timeout.connect(move)
    t1.start(110)
    t2.start(16)


def main():
    ap = argparse.ArgumentParser(description="키보드/마우스를 따라 치는 데스크톱 토끼")
    ap.add_argument("--backend", choices=["auto", "pynput", "evdev"], default="auto")
    ap.add_argument("--demo", action="store_true", help="실제 입력 대신 자동 데모")
    ap.add_argument("--scale", type=float, default=0.75, help="창 크기 배율")
    ap.add_argument("--no-text", action="store_true", help="친 글자 말풍선 숨김 (비번/화면공유 시)")
    ap.add_argument("--skin", type=Path, help="character.png(+character_typing.png, character_blink.png) 폴더")
    ap.add_argument("--reactions", type=Path, default=HERE / "reactions",
                    help="연타 시 팝업할 이미지 폴더 (기본: ./reactions)")
    ap.add_argument("--snapshot", metavar="PNG", help="(개발용) 잠시 후 화면을 PNG로 저장하고 종료")
    ap.add_argument("--snapshot-delay", type=int, default=1500, help=argparse.SUPPRESS)
    args = ap.parse_args()

    session = os.environ.get("XDG_SESSION_TYPE", "").lower()
    if session == "wayland":
        os.environ.setdefault("QT_QPA_PLATFORM", "xcb")   # 항상 위/위치 지정을 위해 XWayland

    app = QApplication(sys.argv)
    bridge = InputBridge()
    bunny = Bunny(bridge, scale=args.scale, show_text=not args.no_text,
                  skin_dir=args.skin, reaction_dir=args.reactions)

    if args.demo or args.snapshot:
        start_demo(bridge, app)
    else:
        backend = args.backend if args.backend != "auto" else ("evdev" if session == "wayland" else "pynput")
        try:
            (start_evdev if backend == "evdev" else start_pynput)(bridge)
            print(f"[desk_bunny] backend = {backend}")
        except Exception as ex:  # noqa: BLE001
            print(f"[desk_bunny] {backend} 백엔드 시작 실패: {ex}\n"
                  "  → Wayland면 --backend evdev (input 그룹 필요), X11이면 --backend pynput",
                  file=sys.stderr)
            return 1

    bunny.show()
    if args.snapshot:
        QTimer.singleShot(args.snapshot_delay, lambda: (bunny.grab().save(args.snapshot), app.quit()))
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
