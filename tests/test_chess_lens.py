from pathlib import Path
import time
import cv2
import numpy as np
import chess
import pytest
from fastapi.testclient import TestClient
from app import app, Session
from vision import Recognizer, detect_board, split_cells, placement, detect_orientation, highlighted_move
from tracking import PositionTracker
from engine_service import Engine

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT/'tests'/'fixtures'
PAWN = '1r4nr/p1pk1ppp/3P4/7q/3P4/2Q2N2/PPP2PPP/R1B1K2R'
KNIGHT = '1r5r/p1pknppp/3P4/7q/3P4/2Q2N2/PPP2PPP/R1B1K2R'


def render(board, size=512, orientation='white', highlight=(), origin=(120,80), canvas=(1000,800), coordinates=True):
    image=np.full((canvas[1],canvas[0],3),(39,42,41),dtype=np.uint8)
    x,y=origin;cell=size/8
    for index in range(64):
        row,col=divmod(index,8)
        square=chess.square(col,7-row) if orientation=='white' else chess.square(7-col,row)
        x0,x1=round(x+col*cell),round(x+(col+1)*cell)
        y0,y1=round(y+row*cell),round(y+(row+1)*cell)
        color=np.array((86,150,118) if (row+col)%2 else (210,238,238))
        if square in highlight:
            color=color*.55+np.array((40,230,245))*.45
        image[y0:y1,x0:x1]=color
        piece=board.piece_at(square)
        if piece:
            name=('w' if piece.color else 'b')+piece.symbol().lower()
            rgba=cv2.imread(str(ROOT/'assets'/'pieces'/'neo'/f'{name}.png'),cv2.IMREAD_UNCHANGED)
            rgba=cv2.resize(rgba,(x1-x0,y1-y0),interpolation=cv2.INTER_AREA);a=rgba[:,:,3:4]/255
            image[y0:y1,x0:x1]=(rgba[:,:,:3]*a+color*(1-a)).astype(np.uint8)
        if coordinates:
            ink=(210,238,238) if (row+col)%2 else (86,150,118)
            if col==0:
                cv2.putText(image,str(chess.square_rank(square)+1),(x0+round(cell*.04),y0+round(cell*.26)),cv2.FONT_HERSHEY_SIMPLEX,cell/110,ink,1,cv2.LINE_AA)
            if row==7:
                cv2.putText(image,chess.square_name(square)[0],(x0+round(cell*.81),y1-3),cv2.FONT_HERSHEY_SIMPLEX,cell/110,ink,1,cv2.LINE_AA)
    payload=cv2.imencode('.jpg',image,[cv2.IMWRITE_JPEG_QUALITY,94])[1].tobytes()
    return cv2.imdecode(np.frombuffer(payload,np.uint8),cv2.IMREAD_COLOR),payload


def wait_for_result(engine, generation, minimum_depth=1, timeout=5):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        data=engine.snapshot()
        if data and data['position_id']==generation:
            assert 'error' not in data,data
            if data.get('game_over') or (data.get('lines') and data['lines'][0]['depth']>=minimum_depth):
                return data
        time.sleep(.005)
    pytest.fail('Timed out waiting for engine result')


def stable(tracker,board,turn=None,last_move=None):
    tracker.observe(board.board_fen(),turn,last_move)
    return tracker.observe(board.board_fen(),turn,last_move)


@pytest.mark.parametrize('size,orientation',[(320,'white'),(512,'white'),(603,'black'),(720,'white')])
def test_detect_read_and_orientation(size,orientation):
    board=chess.Board()
    for san in ('e4','e5','Nf3','Nc6','Bb5'):board.push_san(san)
    image,_=render(board,size,orientation,highlight=(chess.F1,chess.B5))
    started=time.perf_counter();rect=detect_board(image)
    assert rect is not None
    assert abs(rect[0]-120)<=5 and abs(rect[1]-80)<=5 and abs(rect[2]-size)<=8,rect
    cells=split_cells(image,rect);symbols,confidence,uncertain=Recognizer(ROOT).read(cells)
    assert not uncertain,(confidence,uncertain)
    assert placement(symbols,orientation)==board.board_fen()
    assert detect_orientation(image,rect,cells,symbols)==orientation
    assert highlighted_move(image,rect,symbols,orientation)[0]=='black'
    assert time.perf_counter()-started<3


