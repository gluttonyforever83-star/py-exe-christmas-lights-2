"""
Новогодняя гирлянда для Windows: гирлянда по панели задач, ёлка над треем,
падающий снег (ложится на окна, смахивается курсором), настройки, темы, установщик.

Запуск (в папке со скриптом):
    pip install PyQt6
    pythonw christmas_lights.py                 # просто запустить
    pythonw christmas_lights.py --install       # мастер установки (выбор папки, ярлыки, автозапуск)
    pythonw christmas_lights.py --uninstall     # удаление установленной копии

Сборка в один .exe (по желанию):
    pip install pyinstaller
    pyinstaller --noconsole --onefile --name ChristmasLights christmas_lights.py

Управление: иконка в трее (ЛКМ — настройки, ПКМ — меню).
По умолчанию украшения видны только на чистом рабочем столе и пропадают, когда открыто окно.
"""
from __future__ import annotations

import sys
import os
import json
import math
import random
import time
import shutil
import subprocess
import ctypes
from ctypes import wintypes
from pathlib import Path

from PyQt6.QtCore import Qt, QTimer, QRect, QPointF, QLockFile
from PyQt6.QtGui import (
    QPainter, QColor, QPen, QPixmap, QRadialGradient, QBrush, QIcon,
    QPolygonF, QAction, QActionGroup,
)
from PyQt6.QtWidgets import (
    QApplication, QWidget, QSystemTrayIcon, QMenu, QDialog, QVBoxLayout,
    QHBoxLayout, QFormLayout, QLabel, QSlider, QCheckBox, QComboBox,
    QPushButton, QLineEdit, QFileDialog, QMessageBox, QGroupBox,
    QScrollArea, QFrame,
)

APP_ID = "ChristmasLights"
APP_TITLE = "Новогодняя гирлянда"
UNINSTALL_NAME = "Удалить Новогоднюю гирлянду"
FROZEN = getattr(sys, "frozen", False)
IS_WIN = sys.platform == "win32"

CONFIG_DIR = Path(os.environ.get("APPDATA") or Path.home()) / APP_ID
CONFIG_FILE = CONFIG_DIR / "config.json"
INSTALL_FILE = CONFIG_DIR / "install.json"
QUIT_FLAG = CONFIG_DIR / "quit.flag"

CREATE_NO_WINDOW = 0x08000000
DETACHED = 0x00000008 | 0x00000200

# ------------------------------------------------------------------ темы ----
_BASE_EXTRA = [(255, 70, 220), (255, 255, 255)]


def _theme(garland, tree_extra=None, wire=(55, 55, 55), snow=(255, 255, 255)):
    return dict(garland=garland, tree=garland + (tree_extra or []), wire=wire, snow=snow)


THEMES = {
    "Классика": _theme([(60, 255, 70), (255, 55, 65), (80, 175, 255), (255, 215, 90)], _BASE_EXTRA),
    "Тёплая": _theme([(255, 200, 90), (255, 150, 60), (255, 235, 170), (255, 120, 80)],
                     [(255, 255, 230)], wire=(70, 55, 40), snow=(255, 250, 235)),
    "Холодная": _theme([(90, 170, 255), (120, 230, 255), (200, 230, 255), (150, 130, 255)],
                       [(255, 255, 255)], wire=(40, 50, 65), snow=(235, 245, 255)),
    "Неон": _theme([(255, 40, 200), (40, 255, 240), (170, 255, 40), (255, 140, 20)],
                   [(255, 255, 255)], wire=(35, 35, 50)),
    "Золото": _theme([(255, 215, 90), (255, 190, 60), (255, 240, 170)], [(255, 255, 255)],
                     wire=(70, 60, 30)),
    "Красно-зелёная": _theme([(255, 55, 65), (60, 255, 70)], [(255, 255, 255)]),
    "Белая": _theme([(255, 255, 255), (230, 240, 255), (255, 245, 225)], wire=(60, 60, 60)),
}

# ------------------------------------------------------------- настройки ----
SHOW_MODES = {
    "desktop": "Только на чистом рабочем столе",
    "maximized": "Скрывать, когда окно развёрнуто",
    "always": "Всегда поверх окон",
}

DECOR = [
    ("garland", "Гирлянда по панели задач"),
    ("tree", "Ёлка над треем"),
    ("snow", "Падающий снег"),
    ("top_garland", "Гирлянда по верху экрана"),
    ("icicles", "Сосульки сверху"),
    ("stars", "Мерцающие звёзды"),
    ("snowman", "Снеговик"),
    ("gifts", "Подарки у ёлки"),
    ("fireworks", "Салют"),
]

DEFAULTS = dict(
    theme="Классика", garland=True, tree=True, snow=True,
    top_garland=False, icicles=False, stars=False, snowman=False, gifts=False, fireworks=False,
    show_mode="desktop",
    snow_on_windows=True, sweep=True, autostart=False,
    brightness=100, blink=100, tree_size=100, wave=6,
    snow_amount=140, snow_speed=100, wind=0, pile_max=14, melt=0, fps=30,
)


def load_config():
    cfg = dict(DEFAULTS)
    try:
        data = json.loads(CONFIG_FILE.read_text("utf-8"))
        for k, v in data.items():
            if k in DEFAULTS and type(v) is type(DEFAULTS[k]):
                cfg[k] = v
    except Exception:
        pass
    if cfg["theme"] not in THEMES:
        cfg["theme"] = DEFAULTS["theme"]
    if cfg["show_mode"] not in SHOW_MODES:
        cfg["show_mode"] = DEFAULTS["show_mode"]
    return cfg


def save_config(cfg):
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), "utf-8")
    except Exception:
        pass


# ---------------------------------------------------------------- WinAPI ----
SKIP_CLASSES = {
    "Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd",
    "#32768", "tooltips_class32", "NotifyIconOverflowWindow",
    "TopLevelWindowForOverflowXamlIsland", "XamlExplorerHostIslandWindow",
    "Windows.UI.Core.CoreWindow", "ForegroundStaging", "Shell_InputSwitchTopLevelWindow",
}

