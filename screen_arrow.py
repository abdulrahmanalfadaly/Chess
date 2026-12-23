"""Draw the suggested move over the real board in the shared window (Windows only).

The overlay is a transparent, click-through window. It never takes focus, sends no
input, and does not read or change the window underneath it.
"""
import logging
import os
import re
import threading
import cv2
import numpy as np

ARROW_BGR = (89, 199, 245)  # Same gold as #move-arrow in static/style.css.
OPACITY = .85
FOLLOW_SECONDS = .03


def window_handle(label):
    """Chrome and Edge label a shared window's track as window:<HWND>:<n>."""
    match = re.fullmatch(r"window:(\d{1,19}):\d+", label) if isinstance(label, str) else None
    return int(match.group(1)) if match else None


def board_on_screen(areas, frame_size, board):
    """Map a board found in the captured frame to (left, top, width, height) on screen.

    areas holds candidate screen rectangles for the captured window. A frame whose
    shape matches none of them is from before a resize, so it has no valid mapping.
    """
    frame_height, frame_width = frame_size
    shape = frame_width / frame_height
    usable = [area for area in areas if area[2] > 0 and area[3] > 0]
    if not usable:
        return None
    left, top, width, height = min(usable, key=lambda area: abs(area[2] / area[3] / shape - 1))
    if abs(width / height / shape - 1) > .015:
        return None
    x, y, size = board
    across, down = width / frame_width, height / frame_height
    return round(left + x*across), round(top + y*down), round(size*across), round(size*down)


def square_center(name, orientation, width, height):
    col, row = ord(name[0]) - 97, 8 - int(name[1])
    if orientation == "black":
        col, row = 7 - col, 7 - row
    return (col + .5) * width / 8, (row + .5) * height / 8


def draw_arrow(width, height, source, target, orientation):
    """Return a premultiplied BGRA image: transparent apart from the arrow."""
    start = np.array(square_center(source, orientation, width, height))
    end = np.array(square_center(target, orientation, width, height))
    cell = min(width, height) / 8
    direction = (end - start) / np.linalg.norm(end - start)
    side = np.array((-direction[1], direction[0]))
    neck = end - direction * cell * .38
    half, wing = cell * .075, cell * .21
    outline = np.array([start + side*half, neck + side*half, neck + side*wing, end,
                        neck - side*wing, neck - side*half, start - side*half])
    mask = np.zeros((height, width), np.uint8)
    # OpenCV takes fixed-point coordinates; 4 fractional bits keep edges smooth.
    cv2.fillPoly(mask, [np.round(outline * 16).astype(np.int32)], 255, cv2.LINE_AA, shift=4)
    cv2.circle(mask, tuple(int(v) for v in np.round(start * 16)), round(half * 16), 255, -1, cv2.LINE_AA, shift=4)
    alpha = mask.astype(np.float32) * OPACITY
    image = np.empty((height, width, 4), np.uint8)
    for channel, value in enumerate(ARROW_BGR):
        image[:, :, channel] = np.round(alpha * value / 255)
    image[:, :, 3] = np.round(alpha)
    return image


class ScreenArrow:
    """Keeps one arrow aligned with a window until it is hidden or closed."""

    def __init__(self):
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._target = None
        self._closed = False
        self._thread = None

    def show(self, handle, frame_size, board, source, target, orientation):
        if os.name != "nt":
            return
        with self._lock:
            if self._closed:
                return
            self._target = (handle, frame_size, board, source, target, orientation)
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, daemon=True, name="screen-arrow")
                self._thread.start()
        self._wake.set()

    def hide(self):
        with self._lock:
            if self._target is None:
                return
            self._target = None
        self._wake.set()

    def close(self):
        with self._lock:
            self._closed, self._target = True, None
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=2)

    def _run(self):
        window = None
        try:
            window = _LayeredWindow()
            while True:
                with self._lock:
                    target, closed = self._target, self._closed
                if closed:
                    break
                window.update(target)
                # Follow a moving window closely; otherwise just keep the queue drained.
                self._wake.wait(FOLLOW_SECONDS if target else .25)
                self._wake.clear()
        except Exception:
            logging.exception("The on-screen arrow stopped")
        finally:
            if window:
                window.destroy()


