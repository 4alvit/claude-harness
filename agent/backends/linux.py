"""Linux X11 backend for the Harness Device Agent.

Standard-library only. The backend uses ctypes against libX11 (and optionally
libXtst/libXext) so it has no Python package dependency. Background input is
best effort: ``XSendEvent`` synthetic events are accepted by many toolkits and
ignored by others. Wayland compositors do not expose global desktop control to
ordinary clients; run the agent in an X11/XWayland session.

``set_value`` is not supported through raw X11 and returns a bounded error.
UI observation returns an X11 child-window geometry tree, not full AT-SPI
accessibility semantics. The module imports on every platform; platform checks
happen when a backend operation opens the display.
"""
from __future__ import annotations

import ctypes
import ctypes.util
import math
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import threading
import time
import zlib

from .. import protocol
from .base import Backend, BackendError, BackendUnavailable

MAX_IMAGE_PIXELS = 40_000_000

# X11 constants used by this module.
ZPIXMAP = 2
ALL_PLANES = 0xFFFFFFFF
INPUT_OUTPUT = 1
COPY_FROM_PARENT = 0
CW_BACK_PIXEL = 1 << 1
CW_OVERRIDE_REDIRECT = 1 << 9
SHAPE_INPUT = 2
SHAPE_SET = 0
UNSORTED = 0

BUTTON_PRESS = 4
BUTTON_RELEASE = 5
MOTION_NOTIFY = 6
KEY_PRESS = 2
KEY_RELEASE = 3
BUTTON_PRESS_MASK = 1 << 2
BUTTON_RELEASE_MASK = 1 << 3
POINTER_MOTION_MASK = 1 << 6
KEY_PRESS_MASK = 1 << 0
KEY_RELEASE_MASK = 1 << 1
SHIFT_MASK = 1 << 0
LOCK_MASK = 1 << 1
CONTROL_MASK = 1 << 2
MOD1_MASK = 1 << 3
MOD4_MASK = 1 << 6
BUTTON1_MASK = 1 << 8


# ---------------------------------------------------------------------------
# Pure helpers (unit-tested on any platform)
# ---------------------------------------------------------------------------

def png_chunk(kind, data):
    if len(kind) != 4:
        raise ValueError("PNG chunk type must be four bytes")
    return (struct.pack(">I", len(data)) + kind + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))


def encode_png_rgb(width, height, rows):
    """Encode RGB rows (bytes of length width*3) into a bounded PNG."""
    if type(width) is not int or type(height) is not int or width < 1 or height < 1:
        raise ValueError("PNG dimensions must be positive integers")
    if width * height > MAX_IMAGE_PIXELS:
        raise ValueError("Image dimensions exceed the safe pixel limit")
    if len(rows) != height:
        raise ValueError("PNG row count does not match height")
    expected = width * 3
    scanlines = []
    for row in rows:
        if not isinstance(row, (bytes, bytearray)) or len(row) != expected:
            raise ValueError("PNG row has an invalid length")
        scanlines.append(b"\x00" + bytes(row))
    compressed = zlib.compress(b"".join(scanlines), 6)
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", header)
            + png_chunk(b"IDAT", compressed) + png_chunk(b"IEND", b""))


def extract_channel(pixel, mask):
    """Scale a masked X11 channel value into 0..255."""
    if not mask:
        return 0
    shift = (mask & -mask).bit_length() - 1
    maximum = mask >> shift
    if maximum <= 0:
        return 0
    return ((pixel & mask) >> shift) * 255 // maximum


