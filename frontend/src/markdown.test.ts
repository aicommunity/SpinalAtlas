import { describe, expect, it } from 'vitest';
import { renderLesson } from './markdown';

const show = (md: string) => { const d = document.createElement('div'); renderLesson(d, md, { gray: { term: 'Серое вещество', definition: 'внутренняя часть' } }, (p) => `/a/${p}`); return d; };
describe('уроки', () => {
  it('не исполняет разметку HTML', () => { const d = show('Текст <img src=x onerror=alert(1)> и <script>1</script>'); expect(d.querySelector('img,script')).toBeNull(); expect(d.textContent).toContain('<script>'); });
  it('ссылка ведёт только в интернет', () => { const a = show('[x](javascript:alert(1)) и [y](https://a.b)').querySelectorAll('a'); expect(a[0].hasAttribute('href')).toBe(false); expect(a[1].href).toBe('https://a.b/'); });
  it('термин с подсказкой внутри таблицы', () => {
    const d = show('| а | б |\n|---|---|\n| [[gray|серое]] | 1 |');
    expect(d.querySelectorAll('td')).toHaveLength(2); expect(d.querySelector('.term')!.firstChild!.textContent).toBe('серое'); expect(d.querySelector('.term-tip')!.textContent).toContain('внутренняя часть');
  });
  it('врезка, список и код', () => {
    const d = show('> [!TIP] Заголовок\n> Текст\n\n1. раз\n2. два\n\n```python\nfor x in y: pass\n```');
    expect(d.querySelector('.callout-tip')!.textContent).toContain('Совет. Заголовок'); expect(d.querySelectorAll('ol li')).toHaveLength(2); expect(d.querySelectorAll('.tok-kw')).toHaveLength(3);
  });
});
