#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
サブチャンネル（Instagram）の数値を index.html の SUB_CHANNELS に書き込む。
============================================================================
Instagram の数値はこの Mac からは取れないため、定期タスクが Metricool から取った結果を渡す。

  python3 update_sub_instagram.py --key ikai_instagram --from 2026-11-01 --rows rows.json

  --key   fetch_youtube.py の SUB_CHANNELS にある key（platform が instagram のもの）
  --from  Metricool に問い合わせた期間の開始日（必ず月の1日）。この月以降の月間再生数を置き換える
  --rows  Metricool の getAnalyticsDataByMetrics（metrics は IGEV01=フォロワー数, IGEV05=表示回数 の順）
          の結果 JSON をそのまま保存したファイル。{"rows": [[followers, views, "YYYYMMDD"], ...]}

書き換えるのは指定した key の項目だけ。ほかの項目（YouTube など）には触らない。
"""
import argparse
import json
import re
import sys
from datetime import date, datetime

DASHBOARD_FILE    = "index.html"
SUB_BLOCK_PATTERN = r"let SUB_CHANNELS\s*=\s*(\{[\s\S]*?\n\});"
HISTORY_MAX       = 800


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--key", required=True)
    ap.add_argument("--from", dest="start", required=True, help="YYYY-MM-01")
    ap.add_argument("--rows", required=True)
    ap.add_argument("--today", default=None, help="YYYY-MM-DD（省略時は今日）")
    args = ap.parse_args()

    start = datetime.strptime(args.start, "%Y-%m-%d").date()
    if start.day != 1:
        sys.exit("--from は月の1日にしてください（月間再生数を月単位で置き換えるため）")
    today = datetime.strptime(args.today, "%Y-%m-%d").date() if args.today else date.today()

    with open(args.rows, encoding="utf-8") as f:
        rows = json.load(f).get("rows") or []

    monthly = {}          # "YYYY-MM" -> 表示回数の合計
    followers_by_day = {}
    for r in rows:
        if not r or len(r) < 3:
            continue
        day = str(r[-1])
        if not re.fullmatch(r"\d{8}", day):
            continue
        d = date(int(day[:4]), int(day[4:6]), int(day[6:]))
        if d < start or d > today:
            continue
        v = num(r[1])
        if v is not None:
            ym = f"{d.year:04d}-{d.month:02d}"
            monthly[ym] = monthly.get(ym, 0) + int(round(v))
        fo = num(r[0])
        if fo is not None:
            followers_by_day[d] = int(round(fo))
    if not rows:
        sys.exit("rows が空です。Metricool の結果を確認してください（何も書き換えません）")

    with open(DASHBOARD_FILE, encoding="utf-8") as f:
        html = f.read()
    m = re.search(SUB_BLOCK_PATTERN, html)
    if not m:
        sys.exit("index.html に SUB_CHANNELS が見つかりません")
    data = json.loads(m.group(1))
    item = next((it for it in data.get("items", []) if it.get("key") == args.key), None)
    if item is None:
        sys.exit(f"key {args.key} が SUB_CHANNELS にありません")
    if item.get("platform") != "instagram":
        sys.exit(f"key {args.key} は instagram ではありません")

    mv = dict(item.get("monthly_views") or {})
    # 問い合わせた期間に入る月は、データが無ければ 0 として置き換える
    y, mo = start.year, start.month
    while (y, mo) <= (today.year, today.month):
        ym = f"{y:04d}-{mo:02d}"
        mv[ym] = monthly.get(ym, 0)
        y, mo = (y + 1, 1) if mo == 12 else (y, mo + 1)
    item["monthly_views"] = dict(sorted(mv.items()))
    item["total_views"] = sum(item["monthly_views"].values())
    if followers_by_day:
        item["followers"] = followers_by_day[max(followers_by_day)]
    today_s = today.strftime("%Y-%m-%d")
    item["fetched"] = today_s

    h = item.get("history") or {}
    h = {k: list(h.get(k) or []) for k in ("dates", "followers", "total_views")}
    if h["dates"] and h["dates"][-1] == today_s:
        h["followers"][-1], h["total_views"][-1] = item.get("followers"), item["total_views"]
    else:
        h["dates"].append(today_s); h["followers"].append(item.get("followers")); h["total_views"].append(item["total_views"])
    item["history"] = {k: v[-HISTORY_MAX:] for k, v in h.items()}
    data["updated"] = today_s

    new_block = f"let SUB_CHANNELS = {json.dumps(data, ensure_ascii=False, indent=2)};"
    html = re.sub(SUB_BLOCK_PATTERN, lambda _m: new_block, html, count=1)
    with open(DASHBOARD_FILE, "w", encoding="utf-8") as f:
        f.write(html)
    cur = f"{today.year:04d}-{today.month:02d}"
    print(f"OK {args.key}: 月間({cur}) {item['monthly_views'].get(cur)} / 総合 {item['total_views']} / フォロワー {item.get('followers')}")


if __name__ == "__main__":
    main()
