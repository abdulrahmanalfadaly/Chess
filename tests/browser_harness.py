"""Test server: serves screenshot fixtures alongside the unmodified application."""
from app import app, ROOT
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse

app.mount('/fixtures', StaticFiles(directory=ROOT/'tests'/'fixtures'), name='fixtures')


@app.get('/window-game')
def window_game():
    return FileResponse(ROOT/'tests'/'window-game.html')
