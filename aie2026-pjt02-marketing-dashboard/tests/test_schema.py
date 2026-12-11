"""取り込みの検証。担当者がよくやる誤りを、取り込む前に止められるかを確かめる。"""

import io

import pandas as pd

from mkdash import schema

GA4_OK = (
    "date,landingPage,sessionDefaultChannelGroup,sessions,totalUsers,newUsers,engagedSessions,keyEvents_form_start,keyEvents_application_submit\n"
    "20260105,/course-a/,Organic Search,100,90,60,50,20,4\n"
    "20260105,/course-a/,Paid Search,80,70,50,40,18,3\n"
)


def _validate(text: str, name: str = "ga4", enc: str = "utf-8", cfg=None):
    raw = schema.read_table(io.BytesIO(text.encode(enc)), f"{name}.csv")
    return schema.validate(name, raw, cfg)


def test_sample_data_is_valid(cfg):
    res = schema.load_all(schema.SAMPLE_DIR, cfg)
    assert all(r.ok for r in res.values())
    assert [i for i in schema.cross_check(res) if i.level == "error"] == []


def test_ga4_compact_date_and_columns(cfg):
    r = _validate(GA4_OK, cfg=cfg)
    assert r.ok, [i.text() for i in r.issues]
    assert r.df.loc[0, "date"] == pd.Timestamp("2026-01-05")
    assert r.df.loc[0, "form_starts"] == 20


def test_japanese_headers_and_shift_jis(cfg):
    text = '日付,ランディングページ,セッションのデフォルト チャネル グループ,セッション,申込フォームへの遷移,申込完了\n2026/1/5,/course-a/,自然検索,"1,234",200,40\n'
    r = _validate(text, enc="cp932", cfg=cfg)
    assert r.ok, [i.text() for i in r.issues]
    assert r.df.loc[0, "sessions"] == 1234
    assert r.df.loc[0, "channel"] == "Organic Search"


def test_missing_required_column_is_error(cfg):
    r = _validate(
        "date,landingPage,sessionDefaultChannelGroup,sessions\n20260105,/a/,Direct,10\n", cfg=cfg
    )
    assert not r.ok
    assert any("申込ボタンのクリック数" in i.message for i in r.by_level("error"))


def test_wrong_dataset_is_detected(cfg):
    text = "date,course_id,term_id,applications\n2026-01-05,C001,A-2026S,10\n"
    r = _validate(text, name="ga4", cfg=cfg)
    assert any("申込の実績" in i.message for i in r.by_level("error"))


def test_negative_value_reports_row_number(cfg):
    r = _validate(GA4_OK + "20260106,/course-a/,Direct,-5,0,0,0,0,0\n", cfg=cfg)
    assert not r.ok
    assert [i for i in r.by_level("error") if "未満" in i.message][0].rows == [4]


def test_non_numeric_and_bad_date_are_errors(cfg):
    r = _validate(GA4_OK + "20261345,/course-a/,Direct,abc,0,0,0,0,0\n", cfg=cfg)
    msgs = " ".join(i.message for i in r.by_level("error"))
    assert "日付として読めません" in msgs and "数値でない値" in msgs


def test_duplicate_rows_are_error(cfg):
    r = _validate(GA4_OK + "20260105,/course-a/,Organic Search,100,90,60,50,20,4\n", cfg=cfg)
    assert any("重複" in i.message for i in r.by_level("error"))


def test_empty_file_is_error(cfg):
    assert not schema.validate("ga4", schema.read_table(io.BytesIO(b""), "ga4.csv"), cfg).ok


def test_unknown_channel_becomes_unassigned(cfg):
    r = _validate(GA4_OK + "20260106,/course-a/,ポッドキャスト,10,9,5,5,1,0\n", cfg=cfg)
    assert r.ok and r.df["channel"].iloc[-1] == "Unassigned" and r.by_level("warning")


def test_excel_file_is_read(cfg, tmp_path):
    df = pd.DataFrame(
        {
            "date": ["2026-01-05"],
            "course_id": ["C001"],
            "term_id": ["A-2026S"],
            "applications": [10],
        }
    )
    path = tmp_path / "applications.xlsx"
    df.to_excel(path, index=False)
    assert schema.validate("applications", schema.read_table(path), cfg).ok


def test_master_period_must_be_ordered(cfg):
    text = "course_id,course_name,landing_page,term_id,recruitment_start,recruitment_end,target_applications\nC1,講座,/c/,T1,2026-03-01,2026-02-01,100\n"
    assert not _validate(text, name="course_master", cfg=cfg).ok


def test_missing_days_are_reported(cfg, dfs):
    res = {k: schema.LoadResult(k, v.copy()) for k, v in dfs.items()}
    ads = res["ads"].df
    t = dfs["course_master"].iloc[0]
    drop_day = t["recruitment_start"] + pd.Timedelta(days=10)
    res["ads"].df = ads[ads["date"] != drop_day]
    msgs = [i.message for i in schema.cross_check(res)]
    assert any(t["term_id"] in m and drop_day.strftime("%Y-%m-%d") in m for m in msgs)


def test_save_keeps_backup(cfg, tmp_path, monkeypatch):
    monkeypatch.setattr(schema, "BACKUP_DIR", tmp_path / "backup")
    r = _validate(GA4_OK, cfg=cfg)
    schema.save_dataset("ga4", r.df, cfg, dest=tmp_path / "current")
    schema.save_dataset("ga4", r.df, cfg, dest=tmp_path / "current")
    assert len(list((tmp_path / "backup").glob("*/ga4_daily.csv"))) == 1
