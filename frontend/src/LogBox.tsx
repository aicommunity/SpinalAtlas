import { useEffect, useRef } from 'react';
import { copyText } from './copy';
import { useT } from './i18n';
import { Button, useNotice } from './ui';

/** Журнал с кнопками: выделить всё, скопировать, скачать файлом. Пока смотрят на конец, новые строки видны сами. */
export function LogBox({ text, href, tall }: { text: string; href: string; tall?: boolean }) {
  const t = useT();
  const { ok, fail } = useNotice();
  const box = useRef<HTMLPreElement>(null);
  const end = useRef(true);
  useEffect(() => { const b = box.current; if (b && end.current) b.scrollTop = b.scrollHeight; }, [text]);
  const all = () => { const s = getSelection(); if (!s || !box.current) return; box.current.focus({ preventScroll: true }); s.selectAllChildren(box.current); };
  return <div className="log-box"><div className="actions log-tools"><Button small disabled={!text} onClick={all}>{t('log.selectAll')}</Button>
    <Button small disabled={!text} onClick={() => void copyText(text).then(() => ok(t('copied')), () => fail(new Error(t('copyFailed'))))}>{t('copy')}</Button>
    <a className="btn btn-plain btn-small" href={href}>{t('log.download')}</a></div>
    <pre className={tall ? 'log log-tall' : 'log'} ref={box} tabIndex={0} aria-label={t('log.pick')} onScroll={(e) => { const b = e.currentTarget; end.current = b.scrollHeight - b.scrollTop - b.clientHeight < 80; }}
      onKeyDown={(e) => { if ((e.ctrlKey || e.metaKey) && e.code === 'KeyA') { e.preventDefault(); all(); } }}>{text || t('job.logEmpty')}</pre></div>;
}
