import { url } from './api';
import type { View } from './geometry';

export const TILE_THRESHOLD = 4096;
const MAX_RENDERED_TILES = 64;

export interface TileLevel {
  z: number;
  width: number;
  height: number;
  cols: number;
  rows: number;
  scale: number;
}

export interface TileInfo {
  width: number;
  height: number;
  tile_size: number;
  max_level: number;
  tiled: boolean;
  turns: number;
  sha: string;
  levels: TileLevel[];
}

export interface VisibleTile {
  z: number;
  x: number;
  y: number;
  dx: number;
  dy: number;
  dw: number;
  dh: number;
}

/** Для крупных снимков (>4096 px) базовым фоном грузим лёгкий обзор 2048 px, а детализацию догружаем тайлами. */
export function overviewImageUrl(sectionId: string, width: number, height: number, turns: number, normalWidth = 4000): string {
  const w = Math.max(width, height) > TILE_THRESHOLD ? 2048 : normalWidth;
  return url(`/sections/${sectionId}/image?width=${w}&turns=${turns}`);
}

/** Подбирает уровень пирамиды и список видимых тайлов в координатах исходного снимка. */
export function visibleTiles(
  info: TileInfo,
  view: View,
  box: { width: number; height: number },
  dpr = 1,
): { z: number; tiles: VisibleTile[] } {
  if (!info.tiled || !info.levels.length || box.width <= 0 || box.height <= 0 || view.k <= 0) {
    return { z: 0, tiles: [] };
  }
  const effScale = Math.max(1e-6, view.k * Math.max(1, Math.min(dpr, 2)));
  let z = Math.max(0, Math.min(info.max_level, Math.ceil(Math.log2(effScale) + info.max_level)));

  // Видимая область в координатах полного (повёрнутого) изображения
  const vx0 = Math.max(0, -view.x / view.k);
  const vy0 = Math.max(0, -view.y / view.k);
  const vx1 = Math.min(info.width, (box.width - view.x) / view.k);
  const vy1 = Math.min(info.height, (box.height - view.y) / view.k);
  if (vx1 <= vx0 || vy1 <= vy0) return { z, tiles: [] };

  const ts = info.tile_size;
  while (z > 0) {
    const lvl = info.levels[z];
    const tx0 = Math.max(0, Math.floor((vx0 * lvl.scale) / ts));
    const ty0 = Math.max(0, Math.floor((vy0 * lvl.scale) / ts));
    const tx1 = Math.min(lvl.cols - 1, Math.floor(((vx1 * lvl.scale) - 1e-6) / ts));
    const ty1 = Math.min(lvl.rows - 1, Math.floor(((vy1 * lvl.scale) - 1e-6) / ts));
    const count = Math.max(0, tx1 - tx0 + 1) * Math.max(0, ty1 - ty0 + 1);
    if (count <= MAX_RENDERED_TILES) break;
    z -= 1;
  }

  const lvl = info.levels[z];
  const tx0 = Math.max(0, Math.floor((vx0 * lvl.scale) / ts));
  const ty0 = Math.max(0, Math.floor((vy0 * lvl.scale) / ts));
  const tx1 = Math.min(lvl.cols - 1, Math.floor(((vx1 * lvl.scale) - 1e-6) / ts));
  const ty1 = Math.min(lvl.rows - 1, Math.floor(((vy1 * lvl.scale) - 1e-6) / ts));

  const tiles: VisibleTile[] = [];
  for (let y = ty0; y <= ty1; y++) {
    for (let x = tx0; x <= tx1; x++) {
      const lx0 = x * ts;
      const ly0 = y * ts;
      const lx1 = Math.min(lvl.width, lx0 + ts);
      const ly1 = Math.min(lvl.height, ly0 + ts);
      const dx = lx0 / lvl.scale;
      const dy = ly0 / lvl.scale;
      const dw = Math.min(info.width - dx, (lx1 - lx0) / lvl.scale);
      const dh = Math.min(info.height - dy, (ly1 - ly0) / lvl.scale);
      if (dw > 0 && dh > 0) tiles.push({ z, x, y, dx, dy, dw, dh });
    }
  }
  return { z, tiles };
}
