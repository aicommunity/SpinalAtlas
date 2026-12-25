/** Скопировать текст. Когда программу открывают с другого компьютера по http, браузер не даёт navigator.clipboard — тогда по-старому, через поле. */
export async function copyText(text: string): Promise<void> {
  if (navigator.clipboard && isSecureContext) return navigator.clipboard.writeText(text);
  const area = document.createElement('textarea'), was = document.activeElement as HTMLElement | null;
  area.value = text; area.style.position = 'fixed'; area.style.opacity = '0';
  (document.querySelector('dialog[open]') ?? document.body).append(area);
  area.select();
  const done = document.execCommand('copy');
  area.remove(); was?.focus?.();
  if (!done) throw new Error('copy');
}
