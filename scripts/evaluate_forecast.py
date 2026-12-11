"""着地予測（O-3）を過去の募集回で確かめ、目標進捗の判定基準（M-3）を決める。

終了した募集回を1つずつ除き、残りの募集回の累積カーブで予測する（1つ抜き）。
期間の 10〜90% の各時点で、直線のペースによる予測と誤差（APE）を比べる。
予定ペース比の判定基準は、提案方式の誤差の大きさから決める:
  順調 = 1 − e 以上（予測の誤差の範囲内）、注意 = 1 − 2e 以上、遅れ = それ未満
  e = 期間の 20〜80% の時点での誤差の 90 パーセンタイル

使い方: python scripts/evaluate_forecast.py [--data-dir data/provided]
結果: docs/eval/forecast.json, docs/eval/forecast.md
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from mkdash import progress, schema  # noqa: E402

POINTS = [round(x, 1) for x in np.arange(0.1, 0.91, 0.1)]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default=str(schema.PROVIDED_DIR))
    args = ap.parse_args()
    cfg = schema.load_config()
    res = schema.load_all(args.data_dir, cfg)
    apps, master = res["applications"].df, res["course_master"].df
    asof = max(r.df["date"].max() for k, r in res.items() if k != "course_master")
    done = master[master["recruitment_end"] < asof]
    rows = []
    for r in done.itertuples():
        others = [
            progress.cohort_share_curve(apps, o)
            for o in done.itertuples()
            if o.term_id != r.term_id
        ]
        curve = np.mean(others, axis=0)
        cnt = progress.daily_counts(apps, r).cumsum()
        final = cnt.iloc[-1]
        total = len(cnt)
        for p in POINTS:
            k = max(int(round(total * p)), 1)
            tau = k / total
            actual = cnt.iloc[k - 1]
            fc_curve = actual / np.interp(tau, progress.GRID, curve)
            fc_linear = actual / tau
            rows.append(
                {
                    "term_id": r.term_id,
                    "point": p,
                    "ape_curve": abs(fc_curve / final - 1),
                    "ape_linear": abs(fc_linear / final - 1),
                    "bias_curve": fc_curve / final - 1,
                    "bias_linear": fc_linear / final - 1,
                }
            )
    df = pd.DataFrame(rows)
    by_point = df.groupby("point")[["ape_curve", "ape_linear", "bias_curve", "bias_linear"]].mean()
    mid = df[(df["point"] >= 0.2) & (df["point"] <= 0.8)]
    e = float(np.quantile(mid["ape_curve"], 0.9))
    pace_ok = round(1 - e, 2)
    pace_warn = round(1 - 2 * e, 2)
    result = {
        "terms": list(done["term_id"]),
        "mape_by_point": {
            f"{k:.1f}": {kk: float(vv) for kk, vv in v.items()} for k, v in by_point.iterrows()
        },
        "mape_20_80": {
            "curve": float(mid["ape_curve"].mean()),
            "linear": float(mid["ape_linear"].mean()),
        },
        "p90_error_20_80_curve": e,
        "recommended_thresholds": {"pace_ok": pace_ok, "pace_warn": pace_warn},
    }
    out = ROOT / "docs" / "eval"
    out.mkdir(parents=True, exist_ok=True)
    (out / "forecast.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    lines = [
        "# 着地予測の検証（提供データ、1つ抜き）",
        "",
        f"- 対象: 終了した{len(done)}募集回（{', '.join(done['term_id'])}）",
        f"- 期間の20〜80%時点の平均誤差（MAPE）: 累積カーブ {result['mape_20_80']['curve']:.1%} ／ 直線のペース {result['mape_20_80']['linear']:.1%}",
        f"- 累積カーブの誤差の90パーセンタイル e = {e:.1%} → 判定基準: 順調 {pace_ok:.0%} 以上、注意 {pace_warn:.0%} 以上、遅れ それ未満",
        "",
        "| 期間の経過 | 累積カーブ（MAPE） | 直線のペース（MAPE） | 累積カーブの偏り | 直線の偏り |",
        "|---|---|---|---|---|",
    ]
    for k, v in by_point.iterrows():
        lines.append(
            f"| {k:.0%} | {v['ape_curve']:.1%} | {v['ape_linear']:.1%} | {v['bias_curve']:+.1%} | {v['bias_linear']:+.1%} |"
        )
    (out / "forecast.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
