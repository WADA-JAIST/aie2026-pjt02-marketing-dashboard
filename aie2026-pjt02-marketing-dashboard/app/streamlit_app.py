"""マーケ数値管理App の入口。起動: streamlit run app/streamlit_app.py"""

import streamlit as st

st.set_page_config(page_title="マーケ数値管理App", page_icon=":material/monitoring:", layout="wide")

pages = {
    "数値を見る": [
        st.Page(
            "views/overview.py",
            title="概要（目標進捗の一覧）",
            icon=":material/dashboard:",
            default=True,
        ),
        st.Page("views/progress.py", title="募集回の進捗と前回比較", icon=":material/flag:"),
        st.Page("views/channels.py", title="流入チャネルとファネル", icon=":material/insights:"),
    ],
    "運用する": [
        st.Page("views/data_update.py", title="データ更新", icon=":material/upload_file:"),
        st.Page("views/master.py", title="講座・目標の管理", icon=":material/edit_note:"),
        st.Page("views/glossary.py", title="指標の定義と判定の基準", icon=":material/menu_book:"),
    ],
}
st.navigation(pages).run()
