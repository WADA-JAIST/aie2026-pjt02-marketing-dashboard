"""動作確認・自動テスト用の小さな合成データを作る（提供データと同じ列構成）。

提供ダミーデータは公開リポジトリに含めない方針のため、CI とテストはこの合成データで行います。
2講座・3募集回・半年分の日次データです。数値は乱数で作った架空のものです。
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

CHANNELS = [
    "Organic Search",
    "Paid Search",
    "Organic Social",
    "Paid Social",
    "Direct",
    "Referral",
    "Unassigned",
]
BASE = {
    "Organic Search": 300,
    "Paid Search": 0,
    "Organic Social": 140,
    "Paid Social": 0,
    "Direct": 100,
    "Referral": 80,
    "Unassigned": 30,
}
CTA = {
    "Organic Search": 0.20,
    "Paid Search": 0.24,
    "Organic Social": 0.12,
    "Paid Social": 0.13,
    "Direct": 0.28,
    "Referral": 0.26,
    "Unassigned": 0.15,
}
SUBMIT = 0.20  # 申込ボタンのクリック → 本申込
COVER = 0.90  # GA4 で計測される本申込の割合
PLATFORMS = {
    "Google広告": ("Paid Search", "検索", 75.0, 0.055),
    "Meta広告": ("Paid Social", "SNS", 40.0, 0.009),
    "X広告": ("Paid Social", "SNS", 32.0, 0.006),
}

MASTER = [
    # course_id, course_name, landing_page, term_id, term_name, start, end, course_start, target, budget
    (
        "C901",
        "サンプル講座X",
        "/sample-x/",
        "X-2026S",
        "2026 Spring",
        "2026-01-10",
        "2026-03-10",
        "2026-04-01",
        2800,
        2000000,
    ),
    (
        "C901",
        "サンプル講座X",
        "/sample-x/",
        "X-2026U",
        "2026 Summer",
        "2026-05-01",
        "2026-06-30",
        "2026-07-15",
        3200,
        2100000,
    ),
    (
        "C902",
        "サンプル講座Y",
        "/sample-y/",
        "Y-2026S",
        "2026 Spring",
        "2026-02-01",
        "2026-04-15",
        "2026-05-01",
        2600,
        1500000,
    ),
]
START, END = pd.Timestamp("2025-12-01"), pd.Timestamp("2026-06-10")


def generate(
    seed: int = 7, start: pd.Timestamp = START, end: pd.Timestamp = END
) -> dict[str, pd.DataFrame]:
    rng = np.random.default_rng(seed)
    master = pd.DataFrame(
        MASTER,
        columns=[
            "course_id",
            "course_name",
            "landing_page",
            "term_id",
            "term_name",
            "recruitment_start",
            "recruitment_end",
            "course_start",
            "target_applications",
            "ad_budget_jpy",
        ],
    )
    for c in ("recruitment_start", "recruitment_end", "course_start"):
        master[c] = pd.to_datetime(master[c])
    gen_end = max(end, master["recruitment_end"].max())
    dates = pd.date_range(start, gen_end, freq="D")
    n = len(dates)
    dow = dates.day_of_week.to_numpy()
    week = np.where(dow < 5, 1.08, 0.8)
    ga4, ads = [], []
    for cid, cm in master.groupby("course_id"):
        lp = cm["landing_page"].iloc[0]
        term = np.full(n, None, dtype=object)
        tau = np.zeros(n)
        for r in cm.itertuples():
            m = (dates >= r.recruitment_start) & (dates <= r.recruitment_end)
            k = m.sum()
            term[m] = r.term_id
            tau[m] = np.arange(1, k + 1) / k
        inwin = term != None  # noqa: E711
        # 募集の始めと締切前に申込が増える U 字の形
        shape = np.where(
            inwin, 0.7 + 1.6 * np.exp(-tau / 0.06) + 2.4 * np.exp(-(1 - tau) / 0.05), 0.25
        )
        for ch in CHANNELS:
            if BASE[ch] == 0:
                continue
            sess = rng.poisson(BASE[ch] * shape * week * rng.gamma(20, 1 / 20, n))
            fs = np.where(inwin, rng.binomial(sess, CTA[ch]), 0)
            sub = rng.binomial(fs, SUBMIT)
            ga4.append(
                pd.DataFrame(
                    {
                        "date": dates,
                        "landingPage": lp,
                        "sessionDefaultChannelGroup": ch,
                        "sessions": sess,
                        "form": fs,
                        "sub_true": sub,
                    }
                )
            )
        for p, (ch, kind, cpc, ctr) in PLATFORMS.items():
            for r in cm.itertuples():
                m = term == r.term_id
                w = shape[m] * week[m]
                cost = (
                    r.ad_budget_jpy
                    * 0.9
                    * (0.55 if p == "Google広告" else 0.25)
                    * w
                    / w.sum()
                    * rng.lognormal(0, 0.1, m.sum())
                )
                clicks = rng.poisson(cost / (cpc * rng.lognormal(0, 0.05, m.sum())))
                imps = rng.poisson(clicks / ctr)
                conv = rng.poisson(clicks * 0.04)
                ads.append(
                    pd.DataFrame(
                        {
                            "date": dates[m],
                            "platform": p,
                            "campaign_name": f"{r.term_id}_{kind}",
                            "course_id": cid,
                            "term_id": r.term_id,
                            "impressions": imps,
                            "clicks": clicks,
                            "cost_jpy": np.round(cost).astype(int),
                            "platform_conversions": conv,
                        }
                    )
                )
                sess = rng.binomial(clicks, 0.91)
                fs = rng.binomial(sess, CTA[ch])
                sub = rng.binomial(fs, SUBMIT)
                ga4.append(
                    pd.DataFrame(
                        {
                            "date": dates[m],
                            "landingPage": lp,
                            "sessionDefaultChannelGroup": ch,
                            "sessions": sess,
                            "form": fs,
                            "sub_true": sub,
                        }
                    )
                )
    g = (
        pd.concat(ga4)
        .groupby(["date", "landingPage", "sessionDefaultChannelGroup"], as_index=False)[
            ["sessions", "form", "sub_true"]
        ]
        .sum()
    )
    g = g.merge(
        master.drop_duplicates("course_id")[["landing_page", "course_id"]].rename(
            columns={"landing_page": "landingPage"}
        ),
        on="landingPage",
    )
    term_of = {}
    for r in master.itertuples():
        for d in pd.date_range(r.recruitment_start, r.recruitment_end):
            term_of[(r.course_id, d)] = r.term_id
    g["term_id"] = [term_of.get((c, d)) for c, d in zip(g["course_id"], g["date"], strict=True)]
    a = (
        g[g["term_id"].notna()]
        .groupby(["date", "course_id", "term_id"], as_index=False)["sub_true"]
        .sum()
        .rename(columns={"sub_true": "applications"})
    )
    g["keyEvents_application_submit"] = rng.binomial(g["sub_true"], COVER)
    g["engagedSessions"] = rng.binomial(g["sessions"], 0.55)
    g["totalUsers"] = rng.binomial(g["sessions"], 0.88)
    g["newUsers"] = rng.binomial(g["totalUsers"], 0.65)
    g = g.rename(columns={"form": "keyEvents_form_start"})
    g = g[(g["sessions"] > 0) & (g["date"] <= end)]
    g = g[
        [
            "date",
            "landingPage",
            "sessionDefaultChannelGroup",
            "sessions",
            "totalUsers",
            "newUsers",
            "engagedSessions",
            "keyEvents_form_start",
            "keyEvents_application_submit",
        ]
    ]
    ads_df = pd.concat(ads)
    ads_df = ads_df[ads_df["date"] <= end].sort_values(["date", "course_id", "platform"])
    a = a[a["date"] <= end].sort_values(["course_id", "term_id", "date"])
    return {
        "ga4": g.reset_index(drop=True),
        "ads": ads_df.reset_index(drop=True),
        "applications": a.reset_index(drop=True),
        "course_master": master,
    }


def write_csv(data: dict[str, pd.DataFrame], out_dir: Path | str) -> None:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    g = data["ga4"].copy()
    g["date"] = g["date"].dt.strftime("%Y%m%d")  # GA4 の形式
    g.to_csv(out / "ga4_daily.csv", index=False)
    for name, fn in (("ads", "ads_daily.csv"), ("applications", "applications_daily.csv")):
        d = data[name].copy()
        d["date"] = d["date"].dt.strftime("%Y-%m-%d")
        d.to_csv(out / fn, index=False)
    m = data["course_master"].copy()
    for c in ("recruitment_start", "recruitment_end", "course_start"):
        m[c] = m[c].dt.strftime("%Y-%m-%d")
    m.to_csv(out / "course_master.csv", index=False)
