"""講座・目標の管理: 新しい講座・募集回の追加や目標値の変更を、画面から行う（R-2）。

設定ファイルやコードを直接編集せずに済むよう、表を編集して保存します。
保存の前に、取り込みと同じ検証（必須の項目、日付の前後、募集回IDの重複など）を行います。
"""

import pandas as pd
import streamlit as st
from common import CFG, clear_cache, data_dir

from mkdash import schema

st.title("講座・目標の管理")
st.markdown(
    "表を直接編集して「保存する」を押します。**新しい募集回は、表の一番下の行に追加**します。\n"
    "- 新しい講座を追加するときは、講座IDと LP のパスを、GA4 のランディングページと同じ表記にしてください（例: `/course-f/`）。\n"
    "- 目標申込数や広告予算を変えると、概要の判定と着地予測にすぐ反映されます。"
)
st.info(
    f"いま表示しているデータ: {schema.data_source_label(data_dir())}", icon=":material/database:"
)

spec = CFG["datasets"]["course_master"]
src = data_dir() / spec["file_name"]
cur = schema.validate("course_master", schema.read_table(src), CFG).df
cols = list(spec["columns"])
labels = {k: v["label"] for k, v in spec["columns"].items()}
edited = st.data_editor(
    cur[cols],
    num_rows="dynamic",
    width="stretch",
    hide_index=True,
    column_config={
        "course_id": st.column_config.TextColumn(labels["course_id"], required=True),
        "course_name": st.column_config.TextColumn(labels["course_name"], required=True),
        "landing_page": st.column_config.TextColumn(
            labels["landing_page"], required=True, help="GA4 のランディングページと同じ表記"
        ),
        "term_id": st.column_config.TextColumn(
            labels["term_id"], required=True, help="例: F-2027S（重複不可）"
        ),
        "term_name": st.column_config.TextColumn(labels["term_name"]),
        "recruitment_start": st.column_config.DateColumn(
            labels["recruitment_start"], required=True, format="YYYY-MM-DD"
        ),
        "recruitment_end": st.column_config.DateColumn(
            labels["recruitment_end"], required=True, format="YYYY-MM-DD"
        ),
        "course_start": st.column_config.DateColumn(labels["course_start"], format="YYYY-MM-DD"),
        "target_applications": st.column_config.NumberColumn(
            labels["target_applications"], min_value=1, step=1, required=True, format="%d"
        ),
        "ad_budget_jpy": st.column_config.NumberColumn(
            labels["ad_budget_jpy"], min_value=0, step=10000, format="%d"
        ),
    },
    key="master_editor",
)

raw = edited.copy()
for c in ("recruitment_start", "recruitment_end", "course_start"):
    raw[c] = pd.to_datetime(raw[c]).dt.strftime("%Y-%m-%d")
raw = (
    raw.astype("object")
    .where(raw.notna(), "")
    .astype(str)
    .replace({"nan": "", "NaT": "", "None": ""})
)
res = schema.validate("course_master", raw, CFG)
changed = (
    not cur[cols].reset_index(drop=True).equals(res.df[cols].reset_index(drop=True))
    if res.ok
    else True
)
if res.by_level("error"):
    st.error("保存できません。次の誤りを直してください。", icon=":material/error:")
    for i in res.by_level("error"):
        st.markdown(f"- {i.text()}")
for i in res.by_level("warning"):
    st.warning(i.text(), icon=":material/warning:")
if st.button("保存する", type="primary", disabled=not res.ok or not changed):
    schema.ensure_current_initialized(CFG)
    schema.save_dataset("course_master", res.df, CFG)
    clear_cache()
    st.success(
        "保存しました。各画面に反映されます（前の内容は data/backup に保存しました）。",
        icon=":material/check_circle:",
    )
elif res.ok and not changed:
    st.caption("変更はありません。")
