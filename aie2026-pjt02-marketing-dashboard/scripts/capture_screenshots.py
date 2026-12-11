"""起動中のアプリの画面を撮り、表示にかかる時間を測る（発注書 4.「表示の速さ」）。

前提: 別のターミナルで `streamlit run app/streamlit_app.py` を起動しておく（提供データを data/provided に置く）。
使い方:
    python scripts/capture_screenshots.py                       # 画面の撮影と表示時間
    python scripts/capture_screenshots.py --url http://localhost:8502 --label scaled --no-shots
        # データ量を増やしたアプリ（MKDASH_DATA_DIR を指定して起動）の表示時間だけを測る
結果: docs/screenshots/*.png, docs/eval/render_times.json
"""

from __future__ import annotations

import argparse
import json
import statistics
import tempfile
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "screenshots"
PAGES = [
    ("overview", "", "概要"),
    ("progress", "progress", "募集回の進捗と前回比較"),
    ("channels", "channels", "流入チャネルとファネル"),
    ("data_update", "data_update", "データ更新"),
    ("master", "master", "講座・目標の管理"),
    ("glossary", "glossary", "指標の定義と判定の基準"),
]
CHART_PAGES = {"募集回の進捗と前回比較", "流入チャネルとファネル"}
# データ更新の画面で、誤りのあるファイルを選んだときの表示を撮るためのファイル（GA4 形式）
BAD_FILE = (
    "date,landingPage,sessionDefaultChannelGroup,sessions,totalUsers,newUsers,engagedSessions,keyEvents_form_start,keyEvents_application_submit\n"
    "20261101,/course-d/,Organic Search,820,700,450,400,160,33\n"
    "20261102,/course-d/,Organic Search,-3,0,0,0,0,0\n"
    "20261102,/course-d/,Organic Search,-3,0,0,0,0,0\n"
    "20261103,/course-d/,Paid Search,abc,0,0,0,50,10\n"
)


def idle(page) -> None:
    page.wait_for_timeout(120)
    page.wait_for_function(
        "() => !document.querySelector('[data-testid=\"stStatusWidget\"]')", timeout=120_000
    )


def wait_ready(page, title: str) -> None:
    page.get_by_role("heading", name=title).first.wait_for(timeout=120_000)
    idle(page)
    if title in CHART_PAGES:
        page.locator(".js-plotly-plot").first.wait_for(timeout=120_000)
    elif title == "概要":
        page.locator("[data-testid='stDataFrame']").first.wait_for(timeout=120_000)


def shoot(page, path: Path) -> None:
    """画面の内容がすべて入る高さにしてから撮る（Streamlit は内側の領域がスクロールするため）。"""
    h = page.evaluate(
        "() => { const m = document.querySelector('[data-testid=\"stMain\"]') || document.body; return Math.max(m.scrollHeight, document.body.scrollHeight); }"
    )
    page.set_viewport_size({"width": 1440, "height": int(min(max(h, 900), 4200))})
    page.wait_for_timeout(1200)
    page.screenshot(path=str(path), full_page=True)
    page.set_viewport_size({"width": 1440, "height": 900})


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8501")
    ap.add_argument("--chrome", default="/usr/bin/google-chrome")
    ap.add_argument("--repeat", type=int, default=5)
    ap.add_argument("--label", default="provided")
    ap.add_argument("--no-shots", action="store_true")
    ap.add_argument("--provided-dir", default=str(ROOT / "data" / "provided"))
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    times: dict[str, list[float]] = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=args.chrome, args=["--no-sandbox"])
        ctx = browser.new_context(
            viewport={"width": 1440, "height": 900}, device_scale_factor=2, locale="ja-JP"
        )
        page = ctx.new_page()
        for key, path, title in PAGES:
            # 1回目はデータの読み込み（キャッシュの作成）を含むことがあるので別に記録する
            for i in range(args.repeat + 1):
                t0 = time.perf_counter()
                page.goto(f"{args.url}/{path}")
                wait_ready(page, title)
                times.setdefault(key if i else f"{key}_first", []).append(time.perf_counter() - t0)
            if not args.no_shots:
                shoot(page, OUT / f"{key}.png")

        # 操作（絞り込みの変更）から再描画までの時間
        page.goto(f"{args.url}/channels")
        wait_ready(page, "流入チャネルとファネル")
        for label in ["日", "月", "週"] * 2:
            t0 = time.perf_counter()
            page.get_by_text(label, exact=True).first.click()
            idle(page)
            times.setdefault("channels_rerun", []).append(time.perf_counter() - t0)

        if not args.no_shots:
            with tempfile.TemporaryDirectory() as td:
                # 誤りのあるファイルを選んだとき
                page.goto(f"{args.url}/data_update")
                wait_ready(page, "データ更新")
                f = Path(td) / "ga4_bad.csv"
                f.write_text(BAD_FILE, encoding="utf-8")
                page.locator("input[type=file]").first.set_input_files(str(f))
                page.get_by_text("次の誤りを直してから").first.wait_for(timeout=60_000)
                idle(page)
                shoot(page, OUT / "data_update_error.png")
                # 提供データ4種類をまとめて選んだとき（取り込みは押さない）
                page.goto(f"{args.url}/data_update")
                wait_ready(page, "データ更新")
                files = [
                    str(Path(args.provided_dir) / n)
                    for n in (
                        "ga4_daily.csv",
                        "ads_daily.csv",
                        "applications_daily.csv",
                        "course_master.csv",
                    )
                ]
                page.locator("input[type=file]").first.set_input_files(files)
                page.locator("[data-testid='stDataFrame']:visible").first.wait_for(timeout=60_000)
                idle(page)
                page.wait_for_timeout(1500)
                shoot(page, OUT / "data_update_ok.png")
                # 流入チャネル: ファネルのところまで
                page.goto(f"{args.url}/progress")
                wait_ready(page, "募集回の進捗と前回比較")
                page.locator("[data-testid='stSelectbox']").first.click()
                page.get_by_role("option", name="講座A 2026 Autumn（A-2026A・終了）").click()
                idle(page)
                page.wait_for_timeout(800)
                shoot(page, OUT / "progress_a2026a.png")
                # 提供データに含まれていた変化を、当時の基準日で開いたときの概要（警告の確認）
                for day in ("2026-08-13", "2026-09-02"):
                    page.goto(f"{args.url}/?asof={day}")
                    wait_ready(page, "概要")
                    page.get_by_text("確認が必要なこと").first.wait_for(timeout=60_000)
                    idle(page)
                    shoot(page, OUT / f"overview_{day.replace('-', '')}.png")
        browser.close()

    summary = {
        k: {"n": len(v), "median_s": round(statistics.median(v), 3), "max_s": round(max(v), 3)}
        for k, v in times.items()
    }
    out = ROOT / "docs" / "eval" / "render_times.json"
    allres = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
    if not isinstance(allres, dict) or "provided" not in allres and "scaled" not in allres:
        allres = {}
    allres[args.label] = summary
    out.write_text(json.dumps(allres, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
