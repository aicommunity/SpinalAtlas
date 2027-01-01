import { useEffect, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent as RKeyboard, type PointerEvent as RPointer, type ReactNode } from 'react';
import { useHref, useLocation } from 'react-router-dom';
import { get, url, type XY } from './api';
import { fit, zoomAt, type View } from './geometry';
import { useT } from './i18n';
import { TILE_THRESHOLD, visibleTiles, type TileInfo } from './tiles';
import { Button, useNotice } from './ui';
import { ALONE, draft, openAlone } from './windows';
import { usePanel } from './Workspace';

export interface Pointer { at: XY; k: number; event: RPointer<SVGSVGElement> }
export type CanvasOverlay = (ctx: CanvasRenderingContext2D, view: View, size: { width: number; height: number }) => void;
interface Props {
  width: number; height: number; image: string; children?: (view: View) => ReactNode; cursor?: string;
  /** Пирамидальные тайлы для крупных снимков (>4096 px): подгружаются поверх обзорного фона только для видимого окна. */
  tiles?: { sectionId: string; turns: number };
  /** Слой 2D-canvas поверх SVG (для тысяч нейронов на 60 FPS без нагрузки на DOM). */
  overlay?: CanvasOverlay;
  /** Возвращает true, если нажатие занято инструментом; иначе снимок двигается. */
  onDown?: (p: Pointer) => boolean; onMove?: (p: Pointer) => void; onUp?: (p: Pointer) => void; onCancel?: () => void;
  onClick?: (p: Pointer) => void; onDouble?: (p: Pointer) => void; focus?: { x: number; y: number; w: number; h: number };
  /** Насколько виден сам снимок: 1 — полностью, 0 — только разметка. */
  photo?: number;
  /** Яркость и контраст снимка в процентах (по умолчанию 100). */
  brightness?: number;
  contrast?: number;
  /** Режим «руки» (перемещение снимка левой кнопкой мыши вместо инструмента). */
  pan?: boolean;
  onPanChange?: (next: boolean) => void;
}