@pytest.mark.parametrize('name,expected,turn',[('after-white-pawn',PAWN,'black'),('after-black-knight',KNIGHT,'white')])
@pytest.mark.parametrize('scale',[1,.65])
def test_user_screenshots_auto_turn(name,expected,turn,scale):
    image=cv2.imread(str(FIXTURES/f'{name}.png'))
    image=cv2.resize(image,None,fx=scale,fy=scale,interpolation=cv2.INTER_AREA)
    payload=cv2.imencode('.jpg',image,[cv2.IMWRITE_JPEG_QUALITY,94])[1].tobytes()
    session=Session()
    try:
        session.frame(payload);result=session.frame(payload)
        assert result['status']=='ready',result
        assert result['observed']==expected
        assert result['orientation']=='white'
        assert result['turn']==turn
        engine=wait_for_result(session.engine,result['position_id'])
        assert chess.Move.from_uci(engine['lines'][0]['uci']) in chess.Board(result['fen']).legal_moves
    finally:session.engine.close()


def test_both_screenshots_forward_and_back_without_resync():
    session=Session()
    try:
        for name,turn in [('after-white-pawn','black'),('after-black-knight','white'),('after-white-pawn','black')]:
            payload=(FIXTURES/f'{name}.png').read_bytes()
            session.frame(payload);result=session.frame(payload)
            assert result['status']=='ready',result
            assert result['turn']==turn
    finally:session.engine.close()


def test_same_window_game_beside_waiting_popup():
    session=Session()
    try:
        payload=(FIXTURES/'same-window-game.png').read_bytes()
        session.frame(payload);result=session.frame(payload)
        assert result['status']=='ready',result
        assert result['rect']==(44,134,693)
        assert result['observed']=='r1bqkbnr/ppp1pppp/2n5/3p4/3PP3/8/PPP2PPP/RNBQKBNR'
        assert result['turn']=='white'
    finally:session.engine.close()


def test_reacquires_slightly_shifted_cached_board():
    session=Session()
    payload=(FIXTURES/'after-white-pawn.png').read_bytes()
    try:
        session.frame(payload);session.frame(payload)
        x,y,size=session.rect
        session.rect=(x+8,y+8,size)
        first=session.frame(payload)
        assert first['status']=='settling',first
        assert session.rect is None
        session.frame(payload);result=session.frame(payload)
        assert result['status']=='ready',result
        assert result['observed']==PAWN
        assert result['turn']=='black'
    finally:session.engine.close()


def test_native_tab_capture_highlights_ignore_white_rook_edge():
    session=Session()
    try:
        payload=(FIXTURES/'captured-tab-knight.jpg').read_bytes()
        session.frame(payload);result=session.frame(payload)
        assert result['status']=='ready',result
        assert result['observed']==KNIGHT
        assert result['turn']=='white'
        assert result['turn_source']=='move highlights'
    finally:session.engine.close()


@pytest.mark.parametrize('scale', [1, .65])
def test_floating_board_is_ignored_in_shared_screen(scale):
    board=chess.Board(KNIGHT+' w - - 0 1')
    source,_=render(board,720,origin=(30,30),canvas=(1500,850))
    mirror,_=render(board,348,origin=(0,0),canvas=(348,348))
    source[50:406,1000:1356]=(98,78,58)  # Popup outline: #3a4e62.
    source[54:402,1004:1352]=mirror
    image=cv2.resize(source,None,fx=scale,fy=scale,interpolation=cv2.INTER_AREA)
    image=cv2.imdecode(cv2.imencode('.jpg',image,[cv2.IMWRITE_JPEG_QUALITY,94])[1],cv2.IMREAD_COLOR)
    rect=detect_board(image)
    assert rect is not None
    assert abs(rect[0]-30*scale)<5 and abs(rect[2]-720*scale)<8,rect
    # Removing the actual board must not leave analysis locked onto its own popup.
    image[:,:round(850*scale)]=40
    assert detect_board(image) is None


