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
import json
import math
import os
import random
import sys
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QAction, QColor, QFont, QFontMetricsF, QGuiApplication,
                           QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
                           QPolygonF, QRadialGradient, QTransform)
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
# 그리기 (논리 캔버스 440 x 380)
# ──────────────────────────────────────────────────────────────
W, H = 440, 380
CX = 220
INK = QColor(98, 74, 76)            # 외곽선: 새까만 대신 따뜻한 갈색
FUR_HI = QColor(255, 255, 255)
FUR = QColor(255, 251, 246)
FUR_SH = QColor(236, 224, 220)
PINK = QColor(255, 178, 194)
PINK_DEEP = QColor(240, 128, 156)
EYE = QColor(50, 36, 46)
WOOD_HI = QColor(252, 206, 150)
WOOD = QColor(236, 168, 106)
WOOD_RIM = QColor(198, 128, 78)
KEY_TOP = QColor(253, 253, 255)
KEY_SIDE = QColor(204, 208, 224)
KEY_LIT = QColor(150, 215, 255)
KEY_LIT_SIDE = QColor(92, 162, 224)
KEY_TXT = QColor(150, 150, 172)
MOUSE_HIT = QColor(255, 170, 192)

# 키보드는 평면 모델 좌표(240x72)로 그리고, QTransform으로 원근 사다리꼴에 매핑
KB_MODEL = QRectF(0, 0, 240, 72)
KB_QUAD = [QPointF(138, 284), QPointF(302, 284), QPointF(320, 334), QPointF(120, 334)]
KB_T = QTransform()
QTransform.quadToQuad(QPolygonF([KB_MODEL.topLeft(), KB_MODEL.topRight(),
                                 KB_MODEL.bottomRight(), KB_MODEL.bottomLeft()]),
                      QPolygonF(KB_QUAD), KB_T)
KEY_ROWS = [
    [("`", "`", 1)] + [(c, c, 1) for c in "1234567890-="] + [("bksp", "", 2)],
    [("tab", "", 1.5)] + [(c, c.upper(), 1) for c in "qwertyuiop[]"] + [("\\", "\\", 1.5)],
    [("caps", "", 1.75)] + [(c, c.upper(), 1) for c in "asdfghjkl;'"] + [("enter", "", 2.25)],
    [("lshift", "", 2.25)] + [(c, c.upper(), 1) for c in "zxcvbnm,./"] + [("rshift", "", 2.75)],
    [("lctrl", "", 1.5), ("super", "", 1.25), ("lalt", "", 1.25), ("space", "", 7),
     ("ralt", "", 1.25), ("rctrl", "", 2.75)],
]


def build_keys(pad=6):
    """key_id → (모델 좌표 rect, 라벨)"""
    unit = (KB_MODEL.width() - 2 * pad) / 15
    rh = (KB_MODEL.height() - 2 * pad) / len(KEY_ROWS)
    keys = {}
    for r, row in enumerate(KEY_ROWS):
        x = pad
        for kid, label, w in row:
            keys[kid] = (QRectF(x + 0.8, pad + r * rh + 0.8, w * unit - 1.6, rh - 1.6), label)
            x += w * unit
    return keys


def round_pen(color, width):
    return QPen(color, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)


def linear(p1, p2, stops):
    g = QLinearGradient(p1, p2)
    for t, c in stops:
        g.setColorAt(t, c)
    return g


def radial(center, radius, stops):
    g = QRadialGradient(center, radius)
    for t, c in stops:
        g.setColorAt(t, c)
    return g


def soft_ellipse(p, center, rx, ry, color: QColor):
    """가장자리가 흐려지는 타원 (그림자/볼터치/광택)"""
    p.save()
    p.translate(center)
    p.scale(rx, ry)
    clear = QColor(color)
    clear.setAlpha(0)
    p.setPen(Qt.NoPen)
    p.setBrush(radial(QPointF(0, 0), 1.0, [(0, color), (0.55, color), (1, clear)]
                      if color.alpha() > 200 else [(0, color), (1, clear)]))
    p.drawEllipse(QPointF(0, 0), 1.0, 1.0)
    p.restore()


