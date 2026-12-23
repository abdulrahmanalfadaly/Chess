// Read the capture track directly: background tabs need not play/render a video.
// Matches RAW_HEADER in app.py and MAX_FRAME_BYTES in run.py.
const HEADER_BYTES = 32, MAX_PIXEL_BYTES = 38_000_000;

export class ScreenFrames {
  constructor(stream, onFrame = () => {}) {
    this.track = stream.getVideoTracks()[0];
    this.closed = false;
    this.rawFailures = 0;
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

  // Returns the board region (or the whole frame) as raw pixels, which takes about
  // a millisecond. JPEG remains for browsers that cannot copy frames as BGRX.
  async read(region = null) {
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
      const raw = this.reader && this.rawFailures < 3 ? await this.pixels(bitmap, region) : null;
      const data = raw || await this.jpeg(bitmap);
      return this.closed ? null : data;
    } finally {
      bitmap?.close();
    }
  }

  async pixels(frame, region) {
    const {x: left, y: top, width, height} = frame.visibleRect;
    // Coordinates must match what is on screen, and the message must fit the server limit.
    if (width !== frame.displayWidth || height !== frame.displayHeight || width * height * 4 > MAX_PIXEL_BYTES) return null;
    const part = region && region.frameWidth === width && region.frameHeight === height
      ? region : {x: 0, y: 0, width, height};
    const buffer = new ArrayBuffer(HEADER_BYTES + part.width * part.height * 4);
    const header = new DataView(buffer);
    header.setUint32(0, 0x434c4631);  // "CLF1"
    [width, height, part.x, part.y, part.width, part.height].forEach((value, index) => header.setUint32(4 + index * 4, value, true));
    try {
      await this.bounded(frame.copyTo(new Uint8Array(buffer, HEADER_BYTES), {
        rect: {x: left + part.x, y: top + part.y, width: part.width, height: part.height},
        format: 'BGRX', layout: [{offset: 0, stride: part.width * 4}],
      }), 'Screen copy');
      this.rawFailures = 0;
      return {data: buffer, cropped: part === region, width, height};
    } catch (error) {
      this.rawFailures++;
      throw error;
    }
  }

  async jpeg(bitmap) {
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
    return {data: blob, cropped: false};
  }

  close() {
    this.closed = true;
    this.clear();
    this.reader?.cancel().catch(() => {});
    this.capture = null;
    if (this.video) { this.video.pause(); this.video.srcObject = null; }
  }
}
