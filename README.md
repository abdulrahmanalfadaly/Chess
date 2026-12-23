# Chess Lens

A minimal local screen reader for Chess.com: **Share screen → automatic board detection → live Stockfish suggestions**.

## Run

Double-click **Start Chess Lens.bat** the first time. It sets everything up, puts a **Chess Lens** shortcut on your desktop, and opens the page. After that, use the shortcut: it opens the page without a terminal window. If your default browser is not Chrome or Edge, open **http://127.0.0.1:8765** in one of them. Click **Share screen** and select the browser under **Window**, then switch to the Chess.com tab in that window. The suggested move is drawn as an arrow directly over that board. You can also select a game tab directly, or share an entire monitor for a two-monitor setup. **Switch screen** changes the source; **Stop** releases capture and ends the engine search.

First setup needs Windows x64, Python 3.11+, and internet access. It downloads the dependencies, official Stockfish 19 universal x64 build, and Chess.com Neo reference pieces. The engine selects the appropriate CPU optimizations automatically. The launcher also installs the pinned engine release when upgrading an existing installation. Every start checks that the libraries, engine and piece images are in place, and opens the setup window to reinstall anything missing. Setup removes the parts of the libraries the app never uses; the testing tools below stay outside the app folder. After setup, all capture and analysis run locally. No video or screenshots are saved by the application.

**Arrow on screen:** when you share a **Window**, a transparent arrow appears over the real chessboard. Clicks pass straight through it. It follows the window when you move, resize, or maximize it, on any monitor, and disappears while the window is minimized, something covers the move, or the position is being read. **Arrow on screen** in the main window turns it off and on. It needs a shared window: a single tab or an entire monitor cannot be located this way, so use the floating board for those.

**Closing:** closing the last Chess Lens page stops the server and engine right away; refreshing the page does not. Opening Chess Lens while an older version is running replaces it. Startup problems appear in a message box, and `chess-lens.log` keeps the details of the latest run.

**Floating board:** game-tab sharing opens the floating board automatically after you choose the source, and so does window sharing when the on-screen arrow is off. Monitor sharing keeps the manual setting. The **Floating board** button in the main window still turns it on or off. A small, always-on-top window shows only the board and live move arrow. Drag it beside the chessboard on your shared screen; resize it by its edges. Turn the same option off or close the popup to hide it. Keep the main Chess Lens tab open. Stopping capture or losing the source clears the pieces and suggestion in both displays. Slim slate outlines on the main board and popup let the screen reader ignore its own displays when sharing an entire monitor; keep the actual chessboard unobstructed.

Switching windows or tabs keeps capture running. Chrome and Edge read frames directly from the capture track, and only the board's pixels are sent to the local server when they change. Nothing waits on page timers, which browsers slow down in covered tabs. Temporarily unavailable sources show a waiting state and resume automatically; a dropped local connection is retried with the existing capture permission. Returning to Chess Lens requests a fresh frame. Closing the shared source or ending screen sharing clears the board. If the browser ends screen sharing, use **Share screen** to grant a new capture session.

Choose **Window** to follow whichever tab is visible in that browser window. Choosing a single game tab captures only that tab. The picker excludes Chess Lens's own tab to avoid accidentally sharing the preview itself; its containing browser window remains selectable.

## Automatic behavior