def raw_to_png(width, height, raw_rows, *, bits_per_pixel, red_mask, green_mask,
               blue_mask, byte_order=0):
    """Convert raw X11 pixel bytes to a PNG using best-effort masks."""
    if bits_per_pixel == 32 and byte_order == 0 and red_mask == 0xFF0000 and green_mask == 0xFF00 and blue_mask == 0xFF:
        rows = []
        for row in raw_rows:
            rgb = bytearray(width * 3)
            rgb[0::3] = row[2::4]
            rgb[1::3] = row[1::4]
            rgb[2::3] = row[0::4]
            rows.append(bytes(rgb))
        return encode_png_rgb(width, height, rows)
    if bits_per_pixel == 24 and byte_order == 0 and red_mask == 0xFF0000 and green_mask == 0xFF00 and blue_mask == 0xFF:
        rows = []
        for row in raw_rows:
            rgb = bytearray(width * 3)
            rgb[0::3] = row[2::3]
            rgb[1::3] = row[1::3]
            rgb[2::3] = row[0::3]
            rows.append(bytes(rgb))
        return encode_png_rgb(width, height, rows)
    bytes_per_pixel = max(1, bits_per_pixel // 8)
    rows = []
    for row in raw_rows:
        rgb = bytearray(width * 3)
        for x in range(width):
            offset = x * bytes_per_pixel
            pixel = int.from_bytes(row[offset:offset + bytes_per_pixel], "big" if byte_order else "little")
            rgb[x * 3] = extract_channel(pixel, red_mask)
            rgb[x * 3 + 1] = extract_channel(pixel, green_mask)
            rgb[x * 3 + 2] = extract_channel(pixel, blue_mask)
        rows.append(bytes(rgb))
    return encode_png_rgb(width, height, rows)


def window_local_to_global(window, x, y):
    """Convert window-local logical pixels to global screen pixels."""
    if not isinstance(window, dict):
        raise ValueError("window record is required")
    return int(window["x"]) + int(x), int(window["y"]) + int(y)


def scroll_steps(delta, maximum=20):
    if not isinstance(delta, int) or delta == 0:
        return 0
    return min(maximum, max(1, int(math.ceil(abs(delta) / 120.0))))


KEY_SYMBOLS = {
    "return": "Return", "enter": "Return", "tab": "Tab", "escape": "Escape",
    "esc": "Escape", "space": "space", "backspace": "BackSpace", "back": "BackSpace",
    "delete": "Delete", "del": "Delete", "insert": "Insert", "left": "Left",
    "up": "Up", "right": "Right", "down": "Down", "home": "Home", "end": "End",
    "pageup": "Prior", "prior": "Prior", "pagedown": "Next", "next": "Next",
    "plus": "plus", "minus": "minus", "comma": "comma", "period": "period",
    "slash": "slash", "semicolon": "semicolon", "apostrophe": "apostrophe",
    "backtick": "grave", "grave": "grave", "bracketleft": "bracketleft",
    "bracketright": "bracketright", "backslash": "backslash",
}
MODIFIER_KEYSYMS = {
    "ctrl": "Control_L", "control": "Control_L", "alt": "Alt_L", "option": "Alt_L",
    "shift": "Shift_L", "super": "Super_L", "meta": "Super_L", "win": "Super_L",
    "cmd": "Super_L", "command": "Super_L",
}
MODIFIER_MASKS = {"ctrl": CONTROL_MASK, "alt": MOD1_MASK, "shift": SHIFT_MASK,
                  "super": MOD4_MASK}
SHIFTED_CHARS = set("~!@#$%^&*()_+{}|:\"<>?")


def parse_key_combo(keys):
    """Parse a bounded key combo such as 'ctrl+shift+t' or 'Return'."""
    if not isinstance(keys, str) or not keys or len(keys) > 128:
        raise ValueError("keys must be a nonempty bounded string")
    parts = [part.strip() for part in keys.split("+") if part.strip()]
    if not parts:
        raise ValueError("keys is empty")
    token = parts[-1]
    modifiers = []
    for raw in parts[:-1]:
        lowered = raw.lower()
        if lowered not in MODIFIER_KEYSYMS:
            raise ValueError("Unsupported modifier: " + raw)
        canonical = {"control": "ctrl", "option": "alt", "meta": "super",
                     "win": "super", "cmd": "super", "command": "super"}.get(lowered, lowered)
        if canonical not in modifiers:
            modifiers.append(canonical)
    shifted = False
    symbol = None
    if len(token) == 1:
        char = token
        if char.isupper():
            shifted = True
            symbol = char.lower()
        elif char in SHIFTED_CHARS:
            shifted = True
            symbol = char
        elif char.isalnum() or char in " -.,/;'[]\\=`":
            symbol = char
        else:
            raise ValueError("Unsupported key token: " + token)
    else:
        lowered = token.lower()
        if lowered in KEY_SYMBOLS:
            symbol = KEY_SYMBOLS[lowered]
        elif lowered.startswith("f") and lowered[1:].isdigit() and 1 <= int(lowered[1:]) <= 12:
            symbol = "F" + str(int(lowered[1:]))
        else:
            raise ValueError("Unsupported key token: " + token)
    if shifted and "shift" not in modifiers:
        modifiers.append("shift")
    return {"modifiers": modifiers, "symbol": symbol,
            "shifted": shifted or "shift" in modifiers}


# ---------------------------------------------------------------------------
# ctypes X11 structures
# ---------------------------------------------------------------------------

class XWindowAttributes(ctypes.Structure):
    _fields_ = [
        ("x", ctypes.c_int), ("y", ctypes.c_int),
        ("width", ctypes.c_int), ("height", ctypes.c_int),
        ("border_width", ctypes.c_int), ("depth", ctypes.c_int),
        ("visual", ctypes.c_void_p), ("root", ctypes.c_ulong),
        ("c_class", ctypes.c_int), ("bit_gravity", ctypes.c_int),
        ("win_gravity", ctypes.c_int), ("backing_store", ctypes.c_int),
        ("backing_planes", ctypes.c_ulong), ("backing_pixel", ctypes.c_ulong),
        ("save_under", ctypes.c_int), ("colormap", ctypes.c_ulong),
        ("map_installed", ctypes.c_int), ("map_state", ctypes.c_int),
        ("all_event_masks", ctypes.c_long), ("your_event_mask", ctypes.c_long),
        ("do_not_propagate_mask", ctypes.c_long), ("override_redirect", ctypes.c_int),
        ("screen", ctypes.c_void_p),
    ]


class XImage(ctypes.Structure):
    _fields_ = [
        ("width", ctypes.c_int), ("height", ctypes.c_int),
        ("xoffset", ctypes.c_int), ("format", ctypes.c_int),
        ("data", ctypes.c_void_p), ("byte_order", ctypes.c_int),
        ("bitmap_unit", ctypes.c_int), ("bitmap_bit_order", ctypes.c_int),
        ("bitmap_pad", ctypes.c_int), ("depth", ctypes.c_int),
        ("bytes_per_line", ctypes.c_int), ("bits_per_pixel", ctypes.c_int),
        ("red_mask", ctypes.c_ulong), ("green_mask", ctypes.c_ulong),
        ("blue_mask", ctypes.c_ulong), ("obdata", ctypes.c_void_p),
        ("_funcs", ctypes.c_void_p * 6),
    ]


class XSetWindowAttributes(ctypes.Structure):
    _fields_ = [
        ("background_pixmap", ctypes.c_ulong), ("background_pixel", ctypes.c_ulong),
        ("border_pixmap", ctypes.c_ulong), ("border_pixel", ctypes.c_ulong),
        ("bit_gravity", ctypes.c_int), ("win_gravity", ctypes.c_int),
        ("backing_store", ctypes.c_int), ("backing_planes", ctypes.c_ulong),
        ("backing_pixel", ctypes.c_ulong), ("save_under", ctypes.c_int),
        ("event_mask", ctypes.c_long), ("do_not_propagate_mask", ctypes.c_long),
        ("override_redirect", ctypes.c_int), ("colormap", ctypes.c_ulong),
        ("cursor", ctypes.c_ulong),
    ]


class XPoint(ctypes.Structure):
    _fields_ = [("x", ctypes.c_short), ("y", ctypes.c_short)]


class _XButtonEvent(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int), ("serial", ctypes.c_ulong),
        ("send_event", ctypes.c_int), ("display", ctypes.c_void_p),
        ("window", ctypes.c_ulong), ("root", ctypes.c_ulong),
        ("subwindow", ctypes.c_ulong), ("time", ctypes.c_ulong),
        ("x", ctypes.c_int), ("y", ctypes.c_int),
        ("x_root", ctypes.c_int), ("y_root", ctypes.c_int),
        ("state", ctypes.c_uint), ("button", ctypes.c_uint),
        ("same_screen", ctypes.c_int),
    ]


class _XKeyEvent(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int), ("serial", ctypes.c_ulong),
        ("send_event", ctypes.c_int), ("display", ctypes.c_void_p),
        ("window", ctypes.c_ulong), ("root", ctypes.c_ulong),
        ("subwindow", ctypes.c_ulong), ("time", ctypes.c_ulong),
        ("x", ctypes.c_int), ("y", ctypes.c_int),
        ("x_root", ctypes.c_int), ("y_root", ctypes.c_int),
        ("state", ctypes.c_uint), ("keycode", ctypes.c_uint),
        ("same_screen", ctypes.c_int),
    ]