def dominant_color(pm: QPixmap) -> QColor:
    """스킨 이미지에서 가장 많이 쓰인 (밝은) 색 → 손 색으로 사용"""
    img = pm.toImage()
    counts: dict[tuple, int] = {}
    step = max(1, min(img.width(), img.height()) // 60)
    for y in range(0, img.height(), step):
        for x in range(0, img.width(), step):
            c = img.pixelColor(x, y)
            if c.alpha() < 250 or c.lightness() < 120:
                continue
            key = (c.red() // 12, c.green() // 12, c.blue() // 12)
            counts[key] = counts.get(key, 0) + 1
    if not counts:
        return FUR
    r, g, b = max(counts, key=counts.get)
    return QColor(r * 12 + 6, g * 12 + 6, b * 12 + 6)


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
                 skin_dir: Path | None = None, reaction_dir: Path | None = None,
                 paw_color: str | None = None):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                         | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)   # 타이핑 중 포커스 안 뺏음
        self.setWindowTitle("desk bunny")
        self.scale_ = scale
        self.show_text = show_text
        self._apply_size()

        self.keys = build_keys()
        self.kb_t = KB_T
        self.skin = {}
        if skin_dir:
            for name in ("character", "character_typing", "character_blink"):
                f = skin_dir / f"{name}.png"
                if f.exists():
                    self.skin[name] = QPixmap(str(f))
            if "character" not in self.skin:
                print(f"[skin] {skin_dir}/character.png 가 없어 기본 캐릭터를 씁니다.", file=sys.stderr)
        self.reactions = load_pixmaps(reaction_dir) if reaction_dir else []
        self.paw_color = QColor(paw_color) if paw_color else (
            dominant_color(self.skin["character"]) if "character" in self.skin else FUR)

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
        self.paw_pos = [QPointF(178, 294), QPointF(371, 304)]
        self.paw_key = [QPointF(178, 294), QPointF(371, 304)]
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
        target = self.key_center(kid)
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
        return QPointF(371 + self.mouse_d[0] * 13, 310 + self.mouse_d[1] * 6)

    def key_center(self, kid):
        if kid in self.keys:
            return self.kb_t.map(self.keys[kid][0].center())
        return self.kb_t.map(QPointF(20 + (hash(kid) % 200), 8))   # Esc/F키 등: 윗줄 근처

    def tick(self):
        now = time.monotonic()
        dt = min(0.05, now - self._last)
        self._last = now

        for kid, (_s, t) in list(self.held.items()):   # 릴리즈 유실 대비
            if now - t > 2.0:
                self.held.pop(kid)
        for i in range(2):
            self.mouse_d[i] += (self.mouse_n[i] - self.mouse_d[i]) * min(1.0, dt * 18)

        rests = [QPointF(178, 294), self.mouse_center() + QPointF(0, -6)]
        for s in range(2):
            on_key = now < self.paw_until[s] or any(v[0] == s for v in self.held.values())
            target = self.paw_key[s] if on_key else rests[s]
            k = min(1.0, dt * (38 if on_key else 12))
            self.paw_pos[s] = self.paw_pos[s] + (target - self.paw_pos[s]) * k
            pressing = any(v[0] == s for v in self.held.values()) or now - self.paw_hit_t[s] < 0.08
            self.paw_press[s] += ((1.0 if pressing else 0.0) - self.paw_press[s]) * min(1.0, dt * 45)

        for ear in self.ears:
            acc = -80 * ear[0] - 7 * ear[1]
            ear[1] += acc * dt
            ear[0] = max(-22.0, min(22.0, ear[0] + ear[1] * dt))
        self.energy = max(0.0, self.energy - dt * 0.45)
        if now > self.next_blink:
            self.blink_until = now + 0.14
            self.next_blink = now + random.uniform(2.0, 5.0)
        if now - self.last_key_t > 2.5 and self.tokens:
            self.tokens.clear()
        self.update()

    # ── 그리기 ──────────────────────────────────────────────
    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.setRenderHint(QPainter.TextAntialiasing)
        p.scale(self.width() / W, self.height() / H)
        now = time.monotonic()
        dy = math.sin(now * 2.2) * 0.8 + 2.2 * max(self.paw_press)   # 숨쉬기 + 칠 때 들썩

        if "character" in self.skin:
            self.draw_skin(p, now, dy)
        else:
            self.draw_character(p, now, dy)
        self.draw_table(p)
        self.draw_props(p, now)
        self.draw_keyboard(p, now)
        self.draw_mouse(p)
        for s, shoulder in enumerate((QPointF(176, 262 + dy), QPointF(264, 262 + dy))):
            self.draw_arm(p, shoulder, self.paw_pos[s], self.paw_press[s], now - self.paw_hit_t[s])
        if self.show_text and self.tokens:
            self.draw_bubble(p, "".join(self.tokens))
        self.draw_reaction(p, now)
        p.end()

    # ── 기본 캐릭터 (오리지널 흰 토끼) ──────────────────────
    def draw_character(self, p, now, dy):
        p.save()
        p.translate(0, dy * 0.6)
        body = QPainterPath(QPointF(128, 300))
        body.cubicTo(126, 250, 160, 226, CX, 226)
        body.cubicTo(280, 226, 314, 250, 312, 300)
        body.closeSubpath()
        p.setPen(QPen(INK, 2.6))
        p.setBrush(linear(QPointF(0, 226), QPointF(0, 290), [(0, FUR), (1, FUR_SH)]))
        p.drawPath(body)

        p.translate(0, dy * 0.4)
        p.translate(CX, 252)
        p.rotate(self.mouse_d[0] * 2.5)                  # 커서 쪽으로 고개 살짝
        p.translate(-CX, -252)
        self.draw_ear(p, QPointF(182, 120), -15 + self.ears[0][0])
        self.draw_ear(p, QPointF(258, 120), 15 + self.ears[1][0])

        head = QPainterPath(QPointF(104, 184))           # 모찌 모양
        head.cubicTo(104, 124, 156, 92, CX, 92)
        head.cubicTo(284, 92, 336, 124, 336, 184)
        head.cubicTo(336, 238, 290, 262, CX, 262)
        head.cubicTo(150, 262, 104, 238, 104, 184)
        p.setPen(Qt.NoPen)
        p.setBrush(radial(QPointF(196, 146), 175, [(0, FUR_HI), (0.6, FUR), (1, FUR_SH)]))
        p.drawPath(head)
        p.save()
        p.setClipPath(head)
        soft_ellipse(p, QPointF(CX, 262), 110, 22, QColor(225, 205, 200, 110))  # 턱 아래 음영
        soft_ellipse(p, QPointF(172, 124), 42, 14, QColor(255, 255, 255, 235))   # 광택
        p.restore()
        p.setPen(QPen(INK, 2.6))
        p.setBrush(Qt.NoBrush)
        p.drawPath(head)
        self.draw_face(p, now)
        p.restore()

    def draw_ear(self, p, base, angle):
        p.save()
        p.translate(base)
        p.rotate(angle)
        outer = QPainterPath(QPointF(-19, 10))
        outer.cubicTo(-31, -34, -25, -94, -3, -100)
        outer.cubicTo(18, -104, 27, -44, 19, 10)
        outer.closeSubpath()
        p.setPen(QPen(INK, 2.6))
        p.setBrush(linear(QPointF(-22, 0), QPointF(22, 0), [(0, FUR_SH), (0.4, FUR_HI), (1, FUR)]))
        p.drawPath(outer)
        inner = QPainterPath(QPointF(-9, 4))
        inner.cubicTo(-16, -30, -12, -82, -2, -86)
        inner.cubicTo(9, -88, 13, -36, 9, 4)
        inner.closeSubpath()
        clear = QColor(PINK)
        clear.setAlpha(0)
        p.setPen(Qt.NoPen)
        p.setBrush(linear(QPointF(0, -86), QPointF(0, 4), [(0, PINK_DEEP), (0.5, PINK), (1, clear)]))
        p.drawPath(inner)
        p.restore()

    def draw_face(self, p, now):
        typing = now - self.last_key_t < 0.35
        excited = self.energy > 0.6
        ox, oy = self.mouse_d[0] * 3.5, self.mouse_d[1] * 2.5

        for bx in (CX - 66, CX + 66):                    # 볼터치 + 빗금
            soft_ellipse(p, QPointF(bx, 216), 25, 13, QColor(255, 150, 172, 160))
            p.setPen(round_pen(QColor(240, 120, 150, 160), 1.5))
            for i in (-7, 0, 7):
                p.drawLine(QPointF(bx + i - 2, 219), QPointF(bx + i + 2, 213))

        for side, ex in ((-1, CX - 42), (1, CX + 42)):
            c = QPointF(ex + ox, 196 + oy)
            if now < self.blink_until:                   # ‿
                p.setPen(round_pen(EYE, 3))
                p.setBrush(Qt.NoBrush)
                path = QPainterPath(c + QPointF(-9, -1))
                path.quadTo(c + QPointF(0, 7), c + QPointF(9, -1))
                p.drawPath(path)
            elif excited:                                # > <
                p.setPen(round_pen(EYE, 3.4))
                p.setBrush(Qt.NoBrush)
                path = QPainterPath(c + QPointF(8 * side, -8))
                path.lineTo(c + QPointF(-7 * side, 0))
                path.lineTo(c + QPointF(8 * side, 8))
                p.drawPath(path)
            else:
                p.setPen(Qt.NoPen)
                p.setBrush(linear(c + QPointF(0, -12), c + QPointF(0, 12),
                                  [(0, EYE), (0.55, EYE), (1, QColor(130, 86, 120))]))
                p.drawEllipse(c, 10, 12.5)
                p.setBrush(Qt.white)
                p.drawEllipse(c + QPointF(-3.4, -5), 4.2, 4.4)
                p.drawEllipse(c + QPointF(3.8, 4.8), 2, 2)

        nose = QPainterPath(QPointF(CX - 5, 207))
        nose.lineTo(QPointF(CX + 5, 207))
        nose.lineTo(QPointF(CX, 212))
        nose.closeSubpath()
        p.setPen(round_pen(PINK_DEEP, 2.4))
        p.setBrush(PINK)
        p.drawPath(nose)

        if typing:
            h = 4.5 + 2.5 * max(self.paw_press)
            mouth = QPainterPath()
            mouth.addEllipse(QPointF(CX, 219 + h / 2), 5.8, h)
            p.setPen(QPen(INK, 2))
            p.setBrush(QColor(196, 78, 100))
            p.drawPath(mouth)
            p.save()
            p.setClipPath(mouth)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 150, 170))
            p.drawEllipse(QPointF(CX, 220 + 1.6 * h), 4.8, 3.2)
            p.restore()
        else:
            p.setPen(round_pen(INK, 2.1))
            p.setBrush(Qt.NoBrush)
            path = QPainterPath(QPointF(CX - 8, 214))
            path.quadTo(QPointF(CX - 4, 221), QPointF(CX, 215))
            path.quadTo(QPointF(CX + 4, 221), QPointF(CX + 8, 214))
            p.drawPath(path)

    # 사용자 스킨 PNG (머리~몸통 윗부분 그림, 아래는 책상이 가림)
    def draw_skin(self, p, now, dy):
        pm = self.skin["character"]
        if now < self.blink_until and "character_blink" in self.skin:
            pm = self.skin["character_blink"]
        elif now - self.last_key_t < 0.3 and "character_typing" in self.skin:
            pm = self.skin["character_typing"]
        box = QRectF(70, 0, 300, 300)
        s = min(box.width() / pm.width(), box.height() / pm.height())
        w, h = pm.width() * s, pm.height() * s
        p.drawPixmap(QRectF(CX - w / 2, box.bottom() - h + dy, w, h), pm, QRectF(pm.rect()))

    # ── 책상/소품 ───────────────────────────────────────────
    def draw_table(self, p):
        p.setPen(QPen(INK, 2.6))
        p.setBrush(linear(QPointF(0, 330), QPointF(0, 378), [(0, WOOD_RIM), (1, QColor(168, 102, 62))]))
        p.drawEllipse(QPointF(CX, 329), 208, 47)
        p.setBrush(linear(QPointF(0, 271), QPointF(0, 366), [(0, WOOD_HI), (1, WOOD)]))
        p.drawEllipse(QPointF(CX, 318), 208, 47)
        p.setPen(QPen(QColor(205, 135, 85, 60), 1.6))     # 나뭇결
        p.setBrush(Qt.NoBrush)
        for k, (a, span) in zip((0.84, 0.64, 0.44), ((195, 70), (300, 75), (215, 55))):
            p.drawArc(QRectF(CX - 208 * k, 318 - 47 * k, 416 * k, 94 * k), a * 16, span * 16)
        soft_ellipse(p, QPointF(CX, 284), 124, 15, QColor(120, 60, 30, 95))     # 캐릭터 그림자

    def draw_props(self, p, now):
        # 머그컵 + 김
        soft_ellipse(p, QPointF(68, 318), 30, 7, QColor(120, 60, 30, 80))
        p.setPen(round_pen(INK, 8.6))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QRectF(76, 288, 17, 19))
        p.setPen(round_pen(QColor(255, 196, 210), 4.4))
        p.drawEllipse(QRectF(76, 288, 17, 19))
        p.setPen(QPen(INK, 2.4))
        p.setBrush(linear(QPointF(46, 0), QPointF(86, 0),
                          [(0, QColor(255, 214, 224)), (0.4, QColor(255, 230, 236)), (1, QColor(246, 182, 200))]))
        p.drawRoundedRect(QRectF(46, 280, 40, 37), 10, 10)
        p.setBrush(QColor(255, 240, 244))
        p.drawEllipse(QPointF(66, 281), 20, 5)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(156, 100, 72))
        p.drawEllipse(QPointF(66, 281.6), 16, 3.2)
        heart = QPainterPath(QPointF(66, 306))
        heart.cubicTo(58, 300, 59, 292, 63, 292)
        heart.cubicTo(65, 292, 66, 294, 66, 295)
        heart.cubicTo(66, 294, 67, 292, 69, 292)
        heart.cubicTo(73, 292, 74, 300, 66, 306)
        p.setBrush(QColor(255, 255, 255))
        p.drawPath(heart)
        for i in range(2):
            path = QPainterPath()
            for j in range(12):
                y = 272 - j * 3
                x = 60 + i * 11 + 3.2 * math.sin(y * 0.18 + now * 3 + i * 2)
                path.lineTo(QPointF(x, y)) if j else path.moveTo(QPointF(x, y))
            p.setPen(round_pen(QColor(185, 185, 200, 120), 3))
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)

        # 화분
        soft_ellipse(p, QPointF(384, 291), 20, 5, QColor(120, 60, 30, 70))
        for ang, ln in ((-38, 18), (38, 18), (-14, 22), (14, 22), (0, 25)):
            p.save()
            p.translate(384, 270)
            p.rotate(ang)
            p.setPen(QPen(QColor(70, 120, 80), 1.8))
            p.setBrush(linear(QPointF(-6, 0), QPointF(6, 0), [(0, QColor(140, 208, 150)), (1, QColor(96, 170, 112))]))
            p.drawEllipse(QRectF(-6, -ln, 12, ln + 2))
            p.restore()
        pot = QPainterPath(QPointF(371, 270))
        pot.lineTo(QPointF(397, 270))
        pot.lineTo(QPointF(393, 290))
        pot.lineTo(QPointF(375, 290))
        pot.closeSubpath()
        p.setPen(QPen(INK, 2.2))
        p.setBrush(linear(QPointF(371, 0), QPointF(397, 0), [(0, QColor(240, 156, 116)), (1, QColor(206, 116, 82))]))
        p.drawPath(pot)

        # 별 스티커
        star = QPolygonF()
        for i in range(10):
            r = 13 if i % 2 == 0 else 6
            a = -math.pi / 2 + i * math.pi / 5 + 0.25
            star.append(QPointF(98 + r * math.cos(a), 346 + r * 0.72 * math.sin(a)))
        p.setPen(round_pen(INK, 2.2))
        p.setBrush(linear(QPointF(0, 336), QPointF(0, 356), [(0, QColor(255, 236, 120)), (1, QColor(255, 200, 60))]))
        p.drawPolygon(star)

    def draw_keyboard(self, p, now):
        soft_ellipse(p, QPointF(CX, 338), 112, 9, QColor(110, 55, 25, 90))
        p.save()                                         # 케이스 두께
        p.translate(0, 5)
        p.setWorldTransform(KB_T, True)
        p.setPen(QPen(INK, 2.4))
        p.setBrush(QColor(226, 196, 208))
        p.drawRoundedRect(KB_MODEL, 8, 8)
        p.restore()

        p.save()
        p.setWorldTransform(KB_T, True)
        p.setPen(QPen(INK, 2.4))
        p.setBrush(linear(QPointF(0, 0), QPointF(0, 72), [(0, QColor(255, 246, 249)), (1, QColor(246, 228, 236))]))
        p.drawRoundedRect(KB_MODEL, 8, 8)
        lit_centers = []
        for kid, (rect, _label) in self.keys.items():
            held = kid in self.held
            lit = held or now - self.key_time.get(kid, -10) < 0.2
            if lit:
                top_c, side_c = KEY_LIT, KEY_LIT_SIDE
            elif kid == "space":
                top_c, side_c = QColor(226, 216, 255), QColor(176, 164, 228)
            elif len(kid) > 1 or kid in "`\\":
                top_c, side_c = QColor(255, 204, 218), QColor(230, 156, 178)
            else:
                top_c, side_c = QColor(255, 251, 244), QColor(224, 210, 198)
            p.setPen(Qt.NoPen)
            p.setBrush(side_c)
            p.drawRoundedRect(rect, 2.4, 2.4)
            top = rect.adjusted(0.6, 0.3 + (1.0 if held else 0), -0.6, -2.0 + (0.9 if held else 0))
            p.setBrush(top_c)
            p.drawRoundedRect(top, 2, 2)
            if lit:
                lit_centers.append(KB_T.map(rect.center()))
        p.restore()
        for c in lit_centers:                            # 빛 번짐
            soft_ellipse(p, c, 15, 10, QColor(140, 210, 255, 120))

    def draw_mouse(self, p):
        pad = QRectF(340, 293, 62, 34)
        p.setPen(QPen(INK, 2.2))
        p.setBrush(linear(pad.topLeft(), pad.bottomRight(), [(0, QColor(214, 236, 255)), (1, QColor(184, 214, 246))]))
        p.drawRoundedRect(pad, 9, 9)
        c = self.mouse_center()
        soft_ellipse(p, c + QPointF(2, 12), 13, 4.5, QColor(40, 60, 110, 90))
        body = QRectF(c.x() - 10.5, c.y() - 13, 21, 26)
        p.setPen(QPen(INK, 2.2))
        p.setBrush(linear(body.topLeft(), body.bottomRight(), [(0, Qt.white), (1, QColor(238, 226, 232))]))
        p.drawRoundedRect(body, 10.5, 10.5)
        for i, (x0, x1) in enumerate(((body.left(), c.x()), (c.x(), body.right()))):
            if self.buttons[i]:
                p.setPen(Qt.NoPen)
                p.setBrush(MOUSE_HIT)
                p.drawRoundedRect(QRectF(x0 + 2.2, body.top() + 2.6, x1 - x0 - 4.4, 8.5), 3, 3)
        p.setPen(QPen(INK, 1.5))
        p.drawLine(QPointF(c.x(), body.top() + 1.5), QPointF(c.x(), body.top() + 11))
        p.drawLine(QPointF(body.left() + 1.5, body.top() + 11), QPointF(body.right() - 1.5, body.top() + 11))

    def draw_arm(self, p, shoulder, paw, press, hit_age):
        paw = paw + QPointF(0, -9 * (1 - press))         # 들었다가 → 내려침
        fur = self.paw_color
        p.setPen(round_pen(INK, 27))
        p.drawLine(shoulder, paw)
        p.setPen(round_pen(fur, 22))
        p.drawLine(shoulder, paw)
        p.setPen(QPen(INK, 2.4))
        p.setBrush(radial(paw + QPointF(-3, -4), 17, [(0, fur.lighter(106)), (0.7, fur), (1, fur.darker(108))]))
        p.drawEllipse(paw, 14.5, 11.5 - 1.5 * press)
        p.setPen(round_pen(QColor(INK.red(), INK.green(), INK.blue(), 140), 1.5))
        for dx in (-5, 5):                               # 발가락 주름
            p.drawLine(paw + QPointF(dx, 5), paw + QPointF(dx, 9.5 - 1.5 * press))
        if hit_age < 0.12:                               # 타격 이펙트
            p.setPen(round_pen(QColor(255, 170, 60, int(255 * (1 - hit_age / 0.12))), 2))
            for a in (-150, -90, -30):
                v = QPointF(math.cos(math.radians(a)), math.sin(math.radians(a)))
                p.drawLine(paw + v * 18, paw + v * 25)

    def draw_bubble(self, p, text):
        font = QFont()
        font.setPixelSize(17)
        font.setBold(True)
        p.setFont(font)
        fm = QFontMetricsF(font)
        while text and fm.horizontalAdvance(text) > 140:
            text = text[1:]
        box = QRectF(6, 40, max(30.0, fm.horizontalAdvance(text)) + 24, 36)
        bubble = QPainterPath()
        bubble.addRoundedRect(box, 18, 18)
        tail = QPainterPath(QPointF(box.right() - 30, box.bottom() - 2))
        tail.quadTo(QPointF(box.right() - 8, box.bottom() + 4), QPointF(box.right() + 4, box.bottom() + 14))
        tail.quadTo(QPointF(box.right() - 8, box.bottom() - 2), QPointF(box.right() - 14, box.bottom() - 6))
        bubble = bubble.united(tail)
        p.save()
        p.translate(0, 3)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(80, 50, 60, 40))
        p.drawPath(bubble)
        p.restore()
        p.setPen(QPen(INK, 2.2))
        p.setBrush(Qt.white)
        p.drawPath(bubble)
        p.setPen(INK)
        p.drawText(box, Qt.AlignCenter, text)

    def draw_reaction(self, p, now):
        t = now - self.reaction_t
        if t > 1.4:
            return
        pop = min(1.0, t / 0.12) * (1.0 + 0.18 * math.sin(min(t, 0.4) * 25) * max(0, 0.4 - t))
        fade = 1.0 if t < 1.1 else (1.4 - t) / 0.3
        p.save()
        p.setOpacity(max(0.0, fade))
        p.translate(QPointF(356, 90))
        p.scale(pop, pop)
        p.rotate(-6)
        if self.reaction_pm is not None:
            pm = self.reaction_pm
            s = min(150 / pm.width(), 130 / pm.height())
            w, h = pm.width() * s, pm.height() * s
            p.setPen(QPen(INK, 2.5))
            p.setBrush(Qt.white)
            p.drawRoundedRect(QRectF(-w / 2 - 5, -h / 2 - 5, w + 10, h + 10), 6, 6)
            p.drawPixmap(QRectF(-w / 2, -h / 2, w, h), pm, QRectF(pm.rect()))
        else:
            burst = QPolygonF()
            for i in range(24):
                r = 60 if i % 2 == 0 else 42
                a = i * math.pi / 12 + t * 0.6
                burst.append(QPointF(r * math.cos(a), r * 0.78 * math.sin(a)))
            p.setPen(round_pen(INK, 2.5))
            p.setBrush(radial(QPointF(0, 0), 62, [(0, QColor(255, 250, 200)), (1, QColor(255, 214, 70))]))
            p.drawPolygon(burst)
            font = QFont()
            font.setPixelSize(25)
            font.setBold(True)
            txt = QPainterPath()
            txt.addText(QPointF(0, 0), font, "타닥!!")
            br = txt.boundingRect()
            txt.translate(-br.center())
            p.setPen(round_pen(Qt.white, 6))
            p.setBrush(Qt.NoBrush)
            p.drawPath(txt)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(236, 80, 115))
            p.drawPath(txt)
        p.restore()

    # ── 창 조작 ─────────────────────────────────────────────
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._drag_off = e.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self._press_pos = e.globalPosition().toPoint()

    def mouseMoveEvent(self, e):
        if self._drag_off is not None:
            self.move(e.globalPosition().toPoint() - self._drag_off)

    def mouseReleaseEvent(self, e):
        if self._drag_off is not None and            (e.globalPosition().toPoint() - self._press_pos).manhattanLength() < 5:
            self.on_poke()                                  # 드래그 없이 클릭 = 콕!
        self._drag_off = None

    def on_poke(self):
        self.trigger_reaction(time.monotonic())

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
# 파트 조립 모드: 같은 캔버스 크기의 투명 PNG 레이어들을 겹쳐서 그리고,
# 눈동자/팔/키 불빛/마우스 이동/입 모양만 코드로 움직인다.
# ──────────────────────────────────────────────────────────────
PART_FILES = ["body", "table", "props", "face", "mouth", "mouth_open", "mouse", "front"]


