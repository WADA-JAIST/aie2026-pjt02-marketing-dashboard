"""流入チャネルとファネル: 講座LPごとの、チャネル別のアクセス・CVR・CPA の推移（M-2）と、キーイベント別の転換（R-1）。"""

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from common import CHANNEL_COLOR, CHANNEL_ORDER, ch_label, get_model, sidebar_asof, style_fig

from mkdash import metrics

model = get_model()
asof = sidebar_asof(model)

st.title("流入チャネルとファネル")

# 指標名には「どの段階からどの段階への割合か」を含める
METRICS = {
    "アクセス数（セッション＝LP到達）": ("sessions", ",.0f", "件"),
    "申込ボタンのクリック数": ("form_starts", ",.0f", "件"),
    "申込ボタンのクリック率（LP到達→申込ボタン）": ("cta_rate", ".1%", ""),
    "申込完了率（申込ボタン→本申込、GA4）": ("submit_rate", ".1%", ""),
    "本申込数（補正後の推定）": ("applications_est", ",.0f", "件"),
    "本申込CVR（LP到達→本申込、補正後）": ("cvr", ".2%", ""),
    "広告費": ("cost_jpy", ",.0f", "円"),
    "CPA（広告費÷本申込〈補正後〉）": ("cpa", ",.0f", "円"),
    "クリック単価（広告費÷クリック数）": ("cpc", ",.0f", "円"),
}

m = model.master
courses = m.drop_duplicates("course_id")
f1, f2, f3, f4 = st.columns([1.6, 2, 1.1, 2.4])
course_opts = ["（すべての講座）", *courses["course_id"]]
course_label = {r.course_id: f"{r.course_name}（{r.landing_page}）" for r in courses.itertuples()}
running = m[(m["recruitment_start"] <= asof) & (m["recruitment_end"] >= asof)]
cid = f1.selectbox(
    "講座（LP）",
    course_opts,
    index=course_opts.index(running["course_id"].iloc[0]) if len(running) else 0,
    format_func=lambda c: course_label.get(c, c),
)
terms = m if cid == "（すべての講座）" else m[m["course_id"] == cid]
term_opts = ["（期間で指定）", *terms["term_id"]]
default_term = running[running["course_id"] == cid]["term_id"]
tid = f2.selectbox(
    "募集回",
    term_opts,
    index=term_opts.index(default_term.iloc[0]) if len(default_term) else 0,
    format_func=lambda t: (
        t
        if t.startswith("（")
        else f"{t}（{m.set_index('term_id').loc[t, 'recruitment_start']:%Y/%m/%d}〜）"
    ),
)
freq = f3.radio(
    "集計の単位",
    ["D", "W", "M"],
    index=1,
    horizontal=True,
    format_func={"D": "日", "W": "週", "M": "月"}.get,
)
metric_name = f4.selectbox("指標", list(METRICS), index=2)

d = model.daily[model.daily["date"] <= asof]
if cid != "（すべての講座）":
    d = d[d["course_id"] == cid]
if tid != "（期間で指定）":
    d = d[d["term_id"] == tid]
else:
    lo, hi = d["date"].min().date(), asof.date()
    rng = st.slider(
        "期間",
        min_value=lo,
        max_value=hi,
        value=(max(lo, (asof - pd.Timedelta(days=90)).date()), hi),
        format="YYYY/MM/DD",
    )
    d = d[(d["date"] >= pd.Timestamp(rng[0])) & (d["date"] <= pd.Timestamp(rng[1]))]
    if st.toggle(
        "募集期間中の日だけで集計する",
        value=True,
        help="募集期間外は申込フォームが閉じているため、率が0%に見えるのを避けます",
    ):
        d = d[d["term_id"].notna()]
present = [c for c in CHANNEL_ORDER if c in set(d["channel"])]
chs = st.multiselect("チャネル", present, default=present, format_func=ch_label)
d = d[d["channel"].isin(chs)]
if d.empty:
    st.info("条件に合うデータがありません。")
    st.stop()

