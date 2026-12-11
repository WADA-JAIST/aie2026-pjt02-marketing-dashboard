"""目標進捗・前回比較・悪化の検知・通知。"""

import numpy as np
import pandas as pd

from mkdash import alerts, inject, metrics, notify, progress, schema


def test_curve_is_linear_without_finished_terms(dfs):
    curve, used = progress.reference_curve(
        dfs["applications"], dfs["course_master"], pd.Timestamp("2026-01-20")
    )
    assert used == [] and np.allclose(curve, progress.GRID)


def test_reference_curve_is_monotonic_and_ends_at_one(model):
    curve, used = progress.reference_curve(model.applications, model.master, model.asof)
    assert len(used) == 2
    assert np.all(np.diff(curve) >= -1e-12) and curve[-1] == 1.0


def test_progress_values(model, cfg):
    pt = progress.progress_table(model.applications, model.master, model.asof, cfg).set_index(
        "term_id"
    )
    done = pt[pt["phase"] == "終了"]
    assert (done["forecast_final"] == done["actual"]).all()
    cur = pt.loc["X-2026U"]
    assert cur["phase"] == "募集中" and cur["status"] in ("順調", "注意", "遅れ")
    assert cur["gap"] == cur["target"] - cur["actual"]
    assert cur["achievement"] == cur["actual"] / cur["target"]


def test_plan_reaches_target_at_end(model):
    t = model.master.iloc[0]
    curve, _ = progress.reference_curve(model.applications, model.master, model.asof)
    cs = progress.cumulative_series(model.applications, t, model.asof, curve)
    assert cs["plan_cum"].iloc[-1] == t["target_applications"]


def test_compare_with_previous_term(model):
    c = progress.compare_by_day(model.applications, model.master, "X-2026U", model.asof)
    assert c["ref_label"].iloc[0] == "前回（X-2026S）"
    assert c["current_cum"].dropna().is_monotonic_increasing


def test_compare_without_previous_term_uses_average(model):
    c = progress.compare_by_day(model.applications, model.master, "Y-2026S", model.asof)
    assert "平均" in c["ref_label"].iloc[0]


def _flags(dfs, cfg, a=None):
    d = inject.inject(dfs, a, np.random.default_rng(0)) if a else dfs
    m = metrics.build_model(d, cfg)
    return alerts.compute_signals(m, cfg), m


def test_completion_drop_is_detected_within_3_days(dfs, cfg):
    a = inject.Anomaly(
        "completion_drop",
        "X-2026S",
        "全チャネル",
        pd.Timestamp("2026-02-15"),
        pd.Timestamp("2026-02-25"),
        0.3,
    )
    sig, _ = _flags(dfs, cfg, a)
    hit = sig[
        (sig["kind"] == "completion")
        & (sig["term_id"] == "X-2026S")
        & sig["flag"]
        & (sig["date"] >= a.start)
    ]
    assert len(hit) and (hit["date"].min() - a.start).days <= 3


def test_cpc_spike_is_detected(dfs, cfg):
    a = inject.Anomaly(
        "cpc_spike",
        "Y-2026S",
        "Google広告",
        pd.Timestamp("2026-03-10"),
        pd.Timestamp("2026-04-15"),
        2.0,
    )
    sig, _ = _flags(dfs, cfg, a)
    hit = sig[
        (sig["kind"] == "cpc")
        & (sig["key"] == "Google広告")
        & sig["flag"]
        & (sig["date"] >= a.start)
    ]
    assert len(hit) and (hit["date"].min() - a.start).days <= 3


def test_proposed_rule_has_fewer_false_alerts_than_week_over_week(model, cfg):
    stats = alerts.compute_stats(model, cfg)
    proposed = alerts.apply_flags(stats, cfg["thresholds"])["flag"].sum()
    naive = alerts.naive_flags(stats)["flag"].sum()
    assert proposed < naive


def test_notify_message_lists_alerts(model, cfg):
    al = alerts.active_alerts(model, cfg)
    text = notify.build_message(al, model.asof)["text"]
    assert model.asof.strftime("%Y-%m-%d") in text
    for label in al["kind_label"]:
        assert label in text


def test_master_edit_is_reflected_without_code_change(cfg, dfs):
    """R-2: 講座の追加と目標の変更は、マスタの行を変えるだけで判定に反映される。"""
    master = dfs["course_master"].copy()
    running = master.sort_values("recruitment_start").iloc[-1]
    new = running.copy()
    new["course_id"], new["course_name"] = "C999", "講座Z"
    new["landing_page"], new["term_id"] = "/course-z/", "Z-2026U"
    master = pd.concat([master, new.to_frame().T], ignore_index=True)
    raw = master.astype(str).replace({"NaT": "", "nan": ""})
    for c in ("recruitment_start", "recruitment_end", "course_start"):
        raw[c] = pd.to_datetime(master[c]).dt.strftime("%Y-%m-%d")
    res = schema.validate("course_master", raw, cfg)
    assert res.ok, [i.text() for i in res.issues]
    model = metrics.build_model({**dfs, "course_master": res.df}, cfg)
    pt = progress.progress_table(model.applications, model.master, model.asof, cfg)
    assert "Z-2026U" in set(pt["term_id"])
    # 目標を半分にすると、同じ実績でも達成率が2倍になる
    m2 = res.df.copy()
    m2.loc[m2["term_id"] == running["term_id"], "target_applications"] //= 2
    pt2 = progress.progress_table(model.applications, m2, model.asof, cfg).set_index("term_id")
    pt1 = pt.set_index("term_id")
    tid = running["term_id"]
    assert abs(pt2.loc[tid, "achievement"] / pt1.loc[tid, "achievement"] - 2) < 0.01
