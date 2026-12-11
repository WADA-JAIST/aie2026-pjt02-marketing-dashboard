"""画面の数値を、元データから Excel の関数（SUMIFS）で求めた値と照合する（発注書 7.④）。

1. 提供データ4種類を、そのままシートに貼った Excel ファイルを作る
2. 「照合」シートに、SUMIFS などの関数で指標を計算する式を書く（アプリの処理は使わない）
3. LibreOffice で再計算して値を読み、アプリの計算結果（画面と同じ関数）と比べる

使い方: python scripts/excel_crosscheck.py [--data-dir data/provided]
結果: docs/eval/excel_check.md, docs/eval/excel_check.json, docs/figures/excel_check.png
      data/local/excel_check.xlsx（提供データを含むため、コミットしない）
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import openpyxl
import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from mkdash import metrics, progress, schema  # noqa: E402

TERM, LP, START, END = "D-2026A", "/course-d/", "20260901", "20261130"


def app_values(data_dir: str) -> dict[str, float]:
    """画面と同じ関数で求めた値。"""
    cfg = schema.load_config()
    res = schema.load_all(data_dir, cfg)
    m = metrics.build_model({k: v.df for k, v in res.items()}, cfg)
    pt = (
        progress.progress_table(m.applications, m.master, m.asof, cfg)
        .set_index("term_id")
        .loc[TERM]
    )
    d = m.daily[m.daily["term_id"] == TERM]
    tot = metrics.totals(d, ["channel"]).set_index("channel")
    b = metrics.term_summary(m).set_index("term_id")
    return {
        "actual": float(pt["actual"]),
        "gap": float(pt["gap"]),
        "achievement": float(pt["achievement"]),
        "cta_organic": float(tot.loc["Organic Search", "cta_rate"]),
        "submit_paid_search": float(tot.loc["Paid Search", "submit_rate"]),
        "cost_paid_search": float(tot.loc["Paid Search", "cost_jpy"]),
        "cpa_ga4_paid_search": float(tot.loc["Paid Search", "cpa_ga4"]),
        "est_total": float(m.daily["applications_est"].sum()),
        "cost_b": float(b.loc["B-2026A", "cost_jpy"]),
    }


def build_workbook(data_dir: Path, path: Path) -> list[tuple[str, str, str]]:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "照合"
    for name in ("ga4_daily", "ads_daily", "applications_daily", "course_master"):
        df = pd.read_csv(data_dir / f"{name}.csv")
        sh = wb.create_sheet(name)
        sh.append(list(df.columns))
        for row in df.itertuples(index=False):
            sh.append(list(row))
    # GA4 の列: A=date(YYYYMMDD) B=landingPage C=channel D=sessions ... H=form_start I=application_submit
    g_rng = f'ga4_daily!$B:$B,"{LP}",ga4_daily!$A:$A,">={START}",ga4_daily!$A:$A,"<={END}"'
    items = [
        (
            "actual",
            f"{TERM} 本申込の実数（概要「実績」）",
            f'=SUMIFS(applications_daily!D:D,applications_daily!C:C,"{TERM}")',
        ),
        (
            "gap",
            f"{TERM} 差（目標−実績）",
            f'=SUMIFS(course_master!I:I,course_master!D:D,"{TERM}")-C2',
        ),
        (
            "achievement",
            f"{TERM} 達成率",
            f'=C2/SUMIFS(course_master!I:I,course_master!D:D,"{TERM}")',
        ),
        (
            "cta_organic",
            f"{TERM} 自然検索の申込ボタンのクリック率",
            f'=SUMIFS(ga4_daily!H:H,{g_rng},ga4_daily!C:C,"Organic Search")/SUMIFS(ga4_daily!D:D,{g_rng},ga4_daily!C:C,"Organic Search")',
        ),
        (
            "submit_paid_search",
            f"{TERM} 検索広告の申込完了率",
            f'=SUMIFS(ga4_daily!I:I,{g_rng},ga4_daily!C:C,"Paid Search")/SUMIFS(ga4_daily!H:H,{g_rng},ga4_daily!C:C,"Paid Search")',
        ),
        (
            "cost_paid_search",
            f"{TERM} 検索広告（Google広告）の広告費",
            f'=SUMIFS(ads_daily!H:H,ads_daily!E:E,"{TERM}",ads_daily!B:B,"Google広告")',
        ),
        (
            "cpa_ga4_paid_search",
            f"{TERM} 検索広告の CPA（GA4の本申込基準）",
            f'=C7/SUMIFS(ga4_daily!I:I,{g_rng},ga4_daily!C:C,"Paid Search")',
        ),
        (
            "est_total",
            "全期間の本申込（補正後）の合計 = 実数の合計",
            "=SUM(applications_daily!D:D)",
        ),
        ("cost_b", "B-2026A の広告費の合計", '=SUMIFS(ads_daily!H:H,ads_daily!E:E,"B-2026A")'),
    ]
    ws.append(["項目ID", "指標", "Excel で求めた値", "アプリの値", "差", "一致"])
    for i, (key, label, formula) in enumerate(items, start=2):
        ws.cell(i, 1, key)
        ws.cell(i, 2, label)
        ws.cell(i, 3, formula)
        ws.cell(i, 5, f"=C{i}-D{i}")
        ws.cell(i, 6, f'=IF(ABS(E{i})<0.000001,"一致","不一致")')
    for c in ws[1]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor="EAF2FC")
    ws.column_dimensions["A"].width = 20
    ws.column_dimensions["B"].width = 46
    for col in "CDE":
        ws.column_dimensions[col].width = 18
    ws.column_dimensions["F"].width = 8
    wb.save(path)
    return items


def _autocrop(src: Path, dst: Path, pad: int = 16) -> None:
    from PIL import Image, ImageChops

    im = Image.open(src).convert("RGB")
    bbox = ImageChops.difference(im, Image.new("RGB", im.size, "white")).getbbox()
    if bbox:
        im = im.crop(
            (
                max(bbox[0] - pad, 0),
                max(bbox[1] - pad, 0),
                min(bbox[2] + pad, im.width),
                min(bbox[3] + pad, im.height),
            )
        )
    im.save(dst)


def recalc(path: Path, outdir: Path) -> Path:
    """LibreOffice で開いて再計算し、計算済みの値を持つ xlsx と PDF を作る。"""
    subprocess.run(
        [
            "soffice",
            "--headless",
            "--calc",
            "--convert-to",
            "xlsx",
            "--outdir",
            str(outdir),
            str(path),
        ],
        check=True,
        capture_output=True,
        timeout=180,
    )
    return outdir / path.name


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default=str(schema.PROVIDED_DIR))
    args = ap.parse_args()
    data_dir = Path(args.data_dir)
    out = ROOT / "docs" / "eval"
    out.mkdir(parents=True, exist_ok=True)
    vals = app_values(str(data_dir))
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        src = td / "excel_check.xlsx"
        items = build_workbook(data_dir, src)
        # アプリの値を書き込む（比較のため）
        wb = openpyxl.load_workbook(src)
        ws = wb["照合"]
        for i, (key, _, _) in enumerate(items, start=2):
            ws.cell(i, 4, vals[key])
        wb.save(src)
        (td / "calc").mkdir()
        done = recalc(src, td / "calc")
        wb2 = openpyxl.load_workbook(done, data_only=True)
        ws2 = wb2["照合"]
        rows = []
        for i, (key, label, formula) in enumerate(items, start=2):
            excel = ws2.cell(i, 3).value
            rows.append(
                {
                    "key": key,
                    "label": label,
                    "formula": formula,
                    "excel": excel,
                    "app": vals[key],
                    "match": excel is not None and abs(float(excel) - vals[key]) < 1e-6,
                }
            )
        # 照合の結果（再計算した値）だけを表にして PDF → 画像にし、説明資料の図にする
        disp = openpyxl.Workbook()
        ds = disp.active
        ds.title = "照合"
        ds.append(["指標（画面の数値）", "Excel（SUMIFS）で求めた値", "アプリの値", "結果"])
        pct = {"achievement", "cta_organic", "submit_paid_search"}
        for i, r in enumerate(rows, start=2):
            ds.append(
                [r["label"], float(r["excel"]), float(r["app"]), "一致" if r["match"] else "不一致"]
            )
            fmt = (
                "0.00%"
                if r["key"] in pct
                else ("#,##0.00" if r["key"] == "cpa_ga4_paid_search" else "#,##0")
            )
            ds.cell(i, 2).number_format = fmt
            ds.cell(i, 3).number_format = fmt
        for c in ds[1]:
            c.font = Font(bold=True)
            c.fill = PatternFill("solid", fgColor="EAF2FC")
        ds.column_dimensions["A"].width = 48
        for col in "BC":
            ds.column_dimensions[col].width = 30
        ds.column_dimensions["D"].width = 10
        for row in ds.iter_rows(min_row=1, min_col=4, max_col=4):
            for c in row:
                c.alignment = Alignment(horizontal="center")
        ds.page_setup.orientation = "landscape"
        ds.page_setup.fitToWidth = 1
        sheet_only = td / "excel_check_sheet.xlsx"
        disp.save(sheet_only)
        subprocess.run(
            ["soffice", "--headless", "--convert-to", "pdf", "--outdir", str(td), str(sheet_only)],
            check=True,
            capture_output=True,
            timeout=180,
        )
        fig_dir = ROOT / "docs" / "figures"
        fig_dir.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [
                "pdftoppm",
                "-r",
                "150",
                "-png",
                "-singlefile",
                str(td / "excel_check_sheet.pdf"),
                str(td / "excel_check"),
            ],
            check=True,
        )
        _autocrop(td / "excel_check.png", fig_dir / "excel_check.png")
        local = ROOT / "data" / "local"
        local.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, local / "excel_check.xlsx")
    (out / "excel_check.json").write_text(
        json.dumps(rows, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    lines = [
        "# 画面の数値と Excel（SUMIFS）の照合",
        "",
        "| 指標 | Excel | アプリ | 一致 |",
        "|---|---|---|---|",
    ]
    for r in rows:
        fmt = (
            (lambda v: f"{v:.4%}")
            if r["key"] in ("achievement", "cta_organic", "submit_paid_search")
            else (lambda v: f"{v:,.2f}")
        )
        lines.append(
            f"| {r['label']} | {fmt(r['excel'])} | {fmt(r['app'])} | {'一致' if r['match'] else '不一致'} |"
        )
    lines += ["", "| 指標 | Excel の式 |", "|---|---|"]
    lines += [f"| {r['label']} | `{r['formula']}` |" for r in rows]
    lines += [
        "",
        "Excel ファイルは data/local/excel_check.xlsx に作ります（提供データを含むため、リポジトリには含めません）。",
    ]
    (out / "excel_check.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
