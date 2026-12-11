"""説明資料（deck.html）を PDF にする。

使い方: python docs/slides/render_pdf.py [--chrome /usr/bin/google-chrome] [--out docs/PJT02_説明資料.pdf]
deck.html の図は docs/figures、画面は docs/screenshots から切り出したものです。
"""

import argparse
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--chrome", default=None, help="Chrome の実行ファイル（省略時は Playwright の Chromium）"
    )
    ap.add_argument("--out", default=str(HERE.parent / "PJT02_説明資料.pdf"))
    args = ap.parse_args()
    with sync_playwright() as p:
        kw = {"executable_path": args.chrome} if args.chrome else {}
        browser = p.chromium.launch(**kw)
        page = browser.new_page(viewport={"width": 1280, "height": 720})
        page.goto((HERE / "deck.html").as_uri())
        page.wait_for_load_state("networkidle")
        page.pdf(
            path=args.out,
            width="1280px",
            height="720px",
            print_background=True,
            prefer_css_page_size=True,
        )
        browser.close()
    print("saved:", args.out)


if __name__ == "__main__":
    main()
