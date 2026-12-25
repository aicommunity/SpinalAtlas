/** Срез в отдельном окне: та же страница без меню и урока. Окно узнаёт себя по имени, поэтому остаётся таким и после перехода внутри него. */
const VIEW = 'spinalatlas-view';
export const ALONE = window.name.startsWith(VIEW);

/** false — браузер не дал открыть окно. Повторное открытие той же страницы возвращает к её окну. */
export function openAlone(href: string): boolean {
  const width = Math.round(screen.availWidth * 0.94), height = Math.round(screen.availHeight * 0.9);
  const at = `left=${Math.round((screen.availWidth - width) / 2)},top=${Math.round((screen.availHeight - height) / 3)}`;
  const w = window.open(href, VIEW + href.split('?')[0].replace(/\W+/g, '-'), `popup,width=${width},height=${height},${at}`);
  w?.focus();
  return !!w;
}

/** Есть ли на странице несохранённая правка: такую страницу чужие изменения не обновляют. */
export const draft = { dirty: false };

/** Окна одной программы сообщают друг другу, что данные изменились. Учебная копия и рабочая не смешиваются. */
const bus = typeof BroadcastChannel === 'undefined' ? null : new BroadcastChannel(location.pathname.startsWith('/training') ? 'spinalatlas-training' : 'spinalatlas');
const listeners = new Set<() => void>();
let timer = 0;
if (bus) bus.onmessage = () => { clearTimeout(timer); timer = window.setTimeout(() => { if (!draft.dirty) listeners.forEach((f) => f()); }, 200); };
/** Проверка чертежа и вход ничего не меняют: о них не сообщается. */
export const announce = (path: string) => { if (!/\/(check|snap|begin)$|^\/auth\//.test(path)) bus?.postMessage(path); };
export const onElsewhere = (f: () => void) => { listeners.add(f); return () => { listeners.delete(f); }; };
