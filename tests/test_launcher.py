"""Starting without a terminal, stopping with the page, and replacing older servers."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace
import asyncio
import json
import os
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.request
import pytest
import uvicorn
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from websockets.exceptions import InvalidState
from websockets.protocol import State
from websockets.sync.client import connect
import run
import setup_app
from app import app, presence
from build_id import build_id

ROOT = Path(__file__).resolve().parents[1]
ORIGIN = {'origin': 'http://testserver'}
# The real launcher, with a test port, short waits, and no browser window.
LAUNCH = '''
import sys
sys.path.insert(0, {root!r})
sys.dont_write_bytecode = True
import run, app
run.PORT = {port}
run.open_page = lambda: print("page opened", flush=True)
app.presence.RETURN_SECONDS = {wait}
app.presence.FIRST_PAGE_SECONDS = {first}
if {build!r}:
    import build_id
    app.BUILD = {build!r}
    build_id.build_id = lambda: {build!r}
run.main()
'''


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


@pytest.fixture
def launch():
    started = []

    def start(port, wait=1, first=60, build=''):
        code = LAUNCH.format(root=str(ROOT), port=port, wait=wait, first=first, build=build)
        process = subprocess.Popen([sys.executable, '-c', code], stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, text=True, cwd=ROOT)
        started.append(process)
        return process
    yield start
    for process in started:
        if process.poll() is None:
            process.kill()
        process.communicate()


def page(port):
    """Open the connection a page holds, waiting for the server to be ready."""
    deadline = time.monotonic()+20
    while True:
        try:
            return connect(f'ws://127.0.0.1:{port}/presence', origin=f'http://127.0.0.1:{port}')
        except OSError:
            if time.monotonic() > deadline:
                raise
            time.sleep(.1)


def load(port):
    with urllib.request.urlopen(f'http://127.0.0.1:{port}/', timeout=5) as response:
        response.read()


def test_closing_the_last_page_stops_the_server_at_once(launch):
    port = free_port()
    server = launch(port, wait=30)
    first, second = page(port), page(port)
    assert json.loads(first.recv())['build'] == build_id()
    first.close(1001)
    time.sleep(.7)
    assert server.poll() is None  # Another page is still open.
    second.close(1001)
    assert server.wait(4) == 0


class LeavingPage:
    """A connection whose page has said goodbye but is not gone yet, as uvicorn sees it."""
    def __init__(self, connections, seconds=None):
        self.conn = SimpleNamespace(state=State.CLOSING)
        self.transport = SimpleNamespace(abort=lambda: setattr(self, 'aborted', True))
        self.aborted = False
        connections.add(self)
        if seconds:
            asyncio.get_running_loop().call_later(seconds, connections.discard, self)

    def shutdown(self):
        raise InvalidState('connection is closing')


def test_stops_cleanly_while_a_page_is_still_leaving(monkeypatch):
    servers = []
    monkeypatch.setattr(uvicorn.Server, 'run', lambda self, sockets: servers.append(self))
    run.serve(None)
    server = servers[0]

    async def stop():
        async def done():
            pass
        server.servers, server.lifespan = [], SimpleNamespace(shutdown=done)
        connections = server.server_state.connections
        leaving, stuck = LeavingPage(connections, .1), LeavingPage(connections)
        await asyncio.wait_for(server.shutdown(), 5)
        assert not connections and not leaving.aborted and stuck.aborted
    asyncio.run(stop())


def test_refreshing_keeps_the_server(launch):
    port = free_port()
    server = launch(port, wait=2)
    tab = page(port)
    for _ in range(3):
        load(port)  # The browser fetches the new page, then drops the old one.
        tab.close(1001)
        time.sleep(.3)
        tab = page(port)
    time.sleep(2.5)
    assert server.poll() is None
    tab.close(1001)
    assert server.wait(4) == 0


def test_dropped_connection_gets_time_to_return(launch):
    port = free_port()
    server = launch(port, wait=1.5)
    page(port).socket.close()  # No goodbye, as after the computer sleeps.
    time.sleep(.7)
    with page(port):
        time.sleep(2)
        assert server.poll() is None
    lost = launch(free_port(), wait=1)
    lost_port = int(lost.args[2].split('run.PORT = ')[1].split()[0])
    page(lost_port).socket.close()
    assert lost.wait(8) == 0  # It never came back.


def test_server_stops_when_no_page_ever_opens(launch):
    assert launch(free_port(), first=1).wait(15) == 0


def test_opening_again_reuses_the_same_build_and_replaces_another(launch):
    port = free_port()
    old = launch(port, build='old')
    with page(port) as tab:
        assert json.loads(tab.recv())['build'] == 'old'
        again = launch(port, build='old')
        assert again.wait(15) == 0 and 'page opened' in again.stdout.read()
        assert old.poll() is None
        launch(port, build='new')
        assert old.wait(15) == 0  # An open page does not keep the old server alive.
        with page(port) as reopened:
            assert json.loads(reopened.recv())['build'] == 'new'


def test_two_quick_launches_start_one_server(launch):
    port = free_port()
    pair = [launch(port), launch(port)]
    with page(port):
        deadline = time.monotonic()+15
        while all(process.poll() is None for process in pair) and time.monotonic() < deadline:
            time.sleep(.1)
        assert sorted(str(process.poll()) for process in pair) == ['0', 'None']


@contextmanager
def other_server(health):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(health)

        def do_POST(self):
            self.send_error(404)

        def log_message(self, *_):
            pass
    server = HTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield server.server_port
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize('health,message', [
    (b'<html>', 'another program'), (b'{"app":"other"}', 'another program'), (b'[]', 'another program'),
    (b'{"app":"chess-lens","version":2}', 'older Chess Lens')])
def test_a_port_in_use_is_explained(monkeypatch, health, message):
    with other_server(health) as port:
        monkeypatch.setattr(run, 'PORT', port)
        with pytest.raises(run.StartError, match=message):
            run.start('new')


def test_only_the_launcher_can_ask_for_a_shutdown(monkeypatch):
    stopped = threading.Event()
    with TestClient(app) as client:
        assert client.post('/api/shutdown', headers={'X-Chess-Lens': '1'}).status_code == 403  # Not launched by run.py.
        monkeypatch.setattr(presence, 'stop', stopped.set)
        assert client.post('/api/shutdown').status_code == 403
        assert client.get('/api/shutdown').status_code == 405
        assert not stopped.is_set()
        assert client.post('/api/shutdown', headers={'X-Chess-Lens': '1'}).json() == {'stopping': True}
        assert stopped.wait(2)


def test_other_sites_cannot_count_as_a_page():
    with TestClient(app) as client:
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect('/presence', headers={'origin': 'https://example.com'}):
                pass
        assert presence.pages == 0
        with client.websocket_connect('/presence', headers=ORIGIN) as ws:
            assert ws.receive_json()['build'] == client.get('/api/health').json()['build'] == build_id()


@pytest.mark.skipif(os.name != 'nt', reason='Windows shortcut')
def test_shortcut_starts_without_a_terminal(tmp_path):
    subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File',
                    str(ROOT/'scripts'/'create_shortcut.ps1'), '-Folder', str(tmp_path)], check=True, timeout=30)
    read = (f"$l=(New-Object -ComObject WScript.Shell).CreateShortcut('{tmp_path / 'Chess Lens.lnk'}');"
            "$l.TargetPath; $l.Arguments; $l.WorkingDirectory")
    target, arguments, folder = subprocess.run(['powershell', '-NoProfile', '-Command', read], check=True, timeout=30,
                                               capture_output=True, text=True).stdout.split('\n')[:3]
    assert Path(target.strip()).name in ('pyw.exe', 'pythonw.exe') and Path(target.strip()).is_file()
    assert arguments.strip().endswith(f'"{ROOT / "run.py"}"')
    assert Path(folder.strip()) == ROOT


@pytest.fixture
def installed(monkeypatch, tmp_path):
    venv, engine = tmp_path/'.venv', tmp_path/'engine.exe'
    for path in [venv/'Scripts'/'python.exe', venv/'Lib'/'site-packages'/'cv2'/'cv2.pyd', engine,
                 *(tmp_path/'assets'/'pieces'/'neo'/f'{c}{p}.png' for c in 'wb' for p in 'pnbrqk')]:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'x')
    (venv/'ready').write_text('cv2')
    for name, value in dict(ROOT=tmp_path, VENV=venv, READY=venv/'ready', BUNDLED_ENGINE=engine).items():
        monkeypatch.setattr(run, name, value)
    monkeypatch.delenv('STOCKFISH_PATH', raising=False)
    monkeypatch.setattr(sys, 'argv', ['run.py'])
    opened = []
    monkeypatch.setattr(run.os, 'startfile', lambda path, arguments: opened.append((path, arguments)), raising=False)
    return tmp_path, opened


@pytest.mark.parametrize('lost,part', [
    ('.venv/ready', 'libraries'), ('.venv/Scripts/python.exe', 'libraries'),
    ('.venv/Lib/site-packages/cv2/cv2.pyd', 'libraries'), ('engine.exe', 'chess engine'),
    ('assets/pieces/neo/bq.png', 'piece images')])
def test_every_start_reinstalls_what_is_missing(installed, monkeypatch, lost, part):
    folder, opened = installed
    assert run.missing() is None
    (folder/lost).unlink()
    if lost.endswith('.pyd'):
        (folder/lost).parent.rmdir()
    assert run.missing() == part
    run.launch()
    assert opened == [(run.SETUP, 'wait')]
    assert run.READY.exists() == (part != 'libraries')  # Setup rebuilds the libraries only when needed.
    monkeypatch.setattr(sys, 'argv', ['run.py', '--installed'])
    with pytest.raises(run.StartError, match=part):
        run.launch()  # Setup did not help, so explain instead of repeating it.
    assert len(opened) == 1


@pytest.mark.parametrize('code', ['import chess_lens_missing_library', 'import types; types.no_such_name'])
def test_a_damaged_library_is_reinstalled(installed, monkeypatch, code):
    folder, opened = installed
    (folder/'app.py').write_text(code)
    monkeypatch.syspath_prepend(str(folder))
    monkeypatch.delitem(sys.modules, 'app')
    monkeypatch.setattr(sys, 'prefix', str(run.VENV))
    monkeypatch.setattr(run, 'main', lambda: pytest.fail('started with a damaged library'))
    run.launch()
    assert len(opened) == 1 and not run.READY.exists()


def test_setup_and_launcher_agree():
    text = run.SETUP.read_text()
    assert text.count(run.READY.name) == 2 and '--installed' in text and '"wait"' in text


def test_setup_builds_a_valid_icon(monkeypatch, tmp_path):
    neo = tmp_path/'assets'/'pieces'/'neo'
    neo.mkdir(parents=True)
    for color in 'wb':
        for piece in 'pnbrqk':
            source = ROOT/'assets'/'pieces'/'neo'/f'{color}{piece}.png'
            (neo/source.name).write_bytes(source.read_bytes())
    monkeypatch.setattr(setup_app, 'ROOT', tmp_path)
    setup_app.main()
    icon, image = (neo.parent/'chess-lens.ico').read_bytes(), (neo/'wn.png').read_bytes()
    assert struct.unpack('<3H', icon[:6]) == (0, 1, 1)
    size, offset = struct.unpack('<2I', icon[14:22])
    assert icon[offset:offset+size] == image
