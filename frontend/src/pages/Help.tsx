import { useEffect, useRef, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { get } from '../api';
import { useT } from '../i18n';
import { renderLesson } from '../markdown';
import { Loaded, Page, useLoad } from '../ui';

interface Article { id: string; title: string; text: string }

function Body({ text }: { text: string }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => { renderLesson(ref.current!, text, {}, (p) => p); }, [text]);
  return <div ref={ref} className="lesson" />;
}

/** Справка: короткие статьи по страницам программы, с поиском по словам. */
export function HelpPage() {
  const { topic = '' } = useParams();
  const t = useT();
  const [words, setWords] = useState('');
  const state = useLoad((s) => get<Article[]>('/help', s), []);
  return <Loaded state={state}>{(all) => {
    const q = words.trim().toLowerCase(), found = q ? all.filter((a) => `${a.title} ${a.text}`.toLowerCase().includes(q)) : all, one = all.find((a) => a.id === topic);
    return <Page title={one?.title ?? t('nav.help')} trail={one && [[t('nav.help'), '/help']]}><div className="help"><nav aria-label={t('help.topics')}><input type="search" value={words} placeholder={t('help.search')} aria-label={t('help.search')} onChange={(e) => setWords(e.target.value)} />
      {found.map((a) => <Link key={a.id} to={`/help/${a.id}`} className={a.id === topic ? 'nav-link active' : 'nav-link'}>{a.title}</Link>)}{!found.length && <p className="hint">{t('help.none')}</p>}</nav>
      <div>{one ? <Body text={one.text} /> : <p className="lead">{t('help.intro')}</p>}</div></div></Page>;
  }}</Loaded>;
}
