// Document Picture-in-Picture keeps this board visible over other tabs/windows.
// It mirrors the existing display and never starts another capture or engine.
export class FloatingBoard {
  constructor(source, button, error) {
    this.source = source;
    this.button = button;
    this.error = error;
    this.window = null;
    this.opening = false;
    this.markup = null;
    this.observer = new MutationObserver(() => this.sync());
    button.addEventListener('click', () => this.toggle());
    window.addEventListener('pagehide', () => this.close());
  }

  setEnabled(enabled) {
    this.button.setAttribute('aria-pressed', String(enabled));
    this.button.querySelector('.toggle-state').textContent = enabled ? 'On' : 'Off';
  }

  async toggle() {
    if (this.opening) return;
    if (this.window && !this.window.closed) {
      this.close();
      return;
    }
    return this.open();
  }

  async open() {
    if (this.opening || (this.window && !this.window.closed)) return;
    this.error.hidden = true;
    if (!window.documentPictureInPicture?.requestWindow) {
      this.error.textContent = 'Open Chess Lens in desktop Chrome or Edge to use the floating board.';
      this.error.hidden = false;
      return;
    }
    this.opening = true;
    this.button.disabled = true;
    try {
      const popup = await window.documentPictureInPicture.requestWindow({
        width: 360, height: 360, disallowReturnToOpener: true,
      });
      this.window = popup;
      const doc = popup.document;
      doc.title = 'Chess Lens — board';
      doc.documentElement.lang = 'en';
      const base = doc.createElement('base');
      base.href = document.baseURI;
      doc.head.append(base);
      for (const original of document.querySelectorAll('link[rel="stylesheet"]')) {
        const link = doc.createElement('link');
        link.rel = 'stylesheet';
        link.href = original.href;
        doc.head.append(link);
      }
      doc.body.className = 'floating-window';
      popup.addEventListener('pagehide', () => {
        if (this.window === popup) this.reset();
      }, {once: true});
      this.markup = null;
      this.sync();
      this.observer.observe(this.source, {subtree: true, childList: true, attributes: true, characterData: true});
      this.setEnabled(true);
    } catch (error) {
      this.close();
      this.error.textContent = 'The floating board could not open. Click Floating board to try again.';
      this.error.hidden = false;
    } finally {
      this.opening = false;
      this.button.disabled = false;
    }
  }

  sync() {
    const popup = this.window;
    if (!popup || popup.closed) return;
    const markup = this.source.outerHTML;
    if (markup === this.markup) return;
    this.markup = markup;
    popup.document.body.replaceChildren(popup.document.importNode(this.source, true));
  }

  reset() {
    this.observer.disconnect();
    this.window = null;
    this.markup = null;
    this.setEnabled(false);
  }

  close() {
    if (this.window && !this.window.closed) this.window.close();
    this.reset();
  }
}
