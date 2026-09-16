// Run after browser_recovery.js, choosing its 'window' surface and clicking Share.
// Uses the real stream reader, JPEG encoding, server, engine, and PiP window.
(async () => {
  const t = window.recoveryTest, results = [];
  const assert = (ok, name) => { if (!ok) throw new Error(name); results.push(name); };
  const live = () => document.getElementById('move-arrow').style.display === 'block';
  await t.waitFor(live);
  assert(!!documentPictureInPicture.window, 'Window sharing opens the popup automatically');
  assert(t.options.video.displaySurface === 'window' && t.options.selfBrowserSurface === 'exclude', 'Picker favors windows and excludes the preview tab');

  // Deep iterations may not publish another result for a while after focus.
  t.holdAnalysis = true;
  window.dispatchEvent(new Event('focus'));
  await t.waitFor(live);
  assert(live(), 'Focus restores the confirmed move without waiting for another engine result');
  t.holdAnalysis = false;

  t.draw('after-black-knight');
  await t.waitFor(() => document.getElementById('turn').textContent === 'White to move' && live());
  assert(t.read(documentPictureInPicture.window.document).arrow === 'block', 'Move changes reach the floating board');

  // An unchanged window may stop producing new frames; preserve its valid position.
  clearInterval(t.redraw);
  await new Promise(resolve => setTimeout(resolve, 1800));
  assert(live(), 'Static source retains live analysis without requiring another frame');
  t.redraw = setInterval(() => t.draw(t.current), 66);

  t.draw('blank');
  await t.waitFor(t.cleared);
  assert(t.cleared(), 'Leaving the game clears both boards');
  t.draw('after-white-pawn');
  await t.waitFor(() => document.getElementById('turn').textContent === 'Black to move' && live());

  const encode = OffscreenCanvas.prototype.convertToBlob;
  let calls = 0;
  OffscreenCanvas.prototype.convertToBlob = function(...args) {
    if (++calls === 1) return Promise.reject(new Error('Injected encoding failure'));
    return encode.apply(this, args);
  };
  try {
    await t.waitFor(() => calls > 2 && live());
    assert(true, 'Encoding failure recovers automatically');
  } finally { OffscreenCanvas.prototype.convertToBlob = encode; }

  t.dropNextFrame = true;
  const sockets = t.sockets.length;
  await t.waitFor(() => t.sockets.length > sockets && live(), 12000);
  assert(t.permissionCalls === 1, 'Dropped frame reconnects without another capture prompt');

  document.getElementById('floating-toggle').click();
  await t.waitFor(() => !documentPictureInPicture.window || documentPictureInPicture.window.closed);
  assert(document.getElementById('floating-toggle').getAttribute('aria-pressed') === 'false', 'Main toggle closes the automatic popup');
  t.stream.getVideoTracks()[0].stop();
  await t.waitFor(() => t.cleared() && document.getElementById('share').textContent === 'Share screen');
  assert(t.cleared(), 'Closing the capture clears stale pieces');
  clearInterval(t.redraw);
  return results;
})()