col, fmt, unit = METRICS[metric_name]
ts = metrics.timeseries(d, freq, ["channel"])
shown = [
    c
    for c in chs
    if not (col in ("cost_jpy", "cpa", "cpc") and ts.loc[ts["channel"] == c, "cost_jpy"].sum() == 0)
]
fig = go.Figure()
for ch in shown:
    s = ts[ts["channel"] == ch].sort_values("period")
    fig.add_trace(
        go.Scatter(
            x=s["period"],
            y=s[col],
            name=ch_label(ch),
            mode="lines+markers" if freq != "D" else "lines",
            line=dict(color=CHANNEL_COLOR.get(ch, "#9c9c9c"), width=2),
            marker=dict(size=8, line=dict(color="#ffffff", width=2)),
            hovertemplate=f"{ch_label(ch)}: %{{y:{fmt}}}{unit}<extra></extra>",
        )
    )
style_fig(
    fig,
    height=400,
    y_title=f"{metric_name}{'（' + unit + '）' if unit else ''}",
    y_format=fmt if "%" in fmt else None,
)
fig.update_layout(hovermode="x unified")
fig.update_xaxes(tickformat="%m/%d" if freq != "M" else "%Y/%m", hoverformat="%Y/%m/%d")
st.plotly_chart(fig, width="stretch")
last_day = d["date"].max()
period_end = {
    "D": last_day,
    "W": ts["period"].max() + pd.Timedelta(days=6),
    "M": ts["period"].max() + pd.offsets.MonthEnd(0),
}[freq]
notes = []
if last_day < period_end:
    notes.append(
        f"最後の区切り（{ts['period'].max():%m/%d}〜）は {last_day:%m/%d} までの途中の集計です。"
    )
if col in ("applications_est", "cvr", "cpa"):
    notes.append(
        "本申込はGA4では約1割少なく計測されるため、申込システムの実数をGA4の本申込のチャネル構成比（直近7日）で按分した「補正後」の値を使っています。"
    )
if col == "cpa":
    notes.append(
        "CPA は広告費のかかるチャネル（検索広告＝Google広告、SNS広告＝Meta広告・X広告）だけ計算します。"
    )
for n in notes:
    st.caption(n)

st.subheader("チャネル別の合計")
tot = metrics.totals(d, ["channel"])
tot["channel"] = pd.Categorical(tot["channel"], CHANNEL_ORDER, ordered=True)
tot = tot.sort_values("channel")
view = pd.DataFrame(
    {
        "チャネル": tot["channel"].astype(str).map(ch_label),
        "LP到達（セッション）": tot["sessions"],
        "申込ボタン": tot["form_starts"],
        "申込ボタンのクリック率": tot["cta_rate"] * 100,
        "本申込（GA4）": tot["ga4_submits"],
        "申込完了率": tot["submit_rate"] * 100,
        "本申込（補正後）": tot["applications_est"].round(0).astype("Int64"),
        "本申込CVR": tot["cvr"] * 100,
        "広告費（円）": tot["cost_jpy"].map(lambda v: f"{v:,.0f}" if v > 0 else "—"),
        "CPA（円）": tot["cpa"].map(lambda v: f"{v:,.0f}" if pd.notna(v) else "—"),
    }
)
st.dataframe(
    view,
    hide_index=True,
    width="stretch",
    column_config={
        "LP到達（セッション）": st.column_config.NumberColumn(format="localized"),
        "申込ボタン": st.column_config.NumberColumn(format="localized"),
        "申込ボタンのクリック率": st.column_config.NumberColumn(
            format="%.1f%%", help="申込ボタンのクリック数 ÷ セッション数"
        ),
        "本申込（GA4）": st.column_config.NumberColumn(format="localized"),
        "申込完了率": st.column_config.NumberColumn(
            format="%.1f%%", help="本申込（GA4）÷ 申込ボタンのクリック数"
        ),
        "本申込（補正後）": st.column_config.NumberColumn(format="localized"),
        "本申込CVR": st.column_config.NumberColumn(
            format="%.2f%%", help="本申込（補正後）÷ セッション数"
        ),
    },
)
st.download_button(
    "この表をCSVで保存",
    view.to_csv(index=False).encode("utf-8-sig"),
    file_name=f"channel_totals_{asof:%Y%m%d}.csv",
    mime="text/csv",
)

