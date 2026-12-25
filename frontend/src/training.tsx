import { useCallback, useEffect, useState } from 'react';
import { get, post } from './api';
import { useT } from './i18n';
import { Button, useNotice } from './ui';

export interface Stage { state: 'off' | 'starting' | 'preparing' | 'ready' | 'failed'; text: string; unit: string | null; alive: boolean; links?: Record<string, string>; start?: string; files?: string[] }

/** Открыть урок в учебной копии: запуск и подготовка материалов занимают от секунд до минуты, ход виден. */
export function useBegin(onReady: (s: Stage) => void) {
  const { fail } = useNotice();
  const [stage, setStage] = useState<Stage>();
  const [unit, setUnit] = useState('');
  const [asking, setAsking] = useState(false);
  // Спрашивать о ходе можно только после ответа о запуске: раньше сервер честно скажет, что копия выключена
  const begin = useCallback(async (uid: string) => { try { setAsking(true); setStage(undefined); setStage(await post<Stage>(`/learn/units/${uid}/begin`)); setUnit(uid); } catch (e) { fail(e); } finally { setAsking(false); } }, [fail]);
  useEffect(() => {
    if (!unit) return;
    let live = true, timer = 0;
    const look = async () => {
      try {
        const s = await get<Stage>('/learn/training');
        if (!live) return;
        setStage(s);
        if (s.state === 'ready' && s.unit === unit) { setUnit(''); onReady(s); return; }
        if (s.state === 'failed' || s.state === 'off') { setUnit(''); fail(new Error(s.text)); return; }
      } catch (e) { if (live) { setUnit(''); fail(e); } return; }
      timer = window.setTimeout(() => void look(), 500);
    };
    void look();
    return () => { live = false; clearTimeout(timer); };
  }, [unit, fail]); // eslint-disable-line
  return { begin, busy: asking || !!unit, text: asking || unit ? stage?.text ?? '' : '' };
}

export const enter = (s: Stage) => { location.assign(`/training${s.start}`); };

/** Копия остановилась сама, пока ученик отсутствовал: сделанное сохранилось, её нужно только поднять. */
export function Wake() {
  const t = useT();
  const [unit, setUnit] = useState<string | null>();
  useEffect(() => { get<Stage>('/learn/training').then((s) => setUnit(s.unit), () => setUnit(null)); }, []);
  const { begin, busy, text } = useBegin(() => location.reload());
  return <div className="gate"><section className="card gate-card"><h1>{t('training.asleep')}</h1><p>{t('training.asleepText')}</p>{busy && <p className="note" role="status">{text}</p>}
    <div className="actions">{unit && <Button kind="main" disabled={busy} onClick={() => void begin(unit)}>{t('training.wake')}</Button>}<a className="btn btn-plain" href="/learn">{t('training.toList')}</a></div></section></div>;
}
