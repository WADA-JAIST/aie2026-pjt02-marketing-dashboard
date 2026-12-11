"""データ更新の操作を、画面から自動で行って確かめる（発注書 4.「運用のしやすさ」、M-4・M-5）。

手順書（README の「データの更新手順」）どおりに、画面だけで日次の更新を行い、次を記録します。
- 操作の数（クリックやファイル選択など、人が行う操作）
- 機械側の処理時間（ファイルを選んでから検証結果が出るまで、取り込みを押してから完了まで）
- 更新後の数値が、元データから別に計算した値と一致するか
- 誤りのあるファイルでは「取り込む」が押せず、データが変わらないか
- 「取り込んだデータを外す」で、取り込み前の表示に戻るか

人が手で行う時間（ファイルの書き出しや画面の確認）は含みません。第三者による操作の確認は別途行います。

前提: `streamlit run app/streamlit_app.py` を起動し、提供データを data/provided に置く。
結果: docs/eval/ops_check.json, docs/eval/ops_check.md
"""

from __future__ import annotations

import argparse
import json
import shutil
import tempfile
import time
from pathlib import Path

import pandas as pd
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
CURRENT = ROOT / "data" / "current"
BACKUP = ROOT / "data" / "backup"
NEW_DAY = "2026-11-01"
WINDOW_START = "2026-10-26"  # 直近7日分（重なる日は新しい値で置き換わる）
FIX_TERM, FIX_DATE, FIX_DELTA = "D-2026A", "2026-10-31", 5  # 遅れて確定した申込の修正を想定


def make_update_files(provided: Path, out: Path) -> dict[str, Path]:
    """直近7日分＋新しい1日分の「日次更新ファイル」を作る（各システムから書き出した想定）。"""
    files = {}
    # GA4（日付は YYYYMMDD のまま）
    ga4 = pd.read_csv(provided / "ga4_daily.csv", dtype={"date": str})
    w = ga4[ga4["date"] >= WINDOW_START.replace("-", "")]
    new = ga4[ga4["date"] == "20261031"].assign(date=NEW_DAY.replace("-", ""))
    files["ga4"] = out / "ga4_20261101.csv"
    pd.concat([w, new]).to_csv(files["ga4"], index=False)
    # 広告
    ads = pd.read_csv(provided / "ads_daily.csv")
    w = ads[ads["date"] >= WINDOW_START]
    new = ads[ads["date"] == "2026-10-31"].assign(date=NEW_DAY)
    files["ads"] = out / "ads_20261101.csv"
    pd.concat([w, new]).to_csv(files["ads"], index=False)
    # 申込（10/31 の D-2026A を修正し、11/01 を追加）
    app = pd.read_csv(provided / "applications_daily.csv")
    w = app[app["date"] >= WINDOW_START].copy()
    m = (w["date"] == FIX_DATE) & (w["term_id"] == FIX_TERM)
    w.loc[m, "applications"] += FIX_DELTA
    new = app[app["date"] == "2026-10-31"].assign(date=NEW_DAY)
    files["applications"] = out / "applications_20261101.csv"
    pd.concat([w, new]).to_csv(files["applications"], index=False)
    return files


def expected_actual(provided: Path, upd: Path, term: str, asof: str) -> int:
    """アプリとは別に、元データと更新ファイルから実績（累計の本申込数）を計算する。"""
    base = pd.read_csv(provided / "applications_daily.csv")
    new = pd.read_csv(upd)
    key = ["date", "course_id", "term_id"]
    df = pd.concat([base, new]).drop_duplicates(subset=key, keep="last")
    return int(df[(df["term_id"] == term) & (df["date"] <= asof)]["applications"].sum())


def idle(page) -> None:
    page.wait_for_timeout(150)
    page.wait_for_function(
        "() => !document.querySelector('[data-testid=\"stStatusWidget\"]')", timeout=120_000
    )


def card_actual(page, term: str) -> str:
    metric = page.locator("[data-testid='stMetric']")
    card = page.locator("[data-testid='stVerticalBlock']", has_text=term).filter(has=metric).last
    return card.locator("[data-testid='stMetricValue']").first.inner_text().strip()


