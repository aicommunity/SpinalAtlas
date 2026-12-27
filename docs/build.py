"""Собрать документацию в HTML, который открывается без сервера: python docs/build.py ПАПКА

Страницы и порядок — в docs/pages.toml. Ссылки на соседние .md превращаются в .html, битая ссылка останавливает сборку.
"""
from __future__ import annotations

import html
import posixpath
import re
import shutil
import sys
from pathlib import Path

import markdown

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    import tomli as tomllib

HERE = Path(__file__).resolve().parent
HELP = HERE.parent / "spinalatlas" / "help"
CSS = """:root{--bg:#f7f9f9;--panel:#fff;--ink:#17262b;--soft:#5a6c72;--line:#d6dfe1;--accent:#0b5d74;--code:#eef3f4;--warn:#fff4d6}
@media(prefers-color-scheme:dark){:root{--bg:#12191c;--panel:#1a2327;--ink:#e4ecee;--soft:#9db0b6;--line:#33434a;--accent:#7cc4d8;--code:#223036;--warn:#3d3417}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.6 'Segoe UI',system-ui,sans-serif;display:grid;grid-template-columns:270px minmax(0,1fr);min-height:100vh}
nav{border-right:1px solid var(--line);background:var(--panel);padding:1.2rem 1rem;font-size:.95rem}nav h2{font-size:.8rem;color:var(--soft);margin:1.2rem 0 .3rem}nav a{display:block;padding:.25rem .5rem;border-radius:6px;color:inherit;text-decoration:none}nav a:hover,nav a.on{background:var(--code)}nav .home{font-weight:700;font-size:1.05rem}
main{padding:1.6rem 2.4rem 4rem;max-width:900px}a{color:var(--accent)}h1{line-height:1.25}h2{margin-top:2.2rem}pre{background:var(--code);padding:.8rem 1rem;border-radius:8px;overflow:auto}code{background:var(--code);padding:.08em .3em;border-radius:4px;font:.92em Consolas,'DejaVu Sans Mono',monospace}pre code{padding:0}
table{border-collapse:collapse;display:block;overflow-x:auto;margin:1rem 0}th,td{border-bottom:1px solid var(--line);padding:.45rem .9rem .45rem 0;text-align:left;vertical-align:top}blockquote{margin:1rem 0;padding:.3rem 1rem;background:var(--warn);border-radius:8px}img{max-width:100%;border:1px solid var(--line);border-radius:8px;background:#fff}.toc{color:var(--soft);font-size:.95rem}.toc ul{margin:.2rem 0;padding-left:1.2rem}
@media(max-width:800px){body{display:block}nav{border:0;border-bottom:1px solid var(--line)}main{padding:1rem}}@media print{nav{display:none}body{display:block}}"""


def source(page: str) -> Path:
    """Статьи справки лежат в пакете: их показывает и сама программа."""
    return HELP / page.removeprefix("help/") if page.startswith("help/") else HERE / page


def slug(value: str, separator: str) -> str:
    return re.sub(r"[^\w]+", separator, value.lower(), flags=re.UNICODE).strip(separator)


def build(out: Path) -> int:
    groups = tomllib.loads((HERE / "pages.toml").read_text(encoding="utf-8"))["groups"]
    pages = [p for g in groups for p in g["pages"]]
    known = {p.relative_to(HERE).as_posix() for p in HERE.rglob("*.md")} | {f"help/{p.name}" for p in HELP.glob("*.md")}
    if known != set(pages):
        raise SystemExit(f"pages.toml и папка docs расходятся: {sorted(known ^ set(pages))}")
    out.mkdir(parents=True, exist_ok=True)
    text = {p: source(p).read_text(encoding="utf-8") for p in pages}
    destinations = {source(p).resolve(): p for p in pages}
    title = {p: re.search(r"^# (.+)$", t, re.M).group(1) for p, t in text.items()}
    bodies, anchors = {}, {}
    for p in pages:
        md = markdown.Markdown(extensions=["tables", "fenced_code", "toc", "sane_lists"], extension_configs={"toc": {"slugify": slug, "toc_depth": "2-3"}})
        bodies[p] = md.convert(text[p]), md.toc
        anchors[p] = set(re.findall(r'id="([^"]+)"', bodies[p][0]))
    bad, pictures = [], set()

    def link(m, page):
        url = html.unescape(m.group(2))
        if re.match(r"[a-z]+:", url):
            return m.group(0)
        path, _, anchor = url.partition("#")
        # Markdown ссылается на настоящие исходники в Git. В HTML у справки отдельная папка help/.
        file = (source(page).parent / path if path else source(page)).resolve()
        if target := destinations.get(file):
            if anchor and anchor not in anchors[target]:
                bad.append(f"{page}: нет раздела {url}")
            to = posixpath.relpath(target[:-3] + ".html", posixpath.dirname(page) or ".") if path else ""
            return f'{m.group(1)}="{to}{"#" + anchor if anchor else ""}"'
        if not file.is_file() or file.suffix == ".md":
            bad.append(f"{page}: нет файла {url}")
            return m.group(0)
        pictures.add(file)  # рисунки общие с курсом: в собранной документации лежат рядом
        return f'{m.group(1)}="{"../" * page.count("/")}img/{file.name}"'
    for p in pages:
        body = re.sub(r'(href|src)="([^"]*)"', lambda m, p=p: link(m, p), bodies[p][0])
        up = "../" * p.count("/")
        menu = "".join((f"<h2>{html.escape(g['title'])}</h2>" if g["title"] else "") + "".join(
            f'<a href="{up}{q[:-3]}.html"{" class=on" if q == p else ""}>{html.escape(title[q])}</a>' for q in g["pages"]) for g in groups)
        toc = bodies[p][1] if bodies[p][1].count("<li>") > 3 else ""
        f = out / f"{p[:-3]}.html"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(f'<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>{html.escape(title[p])} — SpinalAtlas</title>'
                     f'<link rel="stylesheet" href="{up}style.css"><nav><a class="home" href="{up}index.html">SpinalAtlas</a>{menu}</nav><main>{body.replace("</h1>", "</h1>" + toc, 1)}</main></html>', encoding="utf-8")
    if bad:
        raise SystemExit("\n".join(bad))
    (out / "style.css").write_text(CSS, encoding="utf-8")
    (out / "img").mkdir(exist_ok=True)
    for p in pictures:
        shutil.copy2(p, out / "img" / p.name)
    return len(pages)


if __name__ == "__main__":
    print(f"страниц: {build(Path(sys.argv[1]))}")
