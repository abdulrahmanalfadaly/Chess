"""Play the suggested move by clicking the real board in the shared window (Windows only)."""
import os
import threading
import time
from screen_arrow import board_on_screen, square_center

MODES = ("fast", "balanced", "max")
MAX_DEPTH = 60
MAX_DELAY = 60  # Seconds.
RETRY_SECONDS = 1.5  # A played move is normally visible on the board long before this.
BLOCKED_SECONDS = .2
TRIES = 3  # After this many, say so and try less often: the game may not have started yet.
SLOW_SECONDS = 3
PROMOTION_SECONDS = .15  # The piece picker needs a moment to open.
PICKER = "qnrb"  # From the promotion square towards the middle of the board.


class AutoPlay:
    """Decides when a move is ready, and clicks it on the calling thread without waiting."""

    def __init__(self, again, click=None):
        self._again = again  # Called later when something has to be checked once more.
        self._click = click_squares if click is None else click
        self._lock = threading.Lock()
        self._timer = None
        self._closed = False
        self._fen = None
        self._line = None  # The move already tried in this position.
        self._tries = 0
        self._next = 0
        self.mode = None
        self.depth = 1
        self.delay = 0  # Seconds from this side's turn to its move.
        self.problem = None

    def configure(self, mode, depth, delay=0):
        with self._lock:
            self.mode, self.depth, self.delay = mode, depth, delay
            self._fen = self.problem = None

    def consider(self, window, frame_size, board, orientation, snapshot):
        """Play the snapshot's move if it is this side's turn and the search is deep enough."""
        if self.mode is None or not (window and board and snapshot and snapshot.get("lines")):
            return False
        with self._lock:
            fen, line = snapshot["fen"], snapshot["lines"][0]
            if self._closed or self.mode is None:
                return False
            now = time.monotonic()
            own_turn = fen.split()[1] == orientation[0]
            if fen != self._fen:
                self._fen, self._tries, self._line, self.problem = fen, 0, None, None
                self._next = now + self.delay
                if own_turn and self.delay:
                    # The engine may have nothing new to report by then.
                    self._later(self.delay + .01, self._again)
            if not own_turn:
                return False
            if line["depth"] < self.depth and snapshot.get("search_state") != "max_depth":
                return False
            if now < self._next:
                return False
            # The first try may only be slow to appear, so a second try never changes the move.
            line = self._line or line
            self.problem = self._click(window, frame_size, board, orientation, (line["from"], line["to"]))
            if self.problem:
                self._later(BLOCKED_SECONDS, self._again)
                return False
            self.problem = "stuck" if self._tries >= TRIES else None
            self._tries += 1
            self._line = line
            wait = SLOW_SECONDS if self._tries >= TRIES else RETRY_SECONDS
            self._next = now + wait
            if len(line["uci"]) == 5:
                row = PICKER.index(line["uci"][4])
                square = line["to"][0] + str(8-row if orientation == "white" else 1+row)
                self._later(PROMOTION_SECONDS, lambda: self._promote(window, frame_size, board, orientation, square))
            else:
                self._later(wait, self._again)
            return True

    def _promote(self, window, frame_size, board, orientation, square):
        with self._lock:
            if self._closed or self.mode is None:
                return
            self._click(window, frame_size, board, orientation, (square,))
            self._later(RETRY_SECONDS, self._again)

    def _later(self, seconds, action):
        if self._timer:
            self._timer.cancel()
        self._timer = threading.Timer(seconds, action)
        self._timer.daemon = True
        self._timer.start()

    def close(self):
        with self._lock:
            self._closed = True
            if self._timer:
                self._timer.cancel()


if os.name == "nt":
    import ctypes
    from ctypes import wintypes
    from screen_arrow import _P, _declare, _user32, window_areas

    class _Mouse(ctypes.Structure):
        _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG), ("data", wintypes.DWORD),
                    ("flags", wintypes.DWORD), ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]

    class _Input(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("mouse", _Mouse)]

    _declare(_user32, "SendInput", wintypes.UINT, wintypes.UINT, _P, ctypes.c_int)
    _declare(_user32, "GetCursorPos", wintypes.BOOL, _P)
    _declare(_user32, "GetAsyncKeyState", ctypes.c_short, ctypes.c_int)
    _declare(_user32, "GetSystemMetrics", ctypes.c_int, ctypes.c_int)
    _MOVE = 0x1 | 0x8000 | 0x4000  # MOVE | ABSOLUTE | VIRTUALDESK

    def click_squares(handle, frame_size, board, orientation, squares):
        """Click squares in order, then put the pointer back. Return why not, or None.

        All events are handed to Windows in one call, so there is no delay between
        them and the user's own mouse movement cannot land in the middle.
        """
        previous = _user32.SetThreadDpiAwarenessContext(_P(-4))  # Physical pixels.
        try:
            if not _user32.IsWindowVisible(handle) or _user32.IsIconic(handle):
                return "covered"
            place = board_on_screen(window_areas(handle), frame_size, board)
            if place is None:
                return "covered"
            left, top, width, height = place
            points = []
            for square in squares:
                x, y = square_center(square, orientation, width, height)
                point = wintypes.POINT(round(left+x), round(top+y))
                if _user32.GetAncestor(_user32.WindowFromPoint(point), 2) != handle:
                    return "covered"
                points.append(point)
            if _user32.GetAsyncKeyState(1) < 0 or _user32.GetAsyncKeyState(2) < 0:
                return "mouse"  # The user is pressing a button; do not interfere.
            start = wintypes.POINT()
            returning = _user32.GetCursorPos(ctypes.byref(start))
            # The two buttons may be swapped in the Windows settings.
            down, up = (0x8, 0x10) if _user32.GetSystemMetrics(23) else (0x2, 0x4)
            events = [(point, flag) for point in points for flag in (down, up)]
            if returning:
                events.append((start, 0))
            x0, y0, across, height = (_user32.GetSystemMetrics(index) for index in (76, 77, 78, 79))
            inputs = (_Input*len(events))()
            for item, (point, flag) in zip(inputs, events):
                item.mouse.x = ((point.x-x0)*65536 + across-1)//across
                item.mouse.y = ((point.y-y0)*65536 + height-1)//height
                item.mouse.flags = _MOVE | flag
            if _user32.SendInput(len(inputs), inputs, ctypes.sizeof(_Input)) != len(inputs):
                return "blocked"
            return None
        finally:
            _user32.SetThreadDpiAwarenessContext(previous)
else:
    def click_squares(*_):
        return "blocked"
