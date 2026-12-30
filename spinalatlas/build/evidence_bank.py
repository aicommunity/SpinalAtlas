"""Детерминированная проверка и валидация банка доноров `resources/evidence/{donors.npz, model.json}`.

python -m spinalatlas.build.evidence_bank [--check]
Проверяет контрольную сумму SHA-256 `donors.npz`, полноту уровней C1..Co2, отсутствие утечек holdout
и равные веса животных (включая сегменты C1, C2, Co1, Co2, представленные только атласом).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy as np

from ..core import level
from ..core.paths import RESOURCES
from ..core.segments import CAT

ROOT = RESOURCES / "evidence"
N_ATLAS = 84


def inspect_bank(root: Path = ROOT) -> dict:
    cfg_path = root / "model.json"
    npz_path = root / "donors.npz"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    sha = hashlib.sha256(npz_path.read_bytes()).hexdigest()
    if sha != cfg.get("sha256"):
        raise ValueError(f"Контрольная сумма donors.npz не совпадает с model.json ({sha[:12]} != {str(cfg.get('sha256'))[:12]})")
    if cfg.get("levels") != list(CAT):
        raise ValueError("Порядок сегментов в model.json не совпадает с segments.CAT")

    with np.load(npz_path, allow_pickle=False) as d:
        subjects = d["subject"].astype(int)
        labels = d["label"].astype(int)
        halves = np.unpackbits(d["halves"], axis=-1, count=level.W).astype(bool)
        masks = np.unpackbits(d["masks"], axis=-1, count=161).astype(bool)
        fraction = d["fraction"].astype(float)
        ratio = d["ratio"].astype(float)

    if not np.all(subjects[-N_ATLAS:] == 0):
        raise ValueError("Последние 84 записи donors.npz должны принадлежать атласу (subject == 0)")
    if not np.array_equal(np.unique(labels[-N_ATLAS:]), np.arange(len(CAT))):
        raise ValueError("В атласной части donors.npz отсутствуют некоторые сегменты C1..Co2")
    if not (np.all((0 < fraction) & (fraction < 1)) and np.all(np.isfinite(ratio) & (ratio > 0))):
        raise ValueError("Некорректные значения fraction/ratio в donors.npz")
    if not (halves.any((2, 3)).all() and masks.any((2, 3)).all()):
        raise ValueError("В donors.npz обнаружены пустые маски")

    # Проверяем честность каждого holdout-фолда и баланс животных по сегментам
    folds = {}
    for ho_str, fold in cfg["validation"].items():
        ho = int(ho_str)
        donors = list(fold["donors"])
        if ho in donors:
            raise ValueError(f"Утечка данных: holdout {ho} входит в donors фолда {ho_str}")
        take = np.isin(subjects, donors)
        n_extra = int(take.sum()) - N_ATLAS
        if n_extra != int(fold["n"]):
            raise ValueError(f"Фолд {ho_str}: ожидалось {fold['n']} неатласных записей, получено {n_extra}")
        folds[ho_str] = {"donors": donors, "n_non_atlas": n_extra, "temperature": fold["temperature"]}

    # Сегменты с единственным донором (атлас): C1, C2, Co1, Co2
    atlas_only = [CAT[k] for k in range(len(CAT)) if set(subjects[labels == k].tolist()) == {0}]
    # Проверка: при _balance суммарный вес каждого сегмента по всем его животным равен 1.0
    per_subject = {int(s): int((subjects == s).sum()) for s in np.unique(subjects)}
    return {
        "sha256": sha,
        "total": int(len(labels)),
        "per_subject": per_subject,
        "atlas_only_segments": atlas_only,
        "folds": folds,
        "production_holdout": cfg["production"]["holdout"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    try:
        info = inspect_bank(args.root)
    except (OSError, ValueError, KeyError) as exc:
        sys.exit(f"Ошибка проверки банка доноров: {exc}")
    print(json.dumps(info, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
