import ctypes
import glob
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse

from ctypes import wintypes
from PIL import ImageGrab
from pywinauto import Application
import win32clipboard

# ---------------------------------------------------------------------------
# Dynamic coordinates. Pixel values below are expressed in a 1920x1080 base
# frame and scaled to the actual screen at runtime. Primary buttons are located
# via UIA (resolution independent); pixels are only a fallback.
# The floating icon is anchored to the right edge, load-more to the bottom.
# ---------------------------------------------------------------------------
u = ctypes.windll.user32
ctypes.windll.shcore.SetProcessDpiAwareness(2)  # work in physical pixels

BASE_W, BASE_H = 1920, 1080
SW, SH = u.GetSystemMetrics(0), u.GetSystemMetrics(1)


def scale_xy(x, y):
    return int(x * SW / BASE_W), int(y * SH / BASE_H)


FOCUS_CLICK = scale_xy(1300, 42)
SPLIT_BUTTON = scale_xy(470, 22)
HUMAN_CHECKBOX = scale_xy(735, 428)
HUMAN_CONTINUE = scale_xy(880, 489)
MOUSE_PARK = scale_xy(1400, 1045)
# SellerSprite floating icon is fixed to the right edge of the viewport.
FLOATING_REGION = (max(0, SW - 200), int(SH * 0.45), SW - 20, int(SH * 0.92))
# "Load more" sits near the bottom of the plugin panel.
LOAD_MORE_REGION = (
    int(SW * 1130 / BASE_W), SH - 130,
    int(SW * 1270 / BASE_W), SH - 55,
)

# ---------------------------------------------------------------------------
# 浏览器配置：同时支持 Edge 和 Chrome。
# 默认自动检测：优先找正在运行且开着 Amazon 页面的浏览器。
# 可用 SELLERSPRITE_BROWSER=edge|chrome 强制指定。
# ---------------------------------------------------------------------------
BROWSERS = {
    "edge": {
        "process": "msedge.exe",
        "exe_paths": [
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        ],
        "prefs_rel": ("Microsoft", "Edge", "User Data", "Default", "Preferences"),
        "profile": "edge-profile",
    },
    "chrome": {
        "process": "chrome.exe",
        "exe_paths": [
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            os.path.join(os.environ.get("LOCALAPPDATA", ""), "Google", "Chrome", "Application", "chrome.exe"),
        ],
        "prefs_rel": ("Google", "Chrome", "User Data", "Default", "Preferences"),
        "profile": "chrome-profile",
    },
}


def process_pids(name):
    """PIDs of a given executable. Chromium windows must be filtered by PID:
    Electron apps (WorkBuddy, Feishu...) share the Chrome_WidgetWin class name."""
    out = set()
    snap = ctypes.windll.kernel32.CreateToolhelp32Snapshot(0x00000002, 0)
    if snap == -1:
        return out

    class P(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_void_p),
            ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_char * 260),
        ]

    p = P()
    p.dwSize = ctypes.sizeof(P)
    if ctypes.windll.kernel32.Process32First(snap, ctypes.byref(p)):
        while True:
            if p.szExeFile.lower() == name.lower().encode():
                out.add(p.th32ProcessID)
            if not ctypes.windll.kernel32.Process32Next(snap, ctypes.byref(p)):
                break
    ctypes.windll.kernel32.CloseHandle(snap)
    return out


def windows_for_pids(pids):
    cb_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    found = []

    def cb(h, l):
        if u.IsWindowVisible(h):
            n = u.GetWindowTextLengthW(h)
            if n:
                buf = ctypes.create_unicode_buffer(n + 1)
                u.GetWindowTextW(h, buf, n + 1)
                pid = wintypes.DWORD()
                u.GetWindowThreadProcessId(h, ctypes.byref(pid))
                if pid.value in pids:
                    r = wintypes.RECT()
                    u.GetWindowRect(h, ctypes.byref(r))
                    area = (r.right - r.left) * (r.bottom - r.top)
                    if area > 400000:
                        found.append((h, buf.value, area))
        return True

    u.EnumWindows(cb_type(cb), 0)
    return found