- Detects the 8×8 board and refines its square boundaries at different screen scales.
- Reads board orientation from the rank labels. Keep Chess.com's coordinates visible.
- Uses the two last-move highlights to identify the piece that just moved, then analyzes the opposite side. Legal move tracking follows subsequent moves. A legal move that matches both highlighted squares is accepted at once; anything else must stay unchanged briefly, so a piece caught mid-animation is not mistaken for a move.
- Automatically recovers after missed moves, moving/resizing the board, a new game, or jumping backward/forward through an analysis board.
- Starts a Stockfish search, displays the first available result, and pushes deeper results as they arrive. **Search depth** sets where it stops: Low (12), Medium (18), High (24), or Max (keeps searching). The first move appears equally fast at every level; lower levels use less battery. A board change cancels the previous search immediately. Repeated frames of the same position keep the existing search running.
- Uses up to 4 search threads (half the logical CPU count, minimum 1) and 512 MB of engine memory. On the tested i7-1165G7 this uses 4 threads, with CPU capacity available for capture and recognition. The app analyzes one primary line to focus the search on the strongest move.
- Shows the best move with an arrow, the predicted reply, the line, evaluation from White's perspective, and a large **Depth:** display. Depth turns gold with **MAX DEPTH REACHED** at the bundled engine's actual ceiling (245). A depth that stays unchanged while searching does not count as reaching the maximum. There are no manual turn or board-selection controls.

Use Chess Lens for analysis boards, finished games, and positions you set up yourself. Engine help during live or rated play breaks Chess.com's fair-play rules.

Use Chess.com's **2D Neo pieces**, with the whole board and its coordinate labels visible. The provided user screenshots are covered by regression tests. Overlays, dragged pieces, animations, unsupported piece designs, or hidden board edges can interrupt recognition; the app waits automatically for a readable frame.

**When the turn has no visual evidence:** a static midgame piece layout alone may be legal for either side. If both the last-move highlights and prior move history are unavailable, the app waits for the next visible move instead of guessing White. Starting positions and positions where only one side can legally move can be resolved immediately.

**History limitations:** starting from the beginning preserves castling rights, en passant, and move counts. Joining midgame cannot reveal whether an unmoved-looking king/rook has moved before, so unverified castling rights are disabled. A highlighted double pawn move restores its en passant square. Reacquiring after skipped history resets unverified move counts. This is a screen-based analyzer, not direct access to Chess.com's game state.

## Verification

```powershell
py -3 -m venv "$env:TEMP\chess-lens-tests"
& "$env:TEMP\chess-lens-tests\Scripts\python.exe" -m pip install -r requirements-dev.txt
& "$env:TEMP\chess-lens-tests\Scripts\python.exe" -m pytest -q
```

Tests cover both supplied screenshots and scaled copies, orientation, automatic turn detection, quick replies, takebacks, special moves, recovery after missed moves, cross-origin rejection, continuously deepening Stockfish results, stale-result rejection, and WebSocket updates without additional frames.

`tests/browser_harness.py` serves the unchanged app plus test screenshots on a separate test server. Browser verification feeds those screenshots through a real canvas MediaStream to exercise Share screen, video capture, raw frame transmission, recognition, and result rendering. This verifies the capture pipeline without automating the user's OS permission chooser.

## Development and sources

```powershell
py -3 -m venv --clear .venv
.\.venv\Scripts\python.exe -m pip install --no-compile -r requirements.txt
.\.venv\Scripts\python.exe scripts\trim.py .venv\.chess-lens-ready-2
.\.venv\Scripts\python.exe setup_app.py
.\.venv\Scripts\python.exe run.py
```

Optional environment variable: `STOCKFISH_PATH` points to an existing compatible UCI executable. The server listens on loopback only. Apache/XAMPP is not needed.

- [Stockfish 19 official release](https://github.com/official-stockfish/Stockfish/releases/tag/sf_19), GPL v3; the checksum-verified download retains the release's license and source material.
- [python-chess streaming analysis API](https://python-chess.readthedocs.io/en/latest/engine.html#chess.engine.SimpleEngine.analysis), GPL v3 or later.
- [Screen capture API](https://developer.mozilla.org/en-US/docs/Web/API/MediaDevices/getDisplayMedia): the browser requires a click and fresh permission for each shared source.
- [Document Picture-in-Picture](https://developer.chrome.com/docs/web-platform/document-picture-in-picture): the floating board uses a native always-on-top browser window. The browser controls its initial placement and may adjust the requested 360 × 360 size.
- Neo images are downloaded from Chess.com's asset server for local recognition and display. They remain the property of their respective owners. The piece cache and engine are excluded from Git; review their terms before redistribution.