class PartsPet(Bunny):
    def __init__(self, bridge, parts_dir: Path, scale=1.0, show_text=False):
        super().__init__(bridge, scale=scale, show_text=show_text,
                         reaction_dir=parts_dir / "reactions")
        self.cfg = json.loads((parts_dir / "parts.json").read_text(encoding="utf-8"))
        self.layers = {}
        for name in PART_FILES:
            f = parts_dir / f"{name}.png"
            if f.exists():
                self.layers[name] = QPixmap(str(f))
        if "body" not in self.layers:
            raise FileNotFoundError(f"{parts_dir}/body.png 가 필요합니다")
        self.canvas = (self.layers["body"].width(), self.layers["body"].height())
        q = [QPointF(*xy) for xy in self.cfg["keyboard_quad"]]   # 모델 TL, TR, BR, BL 순서
        self.kb_t = QTransform()
        QTransform.quadToQuad(QPolygonF([KB_MODEL.topLeft(), KB_MODEL.topRight(),
                                         KB_MODEL.bottomRight(), KB_MODEL.bottomLeft()]),
                              QPolygonF(q), self.kb_t)
        self.keys = build_keys(pad=0)
        self.poke_t = -10.0
        self._apply_size()
        avail = QGuiApplication.primaryScreen().availableGeometry()
        self.move(avail.right() - self.width() - 40, avail.bottom() - self.height() + 1)

    def _apply_size(self):
        cw, ch = getattr(self, "canvas", (W, H))
        self.setFixedSize(int(cw * self.scale_), int(ch * self.scale_))

    def on_poke(self):
        self.poke_t = time.monotonic()
        for ear in self.ears:
            ear[1] += random.uniform(-200, 200)

    def paintEvent(self, _e):
        cfg = self.cfg
        cw, ch = self.canvas
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.scale(self.width() / cw, self.height() / ch)
        now = time.monotonic()
        bob = math.sin(now * 2.2) * 0.7 + 2.5 * max(self.paw_press)
        poked = now - self.poke_t < 1.2
        if poked:                                             # 콕! → 통통 튐
            t = now - self.poke_t
            bob -= 7 * math.exp(-t * 6) * abs(math.sin(t * 18))

        def layer(name, dx=0.0, dy=0.0):
            if name in self.layers:
                p.drawPixmap(QPointF(dx, dy), self.layers[name])

        layer("body", 0, bob)
        layer("table")
        self.draw_key_glow(p, now)
        layer("props")

        rx, ry = cfg.get("mouse_range", [12, 6])
        click = 1.2 if (self.buttons[0] or self.buttons[1]) else 0.0
        mo = QPointF(self.mouse_d[0] * rx, self.mouse_d[1] * ry + click)
        layer("mouse", mo.x(), mo.y())
        arm = cfg.get("arm")
        if arm:
            self.draw_parts_arm(p, QPointF(*arm["shoulder"]) + QPointF(0, bob),
                                QPointF(*arm["paw"]) + mo, arm)

        layer("face", 0, bob)
        self.draw_parts_eyes(p, now, bob)
        layer("mouth_open" if poked or self.energy > 0.75 else "mouth", 0, bob)
        layer("front")

        if self.show_text and self.tokens:
            self.draw_bubble(p, "".join(self.tokens))
        if self.reactions:
            self.draw_reaction(p, now)
        p.end()

    def draw_key_glow(self, p, now):
        p.save()
        p.setWorldTransform(self.kb_t, True)
        p.setPen(Qt.NoPen)
        for kid, (rect, _l) in self.keys.items():
            held = kid in self.held
            age = now - self.key_time.get(kid, -10)
            if held or age < 0.25:
                a = 1.0 if held else 1 - age / 0.25
                p.setBrush(QColor(110, 200, 255, int(170 * a)))
                p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 2, 2)
        p.restore()

    def draw_parts_arm(self, p, shoulder, paw, arm):
        fill = QColor(arm.get("color", "#fff0d5"))
        ink = QColor(arm.get("outline", "#231a1e"))
        w, ow = arm.get("width", 18), arm.get("outline_width", 4.5)
        p.setPen(round_pen(ink, w + 2 * ow))
        p.drawLine(shoulder, paw)
        p.setPen(round_pen(fill, w))
        p.drawLine(shoulder, paw)
        p.setPen(Qt.NoPen)                                    # 어깨 쪽 외곽선 지워서 몸에서 나온 것처럼
        p.setBrush(fill)
        p.drawEllipse(shoulder, w / 2 + ow + 0.5, w / 2 + ow + 0.5)

    def draw_parts_eyes(self, p, now, bob):
        cfg = self.cfg
        rx, ry = cfg.get("eye_size", [13, 14.5])
        ink = QColor(cfg.get("eye_color", "#231a1e"))
        ox, oy = self.mouse_d[0] * 3.0, self.mouse_d[1] * 2.2
        for ex, ey in cfg["eyes"]:
            c = QPointF(ex + ox, ey + oy + bob)
            if now < self.blink_until:
                p.setPen(round_pen(ink, 3))
                p.setBrush(Qt.NoBrush)
                p.drawLine(c + QPointF(-rx * 0.8, 0), c + QPointF(rx * 0.8, 0))
                continue
            p.setPen(Qt.NoPen)
            p.setBrush(ink)
            p.drawEllipse(c, rx, ry)
            p.setBrush(Qt.white)                             # 위: 큰 타원 / 아래: 작은 줄 하이라이트
            p.drawEllipse(c + QPointF(0, -ry * 0.3), rx * 0.36, ry * 0.26)
            p.drawEllipse(c + QPointF(0, ry * 0.5), rx * 0.24, ry * 0.11)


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
    ap.add_argument("--parts", type=Path, help="파트 조립 폴더 (body.png, table.png, ... + parts.json)")
    ap.add_argument("--skin", type=Path, help="character.png(+character_typing.png, character_blink.png) 폴더")
    ap.add_argument("--paw-color", help="손 색 (예: '#f3e2c7'). 생략하면 스킨에서 자동 추출")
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
    if args.parts:
        bunny = PartsPet(bridge, args.parts, scale=args.scale, show_text=not args.no_text)
    else:
        bunny = Bunny(bridge, scale=args.scale, show_text=not args.no_text,
                      skin_dir=args.skin, reaction_dir=args.reactions,
                      paw_color=args.paw_color)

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
