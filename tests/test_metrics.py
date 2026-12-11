"""集計の正しさ。画面の数値が、元データから別の方法で求めた値と一致することを確かめる。"""

import numpy as np
import pandas as pd
import pytest

from mkdash import metrics


def test_totals_reconcile_with_raw_data(model, dfs):
    d = model.daily
    assert d["sessions"].sum() == dfs["ga4"]["sessions"].sum()
    assert d["form_starts"].sum() == dfs["ga4"]["form_starts"].sum()
    assert d["cost_jpy"].sum() == pytest.approx(dfs["ads"]["cost_jpy"].sum())
    assert d["applications_est"].sum() == pytest.approx(dfs["applications"]["applications"].sum())


def test_estimated_applications_keep_daily_totals(model, dfs):
    est = model.daily.groupby(["date", "course_id"])["applications_est"].sum()
    act = dfs["applications"].groupby(["date", "course_id"])["applications"].sum()
    pd.testing.assert_series_equal(est.reindex(act.index), act.astype(float), check_names=False)


def test_cvr_definitions_against_raw_data(model, dfs):
    """講座×チャネルの申込ボタンのクリック率を、元データから直接計算した値と比べる。"""
    g = dfs["ga4"]
    lp = dfs["course_master"].iloc[0]["landing_page"]
    raw = g[(g["landing_page"] == lp) & (g["channel"] == "Organic Search")]
    expected = raw["form_starts"].sum() / raw["sessions"].sum()
    cid = dfs["course_master"].iloc[0]["course_id"]
    t = metrics.totals(
        model.daily[
            (model.daily["course_id"] == cid) & (model.daily["channel"] == "Organic Search")
        ],
        ["channel"],
    )
    assert t["cta_rate"].iloc[0] == pytest.approx(expected)


def test_cpa_uses_estimated_paid_applications(model, dfs):
    t = metrics.totals(model.daily[model.daily["channel"] == "Paid Search"], ["channel"])
    google = dfs["ads"][dfs["ads"]["platform"] == "Google広告"]["cost_jpy"].sum()
    assert t["cost_jpy"].iloc[0] == pytest.approx(google)
    assert t["cpa"].iloc[0] == pytest.approx(google / t["applications_est"].iloc[0])


def test_no_cpa_for_channels_without_ad_cost(model):
    t = metrics.totals(model.daily, ["channel"]).set_index("channel")
    assert np.isnan(t.loc["Organic Search", "cpa"])


def test_weekly_periods_start_on_monday(model):
    ts = metrics.timeseries(model.daily, "W", ["channel"])
    assert (ts["period"].dt.day_of_week == 0).all()


def test_rates_handle_zero_division():
    df = pd.DataFrame({c: [0.0] for c in metrics.SUM_COLS})
    r = metrics.add_rates(df)
    assert np.isnan(r.loc[0, "cta_rate"]) and np.isnan(r.loc[0, "cpa"])


def test_term_summary_coverage_is_ga4_over_actual(model, dfs):
    ts = metrics.term_summary(model).set_index("term_id")
    t = ts.index[0]
    actual = dfs["applications"].loc[dfs["applications"]["term_id"] == t, "applications"].sum()
    assert ts.loc[t, "applications"] == actual
    assert 0.5 < ts.loc[t, "coverage"] < 1.1
