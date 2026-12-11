"""説明資料の HTML（deck.html）を、評価結果と画面のスクリーンショットから作る。

数値は docs/eval/*.json と提供データから読み、手で書き写さないようにしています。
使い方:
    python docs/slides/build_deck.py      # 画面の切り出し（img/）と deck.html の作成
    python docs/slides/render_pdf.py      # deck.html → docs/PJT02_説明資料.pdf
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SHOTS = ROOT / "docs" / "screenshots"
EVAL = ROOT / "docs" / "eval"
IMG = HERE / "img"
sys.path.insert(0, str(ROOT / "src"))

from mkdash import metrics, schema  # noqa: E402

# 画面の切り出し位置（スクリーンショットは 2 倍の解像度。横はサイドバーを除いた本文）
X0, X1 = 740, 2740
CROPS = {
    "ov_table": ("overview.png", 440, 1250),
    "ov_cards": ("overview.png", 1300, 2840),
    "ov_0813_alert": ("overview_20260813.png", 2780, 3280),
    "ov_0902_alert": ("overview_20260902.png", 2780, 3160),
    "pr_top": ("progress.png", 450, 1820),
    "pr_compare": ("progress.png", 1880, 2810),
    "ch_top": ("channels.png", 360, 1620),
    "ch_funnel": ("channels.png", 2520, 3330),
    "ch_cpa": ("channels.png", 3390, 3830),
    "du_ok": ("data_update_ok.png", 840, 1720),
    "du_err": ("data_update_error.png", 840, 2390),
    "master": ("master.png", 180, 1560),
}


def crop_images() -> None:
    IMG.mkdir(exist_ok=True)
    for name, (src, y0, y1) in CROPS.items():
        im = Image.open(SHOTS / src)
        im.crop((X0, y0, X1, min(y1, im.height))).save(IMG / f"{name}.png")


def _j(name: str) -> dict:
    return json.loads((EVAL / name).read_text(encoding="utf-8"))


def _pct(x: float, d: int = 0) -> str:
    return f"{x * 100:.{d}f}"


def values() -> dict[str, str]:
    v: dict[str, str] = {}
    # 表示の速さ
    rt = _j("render_times.json")
    main = ["overview", "progress", "channels"]
    p, s = rt["provided"], rt["scaled"]
    v["rt_first"] = f"{max(p[f'{k}_first']['median_s'] for k in main):.1f}"
    v["rt_again"] = f"{max(p[k]['median_s'] for k in main):.1f}"
    v["rt_rerun"] = f"{p['channels_rerun']['median_s']:.1f}"
    v["rt_rerun_max"] = f"{p['channels_rerun']['max_s']:.1f}"
    v["rts_first"] = f"{max(s[f'{k}_first']['median_s'] for k in main):.1f}"
    v["rts_again"] = f"{max(s[k]['median_s'] for k in main):.1f}"
    # 処理時間
    bh = _j("benchmark_history.json")
    big = "50講座×2年"
    v["bm_loop"] = f"{bh['versions'][0]['totals'][big]:.1f}"
    v["bm_roll"] = f"{bh['versions'][1]['totals'][big]:.1f}"
    v["bm_now"] = f"{bh['versions'][2]['totals'][big]:.1f}"
    v["bm_rows"] = f"{bh['ga4_rows'][big] / 10000:.0f}"
    # 操作の確認
    ops = _j("ops_check.json")
    v["ops_n"] = str(ops["n_operations"])
    v["ops_validate"] = f"{ops['timing']['validate_s']:.1f}"
    v["ops_import"] = f"{ops['timing']['import_s']:.1f}"
    v["ops_ok"] = str(sum(c["ok"] for c in ops["checks"]))
    v["ops_total"] = str(len(ops["checks"]))
    v["ops_steps"] = "".join(f"<li>{o}</li>" for o in ops["operations"])
    ok_tag, ng_tag = '<span class="tag good">OK</span>', '<span class="tag bad">NG</span>'
    v["ops_rows"] = "".join(
        f"<tr><td>{c['check']}</td><td>{ok_tag if c['ok'] else ng_tag}</td><td>{c['detail']}</td></tr>"
        for c in ops["checks"]
    )
    # 警告
    al = _j("alerts_eval.json")
    tp, tn = al["test"]["proposed"], al["test"]["naive"]
    v["al_n"] = str(tp["n"])
    v["al_r3"], v["al_r3n"] = _pct(tp["recall_3d"]), _pct(tn["recall_3d"])
    v["al_r7"], v["al_r7n"] = _pct(tp["recall_7d"]), _pct(tn["recall_7d"])
    v["al_d"], v["al_dn"] = f"{tp['median_delay_days']:.0f}", f"{tn['median_delay_days']:.0f}"
    fa = al["false_alerts"]
    v["al_fa"] = f"{fa['proposed_per_term_week']:.2f}"
    v["al_fan"] = f"{fa['naive_per_term_week']:.2f}"
    v["al_fa_ev"] = str(fa["proposed_events"])
    v["al_weeks"] = f"{fa['term_weeks']:.0f}"
    v["al_target"] = str(al["fa_target_per_term_week"])
    v["al_h"] = f"{al['chosen_thresholds']['cusum_h']:.0f}"
    v["al_k"] = str(al["chosen_thresholds"]["cusum_k"])
    v["al_known"] = "".join(
        f"<tr><td>{e['label']}</td><td>{e['start'][5:].replace('-', '/')}</td><td>{e['first_alert'][5:].replace('-', '/')}</td><td class='num'>{e['delay_days']}日</td></tr>"
        for e in al["known_events"]
    )
    hs = sorted({g["cusum_h"] for g in al["grid"]})
    ks = sorted({g["cusum_k"] for g in al["grid"]})
    head = "".join(f"<th class='num'>h={h:.0f}</th>" for h in hs)
    body = ""
    for k in ks:
        cells = ""
        for h in hs:
            g = next(x for x in al["grid"] if x["cusum_h"] == h and x["cusum_k"] == k)
            ok = g["fa_per_term_week"] <= al["fa_target_per_term_week"]
            chosen = (
                h == al["chosen_thresholds"]["cusum_h"] and k == al["chosen_thresholds"]["cusum_k"]
            )
            cls = "chosen" if chosen else ("" if ok else "out")
            cells += f"<td class='num {cls}'>{_pct(g['recall_3d'])}%<br><small>{g['fa_per_term_week']:.2f}</small></td>"
        body += f"<tr><th>k={k}</th>{cells}</tr>"
    v["al_grid"] = f"<table class='grid'><tr><th></th>{head}</tr>{body}</table>"
    # 着地予測
    fc = _j("forecast.json")
    v["fc_curve"] = _pct(fc["mape_20_80"]["curve"], 1)
    v["fc_lin"] = _pct(fc["mape_20_80"]["linear"], 1)
    v["fc_p90"] = _pct(fc["p90_error_20_80_curve"], 1)
    v["fc10_curve"] = _pct(fc["mape_by_point"]["0.1"]["ape_curve"], 1)
    v["fc10_lin"] = _pct(fc["mape_by_point"]["0.1"]["ape_linear"], 1)
    v["fc_terms"] = str(len(fc["terms"]))
    # Excel 照合
    ex = _j("excel_check.json")
    rows = ex["rows"] if isinstance(ex, dict) and "rows" in ex else ex
    v["ex_n"] = str(len(rows))
    v["ex_ok"] = str(sum(1 for r in rows if r.get("match")))
    # テストの件数
    out = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    ).stdout
    m = re.search(r"(\d+) tests? collected", out)
    v["tests"] = m.group(1) if m else "?"
    # 提供データの数値（CPA の比較、GA4 の計測割合）
    cfg = schema.load_config()
    res = schema.load_all(schema.PROVIDED_DIR, cfg)
    model = metrics.build_model({k: r.df for k, r in res.items()}, cfg)
    ts = metrics.term_summary(model)
    v["cov_lo"], v["cov_hi"] = _pct(ts["coverage"].min(), 1), _pct(ts["coverage"].max(), 1)
    pf = ts["platform_conversions"] / ts["paid_ga4_submits"] - 1
    v["pf_lo"], v["pf_hi"] = _pct(pf.min()), _pct(pf.max())
    d = model.daily[model.daily["term_id"] == "D-2026A"]
    rows = []
    for ch, name in (("Paid Search", "検索広告"), ("Paid Social", "SNS広告")):
        g = d[d["channel"] == ch][
            ["cost_jpy", "applications_est", "ga4_submits", "platform_conversions"]
        ].sum()
        rows.append(
            f"<tr><td>{name}</td><td class='num'>{g.cost_jpy:,.0f}</td>"
            f"<td class='num'><b>{g.cost_jpy / g.applications_est:,.0f}</b></td>"
            f"<td class='num'>{g.cost_jpy / g.ga4_submits:,.0f}</td>"
            f"<td class='num'>{g.cost_jpy / g.platform_conversions:,.0f}</td></tr>"
        )
    v["cpa_rows"] = "".join(rows)
    tot = model.course_daily["applications"].sum()
    v["apps_total"] = f"{tot:,.0f}"
    v["apps_est_total"] = f"{model.daily['applications_est'].sum():,.0f}"
    # 通知の文面（Slack に送る内容）
    note = subprocess.run(
        [sys.executable, "-m", "mkdash.notify", "--dry-run", "--data-dir", "data/provided"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        env={"PYTHONPATH": str(ROOT / "src"), "PATH": "/usr/bin:/bin"},
    ).stdout
    v["notify"] = note.strip().replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return v


def main() -> None:
    crop_images()
    vals = values()
    html = (HERE / "deck_template.html").read_text(encoding="utf-8")
    missing = sorted(set(re.findall(r"{{(\w+)}}", html)) - set(vals))
    if missing:
        raise SystemExit(f"値がありません: {missing}")
    html = re.sub(r"{{(\w+)}}", lambda m: vals[m.group(1)], html)
    (HERE / "deck.html").write_text(html, encoding="utf-8")
    print("saved:", HERE / "deck.html")
    for k in sorted(vals):
        if len(vals[k]) < 40:
            print(f"  {k} = {vals[k]}")


if __name__ == "__main__":
    main()
