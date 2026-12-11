"""4種類のデータを1つの日次表にまとめ、CVR・CPA などを計算する。

数値の使い分け（提供データの README の注意に沿って決めた）
- 目標進捗には、申込システムの本申込数（実数）を使う。GA4 の本申込は同意状況などで約1割少なく出るため。
- チャネル別の本申込数は、実数を GA4 の本申込のチャネル構成比で按分した推定値（補正後）を使う。
- CPA = 広告費 ÷ 広告チャネルの本申込数（補正後の推定）。媒体が報告するコンバージョン数は、
  媒体ごとに計測・アトリビューションが異なり GA4 とも合わないため、参考値として並べて示す。

CVR は「どの段階からどの段階か」を名前に含める（画面と資料も同じ名前）。
- 申込ボタンのクリック率 = 申込ボタンのクリック数 ÷ セッション数（LP到達）
- 申込完了率 = 本申込（GA4） ÷ 申込ボタンのクリック数
- 本申込CVR = 本申込（補正後） ÷ セッション数（LP到達）
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

GA4_COLS = ["sessions", "engaged_sessions", "form_starts", "ga4_submits"]
AD_COLS = ["impressions", "clicks", "cost_jpy", "platform_conversions"]
SUM_COLS = [*GA4_COLS, *AD_COLS, "applications_est"]


@dataclass
class Model:
    ga4: pd.DataFrame
    ads: pd.DataFrame
    applications: pd.DataFrame
    master: pd.DataFrame
    daily: pd.DataFrame  # 日付 × 講座 × チャネル
    course_daily: pd.DataFrame  # 日付 × 講座（本申込の実数を含む）
    asof: pd.Timestamp

    def courses(self) -> pd.DataFrame:
        return self.master.drop_duplicates("course_id")[
            ["course_id", "course_name", "landing_page"]
        ]


def assign_term(df: pd.DataFrame, master: pd.DataFrame) -> pd.Series:
    """講座IDと日付から、その日が属する募集回IDを返す（募集期間外は欠損）。"""
    key = pd.DataFrame(
        {"_pos": np.arange(len(df)), "course_id": df["course_id"].values, "date": df["date"].values}
    )
    cols = ["course_id", "term_id", "recruitment_start", "recruitment_end"]
    m = key.merge(master[cols], on="course_id", how="inner")
    m = m[(m["date"] >= m["recruitment_start"]) & (m["date"] <= m["recruitment_end"])]
    m = m.drop_duplicates("_pos", keep="last")  # 期間が重なるときはマスタの後の行を優先
    vals = np.full(len(df), np.nan, dtype=object)
    vals[m["_pos"].to_numpy()] = m["term_id"].to_numpy()
    return pd.Series(vals, index=df.index, dtype="object")


def channel_shares(ga4: pd.DataFrame, window_days: int = 7) -> pd.DataFrame:
    """講座・日付ごとの、直近 window_days 日の本申込（GA4）のチャネル構成比。

    本申込が0件の期間は、申込ボタンのクリック数の構成比で代える。
    """
    out = []
    for col in ("ga4_submits", "form_starts"):
        pv = ga4.pivot_table(
            index=["course_id", "date"], columns="channel", values=col, aggfunc="sum", fill_value=0
        ).sort_index()
        rolled = pv.groupby(level="course_id", group_keys=False).apply(
            lambda g: g.rolling(window_days, min_periods=1).sum()
        )
        tot = rolled.sum(axis=1)
        out.append(rolled.div(tot.where(tot > 0), axis=0))
    sub, form = out
    form = form.reindex(index=sub.index, columns=sub.columns)
    return sub.where(sub.sum(axis=1).gt(0), form, axis=0) if not sub.empty else sub


def build_model(dfs: dict[str, pd.DataFrame], cfg: dict) -> Model:
    master = dfs["course_master"].copy()
    lp2course = master.drop_duplicates("landing_page").set_index("landing_page")["course_id"]
    ga4 = dfs["ga4"].copy()
    ga4["course_id"] = ga4["landing_page"].map(lp2course)
    ga4 = ga4[ga4["course_id"].notna()]
    ads = dfs["ads"].copy()
    pmap = {k: v["channel"] for k, v in cfg["platforms"].items()}
    ads["channel"] = ads["platform"].map(pmap).fillna("Unassigned")
    ads["platform_conversions"] = ads["platform_conversions"].fillna(0)
    apps = dfs["applications"].copy()

    g = ga4.groupby(["date", "course_id", "channel"], as_index=False)[GA4_COLS].sum()
    a = ads.groupby(["date", "course_id", "channel"], as_index=False)[AD_COLS].sum()
    daily = g.merge(a, on=["date", "course_id", "channel"], how="outer")
    daily[GA4_COLS + AD_COLS] = daily[GA4_COLS + AD_COLS].fillna(0)

    # 本申込（実数）をチャネル別に按分する（補正後の推定）
    ca = apps.groupby(["date", "course_id"], as_index=False)["applications"].sum()
    shares = channel_shares(g)
    long = shares.stack().rename("share").reset_index()
    est = ca.merge(long, on=["course_id", "date"], how="left")
    covered = (
        est.assign(_s=est["share"].fillna(0)).groupby(["course_id", "date"])["_s"].transform("sum")
        > 0
    )
    est_ok = est[covered & est["share"].fillna(0).gt(0)].copy()
    est_ok["applications_est"] = est_ok["applications"] * est_ok["share"]
    # GA4 に手がかりが無い日の申込は「未分類」にする
    miss = (
        est[~covered]
        .drop_duplicates(["course_id", "date"])
        .assign(channel="Unassigned", applications_est=lambda d: d["applications"])
    )
    est_all = pd.concat([est_ok, miss])[["date", "course_id", "channel", "applications_est"]]
    daily = daily.merge(est_all, on=["date", "course_id", "channel"], how="outer")
    daily[SUM_COLS] = daily[SUM_COLS].fillna(0)
    daily["term_id"] = assign_term(daily, master)

    cd = daily.groupby(["date", "course_id"], as_index=False)[SUM_COLS].sum()
    cd = cd.merge(ca, on=["date", "course_id"], how="outer")
    cd[[*SUM_COLS, "applications"]] = cd[[*SUM_COLS, "applications"]].fillna(0)
    cd["term_id"] = assign_term(cd, master)

    dates = [
        ga4["date"].max(),
        ads["date"].max() if len(ads) else None,
        apps["date"].max() if len(apps) else None,
    ]
    asof = max(d for d in dates if d is not None and pd.notna(d))
    daily = daily.sort_values(["date", "course_id", "channel"]).reset_index(drop=True)
    return Model(
        ga4,
        ads,
        apps,
        master,
        daily,
        cd.sort_values(["date", "course_id"]).reset_index(drop=True),
        asof,
    )


def _div(a: pd.Series, b: pd.Series) -> pd.Series:
    b = b.astype(float)
    return a.astype(float).div(b.where(b > 0))


def add_rates(df: pd.DataFrame) -> pd.DataFrame:
    """合計値から率を計算する（0 で割る場合は欠損）。広告費の無い行の CPA は計算しない。"""
    d = df.copy()
    d["cta_rate"] = _div(d["form_starts"], d["sessions"])
    d["submit_rate"] = _div(d["ga4_submits"], d["form_starts"])
    d["cvr"] = _div(d["applications_est"], d["sessions"])
    paid = d["cost_jpy"] > 0
    d["cpa"] = _div(d["cost_jpy"], d["applications_est"]).where(paid)
    d["cpa_ga4"] = _div(d["cost_jpy"], d["ga4_submits"]).where(paid)
    d["cpa_platform"] = _div(d["cost_jpy"], d["platform_conversions"]).where(paid)
    d["cpc"] = _div(d["cost_jpy"], d["clicks"]).where(paid)
    d["ctr"] = _div(d["clicks"], d["impressions"]).where(paid)
    d["engagement_rate"] = _div(d["engaged_sessions"], d["sessions"])
    return d


def period_start(dates: pd.Series, freq: str) -> pd.Series:
    if freq == "W":  # 週の始まりは月曜日
        return dates - pd.to_timedelta(dates.dt.day_of_week, unit="D")
    if freq == "M":
        return dates.dt.to_period("M").dt.to_timestamp()
    return dates


def timeseries(daily: pd.DataFrame, freq: str = "W", by: list[str] | None = None) -> pd.DataFrame:
    """日・週・月で集計し、率を付ける。freq は D / W / M。"""
    by = by or ["channel"]
    d = daily.copy()
    d["period"] = period_start(d["date"], freq)
    g = d.groupby(["period", *by], as_index=False)[SUM_COLS].sum()
    return add_rates(g)


def totals(daily: pd.DataFrame, by: list[str]) -> pd.DataFrame:
    g = (
        daily.groupby(by, as_index=False)[SUM_COLS].sum()
        if by
        else daily[SUM_COLS].sum().to_frame().T
    )
    return add_rates(g)


def funnel(daily: pd.DataFrame, by: list[str] | None = None) -> pd.DataFrame:
    """キーイベントの段階ごとの件数と、次の段階への転換率（ファネル）。"""
    by = by or ["channel"]
    t = daily.groupby(by, as_index=False)[
        ["sessions", "form_starts", "ga4_submits", "applications_est"]
    ].sum()
    t["cta_rate"] = _div(t["form_starts"], t["sessions"])
    t["submit_rate"] = _div(t["ga4_submits"], t["form_starts"])
    t["cvr"] = _div(t["applications_est"], t["sessions"])
    return t


def term_summary(model: Model) -> pd.DataFrame:
    """募集回ごとの合計（GA4 の計測率や CPA の3つの算出方法の比較に使う）。"""
    rows = []
    for r in model.master.itertuples():
        d = model.daily[model.daily["term_id"] == r.term_id]
        paid = d[d["cost_jpy"] > 0]
        apps = model.applications.loc[
            model.applications["term_id"] == r.term_id, "applications"
        ].sum()
        cost = model.ads.loc[model.ads["term_id"] == r.term_id, "cost_jpy"].sum()
        rows.append(
            {
                "term_id": r.term_id,
                "applications": apps,
                "ga4_submits": d["ga4_submits"].sum(),
                "coverage": d["ga4_submits"].sum() / apps if apps else np.nan,
                "cost_jpy": cost,
                "paid_apps_est": paid["applications_est"].sum(),
                "paid_ga4_submits": paid["ga4_submits"].sum(),
                "platform_conversions": model.ads.loc[
                    model.ads["term_id"] == r.term_id, "platform_conversions"
                ].sum(),
            }
        )
    t = pd.DataFrame(rows)
    t["cpa_est"] = _div(t["cost_jpy"], t["paid_apps_est"])
    t["cpa_ga4"] = _div(t["cost_jpy"], t["paid_ga4_submits"])
    t["cpa_platform"] = _div(t["cost_jpy"], t["platform_conversions"])
    return t