if IS_WIN:
    user32 = ctypes.windll.user32
    dwm = ctypes.windll.dwmapi
    EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [EnumProc, wintypes.LPARAM]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, wintypes.UINT]
    user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    dwm.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]


def force_topmost(hwnd: int):
    if not IS_WIN:
        return
    try:
        # HWND_TOPMOST = -1; SWP_NOSIZE|SWP_NOMOVE|SWP_NOACTIVATE
        user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)
    except Exception:
        pass


def list_windows(own_hwnds):
    """Видимые окна сверху вниз (z-order): (hwnd, l, t, r, b) в физических пикселях."""
    res = []
    if not IS_WIN:
        return res
    rect = wintypes.RECT()
    cloaked = wintypes.DWORD()
    pid = wintypes.DWORD()
    my_pid = os.getpid()
    buf = ctypes.create_unicode_buffer(128)

    def cb(hwnd, _lparam):
        try:
            if hwnd in own_hwnds or not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
                return True
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == my_pid:
                return True
            if user32.GetWindowTextLengthW(hwnd) == 0:
                return True
            ex = user32.GetWindowLongW(hwnd, -20)
            if ex & (0x80 | 0x20 | 0x08000000):      # TOOLWINDOW | TRANSPARENT | NOACTIVATE
                return True
            if dwm.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), 4) == 0 and cloaked.value:
                return True
            user32.GetClassNameW(hwnd, buf, 128)
            if buf.value in SKIP_CLASSES:
                return True
            if dwm.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(rect), ctypes.sizeof(rect)) != 0:
                user32.GetWindowRect(hwnd, ctypes.byref(rect))
            res.append((int(hwnd), rect.left, rect.top, rect.right, rect.bottom))
        except Exception:
            pass
        return True

    try:
        user32.EnumWindows(EnumProc(cb), 0)
    except Exception:
        pass
    return res


# ------------------------------------------------------- спрайты и иконка ----
_glow_cache = {}


def glow_sprite(rgb, radius):
    key = (rgb, radius)
    pm = _glow_cache.get(key)
    if pm is None:
        size = radius * 2
        pm = QPixmap(size, size)
        pm.fill(Qt.GlobalColor.transparent)
        g = QRadialGradient(radius, radius, radius)
        g.setColorAt(0.0, QColor(*rgb, 255))
        g.setColorAt(0.25, QColor(*rgb, 170))
        g.setColorAt(0.6, QColor(*rgb, 45))
        g.setColorAt(1.0, QColor(*rgb, 0))
        p = QPainter(pm)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(g))
        p.drawEllipse(0, 0, size, size)
        p.end()
        _glow_cache[key] = pm
    return pm


