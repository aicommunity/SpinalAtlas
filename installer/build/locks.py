"""Закреплённые пакеты Windows x64, CPython 3.13: списки с контрольными суммами и папки с колёсами.

    python installer/build/locks.py client|cpu|cuda [--restore | --refresh]

Без ключей только проверяет папку. --restore загружает строго по списку, --refresh обновляет сам список.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit
from urllib.request import Request, urlopen

from common import CACHE, INSTALLER, fail, say, sha256

LOCKS, WHEELHOUSE = INSTALLER / "locks", CACHE / "wheelhouse"
PROFILES = {"client": None, "cpu": "https://download.pytorch.org/whl/cpu", "cuda": "https://download.pytorch.org/whl/cu126"}
AGENT = {"User-Agent": "installer-lock-refresh"}


def identity(path: Path) -> tuple[str, str]:
    from packaging.utils import canonicalize_name, parse_wheel_filename
    name, version, *_ = parse_wheel_filename(path.name)
    return canonicalize_name(name), str(version)


def lock_path(profile: str) -> Path:
    return LOCKS / f"{profile}.lock"


def read_lock(profile: str) -> dict[str, str]:
    out = {}
    for line in lock_path(profile).read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            name, sep, digest = line.partition(" --hash=sha256:")
            if not sep or "==" not in name or len(digest) != 64:
                raise ValueError(f"некорректная строка {lock_path(profile).name}: {line}")
            out[name] = digest
    return out


def verify(profile: str) -> list[Path]:
    """Колёса профиля. Ошибка, если папка и список расходятся."""
    want = read_lock(profile)
    files = sorted((WHEELHOUSE / profile).glob("*.whl"), key=lambda p: p.name.casefold())
    with ThreadPoolExecutor(8) as pool:
        got = {"{}=={}".format(*identity(p)): h for p, h in zip(files, pool.map(sha256, files))}
    if got != want or len(files) != len(want):
        diff = sorted(k for k in {*got, *want} if got.get(k) != want.get(k))
        raise ValueError(f"папка колёс {profile} не совпадает со списком: {diff}. Нужен --restore")
    return files


class _Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.found: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.found += [v for k, v in attrs if k == "href" and v]


def official_url(path: Path, index: str | None) -> str:
    """Адрес именно этого файла у издателя, сверенный по контрольной сумме."""
    name, version = identity(path)
    want = sha256(path)
    if "+" in version:
        page = f"{index}/{name}/"
        links = _Links()
        with urlopen(Request(page, headers=AGENT), timeout=60) as r:
            links.feed(r.read().decode("utf-8"))
        for href in links.found:
            url = urljoin(page, href)
            if unquote(urlsplit(url).path.rpartition("/")[2]) == path.name:
                digest = urlsplit(url).fragment.partition("sha256=")[2]
                if digest and digest != want:
                    raise ValueError(f"другая контрольная сумма у издателя: {path.name}")
                return url.partition("#")[0]
    else:
        with urlopen(Request(f"https://pypi.org/pypi/{name}/{version}/json", headers=AGENT), timeout=60) as r:
            for f in json.load(r)["urls"]:
                if f["filename"] == path.name:
                    if f["digests"]["sha256"] != want:
                        raise ValueError(f"другая контрольная сумма у издателя: {path.name}")
                    return f["url"]
    raise FileNotFoundError(f"издатель не публикует {path.name}")


def download_command(profile: str, new: Path, *, refresh: bool) -> list[str]:
    index = PROFILES[profile]
    requirements = LOCKS / f"{profile}.in" if refresh else lock_path(profile)
    return [sys.executable, "-E", "-s", "-m", "pip", "download", "--only-binary=:all:", "--disable-pip-version-check", "--progress-bar", "off",
            "--index-url", "https://pypi.org/simple", *(["--extra-index-url", index] if index else []), "--dest", str(new),
            *([] if refresh else ["--require-hashes", "--no-deps"]), "-r", str(requirements)]


def download(profile: str, *, refresh: bool) -> list[Path]:
    if sys.version_info[:2] != (3, 13) or sys.platform != "win32":
        raise RuntimeError("списки обновляются на CPython 3.13 x64 Windows")
    index = PROFILES[profile]
    WHEELHOUSE.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f"{profile}-", dir=CACHE) as t:
        new = Path(t) / "wheels"
        new.mkdir()
        cmd = download_command(profile, new, refresh=refresh)
        env = {k: v for k, v in os.environ.items() if not k.startswith("PIP_")}
        if subprocess.run(cmd, env=env).returncode:
            raise RuntimeError(f"pip не собрал профиль {profile}")
        wheels = sorted(new.glob("*.whl"), key=lambda p: p.name.casefold())
        if not refresh and (len(wheels) != len(read_lock(profile)) or {"==".join(identity(w)): sha256(w) for w in wheels} != read_lock(profile)):
            raise RuntimeError(f"загруженные колёса не соответствуют {profile}.lock")
        with ThreadPoolExecutor(12) as pool:
            urls = dict(zip((w.name for w in wheels), pool.map(lambda w: official_url(w, index), wheels)))
        rows = [f"{'=='.join(identity(w))} --hash=sha256:{sha256(w)}" for w in wheels]
        (new / "urls.json").write_text(json.dumps(urls, indent=1, sort_keys=True), encoding="utf-8")
        target, previous = WHEELHOUSE / profile, Path(t) / "previous"
        if target.exists():
            target.rename(previous)
        try:
            new.rename(target)
        except OSError:
            if previous.exists():
                previous.rename(target)
            raise
    if refresh:
        lock_path(profile).write_text("# Создано installer/build/locks.py --refresh, вручную не править.\n" + "\n".join(rows) + "\n", encoding="utf-8", newline="\n")
    return verify(profile)


def urls(profile: str) -> dict[str, str]:
    return json.loads((WHEELHOUSE / profile / "urls.json").read_text(encoding="utf-8"))


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("profile", choices=PROFILES)
    group = p.add_mutually_exclusive_group()
    group.add_argument("--refresh", action="store_true", help="разрешить новые версии и переписать список")
    group.add_argument("--restore", action="store_true", help="скачать по закреплённым версиям и суммам, сохранить список")
    a = p.parse_args()
    try:
        files = download(a.profile, refresh=a.refresh) if a.refresh or a.restore else verify(a.profile)
    except Exception as e:
        fail(str(e))
    say(f"{a.profile}: колёс {len(files)}, {sum(f.stat().st_size for f in files) / 2**20:.0f} МБ")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