EVENT_BUFFER_SIZE = 256


class LinuxBackend(Backend):
    """Harness Device Agent backend for Linux X11/XWayland sessions."""

    name = "linux"
    platform = "linux"

    def __init__(self):
        self._lock = threading.RLock()
        self._lib = None
        self._xext = None
        self._xtst = None
        self._display = None
        self._root = None
        self._screen_width = 0
        self._screen_height = 0
        self._overlay_window = None
        self._overlay_visible = False
        self._overlay_x = 0
        self._overlay_y = 0
        self._has_shape = False
        self._closed = False

    # -- library loading -------------------------------------------------
    def _load_library(self, name, fallback):
        path = ctypes.util.find_library(name) or fallback
        try:
            return ctypes.CDLL(path)
        except OSError:
            return None

    def _ensure_display(self):
        if self._display:
            return
        if self._closed:
            raise BackendUnavailable("Linux backend is closed")
        if sys.platform != "linux":
            raise BackendUnavailable(
                "The Linux X11 backend is available only on Linux; on this platform use its own backend")
        if os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland" and not os.environ.get("DISPLAY"):
            raise BackendUnavailable(
                "Wayland does not permit global desktop control; run the agent in an X11/XWayland session with DISPLAY set")
        lib = self._load_library("X11", "libX11.so.6")
        if lib is None:
            raise BackendUnavailable("libX11.so.6 is not available; install the X11 client libraries")
        self._configure(lib)
        display = lib.XOpenDisplay(None)
        if not display:
            raise BackendUnavailable("Cannot open the X display; set DISPLAY to the active X11/XWayland session")
        self._lib = lib
        self._display = display
        self._root = lib.XDefaultRootWindow(display)
        screen = lib.XDefaultScreen(display)
        self._screen_width = int(lib.XDisplayWidth(display, screen))
        self._screen_height = int(lib.XDisplayHeight(display, screen))
        self._xext = self._load_library("Xext", "libXext.so.6")
        self._xtst = self._load_library("Xtst", "libXtst.so.6")
        if self._xext is not None:
            self._configure_xext(self._xext)
            event_base = ctypes.c_int(0)
            error_base = ctypes.c_int(0)
            try:
                if self._xext.XShapeQueryExtension(display, ctypes.byref(event_base), ctypes.byref(error_base)):
                    self._has_shape = True
            except AttributeError:
                self._has_shape = False
        if self._xtst is not None:
            self._configure_xtst(self._xtst)

    @staticmethod
    def _configure(lib):
        lib.XOpenDisplay.argtypes = [ctypes.c_char_p]
        lib.XOpenDisplay.restype = ctypes.c_void_p
        lib.XCloseDisplay.argtypes = [ctypes.c_void_p]
        lib.XCloseDisplay.restype = ctypes.c_int
        lib.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        lib.XDefaultRootWindow.restype = ctypes.c_ulong
        lib.XDefaultScreen.argtypes = [ctypes.c_void_p]
        lib.XDefaultScreen.restype = ctypes.c_int
        lib.XDisplayWidth.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.XDisplayWidth.restype = ctypes.c_int
        lib.XDisplayHeight.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.XDisplayHeight.restype = ctypes.c_int
        lib.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
        lib.XInternAtom.restype = ctypes.c_ulong
        lib.XGetWindowProperty.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_long,
            ctypes.c_long, ctypes.c_int, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_void_p)]
        lib.XGetWindowProperty.restype = ctypes.c_int
        lib.XFree.argtypes = [ctypes.c_void_p]
        lib.XFree.restype = ctypes.c_int
        lib.XQueryTree.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.POINTER(ctypes.c_ulong)),
            ctypes.POINTER(ctypes.c_uint)]
        lib.XQueryTree.restype = ctypes.c_int
        lib.XGetWindowAttributes.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(XWindowAttributes)]
        lib.XGetWindowAttributes.restype = ctypes.c_int
        lib.XTranslateCoordinates.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_int, ctypes.c_int,
            ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_ulong)]
        lib.XTranslateCoordinates.restype = ctypes.c_int
        lib.XFetchName.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.POINTER(ctypes.c_char))]
        lib.XFetchName.restype = ctypes.c_int
        lib.XGetImage.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int, ctypes.c_uint,
            ctypes.c_uint, ctypes.c_ulong, ctypes.c_int]
        lib.XGetImage.restype = ctypes.POINTER(XImage)
        lib.XSendEvent.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_long, ctypes.c_void_p]
        lib.XSendEvent.restype = ctypes.c_int
        lib.XStringToKeysym.argtypes = [ctypes.c_char_p]
        lib.XStringToKeysym.restype = ctypes.c_ulong
        lib.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        lib.XKeysymToKeycode.restype = ctypes.c_uint
        lib.XFlush.argtypes = [ctypes.c_void_p]
        lib.XFlush.restype = ctypes.c_int
        lib.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.XSync.restype = ctypes.c_int
        lib.XRaiseWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        lib.XRaiseWindow.restype = ctypes.c_int
        lib.XSetInputFocus.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
        lib.XSetInputFocus.restype = ctypes.c_int
        lib.XCreateWindow.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int, ctypes.c_uint,
            ctypes.c_uint, ctypes.c_uint, ctypes.c_int, ctypes.c_uint, ctypes.c_void_p,
            ctypes.c_ulong, ctypes.POINTER(XSetWindowAttributes)]
        lib.XCreateWindow.restype = ctypes.c_ulong
        lib.XDestroyWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        lib.XDestroyWindow.restype = ctypes.c_int
        lib.XMapRaised.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        lib.XMapRaised.restype = ctypes.c_int
        lib.XUnmapWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        lib.XUnmapWindow.restype = ctypes.c_int
        lib.XMoveWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int]
        lib.XMoveWindow.restype = ctypes.c_int
        lib.XCreateGC.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_void_p]
        lib.XCreateGC.restype = ctypes.c_void_p
        lib.XFreeGC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        lib.XFreeGC.restype = ctypes.c_int
        lib.XSetForeground.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong]
        lib.XSetForeground.restype = ctypes.c_int
        lib.XFillPolygon.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p, ctypes.POINTER(XPoint),
            ctypes.c_int, ctypes.c_int, ctypes.c_int]
        lib.XFillPolygon.restype = ctypes.c_int
        try:
            lib.XDestroyImage.argtypes = [ctypes.POINTER(XImage)]
            lib.XDestroyImage.restype = ctypes.c_int
        except AttributeError:
            pass

    @staticmethod
    def _configure_xext(lib):
        lib.XShapeQueryExtension.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int)]
        lib.XShapeQueryExtension.restype = ctypes.c_int
        lib.XShapeCombineRectangles.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int]
        lib.XShapeCombineRectangles.restype = None

    @staticmethod
    def _configure_xtst(lib):
        lib.XTestFakeMotionEvent.argtypes = [
            ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_ulong]
        lib.XTestFakeMotionEvent.restype = ctypes.c_int
        lib.XTestFakeButtonEvent.argtypes = [
            ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
        lib.XTestFakeButtonEvent.restype = ctypes.c_int

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            if self._display and self._lib is not None:
                try:
                    if self._overlay_window:
                        self._lib.XDestroyWindow(self._display, self._overlay_window)
                        self._overlay_window = None
                    if getattr(self, "_overlay_gc", None):
                        self._lib.XFreeGC(self._display, self._overlay_gc)
                        self._overlay_gc = None
                    self._lib.XCloseDisplay(self._display)
                except Exception:
                    pass
            self._display = None
            self._lib = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False

    # -- property / geometry helpers --------------------------------------
    def _atom(self, name):
        return self._lib.XInternAtom(self._display, name.encode("ascii"), 0)

    def _property(self, window, name, limit_units=4096):
        atom = self._atom(name)
        actual_type = ctypes.c_ulong(0)
        actual_format = ctypes.c_int(0)
        nitems = ctypes.c_ulong(0)
        bytes_after = ctypes.c_ulong(0)
        prop = ctypes.c_void_p()
        status = self._lib.XGetWindowProperty(
            self._display, window, atom, 0, limit_units, 0, 0,
            ctypes.byref(actual_type), ctypes.byref(actual_format),
            ctypes.byref(nitems), ctypes.byref(bytes_after), ctypes.byref(prop))
        if status != 0 or not prop.value:
            return None
        try:
            if actual_format.value == 32:
                count = min(int(nitems.value), limit_units)
                raw = ctypes.string_at(prop.value, count * ctypes.sizeof(ctypes.c_long))
                values = list(struct.unpack("@" + "l" * count, raw)) if count else []
                return values, int(actual_type.value), 32, int(bytes_after.value)
            if actual_format.value == 8:
                count = min(int(nitems.value), limit_units)
                raw = ctypes.string_at(prop.value, count)
                return raw, int(actual_type.value), 8, int(bytes_after.value)
            return None
        finally:
            self._lib.XFree(prop.value)

    def _string_property(self, window, name):
        value = self._property(window, name, 4096)
        if not value or value[2] != 8:
            return None
        raw = value[0]
        if b"\x00" in raw:
            raw = raw.split(b"\x00", 1)[0]
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("latin-1", "replace")
        return text[:2048]

    def _window_title(self, window):
        title = self._string_property(window, "_NET_WM_NAME")
        if title:
            return title
        name_ptr = ctypes.POINTER(ctypes.c_char)()
        try:
            if self._lib.XFetchName(self._display, window, ctypes.byref(name_ptr)) and name_ptr:
                raw = ctypes.string_at(name_ptr)
                return raw.decode("latin-1", "replace")[:2048]
        finally:
            if name_ptr:
                self._lib.XFree(ctypes.cast(name_ptr, ctypes.c_void_p))
        return ""

    def _wm_class(self, window):
        value = self._property(window, "WM_CLASS", 512)
        if not value or value[2] != 8:
            return None
        parts = [part for part in value[0].split(b"\x00") if part]
        if not parts:
            return None
        try:
            text = parts[-1].decode("utf-8")
        except UnicodeDecodeError:
            text = parts[-1].decode("latin-1", "replace")
        return text[:128]

    def _process_name(self, pid):
        if not isinstance(pid, int) or pid <= 0:
            return None
        try:
            raw = Path("/proc/%d/comm" % pid).read_text(encoding="utf-8", errors="replace").strip()
            return raw[:128] or None
        except OSError:
            return None

    def _window_pid(self, window):
        value = self._property(window, "_NET_WM_PID", 64)
        if value and value[2] == 32 and value[0]:
            candidate = int(value[0][0])
            if 0 < candidate <= 2_147_483_647:
                return candidate
        return None

    def _window_geometry(self, window):
        attrs = XWindowAttributes()
        if not self._lib.XGetWindowAttributes(self._display, window, ctypes.byref(attrs)):
            return None
        root_x = ctypes.c_int(0)
        root_y = ctypes.c_int(0)
        child = ctypes.c_ulong(0)
        if not self._lib.XTranslateCoordinates(
                self._display, window, self._root, 0, 0,
                ctypes.byref(root_x), ctypes.byref(root_y), ctypes.byref(child)):
            return None
        return {
            "window_id": int(window),
            "x": int(root_x.value),
            "y": int(root_y.value),
            "width": int(attrs.width),
            "height": int(attrs.height),
            "map_state": int(attrs.map_state),
            "override_redirect": bool(attrs.override_redirect),
            "depth": int(attrs.depth),
        }

    def _window_info(self, window, *, require_viewable=True):
        geometry = self._window_geometry(window)
        if geometry is None:
            return None
        if require_viewable and (geometry["map_state"] != 2 or geometry["width"] <= 1 or geometry["height"] <= 1):
            return None
        pid = self._window_pid(window)
        app = self._wm_class(window) or self._process_name(pid) or ""
        title = self._window_title(window)
        if require_viewable and not title and not app:
            return None
        return {
            "window_id": geometry["window_id"],
            "app": app,
            "pid": pid,
            "title": title,
            "x": geometry["x"],
            "y": geometry["y"],
            "width": geometry["width"],
            "height": geometry["height"],
            "on_screen": geometry["map_state"] == 2,
        }

    def _child_windows(self, window):
        root_return = ctypes.c_ulong(0)
        parent_return = ctypes.c_ulong(0)
        children = ctypes.POINTER(ctypes.c_ulong)()
        count = ctypes.c_uint(0)
        if not self._lib.XQueryTree(self._display, window, ctypes.byref(root_return),
                                    ctypes.byref(parent_return), ctypes.byref(children),
                                    ctypes.byref(count)):
            return []
        try:
            return [int(children[index]) for index in range(count.value)]
        finally:
            if children:
                self._lib.XFree(children)

    def _client_list(self):
        value = self._property(self._root, "_NET_CLIENT_LIST", 4096)
        if value and value[2] == 32 and value[0]:
            ordered = []
            for candidate in value[0]:
                if candidate > 0 and candidate not in ordered:
                    ordered.append(candidate)
            if ordered:
                return ordered
        return [child for child in self._child_windows(self._root)]

    def _all_windows(self):
        rows = []
        for window in self._client_list():
            info = self._window_info(window)
            if info is not None:
                rows.append(info)
        return rows

    def _resolve_window(self, window_id=None, app=None):
        if window_id is not None:
            info = self._window_info(int(window_id), require_viewable=False)
            if info is None:
                raise BackendError("Target window is not available: window_id=%s" % window_id)
            return info
        if app is None:
            raise BackendError("window_id or app is required")
        windows = self._all_windows()
        matches = [row for row in windows
                   if row["app"].lower() == app.lower() or row["title"].lower() == app.lower()]
        if not matches:
            raise BackendError("No visible window matches app %r" % app)
        if len(matches) > 1:
            active = self._active_window()
            preferred = [row for row in matches if row["window_id"] == active]
            if preferred:
                return preferred[0]
        return matches[0]

    def _active_window(self):
        value = self._property(self._root, "_NET_ACTIVE_WINDOW", 64)
        if value and value[2] == 32 and value[0]:
            return int(value[0][0])
        return 0

    def _window_at(self, x, y, window=None, depth=0):
        """Find the topmost viewable window containing global point (x, y)."""
        if window is None:
            window = self._root
        if depth > 24:
            return None
        geometry = self._window_geometry(window)
        if geometry is None:
            return None
        if window != self._root:
            if geometry["map_state"] != 2:
                return None
            if not (geometry["x"] <= x < geometry["x"] + geometry["width"]
                    and geometry["y"] <= y < geometry["y"] + geometry["height"]):
                return None
        children = self._child_windows(window)
        for child in reversed(children):
            match = self._window_at(x, y, child, depth + 1)
            if match is not None:
                return match
        if window == self._root:
            return None
        return window

    def _global_point(self, arguments):
        if "window_id" in arguments or "app" in arguments:
            window = self._resolve_window(arguments.get("window_id"), arguments.get("app"))
            gx, gy = window_local_to_global(window, arguments["x"], arguments["y"])
            return gx, gy, window, "window_pixels"
        return int(arguments["x"]), int(arguments["y"]), None, "screen_pixels"

    # -- XSendEvent helpers ----------------------------------------------
    def _send_button_event(self, event_type, window, event_mask, *, local_x, local_y,
                           root_x, root_y, state=0, button=0, root=None):
        if root is None:
            root = self._root
        buffer = (ctypes.c_byte * EVENT_BUFFER_SIZE)()
        event = _XButtonEvent.from_buffer(buffer)
        event.type = event_type
        event.display = self._display
        event.window = window
        event.root = root
        event.subwindow = 0
        event.time = 0
        event.x = int(local_x)
        event.y = int(local_y)
        event.x_root = int(root_x)
        event.y_root = int(root_y)
        event.state = int(state)
        event.button = int(button)
        event.same_screen = 1
        return bool(self._lib.XSendEvent(
            self._display, window, 1, int(event_mask), ctypes.cast(buffer, ctypes.c_void_p)))

    def _send_key_event(self, event_type, window, *, keycode, state=0, root=None):
        if root is None:
            root = self._root
        buffer = (ctypes.c_byte * EVENT_BUFFER_SIZE)()
        event = _XKeyEvent.from_buffer(buffer)
        event.type = event_type
        event.display = self._display
        event.window = window
        event.root = root
        event.subwindow = 0
        event.time = 0
        event.x = 0
        event.y = 0
        event.x_root = 0
        event.y_root = 0
        event.state = int(state)
        event.keycode = int(keycode)
        event.same_screen = 1
        return bool(self._lib.XSendEvent(
            self._display, window, 1, KEY_PRESS_MASK if event_type == KEY_PRESS else KEY_RELEASE_MASK,
            ctypes.cast(buffer, ctypes.c_void_p)))

    def _keysym_to_keycode(self, symbol):
        keysym = self._lib.XStringToKeysym(symbol.encode("ascii"))
        if not keysym:
            raise BackendError("Unknown X11 key symbol: %s" % symbol)
        keycode = int(self._lib.XKeysymToKeycode(self._display, keysym))
        if not keycode:
            raise BackendError("X11 key symbol has no keycode in the current layout: %s" % symbol)
        return keycode

    # -- overlay cursor ---------------------------------------------------
    def _ensure_overlay(self):
        if self._overlay_window:
            return True
        if not self._has_shape or self._xext is None:
            return False
        attributes = XSetWindowAttributes()
        attributes.background_pixel = 0x181818
        mask = CW_BACK_PIXEL | CW_OVERRIDE_REDIRECT
        window = self._lib.XCreateWindow(
            self._display, self._root, self._overlay_x, self._overlay_y, 26, 26, 0,
            COPY_FROM_PARENT, INPUT_OUTPUT, None, mask, ctypes.byref(attributes))
        if not window:
            return False
        gc = self._lib.XCreateGC(self._display, window, 0, None)
        if not gc:
            self._lib.XDestroyWindow(self._display, window)
            return False
        points = (XPoint * 7)(
            XPoint(3, 2), XPoint(3, 22), XPoint(8, 17), XPoint(12, 24),
            XPoint(16, 22), XPoint(12, 15), XPoint(20, 15))
        self._lib.XSetForeground(self._display, gc, 0xFFE840)
        self._lib.XFillPolygon(self._display, window, gc, points, 7, 0, 0)
        # Make the overlay input-transparent so it never blocks user clicks.
        self._xext.XShapeCombineRectangles(
            self._display, window, SHAPE_INPUT, 0, 0, None, 0, SHAPE_SET, UNSORTED)
        self._overlay_gc = gc
        self._overlay_window = window
        return True

    def _show_overlay(self, x, y):
        self._overlay_x = int(x)
        self._overlay_y = int(y)
        if self._ensure_overlay():
            self._lib.XMoveWindow(self._display, self._overlay_window, self._overlay_x - 3, self._overlay_y - 3)
            self._lib.XMapRaised(self._display, self._overlay_window)
            self._overlay_visible = True
        self._lib.XFlush(self._display)

    def _hide_overlay(self):
        if self._overlay_window:
            self._lib.XUnmapWindow(self._display, self._overlay_window)
            self._lib.XFlush(self._display)
        self._overlay_visible = False

    # -- observation -----------------------------------------------------
    def info(self):
        with self._lock:
            self._ensure_display()
            session_type = os.environ.get("XDG_SESSION_TYPE", "x11") or "x11"
            return {
                "platform": "linux",
                "backend": "linux",
                "session_type": session_type,
                "display": {"width": self._screen_width, "height": self._screen_height, "scale": 1},
                "permissions": {
                    "x11_display": True,
                    "atspi": False,
                    "overlay": bool(self._has_shape and self._xext is not None),
                    "xtest": self._xtst is not None,
                },
                "capabilities": {
                    "background_input": "best_effort",
                    "virtual_cursor": bool(self._has_shape and self._xext is not None),
                    "ui_tree": True,
                    "ui_tree_quality": "window_geometry_only",
                    "screenshot": True,
                    "foreground_activation": True,
                },
                "limitations": [
                    "XSendEvent synthetic input is ignored by some toolkits; verify every action with a fresh observation.",
                    "Wayland has no global control path; use an X11/XWayland session.",
                    "set_value is unavailable over raw X11; use type or coordinate input.",
                    "ui_tree reports X11 child-window geometry only, not AT-SPI accessibility semantics.",
                ],
                "virtual_cursor": bool(self._overlay_visible),
            }

    def list_apps(self):
        with self._lock:
            self._ensure_display()
            active_window = self._active_window()
            grouped = {}
            for row in self._all_windows():
                key = (row["app"], row["pid"])
                entry = grouped.get(key)
                if entry is None:
                    entry = {"name": row["app"] or "unknown", "pid": row["pid"],
                             "active": row["window_id"] == active_window,
                             "main_window_title": row["title"]}
                    grouped[key] = entry
                elif row["window_id"] == active_window:
                    entry["active"] = True
                    entry["main_window_title"] = row["title"]
            apps = [entry for entry in grouped.values()]
            apps.sort(key=lambda item: (item["name"].lower(), item["pid"] or 0))
            return {"apps": apps}

    def list_windows(self, app=None, pid=None):
        with self._lock:
            self._ensure_display()
            rows = self._all_windows()
            if app is not None:
                rows = [row for row in rows if row["app"].lower() == app.lower() or row["title"].lower() == app.lower()]
            if pid is not None:
                rows = [row for row in rows if row["pid"] == int(pid)]
            return {"windows": rows}

    def ui_tree(self, window_id=None, app=None, max_nodes=300, max_depth=8):
        with self._lock:
            self._ensure_display()
            if window_id is None and app is None:
                active = self._active_window()
                if active:
                    window_id = active
                else:
                    matches = [row for row in self._all_windows() if row["app"].lower() == app.lower()] if app else []
                    if not matches:
                        raise BackendError("No window is available for ui_tree")
                    window = matches[0]
                    window_id = window["window_id"]
            window = self._resolve_window(window_id, app)
            root_id = int(window["window_id"])
            nodes = []
            truncated = False

            def walk(current, ref, parent_ref, depth, index_label):
                nonlocal truncated
                if len(nodes) >= max_nodes:
                    truncated = True
                    return
                geometry = self._window_geometry(current)
                if geometry is None:
                    return
                bounds = {"x": geometry["x"], "y": geometry["y"],
                          "width": geometry["width"], "height": geometry["height"]}
                title = self._window_title(current)[:500] if current != root_id else (window["title"] or "")[:500]
                nodes.append({
                    "ref": ref, "parent_ref": parent_ref, "role": "X11Window",
                    "title": title, "value": None, "enabled": True, "focused": False,
                    "selected": False, "bounds": bounds, "actions": [],
                })
                if depth >= max_depth:
                    return
                for child_index, child in enumerate(self._child_windows(current)):
                    if len(nodes) >= max_nodes:
                        truncated = True
                        return
                    walk(child, ref + "/" + str(child_index), ref, depth + 1, child_index)

            walk(root_id, "w%d" % root_id, None, 0, 0)
            return {
                "window_id": root_id,
                "app": window["app"],
                "pid": window["pid"],
                "title": window["title"],
                "untrusted_content": True,
                "truncated": truncated,
                "limited": True,
                "nodes": nodes,
            }

    def screenshot(self, window_id=None, app=None):
        with self._lock:
            self._ensure_display()
            if window_id is not None or app is not None:
                window = self._resolve_window(window_id, app)
                target = int(window["window_id"])
                width = int(window["width"])
                height = int(window["height"])
                coordinate_space = "window_pixels"
                reported_window = target
            else:
                target = self._root
                width = self._screen_width
                height = self._screen_height
                coordinate_space = "screen_pixels"
                reported_window = None
            if width < 1 or height < 1:
                raise BackendError("Target has unusable dimensions")
            if width * height > MAX_IMAGE_PIXELS:
                raise BackendError("Target image exceeds the safe pixel limit")
            image_ptr = self._lib.XGetImage(
                self._display, target, 0, 0, width, height, ALL_PLANES, ZPIXMAP)
            if not image_ptr:
                raise BackendError("XGetImage could not capture the target window")
            try:
                image = image_ptr.contents
                if image.width != width or image.height != height:
                    raise BackendError("XGetImage returned unexpected dimensions")
                bytes_per_line = int(image.bytes_per_line)
                bits_per_pixel = int(image.bits_per_pixel)
                bytes_per_pixel = max(1, bits_per_pixel // 8)
                raw_rows = []
                for y in range(height):
                    offset = y * bytes_per_line
                    raw_rows.append(ctypes.string_at(image.data + offset, width * bytes_per_pixel))
                try:
                    png = raw_to_png(
                        width, height, raw_rows, bits_per_pixel=bits_per_pixel,
                        red_mask=int(image.red_mask), green_mask=int(image.green_mask),
                        blue_mask=int(image.blue_mask), byte_order=int(image.byte_order))
                except ValueError as exc:
                    raise BackendError(str(exc)) from None
            finally:
                try:
                    self._lib.XDestroyImage(image_ptr)
                except Exception:
                    pass
            if len(png) > protocol.MAX_SCREENSHOT_BYTES:
                raise BackendError("Screenshot exceeds the wire size limit")
            import base64
            return {
                "png_base64": base64.b64encode(png).decode("ascii"),
                "width": width, "height": height, "window_id": reported_window,
                "coordinate_space": coordinate_space, "untrusted_content": True,
            }

    # -- control ----------------------------------------------------------
    def click(self, **arguments):
        with self._lock:
            self._ensure_display()
            if "ref" in arguments:
                raise BackendError(
                    "X11 geometry refs are not actionable; use ui_tree/coordinates or AT-SPI")
            gx, gy, window, coordinate_space = self._global_point(arguments)
            if window is not None:
                target = int(window["window_id"])
                local_x = int(arguments["x"])
                local_y = int(arguments["y"])
            else:
                target = self._window_at(gx, gy)
                if target is None:
                    raise BackendError("No window at the requested coordinates")
                child_geometry = self._window_geometry(target)
                if child_geometry is None:
                    raise BackendError("Target window geometry is unavailable")
                local_x = gx - child_geometry["x"]
                local_y = gy - child_geometry["y"]
            button_name = arguments.get("button", "left")
            button = {"left": 1, "right": 3, "middle": 2}.get(button_name)
            if button is None:
                raise BackendError("Unsupported mouse button")
            count = int(arguments.get("count", 1))
            activate = arguments.get("activate") is True
            if activate:
                self._lib.XRaiseWindow(self._display, target)
                self._lib.XSetInputFocus(self._display, target, 1, 0)
                self._lib.XFlush(self._display)
            self._show_overlay(gx, gy)
            method = "xsend_event"
            if activate and self._xtst is not None:
                self._xtst.XTestFakeMotionEvent(self._display, -1, gx, gy, 0)
                for _ in range(count):
                    self._xtst.XTestFakeButtonEvent(self._display, button, 1, 0)
                    self._xtst.XTestFakeButtonEvent(self._display, button, 0, 0)
                self._lib.XFlush(self._display)
                method = "xtest"
            else:
                mask = BUTTON_PRESS_MASK | BUTTON_RELEASE_MASK
                for _ in range(count):
                    if not self._send_button_event(
                            BUTTON_PRESS, target, BUTTON_PRESS_MASK, local_x=local_x,
                            local_y=local_y, root_x=gx, root_y=gy, state=0, button=button):
                        raise BackendError("XSendEvent failed before dispatching the click")
                    self._send_button_event(
                        BUTTON_RELEASE, target, BUTTON_RELEASE_MASK, local_x=local_x,
                        local_y=local_y, root_x=gx, root_y=gy, state=0, button=button)
                self._lib.XFlush(self._display)
            return {
                "method": method, "window_id": target, "button": button_name,
                "count": count, "coordinate_space": coordinate_space,
                "dispatch_state": "dispatched",
            }

    def move(self, **arguments):
        with self._lock:
            self._ensure_display()
            gx, gy, _window, _space = self._global_point(arguments)
            self._show_overlay(gx, gy)
            return {"cursor": {"x": gx, "y": gy, "visible": bool(self._overlay_visible)}}

    def type_text(self, **arguments):
        with self._lock:
            self._ensure_display()
            text = arguments["text"]
            if "window_id" in arguments or "app" in arguments:
                window = self._resolve_window(arguments.get("window_id"), arguments.get("app"))
                target = int(window["window_id"])
            else:
                target = self._active_window() or self._window_at(
                    self._screen_width // 2, self._screen_height // 2)
                if not target:
                    raise BackendError("No target window for text input")
            shift_code = self._keysym_to_keycode("Shift_L")
            typed = 0
            for char in text:
                if char == "\n":
                    symbol = "Return"
                    shifted = False
                elif char == "\t":
                    symbol = "Tab"
                    shifted = False
                elif char == "\r":
                    continue
                else:
                    shifted = char.isupper() or char in SHIFTED_CHARS
                    symbol = char.lower() if char.isupper() else char
                    if not symbol.isascii() or not symbol.isprintable():
                        raise BackendError("Text input supports printable ASCII characters on X11")
                try:
                    keycode = self._keysym_to_keycode(symbol)
                except BackendError:
                    if symbol == " ":
                        keycode = self._keysym_to_keycode("space")
                    else:
                        raise
                state = SHIFT_MASK if shifted else 0
                if shifted:
                    self._send_key_event(KEY_PRESS, target, keycode=shift_code, state=0)
                if not self._send_key_event(KEY_PRESS, target, keycode=keycode, state=state):
                    raise BackendError("XSendEvent failed before dispatching text input")
                self._send_key_event(KEY_RELEASE, target, keycode=keycode, state=state)
                if shifted:
                    self._send_key_event(KEY_RELEASE, target, keycode=shift_code, state=0)
                typed += 1
            self._lib.XFlush(self._display)
            if not typed:
                return {"method": "xsend_event_keys", "characters": 0, "dispatch_state": "dispatched"}
            return {"method": "xsend_event_keys", "characters": typed, "dispatch_state": "dispatched"}

    def key(self, **arguments):
        with self._lock:
            self._ensure_display()
            try:
                parsed = parse_key_combo(arguments["keys"])
            except ValueError as exc:
                raise BackendError(str(exc)) from None
            if "window_id" in arguments or "app" in arguments:
                window = self._resolve_window(arguments.get("window_id"), arguments.get("app"))
                target = int(window["window_id"])
            else:
                target = self._active_window() or self._window_at(
                    self._screen_width // 2, self._screen_height // 2)
                if not target:
                    raise BackendError("No target window for key input")
            main_code = self._keysym_to_keycode(parsed["symbol"])
            modifier_codes = []
            state = 0
            for modifier in parsed["modifiers"]:
                keysym = MODIFIER_KEYSYMS[modifier]
                modifier_codes.append(self._keysym_to_keycode(keysym))
                state |= MODIFIER_MASKS[modifier]
            for code in modifier_codes:
                self._send_key_event(KEY_PRESS, target, keycode=code, state=0)
            if not self._send_key_event(KEY_PRESS, target, keycode=main_code, state=state):
                raise BackendError("XSendEvent failed before dispatching the key")
            self._send_key_event(KEY_RELEASE, target, keycode=main_code, state=state)
            for code in reversed(modifier_codes):
                self._send_key_event(KEY_RELEASE, target, keycode=code, state=0)
            self._lib.XFlush(self._display)
            return {"method": "xsend_event_keys", "keys": arguments["keys"], "dispatch_state": "dispatched"}

    def scroll(self, **arguments):
        with self._lock:
            self._ensure_display()
            gx, gy, window, coordinate_space = self._global_point(arguments)
            if window is not None:
                target = int(window["window_id"])
                local_x = int(arguments["x"])
                local_y = int(arguments["y"])
            else:
                target = self._window_at(gx, gy)
                if target is None:
                    raise BackendError("No window at the requested coordinates")
                geometry = self._window_geometry(target)
                if geometry is None:
                    raise BackendError("Target window geometry is unavailable")
                local_x = gx - geometry["x"]
                local_y = gy - geometry["y"]
            self._show_overlay(gx, gy)
            dy = int(arguments.get("delta_y", 0))
            dx = int(arguments.get("delta_x", 0))
            total = 0

            def send_button(button, repeat):
                nonlocal total
                for _ in range(repeat):
                    if not self._send_button_event(
                            BUTTON_PRESS, target, BUTTON_PRESS_MASK, local_x=local_x,
                            local_y=local_y, root_x=gx, root_y=gy, state=0, button=button):
                        raise BackendError("XSendEvent failed before dispatching scroll")
                    self._send_button_event(
                        BUTTON_RELEASE, target, BUTTON_RELEASE_MASK, local_x=local_x,
                        local_y=local_y, root_x=gx, root_y=gy, state=0, button=button)
                    total += 1

            if dy:
                send_button(4 if dy > 0 else 5, scroll_steps(dy))
            if dx:
                send_button(7 if dx > 0 else 6, scroll_steps(dx))
            self._lib.XFlush(self._display)
            return {"method": "xsend_event_wheel", "steps": total, "dispatch_state": "dispatched"}

    def drag(self, **arguments):
        with self._lock:
            self._ensure_display()
            from_point = arguments["from"]
            to_point = arguments["to"]
            from_args = dict(arguments)
            from_args["x"], from_args["y"] = from_point
            to_args = dict(arguments)
            to_args["x"], to_args["y"] = to_point
            fx, fy, window, coordinate_space = self._global_point(from_args)
            tx, ty, _to_window, _space = self._global_point(to_args)
            if window is not None:
                target = int(window["window_id"])
                local_from_x = int(from_point[0])
                local_from_y = int(from_point[1])
            else:
                target = self._window_at(fx, fy)
                if target is None:
                    raise BackendError("No window at the drag start coordinates")
                geometry = self._window_geometry(target)
                if geometry is None:
                    raise BackendError("Target window geometry is unavailable")
                local_from_x = fx - geometry["x"]
                local_from_y = fy - geometry["y"]
            duration = int(arguments.get("duration_ms", 300))
            steps = max(4, min(30, int(duration / 20)))
            self._show_overlay(fx, fy)
            if not self._send_button_event(
                    BUTTON_PRESS, target, BUTTON_PRESS_MASK, local_x=local_from_x,
                    local_y=local_from_y, root_x=fx, root_y=fy, state=0, button=1):
                raise BackendError("XSendEvent failed before dispatching drag")
            geometry = self._window_geometry(target)
            base_x = geometry["x"] if geometry else 0
            base_y = geometry["y"] if geometry else 0
            mask = BUTTON_PRESS_MASK | BUTTON_RELEASE_MASK | POINTER_MOTION_MASK
            for step in range(1, steps + 1):
                qx = int(fx + (tx - fx) * step / steps)
                qy = int(fy + (ty - fy) * step / steps)
                self._send_button_event(
                    MOTION_NOTIFY, target, POINTER_MOTION_MASK, local_x=qx - base_x,
                    local_y=qy - base_y, root_x=qx, root_y=qy, state=BUTTON1_MASK, button=0)
                time.sleep(max(0.005, duration / steps / 1000.0))
            self._show_overlay(tx, ty)
            self._send_button_event(
                BUTTON_RELEASE, target, BUTTON_RELEASE_MASK, local_x=tx - base_x,
                local_y=ty - base_y, root_x=tx, root_y=ty, state=BUTTON1_MASK, button=1)
            self._lib.XFlush(self._display)
            return {"method": "xsend_event_drag", "steps": steps, "coordinate_space": coordinate_space,
                    "dispatch_state": "dispatched"}

    def set_value(self, **arguments):
        with self._lock:
            self._ensure_display()
            raise BackendError(
                "X11 has no accessible value setter; use type or an AT-SPI integration")

    def launch_app(self, **arguments):
        target = arguments["target"]
        executable = None
        if os.path.sep in target:
            candidate = Path(target).expanduser()
            if candidate.is_file() and os.access(str(candidate), os.X_OK):
                executable = str(candidate)
        else:
            executable = shutil.which(target)
        try:
            if executable:
                process = subprocess.Popen(
                    [executable], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)
                return {"method": "popen", "pid": int(process.pid), "dispatch_state": "dispatched"}
            gtk_launch = shutil.which("gtk-launch")
            if gtk_launch and "/" not in target and not target.startswith("."):
                subprocess.Popen(
                    [gtk_launch, target], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)
                return {"method": "gtk-launch", "dispatch_state": "dispatched"}
        except OSError as exc:
            raise BackendError("Could not launch the requested application") from exc
        raise BackendError("Application target was not found or is not executable")

    def open_url(self, **arguments):
        url = arguments["url"]
        app = arguments.get("app")
        try:
            if app:
                executable = shutil.which(app)
                if not executable:
                    raise BackendError("Requested application is not available")
                process = subprocess.Popen(
                    [executable, url], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)
                return {"method": "application", "pid": int(process.pid), "dispatch_state": "dispatched"}
            opener = shutil.which("xdg-open")
            if not opener:
                raise BackendError("xdg-open is required to open URLs")
            process = subprocess.Popen(
                [opener, url], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)
            return {"method": "xdg-open", "pid": int(process.pid), "dispatch_state": "dispatched"}
        except OSError as exc:
            raise BackendError("Could not open the requested URL") from exc

    def cursor(self, **arguments):
        with self._lock:
            self._ensure_display()
            visible = bool(arguments["visible"])
            if visible:
                self._show_overlay(self._overlay_x, self._overlay_y)
            else:
                self._hide_overlay()
            return {"cursor": {"visible": bool(self._overlay_visible)}}
