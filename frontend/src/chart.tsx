import { useState, type ReactNode } from 'react';

/** Круглые деления от нуля до значения не меньше max. */
export function ticks(max: number, about = 4): number[] {
  if (!(max > 0)) return [0, 1];
  const rough = max / about, p = 10 ** Math.floor(Math.log10(rough)), step = [1, 2, 2.5, 5, 10].map((k) => k * p).find((s) => s >= rough * 0.999)!;
  const out = [0];
  while (out[out.length - 1] < max * 0.999) out.push(Number((out.length * step).toPrecision(12)));
  return out;
}

/** Подпись деления: без лишних нулей. */
export const tick = (v: number, share = false) => (share ? `${Math.round(v * 1000) / 10} %` : v.toLocaleString('ru', { maximumFractionDigits: 3 }));

/** Подсказка у курсора и при переходе клавишей Tab. Отметки меньше области, на которую наводят. */
export function Plot({ width, height, label, children }: { width: number; height: number; label: string; children: (tip: (text: ReactNode, x: number, y: number) => { onPointerEnter: () => void; onPointerLeave: () => void; onFocus: () => void; onBlur: () => void; tabIndex: number }) => ReactNode }) {
  const [tip, setTip] = useState<{ text: ReactNode; x: number; y: number }>();
  const bind = (text: ReactNode, x: number, y: number) => ({ onPointerEnter: () => setTip({ text, x, y }), onPointerLeave: () => setTip(undefined), onFocus: () => setTip({ text, x, y }), onBlur: () => setTip(undefined), tabIndex: 0 });
  return <div className="plot" style={{ maxWidth: width }}><svg viewBox={`0 0 ${width} ${height}`} role="group" aria-label={label}>{children(bind)}</svg>
    {tip && <div className="plot-tip" role="status" style={{ left: `${(tip.x / width) * 100}%`, top: `${(tip.y / height) * 100}%`, transform: `translate(${tip.x > width * 0.6 ? 'calc(-100% - 12px)' : '12px'}, -50%)` }}>{tip.text}</div>}</div>;
}
