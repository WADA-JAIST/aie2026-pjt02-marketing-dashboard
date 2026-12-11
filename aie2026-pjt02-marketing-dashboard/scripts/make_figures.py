"""説明資料（PDF）に載せる図を、評価結果から作る。

使い方: python scripts/make_figures.py
入力: docs/eval/*.json（各評価スクリプトの結果）、累積カーブの図だけは提供データ（無ければ仮データ）
結果: docs/figures/*.png
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from mkdash import progress, schema  # noqa: E402

OUT = ROOT / "docs" / "figures"
EVAL = ROOT / "docs" / "eval"
# 色の順番は固定（1: 青, 2: オレンジ, 3: アクア）。色だけに頼らず、線の端や棒の上に名前と値を書く
BLUE, ORANGE, AQUA, GRAY = "#257de0", "#f47230", "#00b894", "#9c9c9c"
INK, INK2, GRIDC, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"

plt.rcParams.update(
    {
        "font.family": ["Noto Sans CJK JP", "sans-serif"],
        "font.size": 11,
        "axes.edgecolor": AXIS,
        "axes.labelcolor": INK2,
        "axes.titlecolor": INK,
        "axes.titlesize": 12,
        "axes.titleweight": "bold",
        "axes.titlelocation": "left",
        "xtick.color": INK2,
        "ytick.color": INK2,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.grid": True,
        "axes.grid.axis": "y",
        "grid.color": GRIDC,
        "grid.linewidth": 0.8,
        "legend.frameon": False,
        "figure.dpi": 100,
        "savefig.dpi": 200,
        "savefig.bbox": "tight",
    }
)


def _load(name: str) -> dict:
    return json.loads((EVAL / name).read_text(encoding="utf-8"))


def _bar_labels(ax, bars, fmt) -> None:
    for b in bars:
        h = b.get_height()
        ax.annotate(
            fmt(h),
            (b.get_x() + b.get_width() / 2, h),
            xytext=(0, 3),
            textcoords="offset points",
            ha="center",
            va="bottom",
            color=INK,
            fontsize=10,
        )


def forecast_mape() -> None:
    d = _load("forecast.json")["mape_by_point"]
    x = np.array([float(k) for k in d]) * 100
    curve = np.array([v["ape_curve"] for v in d.values()]) * 100
    lin = np.array([v["ape_linear"] for v in d.values()]) * 100
    fig, ax = plt.subplots(figsize=(7.6, 3.6))
    ax.plot(x, lin, color=ORANGE, lw=2, marker="o", ms=5, label="直線で伸ばす")
    ax.plot(x, curve, color=BLUE, lw=2, marker="o", ms=5, label="累積カーブで伸ばす（採用）")
    ax.annotate(
        "直線で伸ばす", (x[0], lin[0]), xytext=(8, 0), textcoords="offset points", color=INK2
    )
    ax.annotate(
        "累積カーブ（採用）",
        (x[-1], curve[-1]),
        xytext=(-4, 10),
        textcoords="offset points",
        ha="right",
        color=INK2,
    )
    ax.set_xlabel("募集期間の経過割合（%）")
    ax.set_ylabel("着地予測の誤差（%、平均）")
    ax.set_xticks(x)
    ax.set_ylim(0, max(lin.max(), curve.max()) * 1.12)
    ax.legend(loc="upper right", ncols=2, fontsize=10)
    ax.set_title("着地予測の誤差（終了した5募集回で、1回ずつ外して検証）")
    fig.savefig(OUT / "forecast_mape.png")
    plt.close(fig)


def alerts_compare() -> None:
    ev = _load("alerts_eval.json")
    p, n = ev["test"]["proposed"], ev["test"]["naive"]
    fa = ev["false_alerts"]
    fig, axes = plt.subplots(1, 3, figsize=(10.4, 3.4), gridspec_kw={"width_ratios": [1.6, 1, 1]})
    names = ["提案（CUSUM）", "前週比"]
    colors = [BLUE, ORANGE]

    ax = axes[0]
    xs = np.arange(2)
    w = 0.36
    for i, (src, c, nm) in enumerate(zip([p, n], colors, names, strict=True)):
        vals = [src["recall_3d"] * 100, src["recall_7d"] * 100]
        bars = ax.bar(xs + (i - 0.5) * w, vals, w * 0.92, color=c, label=nm)
        _bar_labels(ax, bars, lambda v: f"{v:.0f}%")
    ax.set_xticks(xs, ["3日以内に検知", "7日以内に検知"])
    ax.set_ylim(0, 138)
    ax.set_yticks([0, 20, 40, 60, 80, 100])
    ax.set_ylabel("検知できた割合（%）")
    ax.set_title("見逃しの少なさ")
    ax.legend(loc="upper left", fontsize=10, ncols=2)

    ax = axes[1]
    vals = [p["median_delay_days"], n["median_delay_days"]]
    bars = ax.bar([0, 1], vals, 0.6, color=colors)
    _bar_labels(ax, bars, lambda v: f"{v:.0f}日")
    ax.set_xticks([0, 1], names)
    ax.set_ylim(0, max(vals) * 1.3)
    ax.set_ylabel("日数（中央値）")
    ax.set_title("気づくまでの日数")

    ax = axes[2]
    vals = [fa["proposed_per_term_week"], fa["naive_per_term_week"]]
    bars = ax.bar([0, 1], vals, 0.6, color=colors)
    _bar_labels(ax, bars, lambda v: f"{v:.2f}")
    target = ev["fa_target_per_term_week"]
    ax.axhline(target, color=INK2, lw=1, ls="--")
    ax.annotate(
        f"目標 {target}以下",
        (0.02, target),
        xycoords=("axes fraction", "data"),
        xytext=(0, 3),
        textcoords="offset points",
        ha="left",
        color=INK2,
        fontsize=10,
    )
    ax.set_xticks([0, 1], names)
    ax.set_ylim(0, max(max(vals), target) * 1.4)
    ax.set_ylabel("件（募集回×週あたり）")
    ax.set_title("誤った警告の数（提供データ）")
    fig.suptitle(
        f"左・中: 異常を埋め込んだ検証用データ{p['n']}件（調整に使っていない乱数）。"
        "右: 提供データで、既知の変化以外に出た警告",
        x=0.01,
        ha="left",
        fontsize=11,
        color=INK2,
    )
    fig.tight_layout()
    fig.savefig(OUT / "alerts_compare.png")
    plt.close(fig)


def cumulative_curve() -> None:
    cfg = schema.load_config()
    d = schema.resolve_data_dir()
    res = schema.load_all(d, cfg)
    apps, master = res["applications"].df, res["course_master"].df
    asof = apps["date"].max()
    curve, used = progress.reference_curve(apps, master, asof)
    fig, ax = plt.subplots(figsize=(7.6, 3.8))
    x = progress.GRID * 100
    for i, tid in enumerate(used):
        r = next(master[master["term_id"] == tid].itertuples())
        ax.plot(
            x,
            progress.cohort_share_curve(apps, r) * 100,
            color=GRAY,
            lw=1,
            alpha=0.8,
            label="終了した各募集回" if i == 0 else None,
        )
    ax.plot(x, curve * 100, color=BLUE, lw=2.5, label="平均（予定ペースに使う）")
    ax.plot([0, 100], [0, 100], color=ORANGE, lw=2, ls="--", label="毎日同じ数ずつ申し込む場合")
    ax.set_xlabel("募集期間の経過割合（%）")
    ax.set_ylabel("最終申込数に対する累積割合（%）")
    ax.set_xlim(0, 100)
    ax.set_ylim(0, 102)
    ax.legend(loc="upper left", fontsize=10)
    src = "提供ダミーデータ" if "provided" in str(d) else schema.data_source_label(d)
    ax.set_title(f"募集回の累積申込の伸び方（{src}、{len(used)}募集回）")
    fig.savefig(OUT / "cumulative_curve.png")
    plt.close(fig)


def benchmark() -> None:
    h = _load("benchmark_history.json")
    sizes = list(h["versions"][0]["totals"])
    rows = h["ga4_rows"]
    fig, ax = plt.subplots(figsize=(7.6, 3.8))
    xs = np.arange(len(sizes))
    colors = [ORANGE, AQUA, BLUE]
    for v, c in zip(h["versions"], colors, strict=True):
        ys = [v["totals"][s] for s in sizes]
        ax.plot(xs, ys, color=c, lw=2, marker="o", ms=5, label=v["label"])
        ax.annotate(
            f"{ys[-1]:.1f}秒",
            (xs[-1], ys[-1]),
            xytext=(8, 0),
            textcoords="offset points",
            va="center",
            color=INK,
        )
    ax.set_xticks(xs, [f"{s}\n（GA4 {rows[s] / 10000:.1f}万行）" for s in sizes])
    ax.set_xlim(-0.2, len(sizes) - 0.4)
    ax.set_ylabel("読み込み〜警告の計算（秒）")
    ax.legend(loc="upper left", fontsize=10)
    ax.set_title("データ量と処理時間（3つの版、判定結果はすべて同じ）")
    fig.savefig(OUT / "benchmark.png")
    plt.close(fig)


def render_times() -> None:
    rt = _load("render_times.json")
    pages = [
        ("overview", "概要"),
        ("progress", "進捗と前回比較"),
        ("channels", "流入チャネル"),
        ("data_update", "データ更新"),
    ]
    fig, axes = plt.subplots(1, 2, figsize=(10.4, 3.4), sharey=True)
    for ax, (label, title) in zip(
        axes,
        [("provided", "提供データ（5講座・1年）"), ("scaled", "50講座×2年に増やしたデータ")],
        strict=True,
    ):
        r = rt[label]
        xs = np.arange(len(pages))
        w = 0.38
        first = [r[f"{k}_first"]["median_s"] for k, _ in pages]
        again = [r[k]["median_s"] for k, _ in pages]
        b1 = ax.bar(xs - w / 2, first, w * 0.92, color=ORANGE, label="起動後の初回")
        b2 = ax.bar(xs + w / 2, again, w * 0.92, color=BLUE, label="2回目以降（中央値）")
        _bar_labels(ax, b1, lambda v: f"{v:.1f}")
        _bar_labels(ax, b2, lambda v: f"{v:.1f}")
        ax.set_xticks(xs, [t for _, t in pages], fontsize=10)
        ax.set_title(title)
    axes[0].set_ylabel("画面が表示されるまで（秒）")
    axes[0].legend(loc="upper right", fontsize=10)
    top = max(rt["scaled"]["overview_first"]["median_s"], 3) * 1.25
    axes[0].set_ylim(0, top)
    fig.tight_layout()
    fig.savefig(OUT / "render_times.png")
    plt.close(fig)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for f in ("alerts_by_volume.png", "alerts_tuning.png"):  # 前の版の図（今は使わない）
        (OUT / f).unlink(missing_ok=True)
    forecast_mape()
    alerts_compare()
    cumulative_curve()
    benchmark()
    render_times()
    print("figures:", sorted(p.name for p in OUT.glob("*.png")))


if __name__ == "__main__":
    main()