st.subheader("ファネル（LP到達 → 申込ボタン → 本申込）")
fl, fr = st.columns([1, 1.3])
fn = d[["sessions", "form_starts", "ga4_submits", "applications_est"]].sum()
stages = [
    "LP到達（セッション）",
    "申込ボタンのクリック",
    "本申込（GA4計測）",
    "本申込（実数、補正後）",
]
vals = [fn["sessions"], fn["form_starts"], fn["ga4_submits"], fn["applications_est"]]
fun = go.Figure(
    go.Funnel(
        y=stages,
        x=vals,
        texttemplate="%{value:,.0f}<br>前の段階の%{percentPrevious:.0%}",
        marker=dict(color=["#257de0", "#257de0", "#9dc8f7", "#1b64be"]),
        hovertemplate="%{y}: %{x:,.0f}<extra></extra>",
    )
)
style_fig(fun, height=300)
fun.update_layout(showlegend=False)
fl.plotly_chart(fun, width="stretch")
fl.caption(
    "「前の段階に対する割合」を表示。最後の段は、GA4で取りこぼした申込を補った実数ベースの値です。"
)
fb = metrics.funnel(d, by=["channel"])
fb["channel"] = pd.Categorical(fb["channel"], CHANNEL_ORDER, ordered=True)
fb = fb.sort_values("channel")
bars = go.Figure()
for name, colname, color in (
    ("LP到達→申込ボタン", "cta_rate", "#257de0"),
    ("申込ボタン→本申込（GA4）", "submit_rate", "#f47230"),
):
    bars.add_trace(
        go.Bar(
            y=fb["channel"].astype(str).map(ch_label),
            x=fb[colname],
            name=name,
            orientation="h",
            marker_color=color,
            text=[f"{v:.1%}" for v in fb[colname]],
            textposition="outside",
            hovertemplate=f"%{{y}} {name}: %{{x:.1%}}<extra></extra>",
        )
    )
style_fig(bars, height=320, y_format=None)
bars.update_layout(barmode="group", bargap=0.25)
bars.update_xaxes(
    tickformat=".0%",
    showgrid=True,
    gridcolor="#e7e7e7",
    range=[0, float(fb[["cta_rate", "submit_rate"]].max().max()) * 1.25],
)
bars.update_yaxes(autorange="reversed", gridcolor="rgba(0,0,0,0)")
bars.update_traces(marker_line_width=0, marker_cornerradius=3)
fr.plotly_chart(bars, width="stretch")
fr.caption("チャネルごとの段階別の転換率。推移は上のグラフで指標を切り替えて確認できます。")

paid = tot[tot["cost_jpy"] > 0]
if not paid.empty:
    st.subheader("CPA の算出方法の比較（広告チャネル）")
    cpa = pd.DataFrame(
        {
            "チャネル": paid["channel"].astype(str).map(ch_label),
            "広告費（円）": paid["cost_jpy"],
            "本申込（補正後）": paid["applications_est"].round(0),
            "CPA（採用：補正後）": paid["cpa"].round(0),
            "本申込（GA4）": paid["ga4_submits"],
            "CPA（GA4の本申込）": paid["cpa_ga4"].round(0),
            "媒体の報告CV": paid["platform_conversions"],
            "CPA（媒体の報告）": paid["cpa_platform"].round(0),
        }
    )
    st.dataframe(
        cpa,
        hide_index=True,
        width="stretch",
        column_config={
            c: st.column_config.NumberColumn(format="localized") for c in cpa.columns[1:]
        },
    )
    st.caption(
        "採用した CPA は、申込システムの実数をGA4の構成比で按分した本申込を分母にしています。"
        "GA4の本申込は同意状況などで約1割少なく出るため、CPAが高めに出ます。"
        "媒体の報告CVは、媒体ごとに計測やアトリビューションの方法が違い、GA4とも一致しないため参考値です。"
    )