def detect_browser():
    explicit = os.environ.get("SELLERSPRITE_BROWSER", "").strip().lower()
    if explicit in BROWSERS:
        return explicit

    running = {k: process_pids(v["process"]) for k, v in BROWSERS.items()}
    # Prefer a browser that already has an Amazon window.
    for name, pids in running.items():
        if pids and any("Amazon" in t for h, t, a in windows_for_pids(pids)):
            return name
    # Otherwise whichever browser is running.
    for name, pids in running.items():
        if pids:
            return name
    # Neither running: use the installed one, Edge first.
    for name in ("edge", "chrome"):
        if any(os.path.exists(p) for p in BROWSERS[name]["exe_paths"]):
            return name
    return "edge"


BROWSER = detect_browser()
CFG = BROWSERS[BROWSER]


def browser_download_dir():
    """Read the real download directory from browser Preferences.
    Never assume ~/Downloads - many users set a custom D: path."""
    try:
        prefs = os.path.join(os.environ["LOCALAPPDATA"], *CFG["prefs_rel"])
        with open(prefs, encoding="utf-8") as f:
            d = json.load(f).get("download", {}).get("default_directory")
        if d and os.path.isdir(d):
            return d
    except Exception:
        pass
    return os.path.join(os.path.expanduser("~"), "Downloads")


DOWNLOADS = browser_download_dir()
LOG = os.path.join(DOWNLOADS, "sellersprite_batch_log.txt")
PROFILE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), CFG["profile"])

print(
    "[init] browser=%s download_dir=%s screen=%dx%d (base %dx%d)"
    % (BROWSER, DOWNLOADS, SW, SH, BASE_W, BASE_H),
    flush=True,
)


def list_browser_windows():
    return windows_for_pids(process_pids(CFG["process"]))


def find_browser_hwnd():
    env = os.environ.get("SELLERSPRITE_EDGE_HWND")
    if env and env.isdigit():
        return int(env)
    found = list_browser_windows()
    if not found:
        raise RuntimeError(
            "%s window not found; open the browser first or set SELLERSPRITE_EDGE_HWND"
            % CFG["process"]
        )
    for h, t, a in found:
        if "Amazon" in t:
            return h
    return max(found, key=lambda x: x[2])[0]


def launch_dedicated_window():
    exe = next((p for p in CFG["exe_paths"] if os.path.exists(p)), None)
    if not exe:
        raise RuntimeError("%s executable not found" % CFG["process"])
    before = {h for h, t, a in list_browser_windows()}
    subprocess.Popen([
        exe,
        "--user-data-dir=" + PROFILE_DIR,
        "--no-first-run",
        "--no-default-browser-check",
        "--new-window",
        "https://www.amazon.com",
    ])
    end = time.time() + 20
    while time.time() < end:
        time.sleep(1)
        for h, t, a in list_browser_windows():
            if h not in before and "Amazon" in t:
                return h
    raise RuntimeError(
        "dedicated window not found; open %s once and sign in to Amazon" % CFG["process"]
    )


# 默认复用现有浏览器窗口（通常已登录亚马逊和卖家精灵）。
# 设为 1 则启动独立配置文件窗口，首次需在里面登录并装插件。
if os.environ.get("SELLERSPRITE_USE_DEDICATED", "0") == "1":
    HWND = launch_dedicated_window()
else:
    HWND = find_browser_hwnd()

# 像素坐标基于最大化的 1920x1080 窗口。
u.ShowWindow(HWND, 3)  # SW_MAXIMIZE
time.sleep(1)

app = Application(backend="uia").connect(handle=HWND)
w = app.window(handle=HWND)


