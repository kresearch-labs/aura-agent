// chunkbuffer.ts — per-frame batching of streamed content chunks.
//
// SSE `content` events arrive per token; appending each one the moment it
// lands re-renders the thread far more often than a screen can show. Chunks
// buffer here and flush ONCE PER ANIMATION FRAME, joined into a single
// append — the resulting text (and so the per-block markdown cache in
// stream.ts) is byte-identical to appending one by one, just less often.
// A timer fallback guarantees a flush when frames stop coming: the tab
// hidden (document.hidden), rAF throttled, or no rAF at all.

export type ChunkSink = (joined: string) => void;

export type BufferOpts = {
  /** Override the frame scheduler (tests inject a manual one). */
  raf?: (cb: () => void) => number;
  cancelRaf?: (handle: number) => void;
  /** Visibility override — e.g. () => false simulates a hidden tab. */
  visible?: () => boolean;
  /** Fallback flush interval (ms); covers hidden/throttled frames. */
  fallbackMs?: number;
};

const FALLBACK_MS = 250;

function framesVisible(): boolean {
  return typeof document === "undefined" || !document.hidden;
}

export function createChunkBuffer(sink: ChunkSink, opts: BufferOpts = {}) {
  const fallbackMs = opts.fallbackMs ?? FALLBACK_MS;
  const visible = opts.visible ?? framesVisible;
  const raf =
    opts.raf ??
    ((cb: () => void): number =>
      // no frames here (node, old webview) — the timer carries it
      typeof requestAnimationFrame === "function" ? requestAnimationFrame(cb) : 0);
  const cancelRaf =
    opts.cancelRaf ??
    ((handle: number) => {
      if (typeof cancelAnimationFrame === "function") cancelAnimationFrame(handle);
    });

  let pending: string[] = [];
  let frame: number | null = null;
  let timer: ReturnType<typeof setTimeout> | null = null;
  let scheduled = false;

  function clearTimer() {
    if (timer !== null) {
      clearTimeout(timer);
      timer = null;
    }
  }

  function flush() {
    clearTimer();
    if (frame !== null) {
      cancelRaf(frame);
      frame = null;
    }
    scheduled = false;
    if (!pending.length) return;
    const joined = pending.join("");
    pending = [];
    sink(joined);
  }

  function onFrame() {
    frame = null;
    flush();
  }

  // Frames stopped (tab hidden mid-stream, rAF throttled): the fallback
  // timer is what fires instead — cancel the waiting frame and drain.
  function onFallback() {
    timer = null;
    if (frame !== null) {
      cancelRaf(frame);
      frame = null;
    }
    flush();
  }

  function schedule() {
    if (scheduled) return;
    scheduled = true;
    if (visible()) frame = raf(onFrame); // flush at the next paint
    // the fallback ALSO rides the rAF path — see onFallback
    timer = setTimeout(onFallback, fallbackMs);
  }

  function push(chunk: string) {
    if (!chunk) return;
    pending.push(chunk);
    schedule();
  }

  function cancel() {
    clearTimer();
    if (frame !== null) {
      cancelRaf(frame);
      frame = null;
    }
    scheduled = false;
    pending = [];
  }

  return { push, flush, cancel };
}
