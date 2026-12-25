import { useEffect, useLayoutEffect, useRef, useState, type PointerEvent as RPointer, type ReactNode } from 'react';
import { useHref, useLocation } from 'react-router-dom';
import type { XY } from './api';
import { fit, zoomAt, type View } from './geometry';
import { useT } from './i18n';
import { Button, useNotice } from './ui';
import { ALONE, draft, openAlone } from './windows';
import { usePanel } from './Workspace';

export interface Pointer { at: XY; k: number; event: RPointer<SVGSVGElement> }
interface Props {
  width: number; height: number; image: string; children?: (view: View) => ReactNode; cursor?: string;
  /** Возвращает true, если нажатие занято инструментом; иначе снимок двигается. */
  onDown?: (p: Pointer) => boolean; onMove?: (p: Pointer) => void; onUp?: (p: Pointer) => void;
  onClick?: (p: Pointer) => void; onDouble?: (p: Pointer) => void; focus?: { x: number; y: number; w: number; h: number };
  /** Насколько виден сам снимок: 1 — полностью, 0 — только разметка. */
  photo?: number;
}

/** Снимок с масштабом и перемещением; поверх него в тех же координатах рисуется разметка. */
export function Canvas({ width, height, image, children, cursor, onDown, onMove, onUp, onClick, onDouble, focus, photo = 1 }: Props) {
  const t = useT();
  const ref = useRef<SVGSVGElement>(null);
  const [view, setView] = useState<View>({ x: 0, y: 0, k: 1 });
  const now = useRef(view); now.current = view;
  const { fail } = useNotice();
  const panel = usePanel();
  const place = useLocation(), href = useHref(place.pathname + place.search);
  const seen = useRef({ width: 0, height: 0, whole: true }); // whole — снимок показан целиком, и при смене размера окна таким и останется
  const press = useRef<{ start: XY; view: View; mode: 'pan' | 'tool'; moved: boolean } | null>(null);

  const show = () => {
    const box = ref.current!.getBoundingClientRect();
    if (!box.width) return;
    seen.current = { width: box.width, height: box.height, whole: true };
    if (focus) { const v = fit(focus.w, focus.h, box, 28); setView({ k: v.k, x: v.x - focus.x * v.k, y: v.y - focus.y * v.k }); } else setView(fit(width, height, box));
  };
  useLayoutEffect(show, [width, height, image, focus?.x, focus?.y, focus?.w]); // eslint-disable-line
  const again = useRef(show); again.current = show;
  useEffect(() => {
    const watch = new ResizeObserver(([e]) => {
      const { width: w, height: h } = e.contentRect, s = seen.current;
      if (!w || (Math.abs(w - s.width) < 1 && Math.abs(h - s.height) < 1)) return;
      if (s.whole) { again.current(); return; }
      setView((v) => ({ ...v, x: v.x + (w - s.width) / 2, y: v.y + (h - s.height) / 2 })); // середина остаётся серединой
      seen.current = { ...s, width: w, height: h };
    });
    watch.observe(ref.current!);
    return () => watch.disconnect();
  }, []);
  useEffect(() => {
    // React вешает wheel как passive, и страница прокручивалась бы вместе со снимком
    const el = ref.current!;
    const wheel = (e: WheelEvent) => {
      e.preventDefault(); seen.current.whole = false;
      const b = el.getBoundingClientRect();
      setView((v) => zoomAt(v, [e.clientX - b.left, e.clientY - b.top], Math.exp(-e.deltaY * (e.deltaMode ? 0.05 : 0.0015))));
    };
    el.addEventListener('wheel', wheel, { passive: false });
    return () => el.removeEventListener('wheel', wheel);
  }, []);

  const local = (e: RPointer<SVGSVGElement>): XY => { const b = ref.current!.getBoundingClientRect(); return [e.clientX - b.left, e.clientY - b.top]; };
  const pointer = (e: RPointer<SVGSVGElement>): Pointer => { const [x, y] = local(e), v = now.current; return { at: [(x - v.x) / v.k, (y - v.y) / v.k], k: v.k, event: e }; };
  const by = (f: number) => { seen.current.whole = false; const b = ref.current!.getBoundingClientRect(); setView((v) => zoomAt(v, [b.width / 2, b.height / 2], f)); };

  return <div className="canvas">
    <svg ref={ref} style={{ cursor: cursor ?? 'grab' }} tabIndex={0} role="application"
      onPointerDown={(e) => {
        if (e.button === 2) return;
        ref.current!.setPointerCapture?.(e.pointerId); ref.current!.focus({ preventScroll: true });
        const tool = e.button === 0 && (onDown?.(pointer(e)) ?? false);
        press.current = { start: local(e), view: now.current, mode: tool ? 'tool' : 'pan', moved: false };
      }}
      onPointerMove={(e) => {
        const p = press.current, at = local(e);
        if (p) {
          if (!p.moved && Math.hypot(at[0] - p.start[0], at[1] - p.start[1]) > 4) p.moved = true;
          if (p.mode === 'pan' && p.moved) { seen.current.whole = false; setView({ ...p.view, x: p.view.x + at[0] - p.start[0], y: p.view.y + at[1] - p.start[1] }); }
        }
        if (!p || p.mode === 'tool') onMove?.(pointer(e));
      }}
      onPointerUp={(e) => {
        const p = press.current; press.current = null;
        if (!p) return;
        onUp?.(pointer(e));
        if (!p.moved && e.button === 0) onClick?.(pointer(e));
      }}
      onPointerCancel={() => { press.current = null; }}
      onDoubleClick={(e) => onDouble?.(pointer(e as unknown as RPointer<SVGSVGElement>))}>
      <g transform={`translate(${view.x},${view.y}) scale(${view.k})`}>
        <image href={image} width={width} height={height} preserveAspectRatio="none" opacity={photo} style={{ imageRendering: view.k > 3 ? 'pixelated' : 'auto' }} />
        {children?.(view)}
      </g>
    </svg>
    <div className="canvas-tools">
      <Button small onClick={() => by(1.4)} aria-label={t('tool.zoomIn')} title={t('tool.zoomIn')}>+</Button>
      <Button small onClick={() => by(1 / 1.4)} aria-label={t('tool.zoomOut')} title={t('tool.zoomOut')}>−</Button>
      <Button small onClick={show}>{t('tool.fit')}</Button>
      {panel && <Button small aria-expanded={panel.open} onClick={panel.toggle}>{t(panel.open ? 'panel.hide' : 'panel.show')}</Button>}
      {!ALONE && <Button small title={t('window.hint')} onClick={() => { if (draft.dirty) fail(new Error(t('window.save'))); else if (!openAlone(href)) fail(new Error(t('window.blocked'))); }}>{t('window.open')}</Button>}
    </div>
  </div>;
}
