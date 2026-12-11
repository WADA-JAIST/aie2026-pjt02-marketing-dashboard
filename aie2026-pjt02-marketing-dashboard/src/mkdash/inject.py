"""検証用に、データへ異常を注入する（検知の評価に使う）。

提供データのばらつきをそのまま残すため、件数は二項分布で間引き（減らす場合）、
費用は倍率をかけて（増やす場合）変えます。元のデータは変更しません。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass
class Anomaly:
    kind: str  # cta_drop / completion_drop / cpc_spike / session_drop
    term_id: str
    key: str  # チャネル名、広告媒体名、または「全チャネル」
    start: pd.Timestamp
    end: pd.Timestamp
    factor: float


def _thin(x: pd.Series, p: float, rng: np.random.Generator) -> pd.Series:
    return pd.Series(rng.binomial(x.astype(int).to_numpy(), min(max(p, 0.0), 1.0)), index=x.index)


def inject(
    dfs: dict[str, pd.DataFrame], a: Anomaly, rng: np.random.Generator
) -> dict[str, pd.DataFrame]:
    out = {k: v.copy() for k, v in dfs.items()}
    m = out["course_master"].set_index("term_id").loc[a.term_id]
    lp, course = m["landing_page"], m["course_id"]
    g = out["ga4"]
    win = (g["date"] >= a.start) & (g["date"] <= a.end) & (g["landing_page"] == lp)
    if a.kind == "cta_drop":
        sel = win & (g["channel"] == a.key)
        before = g.loc[sel, "ga4_submits"].sum()
        g.loc[sel, "form_starts"] = _thin(g.loc[sel, "form_starts"], a.factor, rng)
        g.loc[sel, "ga4_submits"] = np.minimum(
            _thin(g.loc[sel, "ga4_submits"], a.factor, rng), g.loc[sel, "form_starts"]
        )
        lost = before - g.loc[sel, "ga4_submits"].sum()
        _reduce_apps(out, a, course, lost, rng)
    elif a.kind == "completion_drop":
        g.loc[win, "ga4_submits"] = _thin(g.loc[win, "ga4_submits"], a.factor, rng)
        p = out["applications"]
        sel = (p["term_id"] == a.term_id) & (p["date"] >= a.start) & (p["date"] <= a.end)
        p.loc[sel, "applications"] = _thin(p.loc[sel, "applications"], a.factor, rng)
    elif a.kind == "session_drop":
        sel = win & (g["channel"] == a.key)
        for c in (
            "sessions",
            "total_users",
            "new_users",
            "engaged_sessions",
            "form_starts",
            "ga4_submits",
        ):
            if c in g.columns:
                g.loc[sel, c] = _thin(g.loc[sel, c].fillna(0), a.factor, rng)
    elif a.kind == "cpc_spike":
        ad = out["ads"]
        sel = (
            (ad["term_id"] == a.term_id)
            & (ad["platform"] == a.key)
            & (ad["date"] >= a.start)
            & (ad["date"] <= a.end)
        )
        ad.loc[sel, "cost_jpy"] = (ad.loc[sel, "cost_jpy"] * a.factor).round()
    else:
        raise ValueError(a.kind)
    return out


def _reduce_apps(out: dict, a: Anomaly, course: str, lost: float, rng: np.random.Generator) -> None:
    """GA4 の本申込が減った分（の約1.1倍＝計測率の逆数）だけ、実数の本申込も期間内で減らす。"""
    if lost <= 0:
        return
    p = out["applications"]
    sel = (p["term_id"] == a.term_id) & (p["date"] >= a.start) & (p["date"] <= a.end)
    total = p.loc[sel, "applications"].sum()
    if total <= 0:
        return
    keep = max(0.0, 1 - lost * 1.1 / total)
    p.loc[sel, "applications"] = _thin(p.loc[sel, "applications"], keep, rng)
