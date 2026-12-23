"""Raw frames, cached squares, move confirmation, and the search depth setting."""
from pathlib import Path
import threading
import time
import chess
import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient
import tracking
from app import RAW_HEADER, RAW_MAGIC, Session, app
from engine_config import DEPTH_LEVELS
from engine_service import Engine
from test_chess_lens import receive_type, render, wait_for_result
from tracking import PositionTracker
from vision import Recognizer, split_cells

ROOT = Path(__file__).resolve().parents[1]
FRAME = (1000, 800)


def raw(image, region=None):
    """Pack an image the way static/screen-frames.js does; region is x, y, width, height."""
    height, width = image.shape[:2]
    x, y, w, h = region or (0, 0, width, height)
    pixels = cv2.cvtColor(image[y:y+h, x:x+w], cv2.COLOR_BGR2BGRA)
    return RAW_HEADER.pack(RAW_MAGIC, width, height, x, y, w, h, 0) + pixels.tobytes()


def around(rect, margin=16):
    x, y, size = rect
    return x-margin, y-margin, size+2*margin, size+2*margin


def picture(board, move=None, **options):
    return render(board, highlight=(move.from_square, move.to_square) if move else (), **options)[0]


def settle(session, payload, timeout=3):
    deadline = time.monotonic()+timeout
    while time.monotonic() < deadline:
        result = session.frame(payload)
        if result['status'] == 'ready':
            return result
        time.sleep(.02)
    pytest.fail(f'Never became ready: {result}')


@pytest.fixture
def session():
    value = Session()
    yield value
    value.close()


def test_moves_are_read_from_one_cropped_frame(session):
    board = chess.Board()
    settle(session, raw(picture(board)))
    for san in ('e4', 'e5', 'Nf3', 'Nc6', 'Bb5', 'a6', 'Bxc6', 'dxc6', 'O-O'):
        move = board.push_san(san)
        result = session.frame(raw(picture(board, move), around(session.rect)))
        assert result['status'] == 'ready', (san, result)
        assert result['fen'] == board.fen()
        assert result['rect'] == session.rect


def test_board_leaving_the_crop_is_found_again(session):
    board = chess.Board()
    settle(session, raw(picture(board)))
    old = session.rect
    moved = picture(board, origin=(300, 200))
    lost = session.frame(raw(moved, around(old)))
    assert lost['status'] == 'searching' and lost['rect'] is None
    # The next whole frame is searched at once instead of waiting for the scan interval.
    session.frame(raw(moved))
    assert session.rect and abs(session.rect[0]-300) <= 3 and abs(session.rect[1]-200) <= 3


def test_crop_without_a_known_board_asks_for_a_whole_frame(session):
    result = session.frame(raw(picture(chess.Board()), (100, 60, 560, 560)))
    assert result['status'] == 'searching' and result['rect'] is None


@pytest.mark.parametrize('header', [
    (1000, 800, 0, 0, 1000, 800), (1000, 800, 990, 0, 20, 2), (1000, 800, 0, 0, 0, 0), (9000, 800, 0, 0, 10, 4)])
def test_malformed_raw_frames_are_rejected(session, header):
    with pytest.raises(ValueError):
        session.frame(RAW_HEADER.pack(RAW_MAGIC, *header, 0) + bytes(160))
    with pytest.raises(ValueError):
        session.frame(RAW_MAGIC + b'short')


def test_cached_squares_match_a_fresh_reading():
    board, cached = chess.Board(), Recognizer(ROOT)
    for san in ('d4', 'Nf6', 'c4', 'e6', 'Nc3', 'Bb4'):
        move = board.push_san(san)
        cells = split_cells(picture(board, move), (120, 80, 512))
        assert cached.read(cells) == Recognizer(ROOT).read(cells)


def test_highlighted_legal_move_is_accepted_at_once():
    tracker, board = PositionTracker(), chess.Board()
    tracker.reset(chess.STARTING_FEN)
    move = board.push_san('e4')
    assert tracker.observe(board.board_fen(), 'black', (move.from_square, move.to_square), at=1)[0] == 'ready'
    # A move and its instant reply can both land between two frames.
    board.push_san('d5')
    reply = board.push_san('exd5')
    assert tracker.observe(board.board_fen(), 'black', (reply.from_square, reply.to_square), at=1.01)[0] == 'ready'
    assert tracker.board.fen() == board.fen()


