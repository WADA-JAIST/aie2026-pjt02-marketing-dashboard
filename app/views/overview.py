"""概要: 講座ごとの目標進捗を一覧にし、遅れている講座と確認すべきことを目立たせる（M-3, O-1）。"""

import pandas as pd
import streamlit as st
from common import CFG, STATUS, fmt_pct, get_issues, get_model, get_signals, sidebar_asof

from mkdash import alerts, progress, summary

model = get_model()
asof = sidebar_asof(model)
th = CFG["thresholds"]

st.title("概要")
st.caption(f"{asof:%Y年%m月%d日} 時点。本申込数は申込システムの実数です。")

pt = progress.progress_table(model.applications, model.master, asof, CFG)
order_phase = {"募集中": 0, "募集前": 1, "終了": 2}
order_status = {"遅れ": 0, "注意": 1, "順調": 2, "未達": 3, "達成": 4, "—": 5}
pt = (
    pt.assign(_p=pt["phase"].map(order_phase), _s=pt["status"].map(order_status))
    .sort_values(["_p", "_s", "pace_ratio"])
    .drop(columns=["_p", "_s"])
)

st.subheader("目標進捗の一覧")
view = pd.DataFrame(
    {
        "講座": pt["course_name"],
        "募集回": pt["term_id"],
        "状況": pt["phase"],
        "判定": [f"{STATUS.get(s, ('', '', ''))[2]} {s}" for s in pt["status"]],
        "目標": pt["target"],
        "実績": pt["actual"],
        "差（目標−実績）": pt["gap"],
        "達成率": pt["achievement"] * 100,
        # 値が無いときは「—」にする（表は欠損を None と表示するため、文字にする）
        "予定ペース比": [f"{v:.1%}" if pd.notna(v) else "—" for v in pt["pace_ratio"]],
        "着地予測": [f"{v:,.0f}" if pd.notna(v) else "—" for v in pt["forecast_final"]],
        # 終了した募集回では意味が無いため「—」にする
        "残り日数": [
            f"{d}" if ph == "募集中" else "—"
            for d, ph in zip(pt["remaining_days"], pt["phase"], strict=True)
        ],
        "必要な申込/日": [f"{v:,.0f}" if pd.notna(v) else "—" for v in pt["required_per_day"]],
    }
)


def _row_style(row):
    s = row["判定"]
    color = "#fdecec" if "遅れ" in s else ("#fff6dc" if "注意" in s else "")
    return [f"background-color: {color}" if color else "" for _ in row]


styled = view.style.apply(_row_style, axis=1).format(
    {
        "目標": "{:,.0f}",
        "実績": "{:,.0f}",
        "差（目標−実績）": "{:+,.0f}",
    },
    na_rep="—",
)
st.dataframe(
    styled,
    hide_index=True,
    width="stretch",
    column_config={
        "差（目標−実績）": st.column_config.Column(
            help="プラスは目標までの残り、マイナスは目標を上回った件数"
        ),
        "達成率": st.column_config.ProgressColumn(
            format="%.0f%%", min_value=0, max_value=100, help="実績 ÷ 目標"
        ),
        "予定ペース比": st.column_config.Column(
            help="実績 ÷ この時点の予定（目標 × 過去の募集回の累積カーブ）"
        ),
        "着地予測": st.column_config.Column(
            help="今のペースが過去の募集回と同じ形で続いた場合の最終申込数"
        ),
        "必要な申込/日": st.column_config.Column(
            help="残りの日数で目標に届くために必要な1日あたりの本申込数"
        ),
    },
)
st.caption(
    f"判定（募集中）: 予定ペース比が {th['pace_ok']:.0%} 以上で🟢順調、{th['pace_warn']:.0%} 以上で🟡注意、それ未満で🔴遅れ。"
    "基準の根拠は「指標の定義と判定の基準」の画面にあります。"
)

active = pt[pt["phase"] == "募集中"]
if not active.empty:
    st.subheader("募集中の講座")
    for r in active.itertuples():
        color, icon, _ = STATUS.get(r.status, ("gray", "", ""))
        with st.container(border=True):
            head, badge = st.columns([5, 1])
            head.markdown(
                f"**{r.course_name}　{r.term_name}（{r.term_id}）**  \n{r.recruitment_start:%m/%d}〜{r.recruitment_end:%m/%d}（{r.elapsed_days}/{r.total_days}日目）"
            )
            with badge:
                st.badge(r.status, icon=icon, color=color)
            c1, c2, c3, c4 = st.columns(4)
            c1.metric(
                "実績／目標", f"{r.actual:,} / {r.target:,}", help="本申込の実数（申込システム）"
            )
            c2.metric(
                "予定ペース比",
                fmt_pct(r.pace_ratio, 1),
                delta=f"{r.actual - r.expected_to_date:+,.0f}件（予定比）",
            )
            c3.metric(
                "着地予測",
                f"{r.forecast_final:,.0f}件" if pd.notna(r.forecast_final) else "—",
                delta=f"{r.forecast_gap:+,.0f}件（目標比）" if pd.notna(r.forecast_gap) else None,
            )
            c4.metric(
                "必要な1日あたり申込",
                f"{r.required_per_day:,.0f}件" if pd.notna(r.required_per_day) else "—",
                help=f"残り{r.remaining_days}日で目標に届くために必要な件数",
            )

st.subheader("確認が必要なこと")
al = alerts.active_alerts(model, CFG, asof=asof, signals=get_signals())
if al.empty:
    st.success("いま知らせることはありません。", icon=":material/check_circle:")
else:
    for a in al.itertuples():
        icon = ":material/error:" if a.severity == "高" else ":material/warning:"
        where = f"{a.course_name} {a.term_name}（{a.term_id}）" + (
            f"／{a.target}" if a.target else ""
        )
        with st.container(border=True):
            st.markdown(f"{icon} **重要度{a.severity}｜{a.kind_label}**　{where}")
            st.write(a.message)
            since = (
                f"（{a.since:%m/%d} から継続）"
                if a.kind not in ("pace", "budget") and a.since < asof
                else ""
            )
            st.caption(f"{a.hint}{since}")

st.subheader("ローカル LLM による要約")
st.caption(
    "実行には同じマシンで起動した Ollama が必要です。送信するのは警告と進捗の集計値のみで、"
    "生データは送りません。要約は参考情報として確認してください。"
)
if st.button("警告と進捗を要約", key="summarize_dashboard"):
    try:
        with st.spinner("ローカル Ollama で要約しています…"):
            st.session_state["dashboard_summary"] = summary.summarize_dashboard(
                al.to_dict("records"),
                active.to_dict("records"),
                asof.strftime("%Y-%m-%d"),
            )
    except summary.SummaryError as exc:
        st.session_state.pop("dashboard_summary", None)
        st.error(str(exc))
if "dashboard_summary" in st.session_state:
    st.markdown(st.session_state["dashboard_summary"])

gaps = [i for i in get_issues().get("cross", []) if i.level != "info"]
if gaps:
    with st.expander(f"データの欠け・不整合（{len(gaps)}件）", icon=":material/report:"):
        for i in gaps:
            st.write(f"- {i.text()}")
        st.caption(
            "警告の判定では、欠けた日を除いています。広告費や CPA の集計には、欠けた日の広告費が含まれない点に注意してください。元データの再取得を検討してください。"
        )
