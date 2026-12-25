/** Контрольная сумма и запись плотности точек: без неё редакторы считают PNG рисунком на 72 точки на дюйм. */
const table = Array.from({ length: 256 }, (_, n) => { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; return c >>> 0; });
const crc = (b: Uint8Array) => { let c = 0xffffffff; for (const v of b) c = table[(c ^ v) & 255] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0; };

export function withDpi(png: Uint8Array, dpi: number): Uint8Array {
  const chunk = new Uint8Array(21), v = new DataView(chunk.buffer), per = Math.round(dpi / 0.0254);
  v.setUint32(0, 9); chunk.set([112, 72, 89, 115], 4); v.setUint32(8, per); v.setUint32(12, per); chunk[16] = 1;
  v.setUint32(17, crc(chunk.subarray(4, 17)));
  const out = new Uint8Array(png.length + 21);
  out.set(png.subarray(0, 33)); out.set(chunk, 33); out.set(png.subarray(33), 54); // сразу после заголовка IHDR
  return out;
}

/** Рисует SVG в PNG с заданной плотностью. Размер берётся из самого рисунка, в миллиметрах. */
export async function rasterize(svg: string, dpi = 300): Promise<Blob> {
  const size = /width="([\d.]+)mm" height="([\d.]+)mm"/.exec(svg);
  if (!size) throw new Error('svg');
  const [w, h] = [Number(size[1]), Number(size[2])].map((mm) => Math.round((mm / 25.4) * dpi));
  const link = URL.createObjectURL(new Blob([svg.replace(size[0], `width="${w}" height="${h}"`)], { type: 'image/svg+xml' }));
  try {
    const img = new Image();
    img.src = link;
    await img.decode();
    const c = document.createElement('canvas');
    c.width = w; c.height = h;
    const g = c.getContext('2d')!;
    g.fillStyle = '#fff'; g.fillRect(0, 0, w, h); g.drawImage(img, 0, 0, w, h);
    const blob = await new Promise<Blob>((ok, no) => c.toBlob((b) => (b ? ok(b) : no(new Error('png'))), 'image/png'));
    return new Blob([withDpi(new Uint8Array(await blob.arrayBuffer()), dpi) as BlobPart], { type: 'image/png' });
  } finally { URL.revokeObjectURL(link); }
}

export function saveAs(blob: Blob, name: string) {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob); a.download = name;
  document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 10000);
}
