"""悪化の検知（O-1）を、提供データで確かめる。

1. 提供データに含まれている急な変化（申込完了率の急落、クリック単価の高騰）を、何日目に知らせたか
2. 提供データに異常を注入し、7日以内に見つけられた割合と、かかった日数
   - 調整用（種 100〜）でしきい値（h, k）を選び、評価用（種 200〜）で測る
3. 誤報: 元の提供データで、既知の変化を除いて出た警告の件数（連続した日は1件）
4. 比較: 表計算でよく行う「前週比で3割以上の悪化」

使い方: python scripts/evaluate_alerts.py [--data-dir data/provided] [--tune 60] [--test 60] [--jobs 2]
結果: docs/eval/alerts_eval.json, docs/eval/alerts_eval.md
"""

from __future__ import annotations

import argparse
import itertools
import json
import sys
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from mkdash import alerts, inject, metrics, schema  # noqa: E402

KIND_MAP = {
    "cta_drop": "cta_rate",
    "completion_drop": "completion",
    "cpc_spike": "cpc",
    "session_drop": "sessions",
}
# 提供データにもともと含まれている変化（データを見て確認したもの）。誤報の数え方から除く
KNOWN = [
    {
        "kind": "completion",
        "term_id": "A-2026A",
        "key": "全チャネル",
        "start": "2026-08-12",
        "end": "2026-08-25",
        "label": "申込完了率の急落（A-2026A、8/12〜8/16）",
    },
    {
        "kind": "cpc",
        "term_id": "B-2026A",
        "key": "Google広告",
        "start": "2026-09-01",
        "end": "2026-10-05",
        "label": "Google広告のクリック単価の高騰（B-2026A、9/1〜）",
    },
]
CHANNELS_FOR = {
    "cta_drop": [
        "Organic Search",
        "Paid Search",
        "Organic Social",
        "Paid Social",
        "Direct",
        "Referral",
    ],
    "session_drop": [
        "Organic Search",
        "Paid Search",
        "Organic Social",
        "Paid Social",
        "Direct",
        "Referral",
    ],
}
DATA: dict = {}


def _load(data_dir: str) -> None:
    cfg = schema.load_config()
    res = schema.load_all(data_dir, cfg)
    DATA["dfs"] = {k: v.df for k, v in res.items()}
    DATA["cfg"] = cfg


def make_scenario(seed: int) -> inject.Anomaly:
    rng = np.random.default_rng(seed + 50_000)
    m = DATA["dfs"]["course_master"]
    asof = DATA["dfs"]["ga4"]["date"].max()
    done = m[m["recruitment_end"] < asof]
    kind = str(rng.choice(list(KIND_MAP)))
    while True:
        t = done.iloc[rng.integers(len(done))]
        if kind == "cpc_spike":
            key = str(rng.choice(["Google広告", "Meta広告", "X広告"]))
            factor = float(rng.uniform(1.4, 2.0))
        elif kind == "completion_drop":
            key, factor = "全チャネル", float(rng.uniform(0.3, 0.7))
        elif kind == "cta_drop":
            key, factor = str(rng.choice(CHANNELS_FOR[kind])), float(rng.uniform(0.5, 0.75))
        else:
            key, factor = str(rng.choice(CHANNELS_FOR[kind])), float(rng.uniform(0.2, 0.5))
        total = (t["recruitment_end"] - t["recruitment_start"]).days + 1
        start = t["recruitment_start"] + pd.Timedelta(days=int(total * rng.uniform(0.35, 0.75)))
        end = min(start + pd.Timedelta(days=13), t["recruitment_end"])
        overlap = any(
            k["term_id"] == t["term_id"]
            and pd.Timestamp(k["start"]) <= end
            and start <= pd.Timestamp(k["end"])
            for k in KNOWN
        )
        if not overlap:
            return inject.Anomaly(kind, t["term_id"], key, start, end, factor)


def run_one(seed: int) -> dict:
    a = make_scenario(seed)
    dfs = inject.inject(DATA["dfs"], a, np.random.default_rng(seed))
    m = metrics.build_model(dfs, DATA["cfg"])
    stats = alerts.compute_stats(m, DATA["cfg"])
    k = KIND_MAP[a.kind]
    pre = stats[
        (stats["kind"] == k)
        & (stats["term_id"] == a.term_id)
        & (stats["key"] == a.key)
        & (stats["date"] < a.start)
    ]
    vol = (
        float(pre["r7_expected"].iloc[-1])
        if len(pre) and k != "sessions"
        else float(pre["r7_rate"].iloc[-1] * 7)
        if len(pre)
        else np.nan
    )
    stats = stats[(stats["term_id"] == a.term_id) & (stats["key"] == a.key) & (stats["kind"] == k)]
    return {
        "seed": seed,
        "anomaly": {**a.__dict__, "start": str(a.start.date()), "end": str(a.end.date())},
        "weekly_volume": vol,
        "stats": stats,
    }


