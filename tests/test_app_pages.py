"""各画面が、仮データ（data/sample）で例外なく表示できることを確かめる。"""

import sys
from pathlib import Path

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PAGES = ["overview", "progress", "channels", "data_update", "master", "glossary"]


@pytest.fixture(autouse=True)
def _sample_data(monkeypatch):
    monkeypatch.setenv("MKDASH_DATA_DIR", str(ROOT / "data" / "sample"))
    monkeypatch.syspath_prepend(str(ROOT / "app"))
    yield
    sys.modules.pop("common", None)


@pytest.mark.parametrize("name", PAGES)
def test_page_renders(name):
    at = AppTest.from_file(str(ROOT / "app" / "views" / f"{name}.py"), default_timeout=120)
    at.run()
    assert not at.exception, [e.message for e in at.exception]
    assert at.title, "画面のタイトルが表示されていません"


def test_overview_shows_progress_table():
    at = AppTest.from_file(str(ROOT / "app" / "views" / "overview.py"), default_timeout=120)
    at.run()
    assert len(at.dataframe) >= 1
    # 仮データでは X-2026U が募集中
    assert any("X-2026U" in m.value for m in at.markdown)


def test_overview_runs_local_summary_only_when_requested(monkeypatch):
    from mkdash import summary

    calls = []

    def fake_summary(alerts, progress, asof):
        calls.append((alerts, progress, asof))
        return "ローカル要約テスト"

    monkeypatch.setattr(summary, "summarize_dashboard", fake_summary)
    at = AppTest.from_file(str(ROOT / "app" / "views" / "overview.py"), default_timeout=120)
    at.run()
    assert not calls
    at.button[0].click()
    at.run()
    assert calls and calls[0][2]
    assert any("ローカル要約テスト" in item.value for item in at.markdown)


@pytest.mark.parametrize("name", ["overview", "progress", "channels"])
@pytest.mark.parametrize("asof", ["2026-01-03", "2026-03-15"])
def test_page_renders_at_past_date(name, asof):
    """募集の始まった直後など、過去の時点を開いても表示が止まらない（?asof= で指定）。"""
    at = AppTest.from_file(str(ROOT / "app" / "views" / f"{name}.py"), default_timeout=120)
    at.query_params["asof"] = asof
    at.run()
    assert not at.exception, [e.message for e in at.exception]
    assert str(at.date_input[0].value) == asof
