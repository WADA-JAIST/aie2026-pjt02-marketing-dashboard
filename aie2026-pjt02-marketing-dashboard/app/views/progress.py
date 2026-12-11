"""募集回の進捗と前回比較: 累積申込数を予定ペース・目標・着地予測と重ね、前回の募集回と比べる（M-3, R-3, O-3）。"""

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from common import CFG, INK2, STATUS, fmt_int, fmt_pct, get_model, sidebar_asof, style_fig

from mkdash import progress

model = get_model()
asof = sidebar_asof(model)

st.title("募集回の進捗と前回比較")
st.caption(f"{asof:%Y年%m月%d日} 時点。本申込数は申込システムの実数です。")

pt = progress.progress_table(model.applications, model.master, asof, CFG)
pt = pt[pt["phase"] != "募集前"]
if pt.empty:
    st.info("この日までに始まった募集回はありません。")
    st.stop()
labels = {
    r.term_id: f"{r.course_name} {r.term_name}（{r.term_id}・{r.phase}）" for r in pt.itertuples()
}
running = list(pt.loc[pt["phase"] == "募集中"].sort_values("pace_ratio")["term_id"])
default = running[0] if running else pt["term_id"].iloc[-1]
tid = st.selectbox(
    "募集回", list(labels), index=list(labels).index(default), format_func=labels.get
)
r = pt.set_index("term_id").loc[tid]
row = model.master.set_index("term_id").loc[tid]
row = pd.Series({**row.to_dict(), "term_id": tid})

curve, used = progress.reference_curve(model.applications, model.master, asof, exclude=tid)
cs = progress.cumulative_series(model.applications, row, asof, curve)

color, icon, _ = STATUS.get(r["status"], ("gray", "", ""))
st.badge(r["status"], icon=icon, color=color)
c1, c2, c3, c4, c5 = st.columns(5)
c1.metric(f"実績（目標 {r['target']:,}）", f"{r['actual']:,}件")
c2.metric("差（目標−実績）", f"{r['gap']:,}件")
c3.metric("達成率", fmt_pct(r["achievement"], 1))
c4.metric("予定ペース比", fmt_pct(r["pace_ratio"], 1))
c5.metric(
    "着地予測",
    f"{fmt_int(r['forecast_final'])}件" if pd.notna(r["forecast_final"]) else "—",
    delta=f"{r['forecast_gap']:+,.0f}件（目標比）" if pd.notna(r["forecast_gap"]) else None,
)

fig = go.Figure()
fig.add_trace(
    go.Scatter(
        x=cs["date"],
        y=cs["plan_cum"],
        name="予定ペース",
        line=dict(color=INK2, width=2, dash="dash"),
        hovertemplate="%{x|%m/%d} 予定 %{y:,.0f}件<extra></extra>",
    )
)
fig.add_trace(
    go.Scatter(
        x=cs["date"],
        y=cs["actual_cum"],
        name="累積申込数（実績）",
        line=dict(color="#257de0", width=2),
        hovertemplate="%{x|%m/%d} 実績 %{y:,.0f}件<extra></extra>",
    )
)
if r["phase"] == "募集中" and pd.notna(r["forecast_final"]):
    fut = cs[cs["date"] >= asof].copy()
    fut["fc"] = fut["plan_cum"] / r["target"] * r["forecast_final"]
    fig.add_trace(
        go.Scatter(
            x=fut["date"],
            y=fut["fc"],
            name="着地予測",
            line=dict(color="#257de0", width=2, dash="dot"),
            hovertemplate="%{x|%m/%d} 予測 %{y:,.0f}件<extra></extra>",
        )
    )
    fig.add_annotation(
        x=fut["date"].iloc[-1],
        y=r["forecast_final"],
        text=f"予測 {r['forecast_final']:,.0f}件",
        showarrow=True,
        arrowcolor="#c2c2c2",
        ax=-50,
        ay=50,
        font=dict(color="#191919"),
        bgcolor="#ffffff",
    )
fig.add_hline(
    y=r["target"],
    line=dict(color="#c2c2c2", width=1),
    annotation_text=f"目標 {r['target']:,}件",
    annotation_position="top left",
    annotation_font_color=INK2,
)
style_fig(fig, height=400, y_title="累積申込数（件）")
fig.update_layout(hovermode="x unified")
fig.update_xaxes(tickformat="%m/%d", hoverformat="%Y/%m/%d")
st.plotly_chart(fig, width="stretch")
basis = "、".join(used) if used else "なし（直線のペースを使用）"
st.caption(f"予定ペース = 目標 × 終了した募集回の累積申込カーブの平均。使った募集回: {basis}")

st.subheader("前回の募集回との比較（募集開始からの経過日数をそろえる）")
cmp = progress.compare_by_day(model.applications, model.master, tid, asof)
ref_label = cmp["ref_label"].iloc[0]
cur_day = int(cmp["current_cum"].notna().sum())
left, right = st.columns(2)
for col, ycur, yref, title, fmt in (
    (left, "current_cum", "ref_cum", "累積申込数（件）", ",.0f"),
    (right, "current_rate", "ref_rate", "目標に対する達成率", ".0%"),
):
    f = go.Figure()
    f.add_trace(
        go.Scatter(
            x=cmp["day"],
            y=cmp[yref],
            name=ref_label,
            line=dict(color=INK2, width=2, dash="dash"),
            hovertemplate=f"%{{x}}日目 %{{y:{fmt}}}<extra></extra>",
        )
    )
    f.add_trace(
        go.Scatter(
            x=cmp["day"],
            y=cmp[ycur],
            name=f"今回（{tid}）",
            line=dict(color="#257de0", width=2),
            hovertemplate=f"%{{x}}日目 %{{y:{fmt}}}<extra></extra>",
        )
    )
    style_fig(f, height=300, y_title=title, y_format=".0%" if "%" in fmt else None)
    f.update_xaxes(title=dict(text="募集開始からの経過日数", font=dict(color=INK2)))
    f.update_layout(hovermode="x unified")
    col.plotly_chart(f, width="stretch")
at = cmp[cmp["day"] == cur_day]
if cur_day and not at.empty and pd.notna(at["ref_rate"].iloc[0]):
    a = at.iloc[0]
    diff = a["current_rate"] - a["ref_rate"]
    word = "上回って" if diff >= 0 else "下回って"
    st.info(
        f"{cur_day}日目の達成率は、今回 {a['current_rate']:.1%}、{ref_label} {a['ref_rate']:.1%} です（{abs(diff) * 100:.1f}ポイント{word}います）。",
        icon=":material/compare_arrows:",
    )
if "平均" in ref_label:
    st.caption(
        "この講座には前回の募集回が無いため、終了した他の募集回の平均（目標に対する達成率）と比べています。"
    )

st.subheader("日別の申込数")
daily = (
    progress.daily_counts(model.applications, row).reindex(cs["date"], fill_value=0).astype(float)
)
daily[daily.index > asof] = np.nan
bar = go.Figure(
    go.Bar(
        x=daily.index,
        y=daily.to_numpy(),
        marker_color="#257de0",
        hovertemplate="%{x|%m/%d} %{y:,.0f}件<extra></extra>",
    )
)
style_fig(bar, height=240, y_title="申込数（件）")
bar.update_traces(marker_line_width=0, marker_cornerradius=3)
bar.update_layout(bargap=0.15, showlegend=False)
bar.update_xaxes(tickformat="%m/%d")
st.plotly_chart(bar, width="stretch")
