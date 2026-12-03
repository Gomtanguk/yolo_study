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
KB_QUAD = [QPointF(124, 272), QPointF(316, 272), QPointF(338, 338), QPointF(102, 338)]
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


def build_keys():
    """key_id → (모델 좌표 rect, 라벨)"""
    pad = 6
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
        self.paw_pos = [QPointF(166, 286), QPointF(382, 301)]
        self.paw_key = [QPointF(166, 286), QPointF(382, 301)]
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
        return QPointF(382 + self.mouse_d[0] * 15, 307 + self.mouse_d[1] * 7)

    def key_center(self, kid):
        if kid in self.keys:
            return KB_T.map(self.keys[kid][0].center())
        return KB_T.map(QPointF(20 + (hash(kid) % 200), 8))   # Esc/F키 등: 윗줄 근처

    def tick(self):
        now = time.monotonic()
        dt = min(0.05, now - self._last)
        self._last = now

        for kid, (_s, t) in list(self.held.items()):   # 릴리즈 유실 대비
            if now - t > 2.0:
                self.held.pop(kid)
        for i in range(2):
            self.mouse_d[i] += (self.mouse_n[i] - self.mouse_d[i]) * min(1.0, dt * 18)

        rests = [QPointF(166, 286), self.mouse_center() + QPointF(0, -6)]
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
        for s, shoulder in enumerate((QPointF(176, 252 + dy), QPointF(264, 252 + dy))):
            self.draw_arm(p, shoulder, self.paw_pos[s], self.paw_press[s], now - self.paw_hit_t[s])
        if self.show_text and self.tokens:
            self.draw_bubble(p, "".join(self.tokens))
        self.draw_reaction(p, now)
        p.end()

    # ── 기본 캐릭터 (오리지널 흰 토끼) ──────────────────────
    def draw_character(self, p, now, dy):
        p.save()
        p.translate(0, dy * 0.6)
        body = QPainterPath(QPointF(146, 300))
        body.cubicTo(146, 252, 176, 224, CX, 224)
        body.cubicTo(264, 224, 294, 252, 294, 300)
        body.closeSubpath()
        p.setPen(QPen(INK, 2.4))
        p.setBrush(linear(QPointF(0, 224), QPointF(0, 290), [(0, FUR), (1, FUR_SH)]))
        p.drawPath(body)
        soft_ellipse(p, QPointF(CX, 240), 78, 11, QColor(150, 110, 110, 70))   # 머리 그림자

        p.translate(0, dy * 0.4)
        tilt = self.mouse_d[0] * 3.0                     # 커서 쪽으로 고개 살짝
        p.translate(CX, 236)
        p.rotate(tilt)
        p.translate(-CX, -236)
        self.draw_ear(p, QPointF(190, 112), -11 + self.ears[0][0])
        self.draw_ear(p, QPointF(250, 112), 11 + self.ears[1][0])

        head = QPainterPath(QPointF(118, 172))           # 모찌 모양: 위는 납작, 아래는 통통
        head.cubicTo(118, 124, 162, 98, CX, 98)
        head.cubicTo(278, 98, 322, 124, 322, 172)
        head.cubicTo(322, 220, 280, 240, CX, 240)
        head.cubicTo(160, 240, 118, 220, 118, 172)
        p.setPen(QPen(INK, 2.4))
        p.setBrush(radial(QPointF(200, 140), 150, [(0, FUR_HI), (0.65, FUR), (1, FUR_SH)]))
        p.drawPath(head)
        soft_ellipse(p, QPointF(186, 122), 34, 12, QColor(255, 255, 255, 230))  # 광택
        self.draw_face(p, now)
        p.restore()

    def draw_ear(self, p, base, angle):
        p.save()
        p.translate(base)
        p.rotate(angle)
        outer = QPainterPath(QPointF(-17, 8))
        outer.cubicTo(-28, -40, -22, -100, -2, -106)
        outer.cubicTo(17, -110, 24, -48, 17, 8)
        outer.closeSubpath()
        p.setPen(QPen(INK, 2.4))
        p.setBrush(linear(QPointF(-20, 0), QPointF(20, 0), [(0, FUR_SH), (0.35, FUR_HI), (1, FUR)]))
        p.drawPath(outer)
        inner = QPainterPath(QPointF(-8, 4))
        inner.cubicTo(-15, -34, -11, -86, -1, -92)
        inner.cubicTo(9, -94, 12, -40, 8, 4)
        inner.closeSubpath()
        clear = QColor(PINK)
        clear.setAlpha(0)
        p.setPen(Qt.NoPen)
        p.setBrush(linear(QPointF(0, -92), QPointF(0, 4), [(0, PINK_DEEP), (0.45, PINK), (1, clear)]))
        p.drawPath(inner)
        p.restore()

    def draw_face(self, p, now):
        typing = now - self.last_key_t < 0.35
        excited = self.energy > 0.6
        ox, oy = self.mouse_d[0] * 3.5, self.mouse_d[1] * 2.5

        for bx in (CX - 54, CX + 54):                    # 볼터치 + 빗금
            soft_ellipse(p, QPointF(bx, 198), 22, 12, QColor(255, 150, 172, 150))
            p.setPen(round_pen(QColor(240, 120, 150, 170), 1.5))
            for i in (-6, 0, 6):
                p.drawLine(QPointF(bx + i - 2, 201), QPointF(bx + i + 2, 195))

        for side, ex in ((-1, CX - 37), (1, CX + 37)):
            c = QPointF(ex + ox, 178 + oy)
            if now < self.blink_until:                   # 감은 눈 ‿
                p.setPen(round_pen(EYE, 2.8))
                p.setBrush(Qt.NoBrush)
                path = QPainterPath(c + QPointF(-8, -1))
                path.quadTo(c + QPointF(0, 6), c + QPointF(8, -1))
                p.drawPath(path)
            elif excited:                                # > <
                p.setPen(round_pen(EYE, 3.2))
                p.setBrush(Qt.NoBrush)
                path = QPainterPath(c + QPointF(7 * side, -7))
                path.lineTo(c + QPointF(-6 * side, 0))
                path.lineTo(c + QPointF(7 * side, 7))
                p.drawPath(path)
            else:
                p.setPen(Qt.NoPen)
                p.setBrush(radial(c + QPointF(0, 4), 12, [(0, QColor(110, 80, 110)), (0.6, EYE), (1, EYE)]))
                p.drawEllipse(c, 8.5, 10.5)
                p.setBrush(Qt.white)
                p.drawEllipse(c + QPointF(-2.8, -4.2), 3.4, 3.6)
                p.drawEllipse(c + QPointF(3.2, 3.8), 1.6, 1.6)

        nose = QPainterPath(QPointF(CX - 4.5, 190))
        nose.lineTo(QPointF(CX + 4.5, 190))
        nose.lineTo(QPointF(CX, 194.5))
        nose.closeSubpath()
        p.setPen(round_pen(PINK_DEEP, 2.2))
        p.setBrush(PINK)
        p.drawPath(nose)

        if typing:                                       # 입 벌림 (혀 포함)
            h = 4.5 + 2.5 * max(self.paw_press)
            mouth = QPainterPath()
            mouth.addEllipse(QPointF(CX, 201 + h / 2), 5.5, h)
            p.setPen(QPen(INK, 2))
            p.setBrush(QColor(200, 80, 100))
            p.drawPath(mouth)
            p.save()
            p.setClipPath(mouth)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 150, 170))
            p.drawEllipse(QPointF(CX, 202 + 1.6 * h), 4.5, 3)
            p.restore()
        else:                                            # ω
            p.setPen(round_pen(INK, 2))
            p.setBrush(Qt.NoBrush)
            path = QPainterPath(QPointF(CX - 8, 196))
            path.quadTo(QPointF(CX - 4, 203), QPointF(CX, 197))
            path.quadTo(QPointF(CX + 4, 203), QPointF(CX + 8, 196))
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
        p.setPen(QPen(INK, 2.4))
        p.setBrush(linear(QPointF(0, 330), QPointF(0, 378), [(0, WOOD_RIM), (1, QColor(170, 104, 62))]))
        p.drawEllipse(QPointF(CX, 326), 214, 50)
        p.setBrush(linear(QPointF(0, 266), QPointF(0, 366), [(0, WOOD_HI), (1, WOOD)]))
        p.drawEllipse(QPointF(CX, 316), 214, 50)
        p.setPen(QPen(QColor(205, 135, 85, 70), 1.6))     # 나뭇결
        p.setBrush(Qt.NoBrush)
        for k, (a, span) in zip((0.82, 0.62, 0.42), ((200, 70), (300, 80), (210, 60))):
            p.drawArc(QRectF(CX - 214 * k, 316 - 50 * k, 428 * k, 100 * k), a * 16, span * 16)
        soft_ellipse(p, QPointF(96, 290), 46, 7, QColor(255, 240, 215, 160))   # 광택

    def draw_props(self, p, now):
        # 머그컵 + 김
        soft_ellipse(p, QPointF(60, 312), 30, 7, QColor(120, 60, 30, 70))
        p.setPen(round_pen(INK, 8))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QRectF(68, 280, 18, 20))
        p.setPen(round_pen(QColor(170, 205, 250), 4.4))
        p.drawEllipse(QRectF(68, 280, 18, 20))
        p.setPen(QPen(INK, 2.2))
        p.setBrush(linear(QPointF(38, 0), QPointF(80, 0),
                          [(0, QColor(196, 222, 255)), (0.4, QColor(214, 232, 255)), (1, QColor(160, 196, 245))]))
        p.drawRoundedRect(QRectF(38, 272, 40, 38), 9, 9)
        p.setBrush(QColor(236, 244, 255))
        p.drawEllipse(QPointF(58, 273), 20, 5)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(150, 98, 70))
        p.drawEllipse(QPointF(58, 273.5), 16, 3.2)
        heart = QPainterPath(QPointF(58, 297))
        heart.cubicTo(50, 291, 51, 284, 55, 284)
        heart.cubicTo(57, 284, 58, 286, 58, 287)
        heart.cubicTo(58, 286, 59, 284, 61, 284)
        heart.cubicTo(65, 284, 66, 291, 58, 297)
        p.setBrush(QColor(255, 150, 175))
        p.drawPath(heart)
        for i in range(2):
            path = QPainterPath()
            for j in range(13):
                y = 264 - j * 3
                x = 52 + i * 11 + 3.5 * math.sin(y * 0.18 + now * 3 + i * 2)
                path.lineTo(QPointF(x, y)) if j else path.moveTo(QPointF(x, y))
            p.setPen(round_pen(QColor(190, 190, 205, 130), 3))
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)

        # 작은 화분
        soft_ellipse(p, QPointF(404, 284), 22, 5, QColor(120, 60, 30, 60))
        for ang, ln in ((-35, 20), (0, 24), (35, 20), (-12, 16), (14, 16)):
            p.save()
            p.translate(404, 262)
            p.rotate(ang)
            p.setPen(QPen(QColor(70, 120, 80), 1.8))
            p.setBrush(linear(QPointF(-6, 0), QPointF(6, 0), [(0, QColor(130, 200, 140)), (1, QColor(96, 170, 112))]))
            p.drawEllipse(QRectF(-6, -ln, 12, ln + 2))
            p.restore()
        pot = QPainterPath(QPointF(390, 262))
        pot.lineTo(QPointF(418, 262))
        pot.lineTo(QPointF(414, 284))
        pot.lineTo(QPointF(394, 284))
        pot.closeSubpath()
        p.setPen(QPen(INK, 2.2))
        p.setBrush(linear(QPointF(390, 0), QPointF(418, 0), [(0, QColor(236, 150, 110)), (1, QColor(206, 116, 82))]))
        p.drawPath(pot)

        # 별 스티커
        star = QPolygonF()
        for i in range(10):
            r = 15 if i % 2 == 0 else 7
            a = -math.pi / 2 + i * math.pi / 5 + 0.2
            star.append(QPointF(74 + r * math.cos(a), 340 + r * 0.75 * math.sin(a)))
        p.setPen(round_pen(INK, 2.2))
        p.setBrush(linear(QPointF(0, 328), QPointF(0, 352), [(0, QColor(255, 236, 120)), (1, QColor(255, 200, 60))]))
        p.drawPolygon(star)

    def draw_keyboard(self, p, now):
        soft_ellipse(p, QPointF(CX, 344), 134, 11, QColor(110, 55, 25, 80))
        p.save()                                         # 케이스 두께
        p.translate(0, 6)
        p.setWorldTransform(KB_T, True)
        p.setPen(QPen(INK, 2.2))
        p.setBrush(QColor(196, 200, 218))
        p.drawRoundedRect(KB_MODEL, 7, 7)
        p.restore()

        p.save()
        p.setWorldTransform(KB_T, True)
        p.setPen(QPen(INK, 2.2))
        p.setBrush(linear(QPointF(0, 0), QPointF(0, 72), [(0, QColor(250, 250, 255)), (1, QColor(232, 234, 246))]))
        p.drawRoundedRect(KB_MODEL, 7, 7)
        font = QFont()
        font.setPixelSize(6)
        font.setBold(True)
        p.setFont(font)
        lit_centers = []
        for kid, (rect, label) in self.keys.items():
            held = kid in self.held
            lit = held or now - self.key_time.get(kid, -10) < 0.2
            p.setPen(Qt.NoPen)
            p.setBrush(KEY_LIT_SIDE if lit else KEY_SIDE)
            p.drawRoundedRect(rect, 2.2, 2.2)
            top = rect.adjusted(0.5, 0.3 + (1.0 if held else 0), -0.5, -1.6 + (0.8 if held else 0))
            p.setBrush(KEY_LIT if lit else KEY_TOP)
            p.drawRoundedRect(top, 1.8, 1.8)
            if label:
                p.setPen(Qt.white if lit else KEY_TXT)
                p.drawText(top, Qt.AlignCenter, label)
            if lit:
                lit_centers.append(KB_T.map(rect.center()))
        p.restore()
        for c in lit_centers:                            # 빛 번짐
            soft_ellipse(p, c, 16, 11, QColor(140, 210, 255, 110))

    def draw_mouse(self, p):
        pad = QRectF(350, 290, 66, 38)
        p.setPen(QPen(INK, 2.2))
        p.setBrush(linear(pad.topLeft(), pad.bottomRight(), [(0, QColor(255, 222, 230)), (1, QColor(250, 196, 210))]))
        p.drawRoundedRect(pad, 9, 9)
        c = self.mouse_center()
        soft_ellipse(p, c + QPointF(2, 13), 14, 5, QColor(120, 50, 60, 90))
        body = QRectF(c.x() - 11, c.y() - 14, 22, 28)
        p.setPen(QPen(INK, 2.2))
        p.setBrush(linear(body.topLeft(), body.bottomRight(), [(0, Qt.white), (1, QColor(222, 226, 240))]))
        p.drawRoundedRect(body, 11, 11)
        for i, (x0, x1) in enumerate(((body.left(), c.x()), (c.x(), body.right()))):
            if self.buttons[i]:
                p.setPen(Qt.NoPen)
                p.setBrush(MOUSE_HIT)
                p.drawRoundedRect(QRectF(x0 + 2.2, body.top() + 2.6, x1 - x0 - 4.4, 9), 3, 3)
        p.setPen(QPen(INK, 1.5))
        p.drawLine(QPointF(c.x(), body.top() + 1.5), QPointF(c.x(), body.top() + 12))
        p.drawLine(QPointF(body.left() + 1.5, body.top() + 12), QPointF(body.right() - 1.5, body.top() + 12))

    def draw_arm(self, p, shoulder, paw, press, hit_age):
        paw = paw + QPointF(0, -10 * (1 - press))        # 들었다가 → 내려침
        p.setPen(round_pen(INK, 23))
        p.drawLine(shoulder, paw)
        fur = self.paw_color
        p.setPen(round_pen(fur, 18.4))
        p.drawLine(shoulder, paw)
        p.setPen(QPen(INK, 2.2))
        p.setBrush(radial(paw + QPointF(-3, -4), 16, [(0, fur.lighter(106)), (0.7, fur), (1, fur.darker(108))]))
        p.drawEllipse(paw, 13.5, 10.5 - 1.5 * press)
        p.setPen(round_pen(QColor(INK.red(), INK.green(), INK.blue(), 150), 1.4))
        for dx in (-4.5, 4.5):                           # 발가락 주름
            p.drawLine(paw + QPointF(dx, 4.5), paw + QPointF(dx, 8.5 - 1.5 * press))
        if hit_age < 0.12:                               # 타격 이펙트
            p.setPen(round_pen(QColor(255, 170, 60, int(255 * (1 - hit_age / 0.12))), 2))
            for a in (-150, -90, -30):
                v = QPointF(math.cos(math.radians(a)), math.sin(math.radians(a)))
                p.drawLine(paw + v * 17, paw + v * 24)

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
