import { createContext, useCallback, useContext, useEffect, useRef, useState, type ButtonHTMLAttributes, type ReactNode } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { ApiError, type JobState } from './api';
import { copyText } from './copy';
import type { Trail } from './here';
import { topicOf } from './topics';
import { useT, type Key } from './i18n';
import { onElsewhere } from './windows';

export function Button({ kind = 'plain', small, className = '', type = 'button', ...rest }: ButtonHTMLAttributes<HTMLButtonElement> & { kind?: 'main' | 'plain' | 'danger' | 'quiet'; small?: boolean }) {
  return <button type={type} className={`btn btn-${kind}${small ? ' btn-small' : ''} ${className}`} {...rest} />;
}

/** trail — путь до страницы: проекты, проект, срез. Название страницы попадает и во вкладку браузера. work — страница со снимком; fit — строго в высоту окна браузера без внешней прокрутки. */
export function Page({ title, mark, actions, children, wide, work, fit, trail }: { title: string; mark?: ReactNode; actions?: ReactNode; children: ReactNode; wide?: boolean; work?: boolean; fit?: boolean; trail?: Trail }) {
  const t = useT();
  const topic = topicOf(useLocation().pathname);
  useEffect(() => { document.title = `${title} — SpinalAtlas`; return () => { document.title = 'SpinalAtlas'; }; }, [title]);
  const cls = work ? (fit ? 'page page-work page-fit' : 'page page-work') : wide ? 'page page-wide' : 'page';
  return <div className={cls}>
    {trail && trail.length > 0 && <nav className="trail" aria-label={t('nav.trail')}>{trail.map(([text, to]) => <span key={to}><Link to={to}>{text}</Link> / </span>)}</nav>}
    <header className="page-head"><h1>{title}{mark && <> {mark}</>}</h1><div className="actions">{actions}{topic && <Link className="btn btn-quiet help-link" to={`/help/${topic}`} title={t('nav.help')} aria-label={t('help.page')}>?</Link>}</div></header>
    {children}
  </div>;
}

export function Field({ label, hint, error, children }: { label: string; hint?: string; error?: string; children: ReactNode }) {
  return <label className="field"><span className="field-label">{label}</span>{children}
    {error ? <span className="field-error">{error}</span> : hint ? <span className="field-hint">{hint}</span> : null}</label>;
}

export function StateMark({ state }: { state: JobState }) {
  const t = useT();
  return <span className={`mark mark-${state}`}>{t(`state.${state}` as Key)}</span>;
}

