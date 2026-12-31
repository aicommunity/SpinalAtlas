import { createContext, useContext, useState, type ReactNode } from 'react';

const Ctx = createContext<{ open: boolean; toggle: () => void } | null>(null);
/** Панель рядом со снимком: сам снимок показывает кнопку, которая её прячет. */
export const usePanel = () => useContext(Ctx);

/** Снимок и панель инструментов рядом. В редакторах панель всегда открыта по умолчанию; в просмотре выбор запоминается отдельно. */
export function Workspace({ canvas, children, kind = '' }: { canvas: ReactNode; children: ReactNode; kind?: string }) {
  const isViewer = kind === 'whole' || kind === 'result';
  const [open, setOpen] = useState(() => (isViewer ? localStorage.getItem('spinalatlas.panel.view') !== '0' : true));
  const toggle = () => {
    const next = !open;
    if (isViewer) localStorage.setItem('spinalatlas.panel.view', next ? '1' : '0');
    setOpen(next);
  };
  return <Ctx.Provider value={{ open, toggle }}><div className="work-place"><div className={`editor ${kind}${open ? '' : ' editor-bare'}`}>{canvas}<aside className="tools" hidden={!open}>{children}</aside></div></div></Ctx.Provider>;
}
