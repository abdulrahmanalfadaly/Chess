// Evaluate in agent-browser on tests.browser_harness:app, then use the real UI.
// Only screen acquisition is replaced; encoding, sockets, vision and engine are real.
(async () => {
  const state = window.recoveryTest = {images: {}, sockets: [], messages: [], permissionCalls: 0, framesSent: 0};
  for (const name of ['after-white-pawn', 'after-black-knight']) {
    const image = new Image(); image.src = `/fixtures/${name}.png`;
    await image.decode(); state.images[name] = image;
  }
  state.canvas = document.createElement('canvas');
  state.canvas.width = 1200; state.canvas.height = 1000;
  state.current = 'after-white-pawn';
  state.draw = name => {
    state.current = name;
    const ctx = state.canvas.getContext('2d');
    ctx.fillStyle = '#292a27'; ctx.fillRect(0, 0, 1200, 1000);
    if (state.images[name]) ctx.drawImage(state.images[name], 100, 25);
  };
  state.draw(state.current);
  Object.defineProperty(navigator.mediaDevices, 'getDisplayMedia', {configurable: true, value: async options => {
    state.options = options;
    state.permissionCalls++;
    clearInterval(state.redraw);
    state.redraw = setInterval(() => state.draw(state.current), 66);
    state.stream = state.canvas.captureStream(15);
    const track = state.stream.getVideoTracks()[0], settings = track.getSettings.bind(track);
    track.getSettings = () => ({...settings(), displaySurface: state.surface || 'monitor'});
    return state.stream;
  }});
  const NativeSocket = window.WebSocket;
  window.WebSocket = class extends NativeSocket {
    constructor(...args) {
      super(...args); state.sockets.push(this);
      this.addEventListener('message', event => {
        if (state.holdAnalysis && JSON.parse(event.data).type === 'analysis') {
          event.stopImmediatePropagation(); return;
        }
        state.messages.push(JSON.parse(event.data));
        if (state.messages.length > 400) state.messages.shift();
      });
    }
    send(data) {
      if (typeof data !== 'string') {
        state.framesSent++;
        if (state.dropNextFrame) {
          state.dropNextFrame = false; state.droppedAt = Date.now(); return;
        }
      }
      return super.send(data);
    }
  };
  state.waitFor = async (predicate, timeout = 10000) => {
    const end = Date.now() + timeout;
    while (Date.now() < end) {
      if (predicate()) return;
      await new Promise(resolve => setTimeout(resolve, 40));
    }
    throw new Error('Timed out: ' + document.body.innerText);
  };
  state.read = (doc = document) => ({
    pieces: doc.querySelectorAll('#board img').length,
    empty: !doc.getElementById('empty-board').hidden,
    arrow: doc.getElementById('move-arrow').style.display,
  });
  state.cleared = () => {
    const documents = [document];
    if (window.documentPictureInPicture?.window) documents.push(documentPictureInPicture.window.document);
    return documents.every(doc => {
      const view = state.read(doc); return view.pieces === 0 && view.empty && view.arrow === 'none';
    });
  };
  return 'Recovery harness ready';
})()
