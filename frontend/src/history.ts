import { useCallback, useState } from 'react';

/** Состояние с отменой и возвратом. mark запоминает его как сохранённое. */
export function useHistory<S>(initial: S) {
  const [h, setH] = useState({ past: [] as S[], now: initial, next: [] as S[], saved: initial });
  return {
    now: h.now,
    dirty: h.now !== h.saved,
    canUndo: h.past.length > 0,
    canRedo: h.next.length > 0,
    set: useCallback((f: (s: S) => S) => setH((q) => { const now = f(q.now); return now === q.now ? q : { ...q, past: [...q.past.slice(-99), q.now], now, next: [] }; }), []),
    /** Промежуточное изменение, например при перетаскивании: в историю не попадает. */
    live: useCallback((f: (s: S) => S) => setH((q) => ({ ...q, now: f(q.now) })), []),
    /** Запоминает точку возврата перед перетаскиванием. */
    begin: useCallback(() => setH((q) => ({ ...q, past: [...q.past.slice(-99), q.now], next: [] })), []),
    undo: useCallback(() => setH((q) => (q.past.length ? { ...q, past: q.past.slice(0, -1), now: q.past[q.past.length - 1], next: [q.now, ...q.next] } : q)), []),
    redo: useCallback(() => setH((q) => (q.next.length ? { ...q, past: [...q.past, q.now], now: q.next[0], next: q.next.slice(1) } : q)), []),
    reset: useCallback((s: S) => setH({ past: [], now: s, next: [], saved: s }), []),
  };
}
