// Read the capture track directly: background tabs need not play/render a video.
export class ScreenFrames {
  constructor(stream, onFrame = () => {}) {
    this.track = stream.getVideoTracks()[0];
    this.closed = false;
    this.canvas = typeof OffscreenCanvas === 'function'
      ? new OffscreenCanvas(1, 1) : document.createElement('canvas');
    this.context = this.canvas.getContext('2d');
    if (typeof MediaStreamTrackProcessor === 'function') {
      this.reader = new MediaStreamTrackProcessor({track: this.track, maxBufferSize: 1}).readable.getReader();
      this.pump(onFrame);
    } else if (typeof ImageCapture === 'function') {
      this.capture = new ImageCapture(this.track);
    } else {
      this.video = document.createElement('video');
      this.video.muted = true;
      this.video.playsInline = true;
      this.video.srcObject = stream;
      this.resume();
    }
  }

  async pump(onFrame) {
    try {
      while (!this.closed) {
        const {value, done} = await this.reader.read();
        if (done) break;
        if (this.closed || this.track.muted) { value.close(); continue; }
        this.clear();
        this.latest = value;
        onFrame();
      }
    } catch (error) {
      if (!this.closed) this.failure = error;
    }
  }

  clear() {
    this.latest?.close();
    this.latest = null;
  }

  resume() {
    // Never wait for play(): a tab switch can leave its promise pending.
    this.video?.play().catch(() => {});
  }

  bounded(promise, label, dispose = () => {}) {
    return new Promise((resolve, reject) => {
      let expired = false;
      const timer = setTimeout(() => {
        expired = true;
        reject(new Error(`${label} timed out.`));
      }, 1500);
      promise.then(value => {
        clearTimeout(timer);
        if (expired) dispose(value);
        else resolve(value);
      }, error => { clearTimeout(timer); reject(error); });
    });
  }

  async jpeg() {
    if (this.closed || this.track.readyState !== 'live' || this.track.muted) return null;
    let bitmap;
    try {
      if (this.failure) throw this.failure;
      if (this.reader) {
        if (!this.latest) return null;
        bitmap = this.latest.clone();
      } else if (this.capture) {
        try {
          bitmap = await this.bounded(this.capture.grabFrame(), 'Screen capture', value => value.close());
        } catch (error) {
          // Retire a stalled reader; late frames are disposed by bounded().
          if (!this.closed) this.capture = new ImageCapture(this.track);
          throw error;
        }
      } else if (this.video.readyState < 2) {
        this.resume();
        return null;
      }
      if (this.closed || this.track.muted) return null;
      const source = bitmap || this.video;
      const width = bitmap ? (bitmap.displayWidth || bitmap.width) : this.video.videoWidth;
      const height = bitmap ? (bitmap.displayHeight || bitmap.height) : this.video.videoHeight;
      if (!width || !height) return null;
      const scale = Math.min(1, 1920 / width, 1920 / height);
      const w = Math.round(width * scale), h = Math.round(height * scale);
      if (this.canvas.width !== w || this.canvas.height !== h) {
        this.canvas.width = w; this.canvas.height = h;
      }
      this.context.drawImage(source, 0, 0, w, h);
      const encoded = this.canvas.convertToBlob
        ? this.canvas.convertToBlob({type: 'image/jpeg', quality: .94})
        : new Promise(resolve => this.canvas.toBlob(resolve, 'image/jpeg', .94));
      const blob = await this.bounded(encoded, 'Screen encoding');
      if (!blob) throw new Error('Screen frame was unavailable.');
      return this.closed ? null : blob;
    } finally {
      bitmap?.close();
    }
  }

  close() {
    this.closed = true;
    this.clear();
    this.reader?.cancel().catch(() => {});
    this.capture = null;
    if (this.video) { this.video.pause(); this.video.srcObject = null; }
  }
}
