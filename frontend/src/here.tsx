import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from 'react';
import { useT } from './i18n';

/** Проект, внутри которого сейчас человек: по нему раскрывается меню и строится путь над заголовком. */
export interface Here { id: string; name: string }
const Ctx = createContext<{ here: Here | null; set: (h: Here | null) => void }>({ here: null, set: () => {} });

export function HereProvider({ children }: { children: ReactNode }) {
  const [here, set] = useState<Here | null>(null);
  return <Ctx.Provider value={useMemo(() => ({ here, set }), [here])}>{children}</Ctx.Provider>;
}
export const useHere = () => useContext(Ctx).here;

/** Страница сообщает свой проект; уходя, забывает его. */
export function useProject(id?: string, name?: string) {
  const { set } = useContext(Ctx);
  useEffect(() => { if (!id || !name) return; set({ id, name }); return () => set(null); }, [id, name, set]);
}

export type Trail = [text: string, to: string][];
export const useProjectTrail = (id?: string, name?: string): Trail => { const t = useT(); return [[t('nav.projects'), '/projects'], ...(id && name ? [[name, `/projects/${id}`] as [string, string]] : [])]; };
