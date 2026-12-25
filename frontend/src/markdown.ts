/**
 * Показ уроков. Перенесено из SmarTrain Learn (learn_ui/lesson.js): узлы создаются напрямую, innerHTML не используется.
 * Понимает заголовки, абзацы, списки, таблицы, код, рисунки из illustrations/, цитаты, врезки (> [!TIP] …),
 * сворачиваемые блоки (::: details …) и термины глоссария ([[id]] или [[id|текст]]).
 */
export type Glossary = Record<string, { term: string; definition: string }>;
interface Ctx { glossary: Glossary; asset: (path: string) => string; open?: (target: string) => void; used: Set<string>; terms: number }

const CALLOUTS: Record<string, [string, string]> = {
  ACTION: ['tip', 'Ваш ход'], NOTE: ['note', 'Важно'], TIP: ['tip', 'Совет'], WARNING: ['warning', 'Внимание'], EXAMPLE: ['example', 'Пример'], MISTAKE: ['mistake', 'Типичная ошибка'],
};
const IMAGE = /^!\[([^\]]*)\]\(([^)\s]+)\)\s*$/;
const ITEM = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/;
const TABLE = /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$/;

function el<K extends keyof HTMLElementTagNameMap>(tag: K, className = '', text?: string): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

const PYTHON: [string, RegExp][] = [
  ['com', /#[^\n]*/y],
  ['str', /[rRbBfF]{0,2}(?:"""[\s\S]*?"""|'''[\s\S]*?'''|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*')/y],
  ['kw', /\b(?:def|class|return|import|from|as|if|elif|else|for|while|in|not|and|or|is|None|True|False|with|try|except|finally|raise|lambda|yield|pass|break|continue|assert)\b/y],
  ['num', /\b\d+(?:\.\d+)?\b/y],
];
const SHELL: [string, RegExp][] = [['com', /#[^\n]*/y], ['str', /"(?:\\.|[^"\\\n])*"/y], ['kw', /\bspinalatlas\b/y], ['num', /(?<=\s)--?[\w-]+/y]];

function highlight(target: HTMLElement, code: string, language: string) {
  const rules = language === 'python' ? PYTHON : language === 'bash' ? SHELL : null;
  if (!rules) { target.textContent = code; return; }
  let i = 0, plain = '';
  const flush = () => { if (plain) target.append(plain); plain = ''; };
  while (i < code.length) {
    let hit: [string, string] | null = null;
    for (const [kind, re] of rules) { re.lastIndex = i; const m = re.exec(code); if (m?.[0]) { hit = [kind, m[0]]; break; } }
    if (hit) { flush(); target.append(el('span', `tok-${hit[0]}`, hit[1])); i += hit[1].length; } else {
      const word = /^[\p{L}\p{N}_]+/u.exec(code.slice(i, i + 64))?.[0].length ?? 1; // слово целиком, чтобы ключевые слова не находились внутри имён
      plain += code.slice(i, i + word); i += word;
    }
  }
  flush();
}

function term(id: string, label: string | undefined, ctx: Ctx): HTMLElement {
  const entry = ctx.glossary[id];
  const node = el('span', 'term', label || entry?.term || id);
  if (!entry) return node;
  node.tabIndex = 0;
  const tip = el('span', 'term-tip');
  tip.id = `term-${id}-${++ctx.terms}`; tip.setAttribute('role', 'tooltip'); tip.hidden = true;
  tip.append(el('strong', '', entry.term), ` — ${entry.definition}.`);
  node.setAttribute('aria-describedby', tip.id);
  const show = () => {
    tip.hidden = false;
    const r = node.getBoundingClientRect();
    tip.style.left = `${Math.max(10, Math.min(r.left, document.documentElement.clientWidth - tip.offsetWidth - 10))}px`;
    tip.style.top = `${r.bottom + tip.offsetHeight + 10 <= innerHeight ? r.bottom + 5 : Math.max(5, r.top - tip.offsetHeight - 5)}px`;
  };
  const hide = () => { tip.hidden = true; };
  for (const e of ['focus', 'mouseenter', 'click'] as const) node.addEventListener(e, show);
  node.addEventListener('blur', hide);
  node.addEventListener('mouseleave', () => { if (document.activeElement !== node) hide(); });
  node.addEventListener('keydown', (e) => { if (e.key === 'Escape') hide(); });
  node.append(tip);
  return node;
}

function inline(parent: HTMLElement, source: string, ctx: Ctx) {
  const re = /\[\[([a-z0-9_]+)(?:\\?\|([^\]]+))?\]\]|`([^`]+)`|\*\*([^*]+)\*\*|\*([^*\s][^*]*)\*|\[([^\]]+)\]\(([^)\s]+)\)/g;
  let at = 0, m: RegExpExecArray | null;
  while ((m = re.exec(source))) {
    if (m.index > at) parent.append(source.slice(at, m.index));
    if (m[1]) parent.append(term(m[1], m[2], ctx));
    else if (m[3]) parent.append(el('code', '', m[3]));
    else if (m[4]) { const n = el('strong'); inline(n, m[4], ctx); parent.append(n); } else if (m[5]) { const n = el('em'); inline(n, m[5], ctx); parent.append(n); }
    else if (m[6] && m[7].startsWith('app:')) { // страница программы: в панели урока — ссылка, на странице чтения — просто название
      const target = m[7].slice(4), open = ctx.open;
      if (!open) parent.append(el('strong', '', m[6]));
      else { const a = el('button', 'link', m[6]); a.type = 'button'; a.addEventListener('click', () => open(target)); parent.append(a); }
    } else if (m[6]) { const a = el('a', '', m[6]); if (/^https?:\/\//i.test(m[7])) { a.href = m[7]; a.target = '_blank'; a.rel = 'noopener noreferrer'; } parent.append(a); }
    at = re.lastIndex;
  }
  if (at < source.length) parent.append(source.slice(at));
}

const cells = (line: string) => line.trim().replace(/^\||\|$/g, '').split(/(?<!\\)\|(?![^[]*\]\])/).map((c) => c.trim());

function list(lines: string[], i: number, target: HTMLElement, ctx: Ctx): number {
  const first = ITEM.exec(lines[i])!;
  const box = el(/\d/.test(first[2]) ? 'ol' : 'ul');
  let last: HTMLElement | null = null;
  while (i < lines.length) {
    const m = ITEM.exec(lines[i]);
    if (m && m[1].length > first[1].length && last) { i = list(lines, i, last, ctx); continue; }
    if (m && m[1].length === first[1].length && /\d/.test(m[2]) === /\d/.test(first[2])) { last = el('li'); inline(last, m[3], ctx); box.append(last); i++; continue; }
    if (!m && lines[i].trim() && /^\s+/.test(lines[i]) && last) { last.append(' '); inline(last, lines[i].trim(), ctx); i++; continue; }
    break;
  }
  target.append(box);
  return i;
}

const starts = (s: string) => /^(#{1,4}\s|```|>|:::|\s*\|)/.test(s) || ITEM.test(s) || IMAGE.test(s);

function blocks(lines: string[], target: HTMLElement, ctx: Ctx) {
  let i = 0;
  while (i < lines.length) {
    const s = lines[i];
    if (!s.trim() || /^:::\s*$/.test(s)) { i++; continue; }
    const fence = /^```\s*([\w+-]*)/.exec(s);
    if (fence) {
      const body: string[] = [];
      for (i++; i < lines.length && !/^```\s*$/.test(lines[i]); i++) body.push(lines[i]);
      i++;
      const pre = el('pre', 'code'), code = el('code');
      highlight(code, body.join('\n'), fence[1]); pre.append(code); pre.tabIndex = 0; target.append(pre); continue;
    }
    const more = /^:::\s*details\s+(.+?)\s*$/.exec(s);
    if (more) {
      const body: string[] = [];
      for (i++; i < lines.length && !/^:::\s*$/.test(lines[i]); i++) body.push(lines[i]);
      const box = el('details', 'more'), head = el('summary');
      inline(head, more[1], ctx); box.append(head); blocks(body, box, ctx); target.append(box); continue;
    }
    const h = /^(#{1,4})\s+(.+)$/.exec(s);
    if (h) {
      const n = el(`h${Math.min(4, h[1].length)}` as 'h2');
      inline(n, h[2], ctx);
      const base = h[2].toLowerCase().replace(/[^\p{L}\p{N}]+/gu, '-'); let id = base, k = 2;
      while (ctx.used.has(id)) id = `${base}-${k++}`;
      ctx.used.add(id); n.id = id; target.append(n); i++; continue;
    }
    if (s.startsWith('>')) {
      const body: string[] = [];
      for (; i < lines.length && lines[i].startsWith('>'); i++) body.push(lines[i].replace(/^>\s?/, ''));
      const c = /^\[!([A-Z]+)\]\s*(.*)$/.exec(body[0]);
      if (c && CALLOUTS[c[1]]) {
        const box = el('aside', `callout callout-${CALLOUTS[c[1]][0]}`), head = el('p', 'callout-title');
        head.append(el('strong', '', `${CALLOUTS[c[1]][1]}. `)); inline(head, c[2], ctx); box.append(head); blocks(body.slice(1), box, ctx); target.append(box);
      } else { const q = el('blockquote'); blocks(body, q, ctx); target.append(q); }
      continue;
    }
    if (/^\s*\|/.test(s) && TABLE.test(lines[i + 1] ?? '')) {
      const wrap = el('div', 'scroll'), tab = el('table'), head = el('thead'), body = el('tbody');
      const row = (line: string, tag: 'th' | 'td') => { const r = el('tr'); for (const c of cells(line)) { const n = el(tag); inline(n, c, ctx); r.append(n); } return r; };
      head.append(row(s, 'th'));
      for (i += 2; i < lines.length && /^\s*\|/.test(lines[i]); i++) body.append(row(lines[i], 'td'));
      tab.append(head, body); wrap.append(tab); target.append(wrap); continue;
    }
    const img = IMAGE.exec(s);
    if (img) {
      const f = el('figure'), n = el('img');
      n.src = ctx.asset(img[2]); n.alt = img[1]; n.loading = 'lazy';
      const cap = el('figcaption'); inline(cap, img[1], ctx); f.append(n, cap); target.append(f); i++; continue;
    }
    if (ITEM.test(s)) { i = list(lines, i, target, ctx); continue; }
    const text = [s.trim()];
    for (i++; i < lines.length && lines[i].trim() && !starts(lines[i]); i++) text.push(lines[i].trim());
    const p = el('p'); inline(p, text.join(' '), ctx); target.append(p);
  }
}

export function renderLesson(target: HTMLElement, markdown: string, glossary: Glossary, asset: (path: string) => string, open?: (target: string) => void) {
  target.replaceChildren();
  blocks(markdown.split(/\r?\n/), target, { glossary, asset, open, used: new Set(), terms: 0 });
}