def test_cached_board_rejects_main_app_mirror_and_recovers():
    board=chess.Board(KNIGHT+' w - - 0 1')
    image,payload=render(board,720,origin=(30,30),canvas=(1000,850),highlight=(chess.G8,chess.E7))
    session=Session()
    try:
        session.frame(payload);first=session.frame(payload)
        assert first['status']=='ready'
        wait_for_result(session.engine,first['position_id'])
        # Switch to Chess Lens itself at the exact same board rectangle. Its grid
        # still matches the cached source, but the output outline must exclude it.
        mirror=image.copy()
        mirror[26:30,26:754]=(98,78,58)
        mirror[750:754,26:754]=(98,78,58)
        mirror[26:754,26:30]=(98,78,58)
        mirror[26:754,750:754]=(98,78,58)
        data=session.frame(cv2.imencode('.jpg',mirror,[cv2.IMWRITE_JPEG_QUALITY,94])[1].tobytes())
        assert data['status']=='searching',data
        assert 'observed' not in data
        assert session.rect is None
        assert session.engine.snapshot() is None
        session.last_scan=0
        resumed=session.frame(payload)
        assert resumed['status']=='ready',resumed
        assert resumed['fen']==first['fen']
        assert resumed['position_id']>first['position_id']
        wait_for_result(session.engine,resumed['position_id'])
    finally:session.engine.close()


def test_capture_pause_cancels_search_and_preserves_tracking():
    session=Session()
    try:
        payload=(FIXTURES/'after-black-knight.png').read_bytes()
        session.frame(payload);first=session.frame(payload)
        wait_for_result(session.engine,first['position_id'])
        tracked=session.tracker.board
        paused=session.pause()
        assert paused['status']=='paused'
        assert not session.ready
        assert session.rect is None
        assert session.engine.snapshot() is None
        assert session.tracker.board is tracked
        resumed=session.frame(payload)
        assert resumed['status']=='ready'
        assert resumed['fen']==first['fen']
        wait_for_result(session.engine,resumed['position_id'])
    finally:session.engine.close()


def test_recovers_after_many_missed_moves():
    tracker=PositionTracker();stable(tracker,chess.Board())
    board=chess.Board(PAWN+' b - - 0 1')
    assert stable(tracker,board,'black',(chess.E5,chess.D6))[0]=='ready'
    assert tracker.board.board_fen()==PAWN
    assert tracker.board.turn==chess.BLACK


def test_ambiguous_board_waits_instead_of_assuming_white():
    board=chess.Board(PAWN+' b - - 0 1');tracker=PositionTracker()
    assert stable(tracker,board)[0]=='waiting_turn'
    assert tracker.board is None


def test_losing_highlight_on_unchanged_board_keeps_known_turn():
    board=chess.Board(PAWN+' b - - 0 1');tracker=PositionTracker()
    assert stable(tracker,board,'black')[0]=='ready'
    assert tracker.observe(board.board_fen(),None)[0]=='ready'
    assert tracker.board.turn==chess.BLACK


def test_single_selected_square_is_not_a_move():
    image,_=render(chess.Board(),highlight=(chess.E2,))
    cells=split_cells(image,(120,80,512));symbols,_,_=Recognizer(ROOT).read(cells)
    assert highlighted_move(image,(120,80,512),symbols,'white')==(None,None)


