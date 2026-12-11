"""データ更新: ファイルを選ぶ → 検証結果を確認 → 取り込む（M-1, M-4）。誤りがあれば取り込まない。

日次・週次の更新では、新しい期間のファイルだけを「追加・更新」で取り込めます。
同じ日付・LP・チャネルなどの行は、新しいファイルの値で置き換えます。
"""

import shutil
from datetime import datetime

import pandas as pd
import streamlit as st
from common import CFG, clear_cache, data_dir

from mkdash import schema

st.title("データ更新")
st.markdown(
    "1. 更新するファイルを選びます（4種類まとめて選べます。種類は列名から自動で判定します）。\n"
    "2. 検証の結果を確認します。**赤い誤り**があると取り込めません。\n"
    "3. 取り込み方を選び、「取り込む」を押します。前のファイルは自動で保存（バックアップ）されます。"
)
st.info(
    f"いま表示しているデータ: {schema.data_source_label(data_dir())}", icon=":material/database:"
)

with st.expander("各データに必要な列と、記入例"):
    for name in schema.DATASETS:
        spec = CFG["datasets"][name]
        st.markdown(f"**{spec['label']}**（{spec['file_name']}）: {spec['description']}")
        cols = pd.DataFrame(
            [
                {
                    "項目": c["label"],
                    "必須": "必須" if c.get("required", True) else "任意",
                    "使える列名の例": "、".join([k, *c.get("aliases", [])][:4]),
                }
                for k, c in spec["columns"].items()
            ]
        )
        st.dataframe(cols, hide_index=True, width="stretch")
        ex = schema.SAMPLE_DIR / spec["file_name"]
        if ex.exists():
            st.download_button(
                f"{spec['label']}の記入例（CSV）",
                pd.read_csv(ex, nrows=5).to_csv(index=False).encode("utf-8-sig"),
                file_name=f"example_{spec['file_name']}",
                mime="text/csv",
                key=f"ex_{name}",
            )

files = st.file_uploader(
    "ファイルを選ぶ（CSV または Excel、複数可）", type=["csv", "xlsx"], accept_multiple_files=True
)
mode = st.radio(
    "取り込み方",
    ["append", "replace"],
    format_func={
        "append": "追加・更新（日次・週次の更新向け。同じ日付などの行は新しい値で置き換え）",
        "replace": "全体を置き換え（ファイルの内容だけにする）",
    }.get,
)


def import_section(files, mode: str) -> None:
    """選んだファイルを検証し、誤りがなければ取り込む。"""
    results: dict[str, tuple[str, schema.LoadResult]] = {}
    rows = []
    for up in files:
        try:
            raw = schema.read_table(up, up.name)
        except Exception as e:  # 読めないファイルは、理由を表示して止める
            rows.append({"ファイル": up.name, "種類": "—", "結果": f"読めません: {e}"})
            continue
        kind = schema.guess_dataset(raw, CFG)
        if kind is None:
            rows.append(
                {
                    "ファイル": up.name,
                    "種類": "不明",
                    "結果": "列名からデータの種類を判定できません",
                }
            )
            continue
        res = schema.validate(kind, raw, CFG)
        if kind in results:
            rows.append(
                {
                    "ファイル": up.name,
                    "種類": CFG["datasets"][kind]["label"],
                    "結果": "同じ種類のファイルが2つあります。1つにしてください",
                }
            )
            res.issues.append(schema.Issue("error", "同じ種類のファイルが複数選ばれています"))
        results[kind] = (up.name, res)
        period = (
            f"{res.df['date'].min():%Y-%m-%d}〜{res.df['date'].max():%Y-%m-%d}"
            if res.ok and "date" in res.df.columns
            else ""
        )
        status = (
            "取り込めません"
            if not res.ok
            else ("注意あり" if res.by_level("warning") else "問題なし")
        )
        rows.append(
            {
                "ファイル": up.name,
                "種類": CFG["datasets"][kind]["label"],
                "行数": len(raw),
                "期間": period,
                "結果": status,
            }
        )
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")

    for kind, (fname, res) in results.items():
        errs, warns, infos = res.by_level("error"), res.by_level("warning"), res.by_level("info")
        if not (errs or warns):
            continue
        with st.container(border=True):
            st.markdown(f"**{fname}**（{CFG['datasets'][kind]['label']}）")
            if errs:
                st.error(
                    "取り込めません。次の誤りを直してから、もう一度選んでください。",
                    icon=":material/error:",
                )
                for i in errs:
                    st.markdown(f"- {i.text()}")
            for i in warns:
                st.warning(i.text(), icon=":material/warning:")
            for i in infos:
                st.caption(i.text())

    ok = results and all(r.ok for _, r in results.values())
    if st.button("取り込む", type="primary", disabled=not ok):
        schema.ensure_current_initialized(CFG)
        done = []
        for kind, (_fname, res) in results.items():
            df = res.df
            if mode == "append":
                cur_path = schema.CURRENT_DIR / CFG["datasets"][kind]["file_name"]
                cur = (
                    schema.validate(kind, schema.read_table(cur_path), CFG).df
                    if cur_path.exists()
                    else None
                )
                if cur is not None:
                    key = CFG["datasets"][kind]["unique_key"]
                    df = pd.concat([cur, df], ignore_index=True).drop_duplicates(
                        subset=key, keep="last"
                    )
                    sort_cols = [c for c in ("date", *key) if c in df.columns]
                    df = df.sort_values(sort_cols).reset_index(drop=True)
            schema.save_dataset(kind, df, CFG)
            done.append(f"{CFG['datasets'][kind]['label']}（{len(df):,}行）")
        clear_cache()
        st.success(
            "取り込みました: " + "、".join(done) + "。各画面に反映されます。",
            icon=":material/check_circle:",
        )
        cross = schema.cross_check(schema.load_all(schema.CURRENT_DIR, CFG))
        for i in cross:
            st.warning(i.text(), icon=":material/warning:")


if files:
    import_section(files, mode)

st.divider()
st.subheader("取り込む前の状態に戻す")
st.caption(
    "取り込んだデータは data/backup に退避してから外します。元に戻すときは、退避したファイルを取り込み直してください。"
)
if st.button("取り込んだデータを外す", disabled=not schema.CURRENT_DIR.exists()):
    dest = schema.BACKUP_DIR / datetime.now().strftime("%Y%m%d_%H%M%S_current")
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(schema.CURRENT_DIR), str(dest))
    clear_cache()
    st.success(f"退避しました: {dest}")
