"""警告を Slack に通知する（O-1）。

Slack の Incoming Webhook の URL は、環境変数 SLACK_WEBHOOK_URL で渡します（コミットしない）。
URL が無いときや --dry-run のときは、送る内容を表示するだけです。

使い方:
    python -m mkdash.notify                    # 最新日の警告を送る
    python -m mkdash.notify --asof 2026-10-31 --dry-run
定期実行の例（毎朝9時）: cron に `0 9 * * * cd /path/to/repo && python -m mkdash.notify`
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request

import pandas as pd

from . import alerts, metrics, schema


def build_message(al: pd.DataFrame, asof: pd.Timestamp, data_issues: list | None = None) -> dict:
    """Slack に送る本文（Block Kit ではなく、読みやすいテキスト1本）を作る。"""
    lines = [f"*マーケ数値管理App：{asof:%Y-%m-%d} 時点の確認事項*"]
    if al.empty:
        lines.append("いま知らせることはありません。")
    for a in al.itertuples():
        icon = ":red_circle:" if a.severity == "高" else ":large_orange_circle:"
        where = f"{a.course_name} {a.term_name}" + (f"／{a.target}" if a.target else "")
        lines.append(f"{icon} *{a.kind_label}*　{where}\n    {a.message}\n    → {a.hint}")
    for i in data_issues or []:
        lines.append(f":warning: データ: {i.text()}")
    return {"text": "\n".join(lines)}


def send(payload: dict, url: str, timeout: float = 10.0) -> int:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as res:  # URL は利用者が設定する Webhook
        return res.status


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="警告を Slack に通知する")
    ap.add_argument("--asof", help="基準日（省略時はデータの最終日）")
    ap.add_argument("--data-dir", help="データの場所（省略時は画面と同じ）")
    ap.add_argument("--dry-run", action="store_true", help="送らずに内容を表示する")
    args = ap.parse_args(argv)
    cfg = schema.load_config()
    res = schema.load_all(args.data_dir, cfg)
    if not all(r.ok for r in res.values()):
        print(
            "データに誤りがあるため通知できません。画面の「データ更新」で確認してください。",
            file=sys.stderr,
        )
        return 1
    model = metrics.build_model({k: v.df for k, v in res.items()}, cfg)
    asof = pd.Timestamp(args.asof) if args.asof else model.asof
    al = alerts.active_alerts(model, cfg, asof=asof)
    # データの欠けは、募集中の募集回に関するものだけを知らせる（終わった回の欠けは画面で確認できる）
    m = model.master
    active = m[(m["recruitment_start"] <= asof) & (m["recruitment_end"] >= asof)]
    keys = set(active["term_id"]) | set(active["landing_page"])
    issues = [
        i
        for i in schema.cross_check(res)
        if i.level != "info" and any(k in i.message for k in keys)
    ]
    payload = build_message(al, asof, issues)
    url = os.environ.get("SLACK_WEBHOOK_URL", "")
    if args.dry_run or not url:
        print(payload["text"])
        if not url and not args.dry_run:
            print("\n（SLACK_WEBHOOK_URL が未設定のため、送信していません）", file=sys.stderr)
        return 0
    status = send(payload, url)
    print(f"送信しました（HTTP {status}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
