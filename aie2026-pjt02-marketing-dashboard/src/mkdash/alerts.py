"""数値の悪化と、目標・予算の遅れを見つける（O-1）。

悪化の判定は、募集回の中で「通常」と比べます。通常の値は、直近7日より前の28日から求めます
（直近の異常が通常に混ざらないよう、7日あけています）。

判定の方法は CUSUM（累積和）です。
1日ごとに「通常より低い」度合いを、通常の日々のばらつき（標準偏差）で割った値で測り、
少しずつ積み上げます。積み上げがしきい値 h を超えたら知らせます。
1日だけの落ち込みでは知らせず、数日続く悪化を早めに捉えるための方法です。

| 種類 | 対象 | 何を比べるか |
|---|---|---|
| cta_rate | 講座×チャネル | 申込ボタンのクリック率（申込ボタンのクリック数 ÷ セッション数） |
| completion | 講座 | 申込完了率（本申込の実数 ÷ 申込ボタンのクリック数）。申込フォーム・申込システムの不具合を疑う |
| cpc | 講座×広告媒体 | 1円あたりのクリック数（低下 = クリック単価の高騰） |
| sessions | 講座×チャネル | 直近7日の1日平均セッションが、通常の半分以下（計測タグの不具合・広告停止を疑う） |
| pace | 募集回 | 予定ペース比が「注意」「遅れ」の基準を下回った |
| budget | 募集回 | 広告予算の消化が、期間の経過に比べて早い |
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .progress import progress_table

KIND_LABEL = {
    "cta_rate": "申込ボタンのクリック率の低下",
    "completion": "申込完了率の低下",
    "cpc": "広告のクリック単価の高騰",
    "sessions": "セッションの急減",
    "pace": "目標ペースの遅れ",
    "budget": "広告予算の消化が早い",
}
HINT = {
    "cta_rate": "LP の表示崩れや、広告・投稿の内容と LP のずれを確認してください",
    "completion": "申込フォームや申込システム（Omnicampus）の不具合・障害を確認してください",
    "cpc": "入札単価・入札戦略の変更や、競合の出稿状況を確認してください",
    "sessions": "広告の配信停止や、GA4 の計測タグの不具合を確認してください",
}


def _series(model) -> pd.DataFrame:
    """判定に使う日次の系列（分子・分母）を、種類ごとに縦に並べる。"""
    d = model.daily[model.daily["term_id"].notna()]
    cta = d.groupby(["date", "course_id", "term_id", "channel"], as_index=False)[
        ["form_starts", "sessions"]
    ].sum()
    cta = cta.rename(columns={"channel": "key", "form_starts": "num", "sessions": "den"}).assign(
        kind="cta_rate"
    )
    cd = model.course_daily[model.course_daily["term_id"].notna()]
    comp = (
        cd[["date", "course_id", "term_id", "applications", "form_starts"]]
        .rename(columns={"applications": "num", "form_starts": "den"})
        .assign(kind="completion", key="全チャネル")
    )
    ads = model.ads.groupby(["date", "course_id", "term_id", "platform"], as_index=False)[
        ["clicks", "cost_jpy"]
    ].sum()
    cpc = ads.rename(columns={"platform": "key", "clicks": "num", "cost_jpy": "den"}).assign(
        kind="cpc"
    )
    return pd.concat([cta, comp, cpc], ignore_index=True)


def _cusum(z: np.ndarray, k: float) -> np.ndarray:
    out = np.zeros(len(z))
    acc = 0.0
    for i, v in enumerate(z):
        if np.isfinite(v):
            acc = max(0.0, acc - v - k)
        out[i] = acc
    return out


def _grid(s: pd.DataFrame, model, keys: list[str]) -> pd.DataFrame:
    """系列ごとに、募集開始から（データの最終日か募集終了日まで）の全日付の行を作り、値を当てはめる。"""
    terms = model.master.set_index("term_id")
    g = s[keys].drop_duplicates().reset_index(drop=True)
    st = g["term_id"].map(terms["recruitment_start"])
    en = g["term_id"].map(terms["recruitment_end"]).clip(upper=model.asof)
    n = ((en - st).dt.days + 1).clip(lower=0).to_numpy()
    rep = np.repeat(np.arange(len(g)), n)
    offset = np.arange(n.sum()) - np.repeat(np.cumsum(n) - n, n)
    g = g.iloc[rep].reset_index(drop=True)
    g["date"] = st.to_numpy()[rep] + pd.to_timedelta(offset, unit="D")
    return (
        g.merge(s, on=[*keys, "date"], how="left")
        .sort_values([*keys, "date"])
        .reset_index(drop=True)
    )


def _roll(
    df: pd.DataFrame,
    gid: pd.Series,
    col: str,
    window: int,
    min_periods: int,
    how: str = "sum",
    shift: int = 0,
) -> pd.Series:
    """系列ごとの（ずらした）移動集計。系列の番号 gid で分け、まとめて計算する。"""
    x = df[col].groupby(gid, sort=False).shift(shift) if shift else df[col]
    v = getattr(x.groupby(gid, sort=False).rolling(window, min_periods=min_periods), how)()
    return v.reset_index(level=0, drop=True).sort_index()


def compute_stats(model, cfg: dict) -> pd.DataFrame:
    """全日分の判定値（期待値・比・z値・前週比など）。しきい値とは独立に計算する。"""
    th = cfg["thresholds"]
    rd, bd, mind = th["alert_recent_days"], th["alert_baseline_days"], th["alert_min_baseline_days"]
    keys = ["kind", "course_id", "term_id", "key"]
    s = _series(model)
    if s.empty:
        return pd.DataFrame()
    df = _grid(s, model, keys)
    gid = df.groupby(keys, sort=False).ngroup()
    df["q"] = df["num"] / df["den"].where(df["den"] > 0)
    b_num = _roll(df, gid, "num", bd, mind, shift=rd)
    b_den = _roll(df, gid, "den", bd, mind, shift=rd)
    base = b_num / b_den.where(b_den > 0)
    q_sd = _roll(df, gid, "q", bd, mind, how="std", shift=rd)
    exp = base * df["den"]
    ratio = df["num"] / exp.where(exp > 0)
    sd = np.maximum(q_sd / base, 1 / np.sqrt(exp.clip(lower=1e-9)))
    z = ((ratio - 1) / sd).where(exp >= 1)
    r_num, r_den = _roll(df, gid, "num", rd, rd), _roll(df, gid, "den", rd, rd)
    p_num, p_den = (
        _roll(df, gid, "num", rd, rd, shift=rd),
        _roll(df, gid, "den", rd, rd, shift=rd),
    )
    r7 = r_num / r_den.where(r_den > 0)
    df = df.assign(
        expected=exp,
        ratio=ratio,
        z=z,
        r7_rate=r7,
        base_rate=base,
        wow=r7 / (p_num / p_den.where(p_den > 0)),
        r7_expected=base * r_den,
        r7_num=r_num,
    )
    df = df.drop(columns="q")
    # セッションの急減（講座×チャネル）
    d = (
        model.daily[model.daily["term_id"].notna()]
        .groupby(["date", "course_id", "term_id", "channel"], as_index=False)["sessions"]
        .sum()
    )
    d = d.rename(columns={"channel": "key", "sessions": "num"}).assign(kind="sessions")
    sp = _grid(d, model, keys)
    sp["num"] = sp["num"].fillna(0)
    sgid = sp.groupby(keys, sort=False).ngroup()
    r7 = _roll(sp, sgid, "num", rd, rd, how="mean")
    b = _roll(sp, sgid, "num", bd, mind, how="mean", shift=rd)
    sp = sp.assign(r7_rate=r7, base_rate=b, ratio=r7 / b)
    return pd.concat([df, sp], ignore_index=True)


def apply_flags(stats: pd.DataFrame, th: dict) -> pd.DataFrame:
    """しきい値で判定する（しきい値を変えて評価し直せるよう、計算と分けている）。"""
    out = (
        stats.sort_values(["kind", "course_id", "term_id", "key", "date"])
        .reset_index(drop=True)
        .copy()
    )
    out["cusum"] = np.nan
    cus = out["kind"] != "sessions"
    vals = np.full(len(out), np.nan)
    for idx in (
        out[cus].groupby(["kind", "course_id", "term_id", "key"], sort=False).indices.values()
    ):
        vals[idx] = _cusum(out["z"].to_numpy()[idx], th.get("cusum_k", 0.5))
    out["cusum"] = vals
    enough = out["r7_expected"].fillna(0) >= th["alert_min_expected"]
    out["flag"] = np.where(
        cus, (out["cusum"] >= th["cusum_h"]) & enough & (out["ratio"] < 1), False
    )
    sess = (
        (out["kind"] == "sessions")
        & (out["base_rate"] >= th["alert_min_daily_sessions"])
        & (out["ratio"] <= th["alert_session_ratio"])
    )
    out["flag"] = out["flag"] | sess
    return out


def naive_flags(
    stats: pd.DataFrame, ratio: float = 0.7, session_ratio: float = 0.5
) -> pd.DataFrame:
    """比較用: 表計算でよく行う「前週比で3割以上の悪化」を、件数を考えずに判定する方法。"""
    out = stats.copy()
    wow_sess = out.groupby(["course_id", "term_id", "key"])["r7_rate"].shift(7)
    out["flag"] = np.where(
        out["kind"] == "sessions", out["r7_rate"] / wow_sess <= session_ratio, out["wow"] <= ratio
    )
    out["flag"] = out["flag"].fillna(False).astype(bool)
    return out


def compute_signals(model, cfg: dict) -> pd.DataFrame:
    return apply_flags(compute_stats(model, cfg), cfg["thresholds"])


def _since(sig: pd.DataFrame, row, asof: pd.Timestamp) -> pd.Timestamp:
    s = sig[
        (sig["kind"] == row.kind)
        & (sig["course_id"] == row.course_id)
        & (sig["key"] == row.key)
        & (sig["term_id"] == row.term_id)
        & (sig["date"] <= asof)
    ]
    s = s.set_index("date")["flag"].sort_index()
    first = asof
    for day in reversed(s.index):
        if not s.loc[day]:
            break
        first = day
    return first


def active_alerts(
    model, cfg: dict, asof: pd.Timestamp | None = None, signals: pd.DataFrame | None = None
) -> pd.DataFrame:
    """asof の時点で出ている警告の一覧（重要度の高い順）。"""
    asof = asof or model.asof
    labels = cfg["channel_labels"]
    sig = signals if signals is not None else compute_signals(model, cfg)
    names = model.master.set_index("term_id")[["course_name", "term_name"]]
    rows = []
    today = sig[(sig["date"] == asof) & sig["flag"]] if not sig.empty else sig
    for r in today.itertuples():
        target = labels.get(r.key, r.key)
        since = _since(sig, r, asof)
        day = f"{asof:%m/%d}"
        if r.kind == "cta_rate":
            msg = (
                f"{target}の申込ボタンのクリック率が下がっています（{day} は通常の{r.ratio:.0%}。"
                f"直近7日 {r.r7_rate:.1%}／通常 {r.base_rate:.1%}）"
            )
        elif r.kind == "completion":
            msg = (
                f"申込完了率（本申込 ÷ 申込ボタンのクリック）が下がっています（{day} は通常の{r.ratio:.0%}。"
                f"直近7日 {r.r7_rate:.1%}／通常 {r.base_rate:.1%}）"
            )
        elif r.kind == "cpc":
            msg = (
                f"{target}のクリック単価が上がっています（{day} は通常の{1 / r.ratio:.1f}倍。"
                f"直近7日 {1 / r.r7_rate:,.0f}円／通常 {1 / r.base_rate:,.0f}円）"
            )
        else:
            msg = f"{target}のセッションが、1日平均 {r.base_rate:,.0f} から {r.r7_rate:,.0f} に減っています（{r.ratio:.0%}）"
        # 重要度: 直近7日の平均でも通常より2割以上悪い（セッションは4割以上少ない）なら「高」
        sev_ratio = (r.r7_rate / r.base_rate) if r.kind != "sessions" else r.ratio
        high = sev_ratio <= (0.6 if r.kind == "sessions" else 0.8)
        rows.append(
            {
                "severity": "高" if high else "中",
                "kind": r.kind,
                "kind_label": KIND_LABEL[r.kind],
                "term_id": r.term_id,
                "course_name": names.loc[r.term_id, "course_name"],
                "term_name": names.loc[r.term_id, "term_name"],
                "target": target if r.kind != "completion" else "全チャネル",
                "since": since,
                "message": msg,
                "hint": HINT[r.kind],
                "order": sev_ratio,
            }
        )
    th = cfg["thresholds"]
    prog = progress_table(model.applications, model.master, asof, cfg)
    for p in prog[prog["phase"] == "募集中"].itertuples():
        if p.status in ("注意", "遅れ"):
            msg = f"予定ペースの{p.pace_ratio:.1%}です（実績 {p.actual:,}件／この時点の予定 {p.expected_to_date:,.0f}件）"
            if not np.isnan(p.forecast_final):
                msg += f"。このままだと着地は約{p.forecast_final:,.0f}件（目標比 {p.forecast_gap:+,.0f}件）"
            hint = f"残り{p.remaining_days}日で目標に届くには、1日あたり {p.required_per_day:,.0f}件が必要です"
            rows.append(
                {
                    "severity": "高" if p.status == "遅れ" else "中",
                    "kind": "pace",
                    "kind_label": KIND_LABEL["pace"],
                    "term_id": p.term_id,
                    "course_name": p.course_name,
                    "term_name": p.term_name,
                    "target": "",
                    "since": asof,
                    "message": msg,
                    "hint": hint,
                    "order": p.pace_ratio,
                }
            )
    for p in prog[(prog["phase"].isin(["募集中", "終了"])) & (prog["tau"] >= 0.2)].itertuples():
        if p.phase == "終了" and p.recruitment_end < asof - pd.Timedelta(days=7):
            continue
        budget = model.master.set_index("term_id").loc[p.term_id, "ad_budget_jpy"]
        if pd.isna(budget) or budget <= 0:
            continue
        spent = model.ads.loc[
            (model.ads["term_id"] == p.term_id) & (model.ads["date"] <= asof), "cost_jpy"
        ].sum()
        pace = (spent / budget) / p.tau
        if pace >= th["budget_over_ratio"]:
            rows.append(
                {
                    "severity": "中",
                    "kind": "budget",
                    "kind_label": KIND_LABEL["budget"],
                    "term_id": p.term_id,
                    "course_name": p.course_name,
                    "term_name": p.term_name,
                    "target": "",
                    "since": asof,
                    "message": f"予算の{spent / budget:.0%}を消化済みです（期間の経過は{p.tau:.0%}）",
                    "hint": "締切前に予算が尽きないか、日予算と入札単価を確認してください",
                    "order": 1 / pace,
                }
            )
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df["_o"] = df["severity"].map({"高": 0, "中": 1})
    return df.sort_values(["_o", "order"]).drop(columns=["_o", "order"]).reset_index(drop=True)


def alert_history(sig: pd.DataFrame) -> pd.DataFrame:
    """警告が出ていた期間の一覧（連続した日を1件にまとめる）。"""
    f = sig[sig["flag"]].sort_values(["kind", "course_id", "term_id", "key", "date"])
    if f.empty:
        return pd.DataFrame(columns=["kind", "course_id", "term_id", "key", "start", "end", "days"])
    gap = f.groupby(["kind", "course_id", "term_id", "key"])["date"].diff().dt.days.ne(1)
    f = f.assign(run=gap.cumsum())
    out = f.groupby(["run", "kind", "course_id", "term_id", "key"], as_index=False).agg(
        start=("date", "min"), end=("date", "max"), days=("date", "size")
    )
    return out.drop(columns="run")
