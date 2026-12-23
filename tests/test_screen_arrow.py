from pathlib import Path
import time
import chess
import numpy as np
import pytest
from fastapi.testclient import TestClient
import app as server
from app import Session
from screen_arrow import board_on_screen, draw_arrow, square_center, window_handle

FIXTURES = Path(__file__).resolve().parent/'fixtures'


class RecordingArrow:
    """Stands in for the real overlay so tests never draw on the desktop."""
    def __init__(self):
        self.shown, self.closed = None, False

    def show(self, *target):
        self.shown = target

    def hide(self):
        self.shown = None

    def close(self):
        self.shown, self.closed = None, True


@pytest.mark.parametrize('label,handle', [
    ('window:1902460:1', 1902460), ('screen:0:0', None), ('web-contents-media-stream://AB12', None),
    ('window:abc:1', None), ('window:12:1 ', None), ('', None), (None, None), (7, None)])
def test_only_shared_windows_have_a_handle(label, handle):
    assert window_handle(label) == handle


def test_board_maps_to_window_position():
    client, frame = (308, 120, 1084, 842), (307, 120, 1086, 843)
    assert board_on_screen([client, frame], (842, 1084), (44, 134, 640)) == (352, 254, 640, 640)
    # A frame downscaled to 1920 wide still lands on the full-size window.
    assert board_on_screen([(2560, 0, 3840, 2160)], (1080, 1920), (100, 50, 800)) == (2760, 100, 1600, 1600)


def test_title_bar_window_uses_matching_area():
    client, frame = (10, 50, 1000, 700), (10, 20, 1000, 730)
    assert board_on_screen([client, frame], (730, 1000), (0, 0, 400))[:2] == (10, 20)
    assert board_on_screen([client, frame], (700, 1000), (0, 0, 400))[:2] == (10, 50)


def test_frame_from_before_a_resize_is_not_placed():
    assert board_on_screen([(0, 0, 1920, 1032)], (842, 1084), (44, 134, 640)) is None
    assert board_on_screen([(0, 0, 0, 0)], (842, 1084), (44, 134, 640)) is None
    assert board_on_screen([], (842, 1084), (44, 134, 640)) is None


@pytest.mark.parametrize('orientation,start,end', [('white', (450, 650), (450, 450)), ('black', (350, 150), (350, 350))])
def test_arrow_joins_the_right_squares(orientation, start, end):
    assert square_center('e2', orientation, 800, 800) == start
    assert square_center('e4', orientation, 800, 800) == end
    image = draw_arrow(800, 800, 'e2', 'e4', orientation)
    ys, xs = np.where(image[:, :, 3] > 100)
    top, bottom = sorted((start[1], end[1]))
    assert abs(xs.mean()-start[0]) < 2
    assert abs(ys.min()-top) <= 9 and abs(ys.max()-bottom) <= 9
    # Everything else is fully transparent, and colors are premultiplied.
    assert not image[:, :300].any() and not image[:, 500:].any()
    assert (image[:, :, :3] <= image[:, :, 3:4]).all()


def wait_for(condition, timeout=8):
    deadline = time.monotonic()+timeout
    while time.monotonic() < deadline:
        if condition():
            return
        time.sleep(.01)
    pytest.fail('Timed out')


def test_session_shows_only_the_current_move(monkeypatch):
    monkeypatch.setattr(server, 'ScreenArrow', RecordingArrow)
    session = Session()
    try:
        payload = (FIXTURES/'after-white-pawn.png').read_bytes()
        session.frame(payload)
        assert session.frame(payload)['status'] == 'ready'
        wait_for(lambda: (session.engine.snapshot() or {}).get('lines'))
        session.sync_arrow()
        assert session.arrow.shown is None  # No source has been chosen.
        session.set_source('window:42:1', True)
        handle, size, rect, source, target, orientation = session.arrow.shown
        assert (handle, size, rect, orientation) == (42, session.dimensions, session.rect, 'white')
        assert chess.Move.from_uci(source+target) in session.tracker.board.legal_moves
        session.set_source('window:42:1', False)
        assert session.arrow.shown is None
        session.set_source('screen:0:0', True)
        assert session.arrow.shown is None
        session.set_source('window:42:1', True)
        assert session.arrow.shown
        session.pause()
        session.sync_arrow()
        assert session.arrow.shown is None
    finally:
        session.close()
    assert session.arrow.closed


def test_socket_draws_and_clears_with_the_position(monkeypatch):
    arrows = []
    monkeypatch.setattr(server, 'ScreenArrow', lambda: arrows.append(RecordingArrow()) or arrows[-1])
    payload = (FIXTURES/'after-black-knight.png').read_bytes()
    with TestClient(server.app) as client:
        with client.websocket_connect('/ws', headers={'origin': 'http://testserver'}) as ws:
            ws.send_json({'type': 'source', 'label': 'window:42:1', 'arrow': True})
            ws.send_bytes(payload)
            ws.send_bytes(payload)
            wait_for(lambda: arrows and arrows[0].shown)
            ws.send_bytes(b'not an image')
            wait_for(lambda: arrows[0].shown is None)
            ws.send_bytes(payload)
            wait_for(lambda: arrows[0].shown)
        wait_for(lambda: arrows[0].closed)