def test_unconfirmed_move_must_stay_still():
    # A rook sliding to a4 passes a3, which would also be a legal move.
    tracker = PositionTracker()
    tracker.reset('4k3/8/8/8/8/8/8/R3K3 w - - 0 1')
    passing, final = tracker.board.copy(), tracker.board.copy()
    passing.push_uci('a1a3')
    move = final.push_uci('a1a4')
    before = tracker.board.fen()
    for at in (1, 1.016, 1.033, 1+tracking.SETTLE_SECONDS-.001):
        assert tracker.observe(passing.board_fen(), None, None, at)[0] == 'settling'
    assert tracker.board.fen() == before
    # Highlights naming a different destination do not confirm it either.
    assert tracker.observe(passing.board_fen(), 'black', (move.from_square, move.to_square), 1.05)[0] == 'settling'
    assert tracker.observe(final.board_fen(), 'black', (move.from_square, move.to_square), 1.07)[0] == 'ready'
    assert tracker.board.fen() == final.fen()


def test_unconfirmed_move_is_accepted_once_still():
    tracker, board = PositionTracker(), chess.Board()
    tracker.reset(chess.STARTING_FEN)
    board.push_san('e4')
    assert tracker.observe(board.board_fen(), at=1)[0] == 'settling'
    assert tracker.observe(board.board_fen(), at=1+tracking.SETTLE_SECONDS)[0] == 'ready'


def wait_state(engine, state, timeout=8):
    deadline = time.monotonic()+timeout
    while time.monotonic() < deadline:
        data = engine.snapshot()
        if data and data.get('search_state') == state and engine._active is None:
            return data
        time.sleep(.005)
    pytest.fail(f'Never reached {state}: {engine.snapshot()}')


def test_depth_limit_stops_and_raising_it_continues():
    engine = Engine()
    try:
        engine.set_depth(8)
        generation = engine.set_position(chess.Board())
        done = wait_state(engine, 'complete')
        assert done['position_id'] == generation and done['lines'][0]['depth'] == 8
        time.sleep(.1)
        assert engine.snapshot() == done  # Finished means idle.
        shallowest = []
        engine._on_update = lambda: shallowest.append(engine.snapshot()['lines'][0]['depth'])
        engine.set_depth(12)
        deadline = time.monotonic()+8
        while engine.snapshot()['lines'][0]['depth'] < 12 and time.monotonic() < deadline:
            time.sleep(.005)
        deeper = wait_state(engine, 'complete')
        assert deeper['position_id'] == generation and deeper['lines'][0]['depth'] == 12
        assert min(shallowest) == 8  # The shown move never falls back to a shallower one.
    finally:
        engine.close()


def test_lowering_depth_stops_and_keeps_the_deeper_move():
    engine = Engine()
    try:
        generation = engine.set_position(chess.Board())
        wait_for_result(engine, generation, 12)
        engine.set_depth(8)
        done = wait_state(engine, 'complete')
        assert done['position_id'] == generation and done['lines'][0]['depth'] >= 12
        engine.set_depth(None)
        wait_for_result(engine, generation, done['lines'][0]['depth']+1, timeout=10)
        assert engine.snapshot()['search_state'] == 'searching'
        board = chess.Board()
        board.push_san('e4')
        assert wait_for_result(engine, engine.set_position(board))['fen'] == board.fen()
    finally:
        engine.close()


def test_changing_depth_rapidly_ends_in_the_last_setting():
    engine = Engine()
    try:
        generation = engine.set_position(chess.Board())
        for limit in (6, None, 9, 4, 14, 7, 11, 5, 13):
            engine.set_depth(limit)
            time.sleep(.01)
        deadline = time.monotonic()+10
        while time.monotonic() < deadline:
            data = engine.snapshot()
            if data and data['lines'][0]['depth'] >= 13 and data['search_state'] == 'complete':
                break
            time.sleep(.005)
        assert data['position_id'] == generation
        assert data['lines'][0]['depth'] >= 13 and data['search_state'] == 'complete', data
    finally:
        engine.close()


def test_engine_reports_each_update():
    updated = threading.Event()
    engine = Engine(updated.set)
    try:
        engine.set_position(chess.Board())
        assert updated.wait(5)
        assert engine.snapshot()['lines']
    finally:
        engine.close()


def test_socket_applies_depth_and_ignores_unknown_levels():
    assert DEPTH_LEVELS['max'] is None
    payload = (ROOT/'tests'/'fixtures'/'after-black-knight.png').read_bytes()
    with TestClient(app) as client:
        assert all(f'value="{level}"' in client.get('/').text for level in DEPTH_LEVELS)
        with client.websocket_connect('/ws', headers={'origin': 'http://testserver'}) as ws:
            ws.send_json({'type': 'depth', 'level': 'low'})
            for bad in ('deepest', None, 5, ['low']):
                ws.send_json({'type': 'depth', 'level': bad})
            ws.send_bytes(payload)
            ws.send_bytes(payload)
            for _ in range(200):
                result = receive_type(ws, 'analysis')
                if result['search_state'] == 'complete':
                    break
            assert result['search_state'] == 'complete' and result['lines'][0]['depth'] == DEPTH_LEVELS['low']
