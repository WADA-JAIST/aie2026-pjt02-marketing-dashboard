"""募集回ごとの目標進捗・着地予測と、前回の募集回との比較。

申込は募集開始の直後と締切の直前に集中するため、経過日数に比例する「直線のペース」では
途中の進み具合を正しく判断できません。そこで、終了した募集回の累積申込カーブ
（経過割合 → 累積の割合）の平均を「予定ペース」とします。終了した募集回が無い場合は直線を使います。
本申込数は、申込システムの実数（applications_daily）を使います。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

GRID = np.linspace(0, 1, 101)


def _tau(dates, start: pd.Timestamp, end: pd.Timestamp) -> np.ndarray:
    length = (end - start).days + 1
    pos = (pd.DatetimeIndex(dates) - start).days.to_numpy() + 1
    return np.clip(pos / length, 0, 1)


def daily_counts(apps: pd.DataFrame, row, until: pd.Timestamp | None = None) -> pd.Series:
    """募集期間の各日の本申込数（データの無い日は0）。"""
    end = row.recruitment_end if until is None else min(row.recruitment_end, until)
    days = pd.date_range(row.recruitment_start, end, freq="D")
    a = apps[apps["term_id"] == row.term_id].groupby("date")["applications"].sum()
    return a.reindex(days, fill_value=0)


def cohort_share_curve(apps: pd.DataFrame, row) -> np.ndarray:
    """1つの募集回の累積申込の割合を、経過割合 GRID 上の値として返す。"""
    cnt = daily_counts(apps, row).cumsum()
    if cnt.empty or cnt.iloc[-1] == 0:
        return GRID.copy()
    share = cnt.to_numpy() / cnt.iloc[-1]
    tau = _tau(cnt.index, row.recruitment_start, row.recruitment_end)
    return np.interp(GRID, np.r_[0, tau], np.r_[0, share])


def reference_curve(
    apps: pd.DataFrame, master: pd.DataFrame, asof: pd.Timestamp, exclude: str | None = None
) -> tuple[np.ndarray, list[str]]:
    """asof までに終わった募集回の累積カーブの平均。使った募集回IDも返す。"""
    done = master[(master["recruitment_end"] < asof) & (master["term_id"] != exclude)]
    by_term = dict(tuple(apps.groupby("term_id")))  # 募集回ごとに一度だけ分けておく
    curves, used = [], []
    for r in done.itertuples():
        if r.term_id in by_term:
            curves.append(cohort_share_curve(by_term[r.term_id], r))
            used.append(r.term_id)
    if not curves:
        return GRID.copy(), []
    return np.mean(curves, axis=0), used


def progress_table(
    apps: pd.DataFrame,
    master: pd.DataFrame,
    asof: pd.Timestamp,
    cfg: dict,
    curve: np.ndarray | None = None,
) -> pd.DataFrame:
    th = cfg["thresholds"]
    if curve is None:
        curve, _ = reference_curve(apps, master, asof)
    upto = apps[apps["date"] <= asof].groupby("term_id")["applications"].sum()
    rows = []
    for r in master.itertuples():
        actual = int(upto.get(r.term_id, 0))
        total_days = (r.recruitment_end - r.recruitment_start).days + 1
        if asof < r.recruitment_start:
            phase, tau = "募集前", 0.0
        elif asof >= r.recruitment_end:
            phase, tau = "終了", 1.0
        else:
            phase, tau = "募集中", float(_tau([asof], r.recruitment_start, r.recruitment_end)[0])
        share = float(np.interp(tau, GRID, curve))
        expected = r.target_applications * share
        if phase == "終了":
            forecast = float(actual)
        elif phase == "募集中" and share >= 0.05:
            forecast = actual / share
        else:
            forecast = np.nan
        pace = actual / expected if expected > 0 else np.nan
        if phase == "募集中" and not np.isnan(pace):
            status = (
                "順調" if pace >= th["pace_ok"] else ("注意" if pace >= th["pace_warn"] else "遅れ")
            )
        elif phase == "終了":
            status = "達成" if actual >= r.target_applications else "未達"
        else:
            status = "—"
        remaining = max((r.recruitment_end - asof).days, 0) if phase == "募集中" else 0
        need = max(r.target_applications - actual, 0) / remaining if remaining > 0 else np.nan
        rows.append(
            {
                "term_id": r.term_id,
                "course_id": r.course_id,
                "course_name": r.course_name,
                "term_name": r.term_name,
                "recruitment_start": r.recruitment_start,
                "recruitment_end": r.recruitment_end,
                "phase": phase,
                "elapsed_days": min(max((asof - r.recruitment_start).days + 1, 0), total_days),
                "total_days": total_days,
                "remaining_days": remaining,
                "tau": tau,
                "target": r.target_applications,
                "actual": actual,
                "gap": r.target_applications - actual,
                "achievement": actual / r.target_applications,
                "expected_to_date": expected,
                "pace_ratio": pace,
                "forecast_final": forecast,
                "forecast_gap": forecast - r.target_applications
                if not np.isnan(forecast)
                else np.nan,
                "required_per_day": need,
                "status": status,
            }
        )
    return pd.DataFrame(rows)


def cumulative_series(
    apps: pd.DataFrame, row, asof: pd.Timestamp, curve: np.ndarray
) -> pd.DataFrame:
    """1つの募集回の、日ごとの累積実績と予定ペース（目標 × カーブ）。"""
    days = pd.date_range(row.recruitment_start, row.recruitment_end, freq="D")
    cnt = daily_counts(apps, row).reindex(days, fill_value=0).cumsum()
    tau = _tau(days, row.recruitment_start, row.recruitment_end)
    plan = row.target_applications * np.interp(tau, GRID, curve)
    df = pd.DataFrame(
        {
            "date": days,
            "day": np.arange(1, len(days) + 1),
            "actual_cum": cnt.to_numpy().astype(float),
            "plan_cum": plan,
        }
    )
    df.loc[df["date"] > asof, "actual_cum"] = np.nan
    return df


def previous_term(master: pd.DataFrame, term_id: str) -> pd.Series | None:
    """同じ講座の、1つ前の募集回（無ければ None）。"""
    t = master.set_index("term_id").loc[term_id]
    prev = master[
        (master["course_id"] == t["course_id"])
        & (master["recruitment_end"] < t["recruitment_start"])
    ]
    if prev.empty:
        return None
    return prev.sort_values("recruitment_start").iloc[-1]


def compare_by_day(
    apps: pd.DataFrame, master: pd.DataFrame, term_id: str, asof: pd.Timestamp
) -> pd.DataFrame:
    """募集開始からの経過日数をそろえて、今回と比較対象の累積申込数・達成率を並べる（R-3）。

    同じ講座の前回の募集回があればそれと比べる。無ければ、終了した他の募集回の平均
    （目標に対する達成率の推移）と比べる。
    """
    ms = master.set_index("term_id")
    cur = ms.loc[term_id]
    cur_row = pd.Series({**cur.to_dict(), "term_id": term_id})
    cur_cnt = daily_counts(apps, cur_row, until=asof).cumsum()
    out = pd.DataFrame(
        {
            "day": np.arange(1, len(cur_cnt) + 1),
            "current_cum": cur_cnt.to_numpy(),
            "current_rate": cur_cnt.to_numpy() / cur["target_applications"],
        }
    )
    prev = previous_term(master, term_id)
    if prev is not None:
        pc = daily_counts(apps, prev).cumsum()
        ref = pd.DataFrame(
            {
                "day": np.arange(1, len(pc) + 1),
                "ref_cum": pc.to_numpy(),
                "ref_rate": pc.to_numpy() / prev["target_applications"],
            }
        )
        label = f"前回（{prev['term_id']}）"
    else:
        # 前回が無い講座は、終了した他の募集回の平均と比べる。募集期間の長さが違うため、
        # 経過割合をそろえて今回の日数に当てはめる（日数のまま平均すると、短い回が途中で抜けて形が崩れる）
        done = master[(master["recruitment_end"] < asof) & (master["term_id"] != term_id)]
        total = (cur["recruitment_end"] - cur["recruitment_start"]).days + 1
        days = np.arange(1, total + 1)
        rates = []
        for r in done.itertuples():
            pc = daily_counts(apps, r).cumsum()
            tau_r = np.arange(1, len(pc) + 1) / len(pc)
            rates.append(
                np.interp(
                    days / total, np.r_[0, tau_r], np.r_[0, pc.to_numpy() / r.target_applications]
                )
            )
        if not rates:
            return out.assign(ref_cum=np.nan, ref_rate=np.nan, ref_label="比較対象なし")
        avg = np.mean(rates, axis=0)
        ref = pd.DataFrame(
            {"day": days, "ref_rate": avg, "ref_cum": avg * cur["target_applications"]}
        )
        label = "終了した他の募集回の平均（期間の長さをそろえた目標比）"
    out = ref.merge(out, on="day", how="outer").sort_values("day")
    out["ref_label"] = label
    return out.reset_index(drop=True)
