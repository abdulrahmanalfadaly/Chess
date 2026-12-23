"""Installer regressions: upgrades must not reuse the old baseline executable."""
import hashlib
import io
import json
import zipfile

import pytest
import setup_app
from scripts.trim import trim
from engine_config import ENGINE_ASSET, ENGINE_BINARY, ENGINE_TAG


def prepare(monkeypatch, tmp_path, *, bad_digest=False, traversal=False):
    target = tmp_path / 'engine' / ENGINE_TAG / 'stockfish' / ENGINE_BINARY
    monkeypatch.setattr(setup_app, 'ROOT', tmp_path)
    monkeypatch.setattr(setup_app, 'BUNDLED_ENGINE', target)
    pieces = tmp_path / 'assets/pieces/neo'
    pieces.mkdir(parents=True)
    for color in 'wb':
        for piece in 'pnbrqk':
            (pieces / f'{color}{piece}.png').touch()
    old = tmp_path / 'engine/stockfish/stockfish-windows-x86-64.exe'
    old.parent.mkdir(parents=True)
    old.write_bytes(b'old release')
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        archive.writestr(f'stockfish/{ENGINE_BINARY}', b'new release')
        archive.writestr('stockfish/Copying.txt', b'license')
        if traversal:
            archive.writestr('../../outside.txt', b'bad path')
    payload = buffer.getvalue()
    digest = 'sha256:' + hashlib.sha256(payload).hexdigest()
    metadata = {'assets': [{'name': ENGINE_ASSET, 'browser_download_url': 'https://example.test/release.zip',
                            'digest': 'sha256:bad' if bad_digest else digest}]}
    calls = []

    def urlopen(request, timeout):
        assert request.full_url.endswith(f'/releases/tags/{ENGINE_TAG}')
        calls.append(request.full_url)
        return io.BytesIO(json.dumps(metadata).encode())

    def download(url, destination):
        assert url == 'https://example.test/release.zip'
        destination.write_bytes(payload)
        return payload

    monkeypatch.setattr(setup_app.urllib.request, 'urlopen', urlopen)
    monkeypatch.setattr(setup_app, 'download', download)
    return target, old, calls


def test_existing_installation_gets_new_release_and_skips_repeat_download(monkeypatch, tmp_path):
    target, old, calls = prepare(monkeypatch, tmp_path)
    setup_app.main()
    assert target.read_bytes() == b'new release'
    assert old.read_bytes() == b'old release'
    assert (target.parent / 'Copying.txt').is_file()
    setup_app.main()
    assert len(calls) == 1
    assert not list((tmp_path / 'engine').glob('stockfish-install-*'))


@pytest.mark.parametrize('failure', ['bad_digest', 'traversal'])
def test_bad_download_never_replaces_installed_engine(monkeypatch, tmp_path, failure):
    target, old, _ = prepare(monkeypatch, tmp_path, **{failure: True})
    with pytest.raises(RuntimeError, match='checksum mismatch|Unexpected path'):
        setup_app.main()
    assert not target.exists()
    assert old.read_bytes() == b'old release'
    assert not (tmp_path / 'outside.txt').exists()
    assert not list((tmp_path / 'engine').glob('stockfish-install-*'))


def test_trim_removes_only_unused_library_files(tmp_path):
    unused = ['cv2/opencv_videoio_ffmpeg4140_64.dll', 'cv2/data/haarcascade_eye.xml', 'numpy/linalg/tests/test_a.py',
              'numpy/f2py/main.py', 'numpy/__init__.pyi', 'numpy/random/lib/npyrandom.lib', 'pip/main.py',
              'pip-26.3.dist-info/METADATA']
    used = ['cv2/cv2.pyd', 'cv2/data/__init__.py', 'numpy/linalg/linalg.py', 'numpy.libs/openblas.dll',
            'chess/engine.py', 'fastapi/testclient.py']
    for name in unused + used:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'12345')
    assert trim(tmp_path) == 5 * len(unused)
    assert sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob('*') if p.is_file()) == sorted(used)
    assert trim(tmp_path) == 0