def test_no_board_or_corrupt_frame_clears_analysis():
    session=Session()
    try:
        p=(FIXTURES/'after-black-knight.png').read_bytes();session.frame(p);r=session.frame(p)
        wait_for_result(session.engine,r['position_id'])
        empty=np.full((902,899,3),100,np.uint8)
        assert detect_board(empty) is None
        result=session.frame(cv2.imencode('.png',empty)[1].tobytes())
        assert result['status']=='searching'
        assert session.engine.snapshot() is None
        with pytest.raises(ValueError):session.frame(b'not an image')
    finally:session.engine.close()


def test_tracks_castling_capture_and_turns():
    board=chess.Board();tracker=PositionTracker();assert stable(tracker,board)[0]=='ready'
    for san in ('e4','e5','Nf3','Nc6','Bc4','Nf6','O-O','Nxe4'):
        board.push_san(san)
        assert stable(tracker,board)[0]=='ready'
        assert tracker.board.fen()==board.fen()


@pytest.mark.parametrize('fen,uci',[('4k3/P7/8/8/8/8/8/4K3 w - - 0 1','a7a8q'),('4k3/8/8/3pP3/8/8/8/4K3 w - d6 0 2','e5d6')])
def test_special_moves(fen,uci):
    tracker=PositionTracker();tracker.reset(fen);board=chess.Board(fen);board.push_uci(uci)
    assert stable(tracker,board)[0]=='ready'
    assert tracker.board.fen()==board.fen()


def test_two_moves_and_takeback():
    tracker=PositionTracker();board=chess.Board();stable(tracker,board)
    board.push_san('e4');board.push_san('c5');assert stable(tracker,board)[0]=='ready'
    board.pop();assert stable(tracker,board)[0]=='ready'
    assert tracker.board.fen()==board.fen()


def test_invalid_changes_without_visual_cue_not_sent_to_engine():
    tracker=PositionTracker();board=chess.Board();stable(tracker,board);board.remove_piece_at(chess.D1)
    assert stable(tracker,board)[0]=='waiting_turn'
    assert tracker.board.fen()==chess.STARTING_FEN
    with pytest.raises(ValueError):tracker.reset('8/8/8/8/8/8/8/8 w - - 0 1')


def test_midgame_rights_and_double_pawn_ep():
    board=chess.Board();board.push_san('e4');tracker=PositionTracker()
    assert stable(tracker,board,'black',(chess.E2,chess.E4))[0]=='ready'
    assert not tracker.board.castling_rights
    assert tracker.board.ep_square==chess.E3
    assert not tracker.history_known


def test_new_game_resets_history_and_turn():
    tracker=PositionTracker();board=chess.Board();stable(tracker,board)
    board.push_san('e4');stable(tracker,board)
    assert stable(tracker,chess.Board())[0]=='ready'
    assert tracker.board.fen()==chess.STARTING_FEN


def test_continuous_analysis_deepens_and_interrupts_without_stale_results():
    engine=Engine()
    try:
        board=chess.Board();generation=engine.set_position(board)
        first=wait_for_result(engine,generation)
        assert first['name']=='Stockfish 19'
        assert first['search_state']=='searching'
        deeper=wait_for_result(engine,generation,first['lines'][0]['depth']+2)
        assert deeper['sequence']>first['sequence']
        assert deeper['nodes']>first['nodes']
        assert engine.set_position(board)==generation
        board.push_san('e4');next_id=engine.set_position(board)
        assert engine.snapshot() is None
        result=wait_for_result(engine,next_id)
        assert result['fen']==board.fen()
        assert chess.Move.from_uci(result['lines'][0]['uci']) in board.legal_moves
        engine.set_position(None);assert engine.snapshot() is None
        time.sleep(.05);assert engine.snapshot() is None
        mate=chess.Board('7k/6Q1/5K2/8/8/8/8/8 b - - 0 1')
        assert wait_for_result(engine,engine.set_position(mate))['game_over']=='Checkmate'
    finally:
        engine.close()
    assert not engine._thread.is_alive()


