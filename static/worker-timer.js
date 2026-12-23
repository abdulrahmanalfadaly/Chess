// Browsers slow a covered tab's timers to about one per second. Timers inside a
// worker keep their speed, so the capture loop still runs behind another window.
const source = `const timers = new Map();
onmessage = ({data: {id, delay}}) => {
  clearTimeout(timers.get(id)); timers.delete(id);
  if (delay !== null) timers.set(id, setTimeout(() => { timers.delete(id); postMessage(id); }, delay));
};`;
const url = URL.createObjectURL(new Blob([source], {type: 'text/javascript'}));
const worker = new Worker(url);
const callbacks = new Map();
let nextId = 0;

worker.onmessage = ({data: id}) => {
  const callback = callbacks.get(id);
  callbacks.delete(id);
  callback?.();
};

export function setWorkerTimeout(callback, delay) {
  const id = ++nextId;
  callbacks.set(id, callback);
  worker.postMessage({id, delay});
  return id;
}

export function clearWorkerTimeout(id) {
  if (callbacks.delete(id)) worker.postMessage({id, delay: null});
}
