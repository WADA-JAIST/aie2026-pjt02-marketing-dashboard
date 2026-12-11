"""画面で共通に使う処理（データの読み込み、色、グラフの体裁、サイドバー）。"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from mkdash import alerts, metrics, schema  # noqa: E402
from mkdash.metrics import Model  # noqa: E402

CFG = schema.load_config()
CHANNEL_ORDER = list(CFG["channel_labels"])
# チャネルの色は固定（絞り込みで表示するチャネルが変わっても、色が入れ替わらないように）
PALETTE = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
CHANNEL_COLOR = {ch: PALETTE[i] for i, ch in enumerate(CHANNEL_ORDER[:7])}
INK, INK2, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
# 状態は色だけでなく、アイコンと文字でも示す
STATUS = {
    "順調": ("green", ":material/check_circle:", "🟢"),
    "達成": ("green", ":material/check_circle:", "🟢"),
    "注意": ("orange", ":material/warning:", "🟡"),
    "遅れ": ("red", ":material/error:", "🔴"),
    "未達": ("gray", ":material/remove_circle:", "⚪"),
    "—": ("gray", ":material/schedule:", "⚪"),
}


def ch_label(ch: str) -> str:
    return CFG["channel_labels"].get(ch, ch)


def _fingerprint(d: Path) -> tuple:
    return tuple((f.name, f.stat().st_mtime_ns, f.stat().st_size) for f in sorted(d.glob("*.csv")))


@st.cache_resource(show_spinner="データを読み込んでいます…")
def _load(data_dir: str, fp: tuple) -> tuple[Model | None, dict]:
    res = schema.load_all(Path(data_dir), CFG)
    issues = {k: v.issues for k, v in res.items()}
    if not all(v.ok for v in res.values()):
        return None, issues
    issues["cross"] = schema.cross_check(res)
    return metrics.build_model({k: v.df for k, v in res.items()}, CFG), issues


@st.cache_resource(show_spinner=False)
def _signals(data_dir: str, fp: tuple) -> pd.DataFrame:
    model, _ = _load(data_dir, fp)
    return alerts.compute_signals(model, CFG)


def data_dir() -> Path:
    return schema.resolve_data_dir()


def get_model() -> Model:
    d = data_dir()
    model, issues = _load(str(d), _fingerprint(d))
    if model is None:
        st.error(
            "データに誤りがあるため表示できません。「データ更新」の画面で内容を確認してください。"
        )
        for name, lst in issues.items():
            for i in lst:
                if i.level == "error":
                    st.write(f"- {CFG['datasets'].get(name, {}).get('label', name)}: {i.text()}")
        st.stop()
    return model


def get_issues() -> dict:
    d = data_dir()
    return _load(str(d), _fingerprint(d))[1]


def get_signals() -> pd.DataFrame:
    d = data_dir()
    return _signals(str(d), _fingerprint(d))


def clear_cache() -> None:
    _load.clear()
    _signals.clear()


def sidebar_asof(model: Model) -> pd.Timestamp:
    """基準日（いつ時点の数値を見るか）を選ぶ。既定はデータの最終日。"""
    with st.sidebar:
        st.caption(f"データ: {schema.data_source_label(data_dir())}")
        lo = model.daily["date"].min().date()
        hi = model.asof.date()
        # URL の ?asof=YYYY-MM-DD で、基準日を指定して開ける（過去の時点の画面を共有するとき用）
        q = pd.to_datetime(st.query_params.get("asof", ""), errors="coerce")
        default = q.date() if pd.notna(q) and lo <= q.date() <= hi else hi
        picked = st.date_input(
            "基準日",
            value=default,
            min_value=lo,
            max_value=hi,
            help="この日までのデータで、進捗と警告を計算します",
        )
        st.caption(f"データの最終日: {hi:%Y-%m-%d}")
    return pd.Timestamp(picked)


def style_fig(
    fig: go.Figure, height: int = 360, y_title: str = "", y_format: str | None = None
) -> go.Figure:
    """控えめな軸と罫線、ホバー表示をそろえる。"""
    fig.update_layout(
        height=height,
        margin=dict(l=8, r=8, t=36, b=8),
        paper_bgcolor="#ffffff",
        plot_bgcolor="#ffffff",
        font=dict(
            family="system-ui, -apple-system, 'Segoe UI', 'Noto Sans CJK JP', sans-serif",
            color=INK,
            size=13,
        ),
        legend=dict(
            orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0, font=dict(color=INK2)
        ),
        hoverlabel=dict(bgcolor="#ffffff", font_color=INK, bordercolor=AXIS),
    )
    fig.update_xaxes(
        showgrid=False, linecolor=AXIS, tickfont=dict(color=INK2), ticks="outside", tickcolor=AXIS
    )
    fig.update_yaxes(
        gridcolor=GRID,
        zeroline=False,
        linecolor=AXIS,
        tickfont=dict(color=INK2),
        title=dict(text=y_title, font=dict(color=INK2)),
    )
    if y_format:
        fig.update_yaxes(tickformat=y_format)
    return fig


def fmt_int(x) -> str:
    return "—" if pd.isna(x) else f"{x:,.0f}"


def fmt_pct(x, digits: int = 0) -> str:
    return "—" if pd.isna(x) else f"{x:.{digits}%}"
