"""データ量を増やしたときの処理時間を測る（発注書 4.「データ量への耐性」）。

提供データ（5講座・1年分）を複製して、講座数と年数を増やしたデータを作る。
- 講座: LP・講座ID・募集回IDに番号を付けて複製する
- 年数: 日付を1年ずつずらして前の年を足す
読み込み・検証・集計・進捗・警告の計算にかかる時間を、各3回の中央値で記録する。

使い方: python scripts/benchmark.py [--data-dir data/provided] [--write-scaled 10 2]
結果: docs/eval/benchmark.json
--write-scaled N Y を付けると、N倍の講座・Y年分のデータを data/local/scaled/ に書き出す（表示時間の計測用）。
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import tempfile
import time
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from mkdash import alerts, metrics, progress, schema  # noqa: E402

FILES = {
    "ga4": "ga4_daily.csv",
    "ads": "ads_daily.csv",
    "applications": "applications_daily.csv",
    "course_master": "course_master.csv",
}


def scale(data_dir: Path, copies: int, years: int) -> dict[str, pd.DataFrame]:
    raw = {k: pd.read_csv(data_dir / f, dtype=str) for k, f in FILES.items()}
    out = {k: [] for k in raw}
    for y in range(years):
        shift = pd.DateOffset(years=-y)
        for c in range(copies):
            sfx = "" if (c == 0 and y == 0) else f"-{c + 1}y{y}"
            g = raw["ga4"].copy()
            g["landingPage"] = g["landingPage"].str.rstrip("/") + (f"{sfx}/" if sfx else "/")
            g["date"] = (pd.to_datetime(g["date"], format="%Y%m%d") + shift).dt.strftime("%Y%m%d")
            out["ga4"].append(g)
            for k in ("ads", "applications"):
                d = raw[k].copy()
                d["course_id"] = d["course_id"] + sfx.split("y")[0] if c else d["course_id"]
                d["term_id"] = d["term_id"] + sfx
                d["date"] = (pd.to_datetime(d["date"]) + shift).dt.strftime("%Y-%m-%d")
                if k == "ads":
                    d["campaign_name"] = d["campaign_name"] + sfx
                out[k].append(d)
            m = raw["course_master"].copy()
            m["course_id"] = m["course_id"] + sfx.split("y")[0] if c else m["course_id"]
            m["landing_page"] = m["landing_page"].str.rstrip("/") + (f"{sfx}/" if sfx else "/")
            m["term_id"] = m["term_id"] + sfx
            for col in ("recruitment_start", "recruitment_end", "course_start"):
                m[col] = (pd.to_datetime(m[col]) + shift).dt.strftime("%Y-%m-%d")
            out["course_master"].append(m)
    return {k: pd.concat(v, ignore_index=True) for k, v in out.items()}


def write(dfs: dict[str, pd.DataFrame], d: Path) -> None:
    d.mkdir(parents=True, exist_ok=True)
    for k, f in FILES.items():
        dfs[k].to_csv(d / f, index=False)


def run(d: Path, cfg: dict) -> dict[str, float]:
    t = {}
    t0 = time.perf_counter()
    res = schema.load_all(d, cfg)
    schema.cross_check(res)
    t["読み込みと検証"] = time.perf_counter() - t0
    t0 = time.perf_counter()
    m = metrics.build_model({k: v.df for k, v in res.items()}, cfg)
    t["統合と集計"] = time.perf_counter() - t0
    t0 = time.perf_counter()
    progress.progress_table(m.applications, m.master, m.asof, cfg)
    alerts.active_alerts(m, cfg, signals=alerts.compute_signals(m, cfg))
    t["進捗と警告"] = time.perf_counter() - t0
    t["合計"] = sum(t.values())
    t["ga4_rows"] = len(res["ga4"].df)
    return t


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default=str(schema.PROVIDED_DIR))
    ap.add_argument("--write-scaled", nargs=2, type=int, metavar=("COPIES", "YEARS"))
    args = ap.parse_args()
    data_dir = Path(args.data_dir)
    if args.write_scaled:
        c, y = args.write_scaled
        write(scale(data_dir, c, y), ROOT / "data" / "local" / "scaled")
        print("written:", ROOT / "data" / "local" / "scaled")
        return
    cfg = schema.load_config()
    out = {}
    for copies, years in ((1, 1), (4, 1), (10, 1), (10, 2)):
        with tempfile.TemporaryDirectory() as td:
            write(scale(data_dir, copies, years), Path(td))
            runs = [run(Path(td), cfg) for _ in range(3)]
        key = f"{5 * copies}講座×{years}年"
        out[key] = {k: round(statistics.median(r[k] for r in runs), 3) for k in runs[0]}
        print(key, out[key])
    (ROOT / "docs" / "eval").mkdir(parents=True, exist_ok=True)
    (ROOT / "docs" / "eval" / "benchmark.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