def sidebar_text(page) -> str:
    return page.locator("[data-testid='stSidebar']").inner_text()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8501")
    ap.add_argument("--chrome", default="/usr/bin/google-chrome")
    args = ap.parse_args()
    provided = ROOT / "data" / "provided"

    # 既存の data/current があれば退避し、最後に戻す
    stash = None
    if CURRENT.exists():
        stash = Path(tempfile.mkdtemp()) / "current"
        shutil.move(str(CURRENT), stash)
    backups_before = set(BACKUP.glob("*")) if BACKUP.exists() else set()

    ops: list[str] = []
    timing: dict[str, float] = {}
    checks: list[dict] = []

    def check(name: str, ok: bool, detail: str) -> None:
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    try:
        with tempfile.TemporaryDirectory() as td, sync_playwright() as p:
            files = make_update_files(provided, Path(td))
            bad = Path(td) / "ga4_bad.csv"
            header = files["ga4"].read_text(encoding="utf-8").splitlines()[0]
            bad.write_text(
                header + "\n20261101,/course-d/,Organic Search,-3,0,0,0,abc,0\n", encoding="utf-8"
            )
            exp = expected_actual(provided, files["applications"], FIX_TERM, NEW_DAY)

            browser = p.chromium.launch(executable_path=args.chrome, args=["--no-sandbox"])
            page = browser.new_context(
                viewport={"width": 1440, "height": 900}, locale="ja-JP"
            ).new_page()

            # 0) 更新前の表示
            page.goto(args.url)
            page.get_by_role("heading", name="概要").first.wait_for(timeout=120_000)
            idle(page)
            before = card_actual(page, FIX_TERM)
            check("更新前の実績（D-2026A）", before.startswith("3,840"), before)

            # 1) 誤りのあるファイル: 取り込めないこと
            page.goto(f"{args.url}/data_update")
            page.get_by_role("heading", name="データ更新").first.wait_for(timeout=60_000)
            idle(page)
            page.locator("input[type=file]").first.set_input_files(str(bad))
            page.get_by_text("次の誤りを直してから").first.wait_for(timeout=60_000)
            idle(page)
            disabled = page.get_by_role("button", name="取り込む").is_disabled()
            check(
                "誤りのあるファイルでは「取り込む」が押せない",
                disabled,
                "ボタンが無効" if disabled else "ボタンが押せる",
            )
            check(
                "誤りのあるファイルではデータが変わらない",
                not CURRENT.exists(),
                "data/current は作られていない",
            )

            # 2) 日次更新（手順書どおり）
            page.goto(args.url)
            page.get_by_role("heading", name="概要").first.wait_for(timeout=60_000)
            idle(page)
            t_all = time.perf_counter()
            page.locator("[data-testid='stSidebarNav']").get_by_text("データ更新").click()
            ops.append("サイドバーの「データ更新」を押す")
            page.get_by_role("heading", name="データ更新").first.wait_for(timeout=60_000)
            idle(page)
            t0 = time.perf_counter()
            page.locator("input[type=file]").first.set_input_files([str(f) for f in files.values()])
            ops.append("更新ファイル3つをまとめて選ぶ（GA4・広告・申込）")
            page.locator("[data-testid='stDataFrame']:visible").first.wait_for(timeout=60_000)
            idle(page)
            timing["validate_s"] = round(time.perf_counter() - t0, 2)
            n_err = page.get_by_text("次の誤りを直してから").count()
            enabled = page.get_by_role("button", name="取り込む").is_enabled()
            check(
                "3ファイルとも検証を通り、「取り込む」が押せる",
                n_err == 0 and enabled,
                f"誤りの表示 {n_err} 件、ボタンは{'有効' if enabled else '無効'}",
            )
            ops.append(
                "検証結果を見て、取り込み方が「追加・更新」であることを確かめる（既定のまま）"
            )
            t0 = time.perf_counter()
            page.get_by_role("button", name="取り込む").click()
            ops.append("「取り込む」を押す")
            page.get_by_text("取り込みました").first.wait_for(timeout=120_000)
            idle(page)
            timing["import_s"] = round(time.perf_counter() - t0, 2)
            page.locator("[data-testid='stSidebarNav']").get_by_text("概要").click()
            ops.append("サイドバーの「概要」を押して、更新後の数値を確かめる")
            page.get_by_role("heading", name="概要").first.wait_for(timeout=60_000)
            idle(page)
            timing["total_machine_s"] = round(time.perf_counter() - t_all, 2)
            after = card_actual(page, FIX_TERM)
            side = sidebar_text(page)
            check(
                "更新後の実績が、元データから別に計算した値と一致",
                after.startswith(f"{exp:,}"),
                f"画面 {after} ／ 別計算 {exp:,}",
            )
            check(
                "データの最終日が新しい日になる",
                NEW_DAY in side,
                side.split("データの最終日")[-1][:20].strip(" :：\n"),
            )
            check(
                "表示中のデータが「取り込んだデータ」になる",
                "取り込んだデータ" in side,
                "サイドバーの表示",
            )
            rows = {
                k: len(pd.read_csv(CURRENT / f"{k}_daily.csv"))
                for k in ("ga4", "ads", "applications")
            }
            base = {
                k: len(pd.read_csv(provided / f"{k}_daily.csv"))
                for k in ("ga4", "ads", "applications")
            }
            add = {
                "ga4": int(
                    (
                        pd.read_csv(provided / "ga4_daily.csv", dtype={"date": str})["date"]
                        == "20261031"
                    ).sum()
                ),
                "ads": int((pd.read_csv(provided / "ads_daily.csv")["date"] == "2026-10-31").sum()),
                "applications": int(
                    (pd.read_csv(provided / "applications_daily.csv")["date"] == "2026-10-31").sum()
                ),
            }
            check(
                "重なる7日分は置き換えられ、新しい日の行だけが増える",
                all(rows[k] == base[k] + add[k] for k in rows),
                "、".join(f"{k}: {base[k]:,}→{rows[k]:,}（+{add[k]}）" for k in rows),
            )

            # 3) 取り込み前に戻す
            page.locator("[data-testid='stSidebarNav']").get_by_text("データ更新").click()
            page.get_by_role("heading", name="データ更新").first.wait_for(timeout=60_000)
            idle(page)
            page.get_by_role("button", name="取り込んだデータを外す").click()
            page.get_by_text("退避しました").first.wait_for(timeout=60_000)
            idle(page)
            page.locator("[data-testid='stSidebarNav']").get_by_text("概要").click()
            page.get_by_role("heading", name="概要").first.wait_for(timeout=60_000)
            idle(page)
            reverted = card_actual(page, FIX_TERM)
            check(
                "「取り込んだデータを外す」で更新前の表示に戻る", reverted == before, f"{reverted}"
            )
            browser.close()
    finally:
        # 後片付け: この確認で作ったデータを消し、元の状態に戻す
        if CURRENT.exists():
            shutil.rmtree(CURRENT)
        if BACKUP.exists():
            for d in set(BACKUP.glob("*")) - backups_before:
                shutil.rmtree(d) if d.is_dir() else d.unlink()
            if not any(BACKUP.iterdir()):
                BACKUP.rmdir()
        if stash is not None:
            shutil.move(str(stash), CURRENT)

    result = {"operations": ops, "n_operations": len(ops), "timing": timing, "checks": checks}
    out = ROOT / "docs" / "eval"
    (out / "ops_check.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    lines = [
        "# データ更新の操作確認（自動）",
        "",
        "`python scripts/ops_check.py` の結果です。手順書どおりの日次更新を、画面から自動で操作しました。",
        "",
        "## 人が行う操作",
        "",
        *[f"{i}. {o}" for i, o in enumerate(ops, 1)],
        "",
        "## 機械側の処理時間",
        "",
        f"- ファイルを選んでから検証結果が出るまで: {timing.get('validate_s')} 秒",
        f"- 「取り込む」を押してから完了まで: {timing.get('import_s')} 秒",
        f"- 画面を開いてから更新後の概要が出るまで（自動操作）: {timing.get('total_machine_s')} 秒",
        "",
        "人が考えたり、各システムから CSV を書き出したりする時間は含みません。",
        "",
        "## 確認項目",
        "",
        "| 確認 | 結果 | 内容 |",
        "|---|---|---|",
        *[f"| {c['check']} | {'OK' if c['ok'] else 'NG'} | {c['detail']} |" for c in checks],
        "",
    ]
    (out / "ops_check.md").write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if not all(c["ok"] for c in checks):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