/** Снимок с масштабом и перемещением; поверх него в тех же координатах рисуется разметка. */
export function Canvas({ width, height, image, tiles, children, overlay, cursor, onDown, onMove, onUp, onCancel, onClick, onDouble, focus, photo = 1, brightness = 100, contrast = 100, pan, onPanChange }: Props) {
  const t = useT();
  const ref = useRef<SVGSVGElement>(null);
  const layerRef = useRef<HTMLCanvasElement>(null);
  const [view, setView] = useState<View>({ x: 0, y: 0, k: 1 });
  const [boxSize, setBoxSize] = useState({ width: 0, height: 0 });
  const [tileInfo, setTileInfo] = useState<TileInfo | null>(null);
  const [panKey, setPanKey] = useState(false);
  const [panToggle, setPanToggle] = useState(false);
  const [panning, setPanning] = useState(false);
  const interactive = !!(onDown || onClick);
  const panMode = pan ?? panToggle;
  const setPanMode = (next: boolean) => { if (onPanChange) onPanChange(next); else setPanToggle(next); };
  const now = useRef(view); now.current = view;
  const space = useRef(false);
  const { fail } = useNotice();
  const panel = usePanel();
  const place = useLocation(), href = useHref(place.pathname + place.search);
  const seen = useRef({ width: 0, height: 0, whole: true }); // whole — снимок показан целиком, и при смене размера окна таким и останется
  const press = useRef<{ start: XY; view: View; mode: 'pan' | 'tool'; moved: boolean; pointerId: number; panLock: boolean } | null>(null);
  const touches = useRef<Map<number, XY>>(new Map());
  const pinch = useRef<{ dist: number; mid: XY } | null>(null);

  const show = () => {
    const box = ref.current!.getBoundingClientRect();
    if (!box.width) return;
    seen.current = { width: box.width, height: box.height, whole: true };
    setBoxSize({ width: box.width, height: box.height });
    if (focus) { const v = fit(focus.w, focus.h, box, 28); setView({ k: v.k, x: v.x - focus.x * v.k, y: v.y - focus.y * v.k }); } else setView(fit(width, height, box));
  };
  useLayoutEffect(show, [width, height, image, focus?.x, focus?.y, focus?.w]); // eslint-disable-line
  const again = useRef(show); again.current = show;
  useEffect(() => {
    const watch = new ResizeObserver(([e]) => {
      const { width: w, height: h } = e.contentRect, s = seen.current;
      if (!w || (Math.abs(w - s.width) < 1 && Math.abs(h - s.height) < 1)) return;
      setBoxSize({ width: w, height: h });
      if (s.whole) { again.current(); return; }
      setView((v) => ({ ...v, x: v.x + (w - s.width) / 2, y: v.y + (h - s.height) / 2 })); // середина остаётся серединой
      seen.current = { ...s, width: w, height: h };
    });
    watch.observe(ref.current!);
    return () => watch.disconnect();
  }, []);
  useLayoutEffect(() => {
    const el = layerRef.current;
    if (!el || !overlay) return;
    const w = boxSize.width || ref.current?.getBoundingClientRect().width || 0;
    const h = boxSize.height || ref.current?.getBoundingClientRect().height || 0;
    if (!w || !h) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const pw = Math.max(1, Math.round(w * dpr)), ph = Math.max(1, Math.round(h * dpr));
    if (el.width !== pw || el.height !== ph) { el.width = pw; el.height = ph; }
    const ctx = el.getContext('2d');
    if (!ctx) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    overlay(ctx, view, { width: w, height: h });
  }, [overlay, view, boxSize]);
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

  const isTextInput = (el: EventTarget | null) => {
    const node = el as HTMLElement | null;
    if (!node || typeof node.closest !== 'function') return false;
    if (node.closest('textarea,select,dialog,[contenteditable="true"]')) return true;
    const inp = node.closest('input') as HTMLInputElement | null;
    return !!inp && inp.type !== 'checkbox' && inp.type !== 'radio' && inp.type !== 'range' && inp.type !== 'button';
  };

  useEffect(() => {
    // Горячие клавиши холста (Space, H, +/-, 0, Alt+Стрелки) работают даже после клика по кнопке боковой панели.
    const down = (e: KeyboardEvent) => {
      if (isTextInput(e.target)) return;
      if (e.code === 'Space') {
        e.preventDefault();
        if (!e.repeat) { space.current = true; setPanKey(true); }
        return;
      }
      if (e.ctrlKey || e.metaKey) return;
      if (interactive && !e.repeat && !e.altKey && e.code === 'KeyH') {
        e.preventDefault();
        if (onPanChange) onPanChange(!(pan ?? false));
        else setPanToggle((v) => !v);
      } else if (!e.altKey && (e.key === '+' || e.key === '=')) {
        e.preventDefault(); by(1.25);
      } else if (!e.altKey && (e.key === '-' || e.key === '_')) {
        e.preventDefault(); by(1 / 1.25);
      } else if (!e.altKey && e.key === '0') {
        e.preventDefault(); again.current();
      } else if (e.altKey) {
        const step = ({ ArrowLeft: [80, 0], ArrowRight: [-80, 0], ArrowUp: [0, 80], ArrowDown: [0, -80] } as Record<string, XY>)[e.key];
        if (step) { e.preventDefault(); seen.current.whole = false; setView((v) => ({ ...v, x: v.x + step[0], y: v.y + step[1] })); }
      }
    };
    const up = (e: KeyboardEvent) => { if (e.code === 'Space') { space.current = false; setPanKey(false); } };
    const blur = () => { space.current = false; setPanKey(false); setPanning(false); };
    addEventListener('keydown', down); addEventListener('keyup', up); addEventListener('blur', blur);
    return () => { removeEventListener('keydown', down); removeEventListener('keyup', up); removeEventListener('blur', blur); };
  }, [interactive, pan, onPanChange]);

  useEffect(() => {
    setTileInfo(null);
    if (!tiles || Math.max(width, height) <= TILE_THRESHOLD) return;
    const stop = new AbortController();
    void get<TileInfo>(`/sections/${tiles.sectionId}/tiles/info?turns=${tiles.turns}`, stop.signal)
      .then((info) => { if (!stop.signal.aborted && info.tiled) setTileInfo(info); }, () => undefined);
    return () => stop.abort();
  }, [tiles?.sectionId, tiles?.turns, width, height]); // eslint-disable-line

  const shownTiles = useMemo(() => {
    if (!tileInfo || !tiles || photo <= 0) return [];
    const dpr = typeof window !== 'undefined' ? Math.min(window.devicePixelRatio || 1, 2) : 1;
    return visibleTiles(tileInfo, view, boxSize, dpr).tiles;
  }, [tileInfo, tiles, view, boxSize, photo]);

  const local = (e: RPointer<SVGSVGElement>): XY => { const b = ref.current!.getBoundingClientRect(); return [e.clientX - b.left, e.clientY - b.top]; };
  const pointer = (e: RPointer<SVGSVGElement>): Pointer => { const [x, y] = local(e), v = now.current; return { at: [(x - v.x) / v.k, (y - v.y) / v.k], k: v.k, event: e }; };
  const by = (f: number) => { seen.current.whole = false; const b = ref.current!.getBoundingClientRect(); setView((v) => zoomAt(v, [b.width / 2, b.height / 2], f)); };
  const onKeyDown = (_e: RKeyboard<SVGSVGElement>) => { /* обработано глобально на window без фокус-ловушки кнопок */ };

  const imgFilter = brightness !== 100 || contrast !== 100 ? `brightness(${brightness}%) contrast(${contrast}%)` : undefined;
  const activeCursor = panning ? 'grabbing' : (panKey || panMode) ? 'grab' : cursor ?? 'grab';

  return <div className="canvas">
    <svg ref={ref} style={{ cursor: activeCursor }} tabIndex={0} role="application" onKeyDown={onKeyDown}
      onContextMenu={(e) => e.preventDefault()}
      onPointerDown={(e) => {
        if (e.pointerType === 'touch') {
          touches.current.set(e.pointerId, local(e));
          if (touches.current.size === 2) {
            // Двухпальцевый pinch-to-zoom отменяет текущий штрих инструмента и переходит в масштабирование.
            if (press.current?.mode === 'tool') onCancel?.();
            press.current = null;
            setPanning(false);
            const [a, b] = [...touches.current.values()];
            pinch.current = { dist: Math.max(1, Math.hypot(b[0] - a[0], b[1] - a[1])), mid: [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2] };
            ref.current!.setPointerCapture?.(e.pointerId);
            return;
          }
        }
        if (e.isPrimary === false) return;
        if (e.button === 1 || e.button === 2) e.preventDefault();
        if (e.button !== 0 && e.button !== 1 && e.button !== 2) return;
        ref.current!.setPointerCapture?.(e.pointerId); ref.current!.focus({ preventScroll: true });
        const panLock = space.current || panMode || e.button === 1 || e.button === 2;
        const tool = !panLock && e.button === 0 && (onDown?.(pointer(e)) ?? false);
        press.current = { start: local(e), view: now.current, mode: tool ? 'tool' : 'pan', moved: false, pointerId: e.pointerId, panLock };
        if (!tool) setPanning(true);
      }}
      onPointerMove={(e) => {
        const at = local(e);
        if (e.pointerType === 'touch' && touches.current.has(e.pointerId)) {
          touches.current.set(e.pointerId, at);
          if (touches.current.size === 2 && pinch.current) {
            const [a, b] = [...touches.current.values()];
            const d = Math.max(1, Math.hypot(b[0] - a[0], b[1] - a[1]));
            const mid: XY = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
            const ratio = d / pinch.current.dist;
            const dx = mid[0] - pinch.current.mid[0], dy = mid[1] - pinch.current.mid[1];
            pinch.current = { dist: d, mid };
            seen.current.whole = false;
            setView((v) => {
              const shifted = { ...v, x: v.x + dx, y: v.y + dy };
              return zoomAt(shifted, mid, ratio);
            });
            return;
          }
        }
        const p = press.current;
        if (p) {
          if (p.pointerId !== e.pointerId) return;
          if (!p.moved && Math.hypot(at[0] - p.start[0], at[1] - p.start[1]) > 4) p.moved = true;
          if (p.mode === 'pan' && p.moved) { seen.current.whole = false; setView({ ...p.view, x: p.view.x + at[0] - p.start[0], y: p.view.y + at[1] - p.start[1] }); }
        }
        if (!p || p.mode === 'tool') onMove?.(pointer(e));
      }}
      onPointerUp={(e) => {
        if (e.pointerType === 'touch') {
          touches.current.delete(e.pointerId);
          if (touches.current.size < 2) pinch.current = null;
        }
        const p = press.current;
        if (!p || p.pointerId !== e.pointerId) return;
        press.current = null;
        setPanning(false);
        if (p.mode === 'tool') onUp?.(pointer(e));
        if (!p.moved && !p.panLock && e.button === 0) onClick?.(pointer(e));
      }}
      onPointerCancel={(e) => {
        if (e.pointerType === 'touch') {
          touches.current.delete(e.pointerId);
          if (touches.current.size < 2) pinch.current = null;
        }
        const p = press.current;
        if (!p || p.pointerId !== e.pointerId) return;
        press.current = null;
        setPanning(false);
        if (p.mode === 'tool') { if (onCancel) onCancel(); else onUp?.(pointer(e)); }
      }}
      onDoubleClick={(e) => { if (!panMode) onDouble?.(pointer(e as unknown as RPointer<SVGSVGElement>)); }}>
      <g transform={`translate(${view.x},${view.y}) scale(${view.k})`}>
        <image href={image} width={width} height={height} preserveAspectRatio="none" opacity={photo} style={{ imageRendering: view.k > 3 ? 'pixelated' : 'auto', filter: imgFilter }} />
        {tiles && tileInfo && shownTiles.map((q) => (
          <image key={`${q.z}/${q.x}/${q.y}`}
            href={url(`/sections/${tiles.sectionId}/tiles/${q.z}/${q.x}/${q.y}.jpg?turns=${tiles.turns}&v=${tileInfo.sha}`)}
            x={q.dx} y={q.dy} width={q.dw} height={q.dh} preserveAspectRatio="none" opacity={photo}
            style={{ imageRendering: view.k > 3 ? 'pixelated' : 'auto', filter: imgFilter }} />
        ))}
        {children?.(view)}
      </g>
    </svg>
    {overlay && <canvas ref={layerRef} className="canvas-overlay" aria-hidden="true" />}
    <div className="canvas-tools">
      <Button small onClick={() => by(1.4)} aria-label={t('tool.zoomIn')} title={t('tool.zoomIn')}>+</Button>
      <Button small onClick={() => by(1 / 1.4)} aria-label={t('tool.zoomOut')} title={t('tool.zoomOut')}>−</Button>
      <Button small onClick={show}>{t('tool.fit')}</Button>
      {interactive && <Button small kind={panMode ? 'main' : 'plain'} aria-pressed={panMode} title={t('tool.panHint')} onClick={() => setPanMode(!panMode)}>{t('tool.pan')}</Button>}
      {panel && <Button small aria-expanded={panel.open} onClick={panel.toggle}>{t(panel.open ? 'panel.hide' : 'panel.show')}</Button>}
      {!ALONE && <Button small title={t('window.hint')} onClick={() => { if (draft.dirty) fail(new Error(t('window.save'))); else if (!openAlone(href)) fail(new Error(t('window.blocked'))); }}>{t('window.open')}</Button>}
    </div>
  </div>;
}