def score(run: dict, flagged: pd.DataFrame) -> dict:
    a = run["anomaly"]
    start = pd.Timestamp(a["start"])
    hit = flagged[flagged["flag"] & (flagged["date"] >= start)]
    delay = (hit["date"].min() - start).days if len(hit) else np.nan
    return {
        "detected7": bool(len(hit)) and delay <= 6,
        "detected3": bool(len(hit)) and delay <= 2,
        "delay": delay,
    }


def false_alerts(flagged: pd.DataFrame) -> tuple[int, float]:
    """既知の変化を除いた警告の件数（連続した日は1件）と、監視した募集回・週の数。"""
    f = flagged.copy()
    for k in KNOWN:
        sel = (
            (f["kind"] == k["kind"])
            & (f["term_id"] == k["term_id"])
            & (f["key"] == k["key"])
            & (f["date"] >= pd.Timestamp(k["start"]))
            & (f["date"] <= pd.Timestamp(k["end"]))
        )
        f.loc[sel, "flag"] = False
    hist = alerts.alert_history(f)
    weeks = f.groupby("term_id")["date"].nunique().sum() / 7
    return len(hist), float(weeks)


def summarize(runs: list[dict], th: dict | None, naive: bool = False) -> dict:
    rows = []
    for r in runs:
        f = alerts.naive_flags(r["stats"]) if naive else alerts.apply_flags(r["stats"], th)
        s = score(r, f)
        s.update(kind=r["anomaly"]["kind"], volume=r["weekly_volume"])
        rows.append(s)
    df = pd.DataFrame(rows)
    out = {
        "n": len(df),
        "recall_3d": float(df["detected3"].mean()),
        "recall_7d": float(df["detected7"].mean()),
        "median_delay_days": float(df["delay"].median()) if df["delay"].notna().any() else None,
        "by_kind": {
            k: {
                "n": int(len(g)),
                "recall_7d": float(g["detected7"].mean()),
                "median_delay": float(g["delay"].median()) if g["delay"].notna().any() else None,
            }
            for k, g in df.groupby("kind")
        },
    }
    tiers = pd.cut(
        df["volume"],
        [-1, 50, 200, np.inf],
        labels=["少（週50件未満）", "中（週50〜200件）", "多（週200件以上）"],
    )
    out["by_volume"] = {
        str(k): {"n": int(len(g)), "recall_7d": float(g["detected7"].mean())}
        for k, g in df.groupby(tiers, observed=True)
    }
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default=str(schema.PROVIDED_DIR))
    ap.add_argument("--tune", type=int, default=60)
    ap.add_argument("--test", type=int, default=60)
    ap.add_argument("--jobs", type=int, default=2)
    args = ap.parse_args()
    _load(args.data_dir)
    cfg = DATA["cfg"]
    base_th = dict(cfg["thresholds"])
    tune_seeds = list(range(100, 100 + args.tune))
    test_seeds = list(range(200, 200 + args.test))
    with Pool(args.jobs, initializer=_load, initargs=(args.data_dir,)) as pool:
        tune_runs = pool.map(run_one, tune_seeds)
        test_runs = pool.map(run_one, test_seeds)

    # 元のデータ（異常の注入なし）での警告
    model = metrics.build_model(DATA["dfs"], cfg)
    stats0 = alerts.compute_stats(model, cfg)

    fa_target = (
        0.25  # 1つの募集回あたり、誤報は月1件程度まで（週1回の確認で警告が無視されない水準）
    )
    grid = []
    for h, k in itertools.product([3.0, 4.0, 5.0, 6.0, 8.0, 10.0], [0.25, 0.5, 1.0]):
        th = {**base_th, "cusum_h": h, "cusum_k": k}
        n_fa, weeks = false_alerts(alerts.apply_flags(stats0, th))
        sm = summarize(tune_runs, th)
        grid.append(
            {
                "cusum_h": h,
                "cusum_k": k,
                "recall_7d": sm["recall_7d"],
                "recall_3d": sm["recall_3d"],
                "fa_per_term_week": n_fa / weeks,
                "fa_events": n_fa,
            }
        )
    gdf = pd.DataFrame(grid)
    ok = gdf[gdf["fa_per_term_week"] <= fa_target]
    best = (
        (ok if len(ok) else gdf)
        .sort_values(["recall_7d", "recall_3d", "fa_per_term_week"], ascending=[False, False, True])
        .iloc[0]
    )
    chosen = {"cusum_h": float(best["cusum_h"]), "cusum_k": float(best["cusum_k"])}
    th = {**base_th, **chosen}

    flagged0 = alerts.apply_flags(stats0, th)
    n_fa, weeks = false_alerts(flagged0)
    n_fa_naive, _ = false_alerts(alerts.naive_flags(stats0))
    known = []
    for k in KNOWN:
        f = flagged0[
            (flagged0["kind"] == k["kind"])
            & (flagged0["term_id"] == k["term_id"])
            & (flagged0["key"] == k["key"])
            & flagged0["flag"]
            & (flagged0["date"] >= pd.Timestamp(k["start"]))
        ]
        first = f["date"].min()
        known.append(
            {
                "label": k["label"],
                "start": k["start"],
                "first_alert": str(first.date()) if pd.notna(first) else None,
                "delay_days": int((first - pd.Timestamp(k["start"])).days)
                if pd.notna(first)
                else None,
            }
        )
    remaining = alerts.alert_history(flagged0)
    for k in KNOWN:
        remaining = remaining[
            ~(
                (remaining["kind"] == k["kind"])
                & (remaining["term_id"] == k["term_id"])
                & (remaining["key"] == k["key"])
                & (remaining["start"] >= pd.Timestamp(k["start"]))
                & (remaining["start"] <= pd.Timestamp(k["end"]))
            )
        ]

    result = {
        "fa_target_per_term_week": fa_target,
        "chosen_thresholds": chosen,
        "known_events": known,
        "false_alerts": {
            "proposed_events": n_fa,
            "naive_events": n_fa_naive,
            "term_weeks": weeks,
            "proposed_per_term_week": n_fa / weeks,
            "naive_per_term_week": n_fa_naive / weeks,
        },
        "other_alerts_on_provided_data": remaining.assign(
            start=remaining["start"].astype(str), end=remaining["end"].astype(str)
        ).to_dict(orient="records"),
        "tune": {"seeds": [tune_seeds[0], tune_seeds[-1]], **summarize(tune_runs, th)},
        "test": {
            "seeds": [test_seeds[0], test_seeds[-1]],
            "proposed": summarize(test_runs, th),
            "naive": summarize(test_runs, None, naive=True),
        },
        "grid": gdf.to_dict(orient="records"),
    }
    out = ROOT / "docs" / "eval"
    out.mkdir(parents=True, exist_ok=True)
    (out / "alerts_eval.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    t = result["test"]
    lines = [
        "# 悪化の検知の検証（提供データ）",
        "",
        "## 提供データに含まれている変化",
        "",
    ]
    for k in known:
        lines.append(
            f"- {k['label']}: 最初の警告 {k['first_alert']}（開始から{k['delay_days']}日後）"
        )
    lines += [
        "",
        f"## 異常の注入（調整用 種{tune_seeds[0]}〜{tune_seeds[-1]}、評価用 種{test_seeds[0]}〜{test_seeds[-1]}、各{len(test_seeds)}件）",
        "",
        f"- しきい値: h = {chosen['cusum_h']}, k = {chosen['cusum_k']}（誤報 {fa_target}件/募集回・週 以下で、調整用の7日以内の検知率が最大）",
        "",
        "| 方式 | 3日以内の検知率 | 7日以内の検知率 | 検知までの日数（中央値） | 誤報（件/募集回・週） |",
        "|---|---|---|---|---|",
        f"| CUSUM（採用） | {t['proposed']['recall_3d']:.0%} | {t['proposed']['recall_7d']:.0%} | {t['proposed']['median_delay_days']} | {n_fa / weeks:.2f}（{n_fa}件） |",
        f"| 前週比で3割悪化 | {t['naive']['recall_3d']:.0%} | {t['naive']['recall_7d']:.0%} | {t['naive']['median_delay_days']} | {n_fa_naive / weeks:.2f}（{n_fa_naive}件） |",
        "",
        "## 異常の種類別（CUSUM）",
        "",
    ]
    for k, v in t["proposed"]["by_kind"].items():
        lines.append(
            f"- {k}: 7日以内 {v['recall_7d']:.0%}（{v['n']}件、中央値 {v['median_delay']}日）"
        )
    lines += ["", "## 件数の多さ別（CUSUM）", ""]
    for k, v in t["proposed"]["by_volume"].items():
        lines.append(f"- {k}: 7日以内 {v['recall_7d']:.0%}（{v['n']}件）")
    lines += ["", f"## 元の提供データで出たその他の警告（{len(remaining)}件）", ""]
    for r in result["other_alerts_on_provided_data"]:
        lines.append(
            f"- {r['kind']} {r['term_id']} {r['key']}: {r['start']}〜{r['end']}（{r['days']}日）"
        )
    (out / "alerts_eval.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