def test_actual_max_depth_finishes_and_resets_on_new_position():
    engine=Engine()
    try:
        # This forced mate reaches the real 245-ply ceiling in a short search.
        board=chess.Board('7k/5Q2/6K1/8/8/8/8/8 w - - 0 1')
        generation=engine.set_position(board)
        result=wait_for_result(engine,generation,245)
        assert result['search_state']=='max_depth'
        assert result['max_depth']==245
        assert result['lines'][0]['mate']==1
        deadline=time.monotonic()+2
        while engine._active is not None and time.monotonic()<deadline:time.sleep(.01)
        assert engine._active is None
        assert engine.snapshot()['search_state']=='max_depth'
        next_id=engine.set_position(chess.Board())
        next_result=wait_for_result(engine,next_id)
        assert next_result['search_state']=='searching'
        assert next_result['lines'][0]['depth']<245
    finally:engine.close()


def test_invalid_position_does_not_terminate_engine():
    engine=Engine()
    try:
        generation=engine.set_position(chess.Board.empty())
        deadline=time.monotonic()+5
        while engine.snapshot() is None and time.monotonic()<deadline:time.sleep(.005)
        assert engine.snapshot()['position_id']==generation
        assert 'error' in engine.snapshot()
        result=wait_for_result(engine,engine.set_position(chess.Board()))
        assert result['name']=='Stockfish 19'
        assert result['lines']
        assert engine._thread.is_alive()
    finally:engine.close()


def receive_type(ws,kind):
    for _ in range(200):
        data=ws.receive_json()
        assert data.get('type')!='error',data
        if data['type']==kind:return data
    pytest.fail(f'No {kind} message')


def test_websocket_pushes_deeper_results_without_more_frames():
    with TestClient(app) as client:
        assert client.get('/api/health').json()['version']==2
        html=client.get('/').text
        for removed in ('Quick guide','Analysis time','select-region','<header','<footer','<select'):
            assert removed not in html
        with client.websocket_connect('/ws',headers={'origin':'http://testserver'}) as ws:
            for name,turn in [('after-white-pawn','black'),('after-black-knight','white')]:
                payload=(FIXTURES/f'{name}.png').read_bytes()
                ws.send_bytes(payload);receive_type(ws,'frame')
                ws.send_bytes(payload);position=receive_type(ws,'frame')
                assert position['status']=='ready',position
                assert position['turn']==turn
                for _ in range(100):
                    result=receive_type(ws,'analysis')
                    if result['position_id']==position['position_id']:break
                assert result['fen']==position['fen']
                previous_depth=result['lines'][0]['depth']
                while result['lines'][0]['depth']<=previous_depth:
                    result=receive_type(ws,'analysis')
                assert result['position_id']==position['position_id']


def test_rejects_cross_origin_socket():
    from starlette.websockets import WebSocketDisconnect
    with TestClient(app) as client:
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect('/ws',headers={'origin':'https://example.com'}):pass


def test_websocket_capture_pause_and_resume():
    with TestClient(app) as client:
        with client.websocket_connect('/ws',headers={'origin':'http://testserver'}) as ws:
            payload=(FIXTURES/'after-black-knight.png').read_bytes()
            ws.send_bytes(payload);receive_type(ws,'frame')
            ws.send_bytes(payload);first=receive_type(ws,'frame')
            assert first['status']=='ready'
            receive_type(ws,'analysis')
            ws.send_json({'type':'pause'})
            paused=receive_type(ws,'paused')
            assert paused['status']=='paused'
            assert paused['rect'] is None
            ws.send_bytes(payload);resumed=receive_type(ws,'frame')
            assert resumed['status']=='ready'
            assert resumed['position_id']>first['position_id']
            assert resumed['fen']==first['fen']
            for _ in range(100):
                result=receive_type(ws,'analysis')
                if result['position_id']==resumed['position_id']:break
            assert result['position_id']==resumed['position_id']
