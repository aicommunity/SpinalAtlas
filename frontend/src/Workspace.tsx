import { createContext, useContext, useState, type ReactNode } from 'react';

const Ctx = createContext<{ open: boolean; toggle: () => void } | null>(null);
/** Панель рядом со снимком: сам снимок показывает кнопку, которая её прячет. */
export const usePanel = () => useContext(Ctx);

/** Снимок и панель инструментов рядом. Панель можно спрятать, чтобы снимок занял всё место; выбор запоминается. */
export function Workspace({ canvas, children, kind = '' }: { canvas: ReactNode; children: ReactNode; kind?: string }) {
  const [open, setOpen] = useState(() => localStorage.getItem('spinalatlas.panel') !== '0');
  const toggle = () => { localStorage.setItem('spinalatlas.panel', open ? '0' : '1'); setOpen(!open); };
  return <Ctx.Provider value={{ open, toggle }}><div className="work-place"><div className={`editor ${kind}${open ? '' : ' editor-bare'}`}>{canvas}<aside className="tools" hidden={!open}>{children}</aside></div></div></Ctx.Provider>;
}
