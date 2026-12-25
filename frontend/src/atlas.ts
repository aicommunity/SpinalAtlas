import { get } from './api';

/** Какой атлас стоит на сервере. Сегменты и вид берутся из него: у другого вида их другое число. */
export const atlas = { species: '', segments: [] as string[] };

export const loadAtlas = () => get<{ species: string; segments: string[] }>('/atlas/about').then((a) => { atlas.species = a.species; atlas.segments = a.segments; }, () => undefined);

/** Вид животного указан, и он не тот, по которому сделан атлас. */
export const otherSpecies = (species: string | undefined, of = atlas.species) => !!species?.trim() && !!of && species.trim().toLowerCase() !== of.toLowerCase();