def icon_pixmap(size=64):
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.drawPixmap(0, 0, glow_sprite((255, 215, 90), size // 2))
    s = size / 64
    p.setBrush(QColor(255, 80, 80))
    p.drawEllipse(QPointF(32 * s, 34 * s), 12 * s, 16 * s)
    p.setBrush(QColor(70, 70, 70))
    p.drawRect(int(26 * s), int(10 * s), int(12 * s), int(8 * s))
    p.end()
    return pm


def make_icon():
    return QIcon(icon_pixmap(64))


# ------------------------------------------------------------- объекты -------
def pick(rnd, seq):
    return seq[int(rnd.random() * len(seq))]


class Light:
    __slots__ = ("x", "y", "angle", "rgb", "phase", "speed", "size", "leaf")

    def __init__(self, x, y, angle, rgb, size, leaf, rnd):
        self.x, self.y, self.angle = x, y, angle
        self.rgb, self.size, self.leaf = rgb, size, leaf
        self.phase = rnd.uniform(0, math.tau)
        self.speed = rnd.uniform(1.2, 3.0)

    def brightness(self, t, k):
        return 0.2 + 0.8 * (0.5 + 0.5 * math.sin(t * k * self.speed + self.phase))


class Flake:
    __slots__ = ("x", "y", "vy", "vx", "size", "phase", "alpha")


class Pile:
    __slots__ = ("left", "top", "heights")

    def __init__(self, left, top, n):
        self.left, self.top = left, top
        self.heights = [0.0] * n


class Spark:
    __slots__ = ("x", "y", "vx", "vy", "life", "max", "rgb")


BIN = 4  # ширина «столбика» сугроба в пикселях


class Overlay(QWidget):
    WAVE_LEN = 260

    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

        self._layout_key = None
        self.strands, self.tree = [], []
        self.icicles, self.stars = [], []
        self.sparks, self.next_burst = [], 1.0
        self.tree_cx, self.snowman_x = 0, 150
        self.fade, self._applied_fade, self.want_visible = 0.0, -1.0, True
        self.wire_color = (55, 55, 55)
        self.snow_color = (255, 255, 255)
        self.taskbar_top = 0
        self.garland_rect = QRect()
        self.tree_rect = QRect()
        self.dpr = 1.0
        self.origin = (0, 0)
        self.flakes = []
        self.piles = {}
        self.wins = []      # окна, на которые может лечь снег
        self.cover = []     # все видимые окна (для проверки перекрытия)
        self.t0 = self.last = time.perf_counter()
        self.t = 0.0

        self.anim = QTimer(self)
        self.anim.timeout.connect(self.tick)
        self.keeper = QTimer(self)
        self.keeper.timeout.connect(self.keep_on_top)
        self.winscan = QTimer(self)
        self.winscan.timeout.connect(self.refresh_windows)

        self.apply_config(cfg)
        force_topmost(int(self.winId()))
        self.anim.start()
        self.keeper.start(300)
        self.winscan.start(150)

    # ---- конфиг -------------------------------------------------------------
    def apply_config(self, cfg):
        self.cfg = cfg
        self.anim.setInterval(max(10, int(1000 / max(1, cfg["fps"]))))
        if not cfg["snow"]:
            self.flakes.clear()
            self.piles.clear()
        elif not cfg["snow_on_windows"]:
            self.piles.clear()
        self.relayout(force=True)
        self.refresh_windows()

    def clear_snow(self):
        self.piles.clear()
        self.update()

    # ---- геометрия ------------------------------------------------------------
    def wave_y(self, x, base=None):
        base = self.taskbar_top + 3 if base is None else base
        return base + self.cfg["wave"] * math.sin(x / self.WAVE_LEN * math.tau)

    def relayout(self, force=False):
        screen = QApplication.primaryScreen()
        geo, avail = screen.geometry(), screen.availableGeometry()
        key = (geo.getRect(), avail.getRect())
        if key == self._layout_key and not force:
            return
        self._layout_key = key
        self.dpr = screen.devicePixelRatio() or 1.0
        self.origin = (geo.left(), geo.top())
        self.setGeometry(geo)
        W = geo.width()
        if avail.bottom() < geo.bottom():
            self.taskbar_top = avail.bottom() + 1 - geo.top()
        else:
            self.taskbar_top = geo.height() - 48

        cfg = self.cfg
        theme = THEMES.get(cfg["theme"], THEMES["Классика"])
        self.wire_color = theme["wire"]
        self.snow_color = theme["snow"]
        rnd = random.Random(2027)
        amp = cfg["wave"]

        self.strands = []
        for key, base in (("garland", self.taskbar_top + 3), ("top_garland", 12)):
            wire = QPolygonF([QPointF(x, self.wave_y(x, base)) for x in range(0, W + 4, 4)])
            lights = []
            x = 20
            while x < W:
                y = self.wave_y(x, base)
                slope = math.atan(amp * math.tau / self.WAVE_LEN * math.cos(x / self.WAVE_LEN * math.tau))
                side = rnd.choice((-1, 1)) * rnd.randint(5, 9)
                ang = math.degrees(slope) + rnd.choice((-55, -35, 35, 55))
                col = pick(rnd, theme["garland"])
                lights.append(Light(x, y + side, ang, col, rnd.randint(13, 16), True, rnd))
                x += rnd.randint(70, 125)
            self.strands.append((key, wire, lights))

        ts = cfg["tree_size"] / 100
        th, tw = 175 * ts, 100 * ts
        cx = W - 62
        top = self.taskbar_top - th - 4
        self.tree = []
        n = max(20, int(330 * ts))
        for i in range(n):
            tt = (i / n) ** 0.85
            half = tt * tw / 2 + 2
            ang = i * 2.399963
            px = cx + math.sin(ang) * half * rnd.uniform(0.55, 1.0)
            py = top + tt * th + rnd.uniform(-2, 2)
            col = pick(rnd, theme["tree"])
            self.tree.append(Light(px, py, 0, col, rnd.choice((4, 5, 5, 6)), False, rnd))

        self.tree_cx = cx
        self.snowman_x = 150
        self.icicles = []
        x = 0.0
        while x < W:
            self.icicles.append((x + rnd.uniform(0, 10), rnd.uniform(7, 12),
                                 rnd.uniform(14, 44), rnd.uniform(0, math.tau)))
            x += rnd.uniform(26, 48)
        star_cols = [(255, 255, 255), (255, 240, 190), (200, 225, 255)]
        self.stars = [
            Light(rnd.uniform(0, W), rnd.uniform(6, max(20, self.taskbar_top * 0.6)), 0,
                  pick(rnd, star_cols), rnd.choice((5, 6, 7, 8)), False, rnd)
            for _ in range(70)
        ]
        self.garland_rect = QRect(0, self.taskbar_top - 30, W, 70)
        self.tree_rect = QRect(int(cx - tw / 2 - 20), int(top - 14), int(tw + 40), int(th + 50))
        self.update()

    # ---- служебное ---------------------------------------------------------------
    def keep_on_top(self):
        self.relayout()
        force_topmost(int(self.winId()))

    def cursor_local(self):
        if not IS_WIN:
            return None
        pt = wintypes.POINT()
        if not user32.GetCursorPos(ctypes.byref(pt)):
            return None
        return QPointF(pt.x / self.dpr - self.origin[0], pt.y / self.dpr - self.origin[1])

    def refresh_windows(self):
        cfg = self.cfg
        mode = cfg["show_mode"]
        if mode == "always" and not (cfg["snow"] and cfg["snow_on_windows"]):
            self.wins, self.cover = [], []
            self.want_visible = True
            return
        d = self.dpr
        ox, oy = self.origin
        W = self.width()
        cover, wins = [], []
        for hwnd, l, t, r, b in list_windows({int(self.winId())}):
            l, t, r, b = l / d - ox, t / d - oy, r / d - ox, b / d - oy
            ci = len(cover)
            cover.append((hwnd, l, t, r, b))
            if r - l < 150 or b - t < 60 or t < 40 or t > self.taskbar_top - 30 or r < 0 or l > W:
                continue
            wins.append((hwnd, l, t, r, b, ci))
        self.cover, self.wins = cover, wins

        alive = {w[0] for w in wins}
        for k in list(self.piles):
            if k not in alive:
                del self.piles[k]
        for hwnd, l, t, r, b, _ci in wins:
            p = self.piles.get(hwnd)
            if p:
                p.left, p.top = l, t
                nb = max(1, int((r - l) // BIN) + 1)
                if len(p.heights) != nb:
                    p.heights = (p.heights + [0.0] * nb)[:nb]

        # прячем всё, когда открыто окно приложения (браузер и т.п.)
        if mode == "always":
            self.want_visible = True
            return
        work = max(1, W * self.taskbar_top)
        hide = False
        for _h, l, t, r, b in cover:
            iw = min(r, W) - max(l, 0)
            ih = min(b, self.taskbar_top) - max(t, 0)
            if iw <= 0 or ih <= 0:
                continue
            if mode == "desktop":
                if iw >= 120 and ih >= 50:
                    hide = True
                    break
            elif iw * ih >= 0.85 * work:
                hide = True
                break
        self.want_visible = not hide

    # ---- снег ------------------------------------------------------------------------
    def new_flake(self):
        f = Flake()
        W = self.width()
        wind = self.cfg["wind"] / 100
        lo, hi = (-0.3 * W, W) if wind > 0 else ((0, 1.3 * W) if wind < 0 else (0, W))
        f.x = random.uniform(lo, hi)
        f.y = -random.uniform(0, 30)
        f.size = random.uniform(1.3, 4.2)
        f.vy = 35 + f.size * 16 + random.uniform(-8, 8)
        f.vx = 0.0
        f.phase = random.uniform(0, math.tau)
        f.alpha = int(random.uniform(150, 235))
        return f

    def try_land(self, f, prev_y):
        x = f.x
        for hwnd, l, t, r, b, ci in self.wins:
            if l <= x <= r and prev_y < t <= f.y:
                if any(c[1] <= x <= c[3] and c[2] <= t + 2 <= c[4] for c in self.cover[:ci]):
                    continue
                self.add_snow(hwnd, l, t, r, x)
                return True
        return False

    def add_snow(self, hwnd, l, t, r, x):
        nb = max(1, int((r - l) // BIN) + 1)
        p = self.piles.get(hwnd)
        if p is None:
            p = self.piles[hwnd] = Pile(l, t, nb)
        h = p.heights
        i = min(len(h) - 1, max(0, int((x - l) // BIN)))
        if h[i] >= self.cfg["pile_max"]:
            return
        h[i] += 0.6
        for j in (i - 1, i + 1):
            if 0 <= j < len(h) and h[i] - h[j] > 1.2:
                d = (h[i] - h[j]) * 0.25
                h[i] -= d
                h[j] += d

    def step_snow(self, dt):
        cfg = self.cfg
        W = self.width()
        speed = cfg["snow_speed"] / 100
        wind = cfg["wind"] / 100
        target = cfg["snow_amount"]
        fl = self.flakes
        if len(fl) < target:
            for _ in range(min(target - len(fl), max(2, int(target * dt * 1.5)))):
                fl.append(self.new_flake())
        cur = self.cursor_local() if cfg["sweep"] else None
        landing = cfg["snow_on_windows"] and bool(self.wins)
        ground = self.taskbar_top + 10
        over = len(fl) - target
        keep = []
        for f in fl:
            py = f.y
            f.vx *= max(0.0, 1 - 2.5 * dt)
            f.x += (math.sin(self.t * 0.9 + f.phase) * 14 + wind * 60 + f.vx) * dt
            f.y += f.vy * speed * dt
            if cur is not None:
                dx, dy = f.x - cur.x(), f.y - cur.y()
                dist2 = dx * dx + dy * dy
                if dist2 < 2500:
                    dist = math.sqrt(dist2) or 1.0
                    f.vx += dx / dist * 300 * dt
            gone = False
            if landing and self.try_land(f, py):
                gone = True
            elif f.y > ground or f.x < -40 or f.x > W + 40:
                gone = True
            if gone:
                if over > 0:
                    over -= 1
                    continue
                nf = self.new_flake()
                f.x, f.y, f.vx = nf.x, nf.y, 0.0
            keep.append(f)

        # таяние и «смахивание» курсором
        melt = cfg["melt"] * 0.05 * dt
        crumbs = []
        for hwnd, p in list(self.piles.items()):
            h = p.heights
            for i in range(len(h)):
                if h[i] <= 0:
                    continue
                if melt:
                    h[i] = max(0.0, h[i] - melt)
                if cur is not None:
                    bx = p.left + i * BIN + BIN / 2
                    if abs(bx - cur.x()) < 26 and -30 < cur.y() - p.top < 22:
                        h[i] = max(0.0, h[i] - 35 * dt)
                        crumbs.append((bx, p.top - h[i]))
            if max(h) <= 0:
                del self.piles[hwnd]
        if crumbs and len(keep) < target + 80:
            for bx, by in crumbs[::3]:
                nf = self.new_flake()
                nf.x, nf.y, nf.vx = bx, by - 2, random.uniform(-140, 140)
                nf.vy *= 0.5
                keep.append(nf)
        self.flakes = keep

    # ---- кадр ---------------------------------------------------------------------------
    def tick(self):
        now = time.perf_counter()
        dt = min(now - self.last, 0.1)
        self.last = now
        self.t = now - self.t0
        cfg = self.cfg

        # плавное появление / исчезновение
        step = dt * 3.5
        self.fade = min(1.0, self.fade + step) if self.want_visible else max(0.0, self.fade - step)
        if self.fade <= 0.001:
            if self.isVisible():
                self.hide()
            return
        if not self.isVisible():
            self.show()
            force_topmost(int(self.winId()))
            self._applied_fade = -1.0
        if abs(self.fade - self._applied_fade) > 0.004:
            self.setWindowOpacity(self.fade)
            self._applied_fade = self.fade

        if cfg["snow"]:
            self.step_snow(dt)
        if cfg["fireworks"]:
            self.step_fireworks(dt)
        if cfg["snow"] or cfg["fireworks"] or cfg["stars"] or cfg["icicles"] or cfg["top_garland"]:
            self.update()
        else:
            self.update(self.garland_rect)
            self.update(self.tree_rect)

    # ---- салют ----------------------------------------------------------------------
    def step_fireworks(self, dt):
        self.next_burst -= dt
        if self.next_burst <= 0 and len(self.sparks) < 500:
            self.next_burst = random.uniform(1.4, 3.8)
            W, H = self.width(), self.taskbar_top
            cx = random.uniform(0.12 * W, 0.88 * W)
            cy = random.uniform(0.08 * H, 0.45 * H)
            theme = THEMES.get(self.cfg["theme"], THEMES["Классика"])
            col = random.choice(theme["garland"])
            for _ in range(42):
                s = Spark()
                a = random.uniform(0, math.tau)
                sp = random.uniform(40, 190)
                s.x, s.y = cx, cy
                s.vx, s.vy = math.cos(a) * sp, math.sin(a) * sp
                s.max = s.life = random.uniform(1.0, 1.9)
                s.rgb = col
                self.sparks.append(s)
        k = 0.985 ** (dt * 60)
        alive = []
        for s in self.sparks:
            s.life -= dt
            if s.life <= 0:
                continue
            s.vx *= k
            s.vy = s.vy * k + 80 * dt
            s.x += s.vx * dt
            s.y += s.vy * dt
            alive.append(s)
        self.sparks = alive

    def paint_fireworks(self, p):
        p.setPen(Qt.PenStyle.NoPen)
        for s in self.sparks:
            a = max(0.0, s.life / s.max)
            p.setOpacity(a * 0.9)
            p.drawPixmap(int(s.x - 8), int(s.y - 8), glow_sprite(s.rgb, 8))
            p.setOpacity(a)
            p.setBrush(QColor(*s.rgb))
            p.drawEllipse(QPointF(s.x, s.y), 1.6, 1.6)

    # ---- декорации фона -----------------------------------------------------------------
    def paint_back(self, p, t, gb):
        cfg = self.cfg
        k = cfg["blink"] / 100
        p.setPen(Qt.PenStyle.NoPen)
        if cfg["stars"]:
            for l in self.stars:
                b = l.brightness(t, k * 0.6)
                r = l.size * 2
                p.setOpacity(b * 0.7 * gb)
                p.drawPixmap(int(l.x - r), int(l.y - r), glow_sprite(l.rgb, r))
                p.setOpacity((0.4 + 0.6 * b) * gb)
                p.setBrush(QColor(*l.rgb))
                p.drawEllipse(QPointF(l.x, l.y), 1.3, 1.3)
        if cfg["icicles"]:
            p.setOpacity(1.0)
            for x, w, ln, ph in self.icicles:
                tw = 0.65 + 0.35 * math.sin(t * 1.5 + ph)
                p.setBrush(QColor(190, 225, 255, int(120 * tw + 50)))
                p.setPen(QPen(QColor(235, 247, 255, 160), 1))
                p.drawPolygon(QPolygonF([QPointF(x - w / 2, 0), QPointF(x + w / 2, 0), QPointF(x, ln)]))
            p.setPen(Qt.PenStyle.NoPen)
        if cfg["gifts"]:
            p.setOpacity(1.0)
            base = self.taskbar_top
            for dx, w, h, body, rib in ((-82, 30, 24, (210, 40, 50), (255, 215, 90)),
                                        (-52, 22, 18, (60, 120, 220), (255, 255, 255)),
                                        (-104, 20, 16, (40, 170, 80), (255, 80, 80))):
                x, y = int(self.tree_cx + dx), int(base - h)
                p.setPen(QPen(QColor(0, 0, 0, 70), 1))
                p.setBrush(QColor(*body))
                p.drawRect(x, y, w, h)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(*rib))
                p.drawRect(x + w // 2 - 2, y, 4, h)
                p.drawRect(x, y + h // 2 - 2, w, 4)
                p.drawEllipse(QPointF(x + w / 2 - 4, y - 2), 4, 3)
                p.drawEllipse(QPointF(x + w / 2 + 4, y - 2), 4, 3)
        if cfg["snowman"]:
            self.paint_snowman(p)

    def paint_snowman(self, p):
        x, base = self.snowman_x, self.taskbar_top - 1
        p.setOpacity(1.0)
        line = QColor(160, 180, 215)
        p.setPen(QPen(QColor(110, 75, 45), 2.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(x - 17, base - 66), QPointF(x - 42, base - 82))
        p.drawLine(QPointF(x + 17, base - 66), QPointF(x + 42, base - 84))
        p.setPen(QPen(line, 1.5))
        p.setBrush(QColor(245, 248, 255))
        p.drawEllipse(QPointF(x, base - 26), 26, 26)
        p.drawEllipse(QPointF(x, base - 66), 19, 19)
        p.drawEllipse(QPointF(x, base - 95), 14, 14)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(220, 40, 50))                       # шарф
        p.drawRect(int(x - 13), int(base - 84), 26, 6)
        p.drawRect(int(x + 6), int(base - 84), 6, 18)
        p.setBrush(QColor(30, 30, 35))                        # шляпа, глаза, пуговицы
        p.drawRect(int(x - 17), int(base - 108), 34, 4)
        p.drawRect(int(x - 10), int(base - 124), 20, 17)
        for ex, ey in ((-5, -98), (5, -98), (0, -70), (0, -61), (0, -30)):
            p.drawEllipse(QPointF(x + ex, base + ey), 1.8, 1.8)
        p.setBrush(QColor(255, 140, 30))                      # нос-морковка
        p.drawPolygon(QPolygonF([QPointF(x, base - 95), QPointF(x + 16, base - 92), QPointF(x, base - 90)]))

    def paintEvent(self, event):
        cfg = self.cfg
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        region = event.rect()
        t = self.t
        gb = cfg["brightness"] / 100
        k = cfg["blink"] / 100

        self.paint_back(p, t, gb)

        glights, wires = [], []
        for skey, wire, lights in self.strands:
            if cfg[skey]:
                wires.append(wire)
                glights.extend(lights)
        if glights:
            p.setOpacity(1.0)
            p.setPen(QPen(QColor(*self.wire_color, 220), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            for w in wires:
                p.drawPolyline(w)
            p.setPen(Qt.PenStyle.NoPen)
            for l in glights:
                if not region.intersects(QRect(int(l.x) - 30, int(l.y) - 30, 60, 60)):
                    continue
                b = l.brightness(t, k)
                p.setOpacity(b * 0.8 * gb)
                r = l.size * 2
                p.drawPixmap(int(l.x - r), int(l.y - r), glow_sprite(l.rgb, r))
                p.setOpacity((0.35 + 0.65 * b) * gb)
                p.save()
                p.translate(l.x, l.y)
                p.rotate(l.angle)
                p.setBrush(QColor(*l.rgb))
                p.drawEllipse(QPointF(0, 0), l.size / 2, l.size / 4.2)
                p.setBrush(QColor(255, 255, 255, 140))
                p.drawEllipse(QPointF(-l.size * 0.12, -l.size * 0.07), l.size / 6, l.size / 14)
                p.restore()

        if cfg["tree"]:
            p.setPen(Qt.PenStyle.NoPen)
            for l in self.tree:
                if not region.contains(int(l.x), int(l.y)):
                    continue
                b = l.brightness(t, k)
                p.setOpacity(b * 0.85 * gb)
                r = l.size * 2
                p.drawPixmap(int(l.x - r), int(l.y - r), glow_sprite(l.rgb, r))
                p.setOpacity((0.5 + 0.5 * b) * gb)
                p.setBrush(QColor(*l.rgb))
                p.drawEllipse(QPointF(l.x, l.y), l.size / 3.2, l.size / 3.2)

        if cfg["snow"]:
            p.setOpacity(1.0)
            sc = self.snow_color
            cap = cfg["pile_max"]
            p.setPen(QPen(QColor(*sc, 235), 1.5, Qt.PenStyle.SolidLine,
                          Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.setBrush(QColor(*sc, 235))
            for pile in self.piles.values():
                h = pile.heights
                if max(h) < 0.4:
                    continue
                poly = QPolygonF()
                poly.append(QPointF(pile.left, pile.top + 1))
                for i, hv in enumerate(h):
                    poly.append(QPointF(pile.left + i * BIN + BIN / 2, pile.top - min(hv, cap)))
                poly.append(QPointF(pile.left + len(h) * BIN, pile.top + 1))
                p.drawPolygon(poly)
            p.setPen(Qt.PenStyle.NoPen)
            for f in self.flakes:
                p.setBrush(QColor(*sc, f.alpha))
                p.drawEllipse(QPointF(f.x, f.y), f.size, f.size)
        if cfg["fireworks"]:
            self.paint_fireworks(p)
        p.end()


# ------------------------------------------------- ярлыки / установка ---------
def current_entry() -> Path:
    return Path(sys.executable if FROZEN else __file__).resolve()


def launch_argv(entry, *extra):
    if FROZEN:
        return [str(entry), *extra]
    pyw = Path(sys.executable).with_name("pythonw.exe")
    return [str(pyw if pyw.exists() else sys.executable), str(entry), *extra]


def launch_target_args(entry, *extra):
    argv = launch_argv(entry, *extra)
    return argv[0], subprocess.list2cmdline(argv[1:])


def _ps(script):
    subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden",
         "-Command", script],
        creationflags=CREATE_NO_WINDOW, timeout=40)


def _q(s):
    return str(s).replace("'", "''")


def make_shortcut(folder_kind, name, target, args="", workdir="", icon=""):
    """folder_kind: Desktop | Programs | Startup"""
    ps = (f"$f=[Environment]::GetFolderPath('{folder_kind}');"
          f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $f '{_q(name)}.lnk'));"
          f"$s.TargetPath='{_q(target)}';$s.Arguments='{_q(args)}';$s.WorkingDirectory='{_q(workdir)}';"
          + (f"$s.IconLocation='{_q(icon)}';" if icon else "") + "$s.Save()")
    _ps(ps)


def remove_shortcut(folder_kind, name):
    _ps(f"$f=[Environment]::GetFolderPath('{folder_kind}');"
        f"Remove-Item -ErrorAction SilentlyContinue (Join-Path $f '{_q(name)}.lnk')")


def load_install_info():
    try:
        return json.loads(INSTALL_FILE.read_text("utf-8"))
    except Exception:
        return None


def set_autostart(enabled):
    if not IS_WIN:
        return
    if enabled:
        entry = current_entry()
        tgt, args = launch_target_args(entry)
        info = load_install_info()
        icon = str(Path(info["dir"]) / "icon.ico") if info else ""
        make_shortcut("Startup", APP_TITLE, tgt, args, str(entry.parent),
                      icon if icon and Path(icon).exists() else "")
    else:
        remove_shortcut("Startup", APP_TITLE)


def request_quit_running(wait=False):
    """Просит уже запущенную копию завершиться (она проверяет флаг раз в секунду)."""
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        QUIT_FLAG.write_text("1")
        if wait:
            time.sleep(1.8)
            QUIT_FLAG.unlink(missing_ok=True)
    except Exception:
        pass


class InstallDialog(QDialog):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"Установка — {APP_TITLE}")
        self.setWindowIcon(make_icon())
        self.setMinimumWidth(460)
        default = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Programs" / APP_ID
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Папка установки:"))
        row = QHBoxLayout()
        self.edit = QLineEdit(str(default))
        browse = QPushButton("Обзор…")
        browse.clicked.connect(self.browse)
        row.addWidget(self.edit, 1)
        row.addWidget(browse)
        lay.addLayout(row)
        self.cb_menu = QCheckBox("Ярлык в меню «Пуск» (и пункт удаления)")
        self.cb_desktop = QCheckBox("Ярлык на рабочем столе")
        self.cb_auto = QCheckBox("Запускать вместе с Windows")
        self.cb_run = QCheckBox("Запустить после установки")
        for c in (self.cb_menu, self.cb_desktop, self.cb_auto, self.cb_run):
            c.setChecked(True)
            lay.addWidget(c)
        btns = QHBoxLayout()
        btns.addStretch(1)
        ok = QPushButton("Установить")
        ok.setDefault(True)
        ok.clicked.connect(self.install)
        cancel = QPushButton("Отмена")
        cancel.clicked.connect(self.reject)
        btns.addWidget(ok)
        btns.addWidget(cancel)
        lay.addLayout(btns)

    def browse(self):
        d = QFileDialog.getExistingDirectory(self, "Выберите папку установки", self.edit.text())
        if d:
            self.edit.setText(d if Path(d).name == APP_ID else str(Path(d) / APP_ID))

    def install(self):
        text = self.edit.text().strip()
        if not text:
            return
        target = Path(text).expanduser()
        try:
            request_quit_running(wait=True)
            target.mkdir(parents=True, exist_ok=True)
            src = current_entry()
            dst = target / ("ChristmasLights.exe" if FROZEN else "christmas_lights.py")
            if src != dst:
                shutil.copy2(src, dst)
            icon = target / "icon.ico"
            try:
                icon_pixmap(64).save(str(icon), "ICO")
            except Exception:
                pass
            icon_s = str(icon) if icon.exists() else ""
            tgt, args = launch_target_args(dst)
            utgt, uargs = launch_target_args(dst, "--uninstall")
            if self.cb_menu.isChecked():
                make_shortcut("Programs", APP_TITLE, tgt, args, str(target), icon_s)
                make_shortcut("Programs", UNINSTALL_NAME, utgt, uargs, str(target), icon_s)
            if self.cb_desktop.isChecked():
                make_shortcut("Desktop", APP_TITLE, tgt, args, str(target), icon_s)
            if self.cb_auto.isChecked():
                make_shortcut("Startup", APP_TITLE, tgt, args, str(target), icon_s)
            else:
                remove_shortcut("Startup", APP_TITLE)
            cfg = load_config()
            cfg["autostart"] = self.cb_auto.isChecked()
            save_config(cfg)
            CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            INSTALL_FILE.write_text(json.dumps({"dir": str(target), "entry": str(dst)}), "utf-8")
            if self.cb_run.isChecked():
                subprocess.Popen(launch_argv(dst), creationflags=DETACHED, close_fds=True)
            QMessageBox.information(self, APP_TITLE, f"Готово! Установлено в:\n{target}")
            self.accept()
        except Exception as e:
            QMessageBox.critical(self, "Ошибка установки", str(e))


def run_uninstaller():
    info = load_install_info()
    if not info:
        QMessageBox.information(None, APP_TITLE, "Установленная копия не найдена.")
        return
    yes_no = QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
    if QMessageBox.question(None, APP_TITLE, f"Удалить «{APP_TITLE}» из\n{info['dir']}?",
                            yes_no) != QMessageBox.StandardButton.Yes:
        return
    wipe = QMessageBox.question(None, APP_TITLE, "Удалить также сохранённые настройки?",
                                yes_no) == QMessageBox.StandardButton.Yes
    request_quit_running(wait=True)
    for kind, name in (("Desktop", APP_TITLE), ("Programs", APP_TITLE),
                       ("Programs", UNINSTALL_NAME), ("Startup", APP_TITLE)):
        remove_shortcut(kind, name)
    d = Path(info["dir"])
    shutil.rmtree(d, ignore_errors=True)
    if d.exists():
        subprocess.Popen(["cmd", "/c", f'ping -n 3 127.0.0.1 >nul & rmdir /s /q "{d}"'],
                         creationflags=CREATE_NO_WINDOW)
    INSTALL_FILE.unlink(missing_ok=True)
    if wipe:
        shutil.rmtree(CONFIG_DIR, ignore_errors=True)
    QMessageBox.information(None, APP_TITLE, "Удалено.")


# ----------------------------------------------------------- окно настроек ----
class SettingsDialog(QDialog):
    def __init__(self, ctl):
        super().__init__()
        self.ctl = ctl
        self.ctrls = {}
        self.setWindowTitle(f"Настройки — {APP_TITLE}")
        self.setWindowIcon(make_icon())
        self.setMinimumWidth(420)
        self.resize(450, 680)
        outer = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        inner = QWidget()
        root = QVBoxLayout(inner)
        scroll.setWidget(inner)
        outer.addWidget(scroll)

        g = QGroupBox("Что поставить на рабочий стол")
        f = QFormLayout(g)
        for key, text in DECOR:
            self._check(f, text, key)
        self.mode = QComboBox()
        for mk, label in SHOW_MODES.items():
            self.mode.addItem(label, mk)
        self.mode.currentIndexChanged.connect(
            lambda i: self.ctl.set("show_mode", self.mode.itemData(i), refresh=False))
        f.addRow("Когда показывать", self.mode)
        root.addWidget(g)

        g = QGroupBox("Оформление")
        f = QFormLayout(g)
        self.theme = QComboBox()
        self.theme.addItems(list(THEMES))
        self.theme.currentTextChanged.connect(lambda v: self.ctl.set("theme", v, refresh=False))
        f.addRow("Тема", self.theme)
        self._slider(f, "Яркость", "brightness", 20, 100, "%")
        self._slider(f, "Скорость мигания", "blink", 20, 300, "%")
        self._slider(f, "Размер ёлки", "tree_size", 50, 150, "%")
        self._slider(f, "Волна гирлянды", "wave", 0, 14, " px")
        root.addWidget(g)

        g = QGroupBox("Снег")
        f = QFormLayout(g)
        self._check(f, "Снег ложится на окна (режим «Всегда поверх окон»)", "snow_on_windows")
        self._check(f, "Смахивать снег курсором", "sweep")
        self._slider(f, "Количество снежинок", "snow_amount", 0, 500, "")
        self._slider(f, "Скорость падения", "snow_speed", 20, 300, "%")
        self._slider(f, "Ветер", "wind", -100, 100, "")
        self._slider(f, "Высота сугроба", "pile_max", 2, 30, " px")
        self._slider(f, "Таяние", "melt", 0, 20, "")
        root.addWidget(g)

        g = QGroupBox("Система")
        f = QFormLayout(g)
        self._slider(f, "Кадров в секунду", "fps", 15, 60, "")
        self.auto = QCheckBox("Запускать вместе с Windows")
        self.auto.toggled.connect(self.on_auto)
        f.addRow(self.auto)
        root.addWidget(g)

        row = QHBoxLayout()
        b = QPushButton("Очистить снег")
        b.clicked.connect(self.ctl.overlay.clear_snow)
        row.addWidget(b)
        b = QPushButton("Сбросить")
        b.clicked.connect(self.ctl.reset)
        row.addWidget(b)
        b = QPushButton("Установить на ПК…")
        b.clicked.connect(self.ctl.launch_installer)
        row.addWidget(b)
        b = QPushButton("Закрыть")
        b.clicked.connect(self.hide)
        row.addWidget(b)
        outer.addLayout(row)
        self.load()

    def _check(self, form, text, key):
        cb = QCheckBox(text)
        cb.toggled.connect(lambda v, k=key: self.ctl.set(k, v, refresh=False))
        form.addRow(cb)
        self.ctrls[key] = (cb, None, "")

    def _slider(self, form, text, key, lo, hi, unit):
        s = QSlider(Qt.Orientation.Horizontal)
        s.setRange(lo, hi)
        lab = QLabel()
        lab.setMinimumWidth(56)

        def changed(v, k=key, lab=lab, unit=unit):
            lab.setText(f"{v}{unit}")
            self.ctl.set(k, v, refresh=False)

        s.valueChanged.connect(changed)
        row = QHBoxLayout()
        row.addWidget(s, 1)
        row.addWidget(lab)
        form.addRow(text, row)
        self.ctrls[key] = (s, lab, unit)

    def on_auto(self, v):
        try:
            set_autostart(v)
            self.ctl.set("autostart", v, refresh=False)
        except Exception as e:
            QMessageBox.warning(self, APP_TITLE, f"Не удалось изменить автозапуск:\n{e}")

    def load(self):
        cfg = self.ctl.cfg
        self.theme.blockSignals(True)
        self.theme.setCurrentText(cfg["theme"])
        self.theme.blockSignals(False)
        self.auto.blockSignals(True)
        self.auto.setChecked(cfg["autostart"])
        self.auto.blockSignals(False)
        self.mode.blockSignals(True)
        self.mode.setCurrentIndex(max(0, self.mode.findData(cfg["show_mode"])))
        self.mode.blockSignals(False)
        for key, (w, lab, unit) in self.ctrls.items():
            w.blockSignals(True)
            if isinstance(w, QCheckBox):
                w.setChecked(cfg[key])
            else:
                w.setValue(cfg[key])
                lab.setText(f"{cfg[key]}{unit}")
            w.blockSignals(False)


# ------------------------------------------------------------ контроллер ------
class Controller:
    def __init__(self, app):
        self.app = app
        self.cfg = load_config()
        self.overlay = Overlay(self.cfg)
        self.dialog = None

        self.save_timer = QTimer()
        self.save_timer.setSingleShot(True)
        self.save_timer.timeout.connect(lambda: save_config(self.cfg))

        self.tray = QSystemTrayIcon(make_icon(), app)
        self.tray.setToolTip(APP_TITLE)
        self.menu = QMenu()
        self.build_menu()
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(self.on_tray)
        self.tray.show()

        self.flag_timer = QTimer()
        self.flag_timer.timeout.connect(self.check_quit_flag)
        self.flag_timer.start(1000)

    def _act(self, menu, text, fn):
        a = QAction(text, menu)
        a.triggered.connect(lambda *_: fn())
        menu.addAction(a)
        return a

    def build_menu(self):
        m = self.menu
        self._act(m, "Настройки…", self.open_settings)
        tm = m.addMenu("Тема")
        grp = QActionGroup(tm)
        grp.setExclusive(True)
        self.theme_actions = {}
        for name in THEMES:
            a = QAction(name, tm)
            a.setCheckable(True)
            grp.addAction(a)
            tm.addAction(a)
            a.triggered.connect(lambda _c=False, n=name: self.set("theme", n))
            self.theme_actions[name] = a
        dm = m.addMenu("Что поставить на рабочий стол")
        self.toggles = {}
        for key, text in DECOR:
            a = QAction(text, dm)
            a.setCheckable(True)
            a.toggled.connect(lambda v, k=key: self.set(k, v))
            dm.addAction(a)
            self.toggles[key] = a
        mm = m.addMenu("Когда показывать")
        mgrp = QActionGroup(mm)
        mgrp.setExclusive(True)
        self.mode_actions = {}
        for mode, label in SHOW_MODES.items():
            a = QAction(label, mm)
            a.setCheckable(True)
            mgrp.addAction(a)
            mm.addAction(a)
            a.triggered.connect(lambda _c=False, md=mode: self.set("show_mode", md))
            self.mode_actions[mode] = a
        self._act(m, "Очистить снег", self.overlay.clear_snow)
        m.addSeparator()
        self._act(m, "Установить на ПК…", self.launch_installer)
        self._act(m, "Выход", self.quit)
        self.sync_menu()

    def sync_menu(self):
        for n, a in self.theme_actions.items():
            a.setChecked(n == self.cfg["theme"])
        for md, a in self.mode_actions.items():
            a.setChecked(md == self.cfg["show_mode"])
        for k, a in self.toggles.items():
            a.blockSignals(True)
            a.setChecked(self.cfg[k])
            a.blockSignals(False)

    def set(self, key, value, refresh=True):
        self.cfg[key] = value
        self.overlay.apply_config(self.cfg)
        self.sync_menu()
        if refresh and self.dialog:
            self.dialog.load()
        self.save_timer.start(400)

    def reset(self):
        keep_auto = self.cfg["autostart"]
        self.cfg.clear()
        self.cfg.update(DEFAULTS)
        self.cfg["autostart"] = keep_auto
        self.overlay.apply_config(self.cfg)
        self.sync_menu()
        if self.dialog:
            self.dialog.load()
        save_config(self.cfg)

    def open_settings(self):
        if self.dialog is None:
            self.dialog = SettingsDialog(self)
        self.dialog.load()
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.activateWindow()

    def on_tray(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.open_settings()

    def launch_installer(self):
        try:
            subprocess.Popen(launch_argv(current_entry(), "--install"),
                             creationflags=DETACHED, close_fds=True)
        except Exception as e:
            QMessageBox.warning(None, APP_TITLE, str(e))

    def check_quit_flag(self):
        if QUIT_FLAG.exists():
            QUIT_FLAG.unlink(missing_ok=True)
            self.quit()

    def quit(self):
        save_config(self.cfg)
        self.tray.hide()
        self.app.quit()


def main():
    args = sys.argv[1:]
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName(APP_TITLE)

    if "--install" in args:
        InstallDialog().exec()
        return
    if "--uninstall" in args:
        run_uninstaller()
        return

    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(CONFIG_DIR / "app.lock"))
    if not lock.tryLock(200):
        return                       # уже запущено
    QUIT_FLAG.unlink(missing_ok=True)

    app._lock = lock
    app._ctl = Controller(app)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