export function Dialog({ title, onClose, children, actions }: { title: string; onClose: () => void; children: ReactNode; actions?: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  const t = useT();
  useEffect(() => { const d = ref.current!; if (!d.open) d.showModal?.(); return () => d.close?.(); }, []);
  return <dialog ref={ref} className="dialog" onCancel={(e) => { e.preventDefault(); onClose(); }}>
    <header><h2>{title}</h2><Button kind="quiet" small onClick={onClose} aria-label={t('close')}>✕</Button></header>
    <div className="dialog-body">{children}</div>
    {actions && <footer>{actions}</footer>}
  </dialog>;
}

/** Неблокирующее доступное окно подтверждения вместо window.confirm(). */
export function ConfirmDialog({ title, message, confirmLabel, danger, busy, onConfirm, onCancel }: {
  title: string; message: string; confirmLabel?: string; danger?: boolean; busy?: boolean; onConfirm: () => void; onCancel: () => void;
}) {
  const t = useT();
  return <Dialog title={title} onClose={onCancel} actions={<>
    <Button disabled={busy} onClick={onCancel}>{t('cancel')}</Button>
    <Button kind={danger ? 'danger' : 'main'} disabled={busy} onClick={onConfirm}>{confirmLabel ?? t('yes')}</Button>
  </>}><p>{message}</p></Dialog>;
}

type Notice = { id: number; text: string; bad: boolean };
const Notices = createContext<{ ok: (s: string) => void; fail: (e: unknown) => void }>({ ok: () => {}, fail: () => {} });
export const useNotice = () => useContext(Notices);

export function NoticeProvider({ children }: { children: ReactNode }) {
  const [list, setList] = useState<Notice[]>([]);
  const ref = useRef<HTMLDivElement>(null);
  const t = useT();
  const n = useRef(0);
  const push = useCallback((text: string, bad: boolean) => {
    const id = ++n.current;
    setList((l) => [...l.filter((q) => q.text !== text), { id, text, bad }]);
    setTimeout(() => setList((l) => l.filter((q) => q.id !== id)), bad ? 9000 : 3000);
  }, []);
  const ok = useCallback((s: string) => push(s, false), [push]);
  const fail = useCallback((e: unknown) => push(errorText(e, t('app.offline')), true), [push, t]);
  useEffect(() => {
    const el = ref.current as (HTMLDivElement & { showPopover?: () => void; hidePopover?: () => void }) | null;
    if (!el || typeof el.showPopover !== 'function') return;
    if (!el.hasAttribute('popover')) el.setAttribute('popover', 'manual');
    try {
      if (list.length > 0) {
        if (!el.matches(':popover-open')) el.showPopover();
      } else if (el.matches(':popover-open')) {
        el.hidePopover();
      }
    } catch { /* fallback to fixed z-index */ }
  }, [list.length]);
  return <Notices.Provider value={{ ok, fail }}>{children}
    <div ref={ref} className="notices" aria-live="polite">{list.map((q) => <div key={q.id} className={q.bad ? 'notice notice-bad' : 'notice'} role={q.bad ? 'alert' : 'status'}>{q.text}</div>)}</div>
  </Notices.Provider>;
}

export const errorText = (e: unknown, offline: string) => (e instanceof ApiError && e.status === 0 ? offline : e instanceof Error ? e.message : String(e));

/** Загружает данные и при every > 0 обновляет их, пока вкладка видна. */
export function useLoad<R>(load: (signal: AbortSignal) => Promise<R>, deps: unknown[], every: number | ((r: R) => number) = 0) {
  const [data, setData] = useState<R>();
  const [error, setError] = useState<unknown>();
  const [turn, setTurn] = useState(0);
  const fn = useRef(load); fn.current = load;
  const period = useRef(every); period.current = every;
  useEffect(() => { setData(undefined); setError(undefined); /* другая страница — прежние данные не показывать */ }, deps); // eslint-disable-line
  useEffect(() => {
    const stop = new AbortController();
    let timer = 0;
    const run = async () => {
      let wait = 0;
      try {
        if (document.hidden) wait = 1000;
        else {
          const r = await fn.current(stop.signal);
          if (stop.signal.aborted) return;
          setData(r); setError(undefined);
          wait = typeof period.current === 'function' ? period.current(r) : period.current;
        }
      } catch (e) {
        if (stop.signal.aborted) return;
        setError(e);
        wait = period.current ? 3000 : 0;
      }
      if (wait) timer = window.setTimeout(run, wait);
    };
    void run();
    return () => { stop.abort(); clearTimeout(timer); };
  }, [...deps, turn]); // eslint-disable-line
  useEffect(() => onElsewhere(() => setTurn((n) => n + 1)), []); // то же могли изменить в соседнем окне
  return { data, error, reload: useCallback(() => setTurn((n) => n + 1), []) };
}

export function Loaded<R>({ state, children }: { state: { data?: R; error?: unknown }; children: (r: R) => ReactNode }) {
  const t = useT();
  if (state.data !== undefined) {
    return <>
      {state.error ? <p className="warning poll-offline" role="status">{t('app.pollOffline', { error: errorText(state.error, t('app.offline')) })}</p> : null}
      {children(state.data)}
    </>;
  }
  if (state.error) return <p className="problem">{errorText(state.error, t('app.offline'))}</p>;
  return <p className="hint">{t('app.loading')}</p>;
}

export function CopyBox({ text }: { text: string }) {
  const t = useT();
  const { fail } = useNotice();
  const [done, setDone] = useState(false);
  return <div className="copybox"><code>{text}</code><Button small onClick={() => void copyText(text).then(() => { setDone(true); setTimeout(() => setDone(false), 1500); }, () => fail(new Error(t('copyFailed'))))}>{done ? t('copied') : t('copy')}</Button></div>;
}