def log(msg):
    line = time.strftime("%H:%M:%S") + " " + msg
    print(line, flush=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def activate():
    """Force the browser to foreground AND keep it maximized.
    AttachThreadInput bypasses Windows' foreground-lock when this script runs
    from a background process. Maximizing is essential: a restored/shrunken
    window clips the SellerSprite panel so its buttons are not in the UIA tree."""
    fg = u.GetForegroundWindow()
    cur_tid = ctypes.windll.kernel32.GetCurrentThreadId()
    fg_tid = u.GetWindowThreadProcessId(fg, None)
    attached = False
    if fg_tid and fg_tid != cur_tid:
        attached = bool(u.AttachThreadInput(cur_tid, fg_tid, True))
    try:
        # SW_MAXIMIZE (3), never SW_RESTORE (9) - restoring hid plugin controls.
        if not u.IsZoomed(HWND):
            u.ShowWindow(HWND, 3)
        u.SetForegroundWindow(HWND)
        u.BringWindowToTop(HWND)
    finally:
        if attached:
            u.AttachThreadInput(cur_tid, fg_tid, False)
    time.sleep(0.35)
    if u.GetForegroundWindow() != HWND:
        u.SetCursorPos(*FOCUS_CLICK)
        time.sleep(0.08)
        u.mouse_event(0x0002, 0, 0, 0, 0)
        time.sleep(0.06)
        u.mouse_event(0x0004, 0, 0, 0, 0)
        time.sleep(0.35)


def title():
    b = ctypes.create_unicode_buffer(512)
    u.GetWindowTextW(HWND, b, 512)
    return b.value


def hotkey(mod, key):
    u.keybd_event(mod, 0, 0, 0)
    u.keybd_event(key, 0, 0, 0)
    time.sleep(0.04)
    u.keybd_event(key, 0, 2, 0)
    u.keybd_event(mod, 0, 2, 0)
    time.sleep(0.3)


def ctrl_tab():
    hotkey(0x11, 0x09)


def new_tab():
    activate()
    hotkey(0x11, 0x54)
    time.sleep(0.5)


def set_clipboard(text):
    for _ in range(5):
        try:
            win32clipboard.OpenClipboard()
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardText(text)
            win32clipboard.CloseClipboard()
            return True
        except Exception:
            time.sleep(0.2)
    return False


def click_xy(x, y):
    # Only grab foreground right before a click, not during polling.
    if u.GetForegroundWindow() != HWND or u.IsIconic(HWND):
        activate()
    u.SetCursorPos(x, y)
    time.sleep(0.08)
    u.mouse_event(0x0002, 0, 0, 0, 0)
    time.sleep(0.06)
    u.mouse_event(0x0004, 0, 0, 0, 0)


def find_tab(expected):
    if expected.lower() in title().lower():
        return True
    for _ in range(30):
        activate()
        ctrl_tab()
        if expected.lower() in title().lower():
            return True
    return False


def recover(expected):
    activate()
    click_xy(*SPLIT_BUTTON)
    time.sleep(0.8)
    return find_tab(expected)


def find_count_ctrl():
    for x in w.descendants():
        if re.search(r"加载数据\s*\d+\s*条", x.window_text()):
            return x
    return None


def get_count():
    # Re-resolve every time: the plugin replaces the count node while loading.
    ctrl = find_count_ctrl()
    if ctrl is None:
        return None
    try:
        m = re.search(r"加载数据\s*(\d+)\s*条", ctrl.window_text())
        return int(m.group(1)) if m else None
    except Exception:
        return None


def plugin_login_required():
    """Detect SellerSprite login popup. Without login the panel never loads.
    Do NOT match generic '请先登录': Amazon shows its own banner
    '请先登录亚马逊买家账号' on every search page, which caused false BLOCKED."""
    keys = ("卖家精灵用户登录", "扫码登录", "登录卖家精灵")
    for x in w.descendants():
        try:
            t = x.window_text()
            if any(k in t for k in keys):
                return True
        except Exception:
            pass
    return False


def click_floating_icon():
    """Find the orange SellerSprite floating icon on the right edge and click
    it to (re)open the panel. Returns True if a click was issued."""
    x0, y0, x1, y1 = FLOATING_REGION
    im = ImageGrab.grab(bbox=(x0, y0, x1, y1)).convert("RGB")
    p = im.load()
    xs, ys = [], []
    for x in range(x1 - x0):
        for y in range(y1 - y0):
            r, g, b = p[x, y]
            if r > 220 and 70 < g < 170 and b < 80:
                xs.append(x)
                ys.append(y)
    if not xs:
        return False
    cx = x0 + sum(xs) // len(xs)
    cy = y0 + sum(ys) // len(ys)
    click_xy(cx, cy)
    return True


def open_plugin_if_needed():
    if get_count() is not None:
        return True
    for _ in range(3):
        if click_floating_icon():
            time.sleep(3)
            if get_count() is not None:
                return True
        time.sleep(1)
    return get_count() is not None


def solve_human_if_needed():
    for x in w.descendants():
        if "I am human" in x.window_text() or "Check the box to continue" in x.window_text():
            break
    else:
        return False
    log("  Amazon human check appeared, clicking checkbox")
    checked = False
    for x in w.descendants():
        try:
            if x.element_info.control_type == "CheckBox" and "human" in x.window_text().lower():
                x.click_input()
                checked = True
                break
        except Exception:
            pass
    if not checked:
        click_xy(*HUMAN_CHECKBOX)
    time.sleep(0.6)
    continued = False
    for x in w.descendants():
        if "Continue shopping" in x.window_text():
            try:
                x.click_input()
                continued = True
                break
            except Exception:
                pass
    if not continued:
        click_xy(*HUMAN_CONTINUE)
    time.sleep(4)
    return True


def navigate(keyword):
    url = "https://www.amazon.com/s?k=" + urllib.parse.quote_plus(keyword)
    activate()
    if not set_clipboard(url):
        log("  clipboard failed")
        return False
    hotkey(0x11, 0x4C)
    hotkey(0x11, 0x56)
    u.keybd_event(0x0D, 0, 0, 0)
    u.keybd_event(0x0D, 0, 2, 0)
    time.sleep(4)
    if solve_human_if_needed():
        time.sleep(3)
    if not find_tab(keyword):
        hotkey(0x11, 0x52)
        time.sleep(4)
        if not find_tab(keyword):
            log("  navigation failed: tab title mismatch")
            return False
    return True


def wait_count(keyword, timeout=90):
    end = time.time() + timeout
    while time.time() < end:
        c = get_count()
        if c is not None:
            return c
        if plugin_login_required():
            log("BLOCKED: SellerSprite login required. Scan QR in browser, then rerun.")
            return None
        if solve_human_if_needed():
            continue
        if open_plugin_if_needed():
            continue
        time.sleep(1)
    return None


def orange_box():
    x0, y0, x1, y1 = LOAD_MORE_REGION
    im = ImageGrab.grab(bbox=(x0, y0, x1, y1)).convert("RGB")
    p = im.load()
    xs, ys = [], []
    for x in range(x1 - x0):
        for y in range(y1 - y0):
            r, g, b = p[x, y]
            if r > 200 and 60 < g < 190 and b < 100:
                xs.append(x)
                ys.append(y)
    if not xs:
        return None
    return (min(xs), min(ys), max(xs), max(ys), len(xs))


def ensure_button(keyword):
    for _ in range(12):
        b = orange_box()
        if b and b[4] < 2000:
            return b
        time.sleep(0.5)
    recover(keyword)
    for _ in range(12):
        b = orange_box()
        if b and b[4] < 2000:
            return b
        time.sleep(0.5)
    return None


def find_load_more_uia():
    """Prefer UIA text over pixel detection: the button is a real UIA Button."""
    for x in w.descendants():
        try:
            if "加载更多" in x.window_text() and x.element_info.control_type == "Button":
                r = x.rectangle()
                if 0 <= r.top < SH:
                    return x
        except Exception:
            pass
    return None


def locate_button(keyword):
    btn = find_load_more_uia()
    if btn is not None:
        r = btn.rectangle()
        return (r.left + r.right) // 2, (r.top + r.bottom) // 2
    b = ensure_button(keyword)
    if b:
        x0, y0, _, _ = LOAD_MORE_REGION
        return x0 + (b[0] + b[2]) // 2, y0 + (b[1] + b[3]) // 2
    recover(keyword)
    time.sleep(1)
    btn = find_load_more_uia()
    if btn is not None:
        r = btn.rectangle()
        return (r.left + r.right) // 2, (r.top + r.bottom) // 2
    b = ensure_button(keyword)
    if b:
        x0, y0, _, _ = LOAD_MORE_REGION
        return x0 + (b[0] + b[2]) // 2, y0 + (b[1] + b[3]) // 2
    return None


def load_more(keyword, start_count):
    count = start_count
    stagnant = 0
    for i in range(200):
        if keyword.lower() not in title().lower() and not find_tab(keyword):
            log("  lost target tab during loading")
            break
        pos = locate_button(keyword)
        if pos is None:
            log("  load-more button gone after %d clicks" % i)
            break
        cx, cy = pos
        click_xy(cx, cy)
        u.SetCursorPos(*MOUSE_PARK)
        new = None
        end = time.time() + 25
        while time.time() < end:
            time.sleep(0.5)
            c = get_count()
            if c is not None and c > count:
                new = c
                break
        if new is not None:
            stagnant = 0
            count = new
        else:
            # Critical: a stale count must NOT end loading while the button
            # is still there. Plugin often updates the label several clicks late.
            stagnant += 1
            if stagnant >= 8:
                log("  button still present but count flat at %d, stop" % count)
                break
    return count


def is_translating():
    for x in w.descendants():
        try:
            if x.window_text() == "翻译中" and x.element_info.control_type == "Button":
                return True
        except Exception:
            pass
    return False


def find_export_button():
    found = []
    for x in w.descendants():
        try:
            if x.window_text() == "导出" and x.element_info.control_type == "Button":
                r = x.rectangle()
                if 0 <= r.top < SH:
                    found.append(x)
        except Exception:
            pass
    return min(found, key=lambda x: x.rectangle().left) if found else None


def wait_export_button(timeout=120):
    """Wait out '翻译中', and reopen the panel if scrolling collapsed it."""
    end = time.time() + timeout
    saw_translating = False
    last_reopen = 0.0
    while time.time() < end:
        btn = find_export_button()
        if btn:
            return btn
        if is_translating():
            saw_translating = True
        # After loading-all the page is scrolled to the bottom and the plugin
        # panel can collapse; its buttons then leave the UIA tree. Reopen it.
        if not saw_translating and time.time() - last_reopen > 10:
            if get_count() is None and click_floating_icon():
                log("  panel collapsed, reopened via floating icon")
                time.sleep(2)
            last_reopen = time.time()
        time.sleep(2)
    if saw_translating:
        log("BLOCKED: plugin stuck in '翻译中'. Refresh the page manually and rerun.")
    return None


def find_translate_checkbox():
    for x in w.descendants():
        if x.window_text() == "翻译商品标题及亮点" and x.element_info.control_type == "CheckBox":
            return x
    return None


def click_export():
    activate()
    # Loading-all scrolls to the bottom; go back to the top so the plugin
    # panel (and its toolbar) stays expanded and visible.
    u.keybd_event(0x24, 0, 0, 0)  # VK_HOME
    u.keybd_event(0x24, 0, 2, 0)
    time.sleep(1)
    btn = wait_export_button()
    if btn is None:
        return False
    btn.click_input()
    log("  clicked export button")
    time.sleep(1)
    cb = find_translate_checkbox()
    if cb is not None:
        try:
            if cb.get_toggle_state() == 0:
                cb.click_input()
                log("  restored translate-title option")
                time.sleep(0.8)
                btn2 = wait_export_button()
                if btn2:
                    btn2.click_input()
                    log("  clicked export button again after restoring translate")
        except Exception:
            pass
    return True


def norm_name(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


def wait_download(keyword, start_ts, timeout=480):
    target = norm_name(keyword)
    pattern = os.path.join(DOWNLOADS, "Search*.xlsx")
    end = time.time() + timeout
    last_size = -1
    stable = 0
    while time.time() < end:
        files = [
            f for f in glob.glob(pattern)
            if target in norm_name(os.path.basename(f))
            and os.path.getmtime(f) >= start_ts - 3
        ]
        if files:
            f = max(files, key=os.path.getmtime)
            size = os.path.getsize(f)
            if size == last_size and size > 0:
                stable += 1
                if stable >= 3:
                    return f, size
            else:
                stable = 0
                last_size = size
        time.sleep(1)
    return None, None


def process(keyword):
    log("START " + keyword)
    if not navigate(keyword):
        log("FAIL " + keyword + " navigate")
        return False
    c = wait_count(keyword)
    if c is None:
        log("FAIL " + keyword + " no plugin count")
        return False
    log("  initial count %d" % c)
    c = load_more(keyword, c)
    log("  final count %d" % c)
    start_ts = time.time()
    if not click_export():
        log("FAIL " + keyword + " export button missing")
        return False
    f, size = wait_download(keyword, start_ts)
    if not f:
        log("  retry export for " + keyword)
        if click_export():
            f, size = wait_download(keyword, start_ts)
    if not f:
        log("FAIL " + keyword + " download not found")
        return False
    log("OK %s | %d | %s | %d bytes" % (keyword, c, os.path.basename(f), size))
    return True


if __name__ == "__main__":
    args = sys.argv[1:]
    if args and args[0].isdigit():
        args = args[1:]
    keywords = args
    if not keywords:
        print("usage: batch_export.py [--start-index] KEYWORD [KEYWORD ...]")
        sys.exit(1)
    new_tab()
    ok = 0
    for kw in keywords:
        try:
            if process(kw):
                ok += 1
        except Exception as e:
            log("ERROR %s %s" % (kw, repr(e)))
            if plugin_login_required():
                log("BLOCKED: SellerSprite login required. Scan QR in browser, then rerun.")
                break
    log("DONE success=%d/%d" % (ok, len(keywords)))