if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    _dwmapi = ctypes.WinDLL("dwmapi")

    class _Blend(ctypes.Structure):
        _fields_ = [("op", ctypes.c_byte), ("flags", ctypes.c_byte),
                    ("alpha", ctypes.c_ubyte), ("format", ctypes.c_byte)]

    class _BitmapInfo(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("width", wintypes.LONG), ("height", wintypes.LONG),
                    ("planes", wintypes.WORD), ("bits", wintypes.WORD), ("compression", wintypes.DWORD),
                    ("image_size", wintypes.DWORD), ("x_ppm", wintypes.LONG), ("y_ppm", wintypes.LONG),
                    ("used", wintypes.DWORD), ("important", wintypes.DWORD), ("colors", wintypes.DWORD * 3)]

    def _declare(library, name, result, *arguments):
        function = getattr(library, name)
        function.restype, function.argtypes = result, arguments

    _H, _P = wintypes.HANDLE, ctypes.c_void_p
    _declare(_user32, "SetThreadDpiAwarenessContext", _P, _P)
    _declare(_user32, "CreateWindowExW", wintypes.HWND, wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR,
             wintypes.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
             wintypes.HWND, _H, _H, _P)
    _declare(_user32, "DestroyWindow", wintypes.BOOL, wintypes.HWND)
    _declare(_user32, "ShowWindow", wintypes.BOOL, wintypes.HWND, ctypes.c_int)
    _declare(_user32, "SetWindowPos", wintypes.BOOL, wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
             ctypes.c_int, ctypes.c_int, wintypes.UINT)
    _declare(_user32, "IsWindowVisible", wintypes.BOOL, wintypes.HWND)
    _declare(_user32, "IsIconic", wintypes.BOOL, wintypes.HWND)
    _declare(_user32, "GetClientRect", wintypes.BOOL, wintypes.HWND, _P)
    _declare(_user32, "ClientToScreen", wintypes.BOOL, wintypes.HWND, _P)
    _declare(_user32, "WindowFromPoint", wintypes.HWND, wintypes.POINT)
    _declare(_user32, "GetAncestor", wintypes.HWND, wintypes.HWND, wintypes.UINT)
    _declare(_user32, "GetDC", _H, wintypes.HWND)
    _declare(_user32, "ReleaseDC", ctypes.c_int, wintypes.HWND, _H)
    _declare(_user32, "UpdateLayeredWindow", wintypes.BOOL, wintypes.HWND, _H, _P, _P, _H, _P,
             wintypes.DWORD, _P, wintypes.DWORD)
    _declare(_user32, "PeekMessageW", wintypes.BOOL, _P, wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT)
    _declare(_user32, "DispatchMessageW", _P, _P)
    _declare(_gdi32, "CreateCompatibleDC", _H, _H)
    _declare(_gdi32, "CreateDIBSection", _H, _H, _P, wintypes.UINT, _P, _H, wintypes.DWORD)
    _declare(_gdi32, "SelectObject", _H, _H, _H)
    _declare(_gdi32, "DeleteObject", wintypes.BOOL, _H)
    _declare(_gdi32, "DeleteDC", wintypes.BOOL, _H)
    _declare(_dwmapi, "DwmGetWindowAttribute", ctypes.c_long, wintypes.HWND, wintypes.DWORD, _P, wintypes.DWORD)

    def window_areas(handle):
        """Screen rectangles a browser may capture: the client area, then the visible frame."""
        areas = []
        client, corner = wintypes.RECT(), wintypes.POINT()
        if _user32.GetClientRect(handle, ctypes.byref(client)) and _user32.ClientToScreen(handle, ctypes.byref(corner)):
            areas.append((corner.x, corner.y, client.right, client.bottom))
        frame = wintypes.RECT()
        if _dwmapi.DwmGetWindowAttribute(handle, 9, ctypes.byref(frame), ctypes.sizeof(frame)) == 0:
            areas.append((frame.left, frame.top, frame.right-frame.left, frame.bottom-frame.top))
        return areas

    class _LayeredWindow:
        """All calls must stay on the thread that created the window."""

        def __init__(self):
            # Physical pixels on every monitor, whatever its display scaling.
            _user32.SetThreadDpiAwarenessContext(_P(-4))
            # LAYERED | TRANSPARENT | NOACTIVATE | TOOLWINDOW | TOPMOST, as a bare popup.
            self.handle = _user32.CreateWindowExW(0x80000 | 0x20 | 0x8000000 | 0x80 | 0x8, "Static",
                                                  "Chess Lens arrow", 0x80000000, 0, 0, 1, 1, None, None, None, None)
            if not self.handle:
                raise ctypes.WinError(ctypes.get_last_error())
            self.drawn = self.position = None
            self.visible = False

        def update(self, target):
            message = wintypes.MSG()
            while _user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):
                _user32.DispatchMessageW(ctypes.byref(message))
            place = self._place(target) if target else None
            if place is None:
                if self.visible:
                    _user32.ShowWindow(self.handle, 0)
                    self.visible = False
                return
            left, top, width, height = place
            drawing = (width, height, *target[3:])
            if drawing != self.drawn:
                self._paint(draw_arrow(*drawing), left, top)
                self.drawn, self.position = drawing, (left, top)
            if not self.visible or self.position != (left, top):
                # Topmost; NOSIZE | NOACTIVATE | SHOWWINDOW.
                _user32.SetWindowPos(self.handle, wintypes.HWND(-1), left, top, 0, 0, 0x1 | 0x10 | 0x40)
                self.position, self.visible = (left, top), True

        def _place(self, target):
            handle, frame_size, board, source, destination, orientation = target
            if not _user32.IsWindowVisible(handle) or _user32.IsIconic(handle):
                return None
            place = board_on_screen(window_areas(handle), frame_size, board)
            if place is None or min(place[2:]) < 80:
                return None
            left, top, width, height = place
            start = square_center(source, orientation, width, height)
            end = square_center(destination, orientation, width, height)
            # Hide while another window covers the move. Hit testing skips this overlay.
            for part in (0, .5, 1):
                point = wintypes.POINT(round(left + start[0] + (end[0]-start[0])*part),
                                       round(top + start[1] + (end[1]-start[1])*part))
                if _user32.GetAncestor(_user32.WindowFromPoint(point), 2) != handle:
                    return None
            return place

        def _paint(self, image, left, top):
            height, width = image.shape[:2]
            info = _BitmapInfo(size=40, width=width, height=-height, planes=1, bits=32)
            screen = _user32.GetDC(None)
            memory = _gdi32.CreateCompatibleDC(screen)
            pixels = _P()
            bitmap = _gdi32.CreateDIBSection(screen, ctypes.byref(info), 0, ctypes.byref(pixels), None, 0)
            try:
                if not bitmap:
                    raise ctypes.WinError(ctypes.get_last_error())
                ctypes.memmove(pixels, image.tobytes(), image.nbytes)
                previous = _gdi32.SelectObject(memory, bitmap)
                position, size, origin = wintypes.POINT(left, top), wintypes.SIZE(width, height), wintypes.POINT()
                blend = _Blend(0, 0, 255, 1)
                drawn = _user32.UpdateLayeredWindow(self.handle, screen, ctypes.byref(position), ctypes.byref(size),
                                                    memory, ctypes.byref(origin), 0, ctypes.byref(blend), 2)
                error = ctypes.get_last_error()
                _gdi32.SelectObject(memory, previous)
                if not drawn:
                    raise ctypes.WinError(error)
            finally:
                if bitmap:
                    _gdi32.DeleteObject(bitmap)
                _gdi32.DeleteDC(memory)
                _user32.ReleaseDC(None, screen)

        def destroy(self):
            _user32.DestroyWindow(self.handle)
