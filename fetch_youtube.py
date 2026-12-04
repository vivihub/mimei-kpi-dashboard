#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
未明シアター YouTube APIデータ取得スクリプト
============================================
このスクリプトは YouTube Data API / Analytics API からデータを取得し、
mimei_dashboard.html の実績値を自動更新します。

【初回実行】
  python fetch_youtube.py
  → ブラウザが開くので Google アカウントでログイン
  → 以降は token.json が保存されるため再ログイン不要

【毎日の使い方】
  python fetch_youtube.py          # 当月のデータを取得
  python fetch_youtube.py --all    # 全月分を再取得
"""

import os
import re
import sys
import json
import calendar
import argparse
import webbrowser
from datetime import datetime, date, timedelta

# ── サードパーティライブラリ ──
try:
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from google.auth.transport.requests import Request
    from googleapiclient.discovery import build
except ImportError:
    print("❌ 必要なライブラリが見つかりません。以下を実行してください:\n")
    print("   pip install google-api-python-client google-auth-httplib2 google-auth-oauthlib\n")
    sys.exit(1)

# ── 設定 ──────────────────────────────────────────────
SCOPES = [
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/yt-analytics.readonly",          # 視聴回数/登録者など非収益メトリクス
    "https://www.googleapis.com/auth/yt-analytics-monetary.readonly", # 収益（要収益化）
]

CLIENT_SECRET_FILE = "client_secret.json"   # Google Cloud からダウンロードしたファイル
TOKEN_FILE         = "token.json"            # 認証後に自動生成
DASHBOARD_FILE     = "index.html"            # 更新対象の HTML
SUB_BLOCK_PATTERN  = r"let SUB_CHANNELS\s*=\s*(\{[\s\S]*?\n\});"   # index.html 内のサブチャンネル欄のデータ

# 2026年度の月一覧 (年, 月) 順で 12ヶ月
FISCAL_MONTHS = [
    (2026, 4), (2026, 5), (2026, 6), (2026, 7), (2026, 8), (2026, 9),
    (2026, 10), (2026, 11), (2026, 12), (2027, 1), (2027, 2), (2027, 3),
]

# ── サブチャンネル更新リスト ──────────────────────────
# ここに並べたチャンネルが、ダッシュボードの「サブチャンネル」欄（月間再生数・総合再生数・フォロワー数）に出る。
#   platform "youtube"   : このスクリプトが毎朝、公開統計（登録者数・総再生数）を取得する。
#                          月間再生数は「総再生数 − その月の最初に記録した総再生数」で出す。
#   platform "instagram" / "x" : このスクリプトは触らない。update_sub_metricool.py（Metricool の数値を
#                          定期タスクが渡す）が更新する。ここでは一覧への登録だけ。
SUB_CHANNELS = [
    {
        "key": "kaii_youtube",
        "platform": "youtube",
        "name": "聞かせて、怪異放送。",
        "channel_id": "UC15HVDvEfp8tdHlkGnjAO8Q",
        "url": "https://www.youtube.com/channel/UC15HVDvEfp8tdHlkGnjAO8Q",
    },
    {
        "key": "watashi_youtube",
        "platform": "youtube",
        "name": "ワタシ【短編ホラー紹介】（切り抜き）",
        "channel_id": "UCxFAeeOEPNvU_h8jVAax3Jw",
        "url": "https://www.youtube.com/channel/UCxFAeeOEPNvU_h8jVAax3Jw",
    },
    {
        "key": "ikai_instagram",
        "platform": "instagram",
        "name": "異界放送",
        "handle": "@ikaihousou",
        "url": "https://www.instagram.com/ikaihousou/",
    },
    {
        "key": "ikai_instagram_th",
        "platform": "instagram",
        "name": "異界放送 Thailand（タイ語版）",
        "handle": "@ikaihousou_thailand",
        "url": "https://www.instagram.com/ikaihousou_thailand/",
    },
    {
        "key": "mimei_instagram",
        "platform": "instagram",
        "name": "未明シアター",
        "handle": "@mimei_theater",
        "url": "https://www.instagram.com/mimei_theater/",
    },
    {
        "key": "mimei_x",
        "platform": "x",
        "name": "未明シアター",
        "handle": "@mimei_theater",
        "url": "https://x.com/mimei_theater",
    },
]
SUB_HISTORY_MAX = 800   # 日次履歴の保持日数

# ── 認証 ─────────────────────────────────────────────
def get_credentials(force_reauth: bool = False):
    """OAuth 認証情報を取得（初回はブラウザが開く）"""
    creds = None

    if not os.path.exists(CLIENT_SECRET_FILE):
        print(f"❌ {CLIENT_SECRET_FILE} が見つかりません。")
        print("   Google Cloud Console で OAuth クライアント ID を作成し、")
        print(f"   このスクリプトと同じフォルダに {CLIENT_SECRET_FILE} として保存してください。\n")
        print("   詳細: https://console.cloud.google.com/apis/credentials")
        sys.exit(1)

    if force_reauth and os.path.exists(TOKEN_FILE):
        print("🔁 --reauth 指定: 既存の token.json を無視して再ログインします")
        try:
            os.remove(TOKEN_FILE)
        except Exception:
            pass

    if not force_reauth and os.path.exists(TOKEN_FILE):
        creds = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            print("🔄 トークンを更新中...")
            creds.refresh(Request())
        else:
            print("🌐 ブラウザで Google アカウントにログインしてください...")
            flow = InstalledAppFlow.from_client_secrets_file(CLIENT_SECRET_FILE, SCOPES)
            creds = flow.run_local_server(port=0)

        with open(TOKEN_FILE, "w") as f:
            f.write(creds.to_json())
        print(f"✅ 認証完了。トークンを {TOKEN_FILE} に保存しました。\n")

    return creds


# ── YouTube Data API ──────────────────────────────────
def get_channel_id(youtube, debug=False):
    """自分のチャンネル ID を取得"""
    resp = youtube.channels().list(part="id,snippet,statistics", mine=True).execute()
    if not resp.get("items"):
        raise RuntimeError("チャンネルが見つかりません。")
    ch = resp["items"][0]
    print(f"📺 チャンネル: {ch['snippet']['title']} ({ch['id']})")
    if debug:
        stats = ch.get("statistics", {})
        print(f"  [DEBUG] 累計再生数: {stats.get('viewCount')}  登録者: {stats.get('subscriberCount')}  動画数: {stats.get('videoCount')}")
        print(f"  [DEBUG] 説明: {ch['snippet'].get('description','')[:120]!r}")
        print(f"  [DEBUG] カスタムURL: {ch['snippet'].get('customUrl')}")
    return ch["id"]


def get_videos_for_month(youtube, channel_id, year, month):
    """
    指定月に投稿された動画の (video_id, duration_seconds) リストを返す。
    60秒以下 → Shorts / それ以上 → 横動画 で判別。
    """
    last_day = calendar.monthrange(year, month)[1]
    published_after  = f"{year}-{month:02d}-01T00:00:00Z"
    published_before = f"{year}-{month:02d}-{last_day}T23:59:59Z"

    video_ids = []
    page_token = None

    # Search API で当月投稿動画を取得
    while True:
        resp = youtube.search().list(
            part="id",
            channelId=channel_id,
            publishedAfter=published_after,
            publishedBefore=published_before,
            type="video",
            maxResults=50,
            pageToken=page_token,
        ).execute()

        for item in resp.get("items", []):
            video_ids.append(item["id"]["videoId"])

        page_token = resp.get("nextPageToken")
        if not page_token:
            break

    if not video_ids:
        return [], []

    # Videos API で各動画の長さを取得（50件ずつ）
    shorts_ids = []
    horizontal_ids = []

    for i in range(0, len(video_ids), 50):
        batch = video_ids[i : i + 50]
        resp = youtube.videos().list(
            part="contentDetails",
            id=",".join(batch),
        ).execute()

        for v in resp.get("items", []):
            secs = parse_duration(v["contentDetails"]["duration"])
            if secs <= 60:
                shorts_ids.append(v["id"])
            else:
                horizontal_ids.append(v["id"])

    return horizontal_ids, shorts_ids


def parse_duration(iso_duration: str) -> int:
    """ISO 8601 duration (PT1M30S) → 秒数"""
    m = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso_duration)
    if not m:
        return 0
    h = int(m.group(1) or 0)
    mi = int(m.group(2) or 0)
    s = int(m.group(3) or 0)
    return h * 3600 + mi * 60 + s


# ── YouTube Analytics API ──────────────────────────────
def get_analytics_for_month(analytics, year, month, debug=False):
    """
    指定月のチャンネル全体の Analytics を取得。
    Returns: { revenue, total_views, subs_net }
    """
    last_day = calendar.monthrange(year, month)[1]
    start = f"{year}-{month:02d}-01"
    end   = f"{year}-{month:02d}-{last_day}"

    try:
        resp = analytics.reports().query(
            ids="channel==MINE",
            startDate=start,
            endDate=end,
            metrics="estimatedRevenue,views,subscribersGained,subscribersLost",
            currency="JPY",
        ).execute()
    except Exception as e:
        if debug:
            print(f"\n  [DEBUG] Analytics API エラー ({year}-{month:02d}): {e}")
        else:
            print(f" Analytics エラー: {type(e).__name__}")
        return None

    if debug:
        import json as _json
        print(f"\n  [DEBUG] Analytics raw response ({year}-{month:02d}): {_json.dumps(resp, ensure_ascii=False)[:600]}")

    rows = resp.get("rows", [])
    if not rows:
        if debug:
            print(f"  [DEBUG] rows が空: ColumnHeaders={resp.get('columnHeaders')}")
        return None

    row = rows[0]
    subs_gained = int(row[2])
    subs_lost   = int(row[3])
    return {
        "revenue":     int(float(row[0])),   # JPY（currency="JPY" 指定済み）
        "total_views": int(row[1]),
        "subs_net":    subs_gained - subs_lost,  # 純増数（gained - lost）
    }


def get_views_by_content_type(analytics, year, month, debug=False):
    """
    チャンネル全体の再生数をコンテンツタイプ別（横動画 / ショート）に取得。
    過去動画の再生数も含む月間合計。
    Returns: (h_views, s_views)
    """
    last_day = calendar.monthrange(year, month)[1]
    start = f"{year}-{month:02d}-01"
    end   = f"{year}-{month:02d}-{last_day}"

    try:
        resp = analytics.reports().query(
            ids="channel==MINE",
            startDate=start,
            endDate=end,
            dimensions="creatorContentType",
            metrics="views",
        ).execute()
    except Exception as e:
        if debug:
            print(f"\n  [DEBUG] creatorContentType エラー: {e}")
        return None, None

    if debug:
        import json as _json
        print(f"\n  [DEBUG] contentType response ({year}-{month:02d}): {_json.dumps(resp, ensure_ascii=False)[:400]}")

    h_views = 0
    s_views = 0
    for row in resp.get("rows", []):
        content_type = row[0].lower()   # APIは小文字("shorts")で返す
        views = int(row[1])
        if content_type == "shorts":
            s_views = views
        elif content_type in ("videoondemand", "live_stream", "uploaded_video_long_form", "video_long_form"):
            h_views += views
        # "posts"（コミュニティ投稿）などは集計しない

    return h_views, s_views


# ── メイン処理 ────────────────────────────────────────
def fetch_month(youtube, analytics, channel_id, year, month, force=False, debug=False):
    """1ヶ月分のデータを取得して辞書で返す"""
    today = date.today()

    # 将来月はスキップ（当月は取得する、force なら全月取得）
    month_start = date(year, month, 1)
    if not force and month_start > today:
        return None

    print(f"  📅 {year}年{month}月 を取得中...", end=" ", flush=True)

    # Analytics（収益・合計再生数・純増登録者数）
    analytics_data = get_analytics_for_month(analytics, year, month, debug=debug)
    if not analytics_data:
        print("データなし")
        return None

    revenue     = analytics_data["revenue"]
    total_views = analytics_data["total_views"]
    subs        = analytics_data["subs_net"]   # 純増数（gained - lost）

    # コンテンツタイプ別再生数（チャンネル全体・過去動画含む）
    h_views, s_views = get_views_by_content_type(analytics, year, month, debug=debug)

    if h_views is None:
        # フォールバック: 合計再生数を横動画に割り当て
        h_views = total_views
        s_views = 0

    print(f"収益¥{revenue:,} / 横{h_views:,} / ショート{s_views:,} / 登録純増{subs:+,}")
    return {
        "revenue": revenue,
        "hview":   h_views,
        "sview":   s_views,
        "sub":     subs,
    }


def get_daily_subscribers(youtube, analytics, debug=False):
    """
    年度開始(4/1)から今日までの日次チャンネル登録者数推移を取得。
    Returns: { "dates": [...], "counts": [...] }
    """
    today = date.today()
    start = "2026-04-01"
    end   = today.strftime("%Y-%m-%d")

    # 1. 現在の総登録者数を取得
    resp = youtube.channels().list(part="statistics", mine=True).execute()
    current_subs = int(resp["items"][0]["statistics"]["subscriberCount"])
    print(f"  📊 現在の登録者数: {current_subs:,} 人")

    # 2. 日次増減を取得
    try:
        resp2 = analytics.reports().query(
            ids="channel==MINE",
            startDate=start,
            endDate=end,
            dimensions="day",
            metrics="subscribersGained,subscribersLost",
        ).execute()
    except Exception as e:
        print(f"  ⚠️  日次データ取得エラー: {e}")
        return None

    if debug:
        import json as _json
        print(f"\n  [DEBUG] daily subs rows: {len(resp2.get('rows', []))}")

    # 日付 → 純増数マップ
    daily_net = {}
    for row in resp2.get("rows", []):
        day_str = row[0]   # "2026-04-01"
        net = int(row[1]) - int(row[2])   # gained - lost
        daily_net[day_str] = net

    # 3. 日付リスト生成（4/1 ～ 今日）
    dates = []
    d = date(2026, 4, 1)
    while d <= today:
        dates.append(d.strftime("%Y-%m-%d"))
        d += timedelta(days=1)

    # 4. 今日の値 = current_subs から逆算
    counts = [None] * len(dates)
    counts[-1] = current_subs
    for i in range(len(dates) - 2, -1, -1):
        next_day = dates[i + 1]
        net = daily_net.get(next_day, 0)
        counts[i] = counts[i + 1] - net

    # 4.5 Analytics未確定（通常2〜3日遅延）の末尾を除外する。
    #   直近日は subscribersGained/Lost がまだ返らず net=0 のため、
    #   逆算で「今日の丸め値」がそのまま並びフラットになる。これは確定値
    #   ではないので、純増データが実在する最後の日までで線を止める。
    last_idx = len(dates) - 1
    while last_idx > 0 and daily_net.get(dates[last_idx], 0) == 0:
        last_idx -= 1
    trimmed = (len(dates) - 1) - last_idx
    dates  = dates[:last_idx + 1]
    counts = counts[:last_idx + 1]

    note = f"（確定分のみ・末尾{trimmed}日は未確定のため除外）" if trimmed else ""
    print(f"  📈 日次データ: {dates[0]} ～ {dates[-1]} ({len(dates)}日分){note}")
    return {"dates": dates, "counts": counts}


def load_sub_channels():
    """index.html に入っている SUB_CHANNELS（前回までの値と日次履歴）を読む。無ければ空。"""
    if not os.path.exists(DASHBOARD_FILE):
        return {}
    with open(DASHBOARD_FILE, "r", encoding="utf-8") as f:
        html = f.read()
    m = re.search(SUB_BLOCK_PATTERN, html)
    if not m:
        return {}
    try:
        data = json.loads(m.group(1))
    except Exception:
        return {}
    return {item.get("key"): item for item in data.get("items", []) if item.get("key")}


def _month_key(d):
    return f"{d.year:04d}-{d.month:02d}"


def get_sub_channels(youtube, debug=False):
    """
    SUB_CHANNELS（更新リスト）のうち YouTube の現在値を取得して返す。
    Returns: { "updated": "YYYY-MM-DD", "items": [...] }
      各 item: followers / total_views / monthly_views{"YYYY-MM": n} / month_base{"YYYY-MM": 月初の総再生数}
               / history{dates, followers, total_views}
    Instagram の item は index.html に入っている値をそのまま残す（update_sub_metricool.py の担当）。
    取得に失敗したチャンネルも前回の値を残す（本体の更新は止めない）。
    """
    today_d = date.today()
    today = today_d.strftime("%Y-%m-%d")
    ym = _month_key(today_d)
    prev = load_sub_channels()

    # YouTube は ID をまとめて1回で取得（公開統計。クォータ1）
    stats_by_id = {}
    yt_ids = [c["channel_id"] for c in SUB_CHANNELS if c.get("platform") == "youtube" and c.get("channel_id")]
    if yt_ids:
        try:
            resp = youtube.channels().list(part="snippet,statistics", id=",".join(yt_ids), maxResults=50).execute()
            for ch in resp.get("items", []):
                stats_by_id[ch["id"]] = ch
            if debug:
                print(f"  [DEBUG] sub channels: {len(resp.get('items', []))} / {len(yt_ids)} 件取得")
        except Exception as e:
            print(f"  ⚠️  サブチャンネルの取得エラー（前回の値を残します）: {e}")

    def to_int(v):
        try:
            return int(v)
        except (TypeError, ValueError):
            return None

    items = []
    for conf in SUB_CHANNELS:
        old = prev.get(conf["key"], {})
        item = dict(old)                      # 前回の値・履歴・Instagram の数値はそのまま引き継ぐ
        item.update({
            "key":      conf["key"],
            "platform": conf.get("platform"),
            "name":     conf.get("name"),
            "url":      conf.get("url"),
            "handle":   conf.get("handle"),
        })
        for k, default in (("followers", None), ("total_views", None), ("fetched", None)):
            item.setdefault(k, default)
        item["monthly_views"] = dict(item.get("monthly_views") or {})
        item["month_base"]    = dict(item.get("month_base") or {})
        h = item.get("history") or {}
        item["history"] = {k: list(h.get(k) or []) for k in ("dates", "followers", "total_views")}
        h = item["history"]

        ch = stats_by_id.get(conf.get("channel_id"))
        if ch:
            st = ch.get("statistics", {})
            subs  = None if st.get("hiddenSubscriberCount") else to_int(st.get("subscriberCount"))
            total = to_int(st.get("viewCount"))
            if total is not None:
                # 月の基準値（その月に最初に記録した総再生数）。無ければ直前の記録、それも無ければ今の値。
                if ym not in item["month_base"]:
                    last_total = next((v for v in reversed(h["total_views"]) if v is not None), None)
                    new_base = last_total if last_total is not None else total
                    # 月が替わったら、前月分を「新しい基準 − 前月の基準」で確定させる
                    prev_d = today_d.replace(day=1) - timedelta(days=1)
                    pym = _month_key(prev_d)
                    if pym in item["month_base"]:
                        item["monthly_views"][pym] = max(0, new_base - item["month_base"][pym])
                    item["month_base"][ym] = new_base
                item["monthly_views"][ym] = max(0, total - item["month_base"][ym])
            item.update({"followers": subs, "total_views": total, "fetched": today})
            if h["dates"] and h["dates"][-1] == today:      # 同じ日に2回実行したら上書き
                h["followers"][-1], h["total_views"][-1] = subs, total
            else:
                h["dates"].append(today); h["followers"].append(subs); h["total_views"].append(total)
            for k in ("dates", "followers", "total_views"):
                h[k] = h[k][-SUB_HISTORY_MAX:]
            fmt = lambda v: f"{v:,}" if v is not None else "—"
            print(f"  📡 {conf['name']}: 月間 {fmt(item['monthly_views'].get(ym))} / 総合 {fmt(total)} / 登録者 {fmt(subs)}")
        elif conf.get("platform") == "youtube":
            print(f"  ⚠️  {conf['name']}: 取得できませんでした（channel_id を確認してください）")
        else:
            print(f"  ・ {conf['name']}: 変更なし（{conf.get('platform')} は update_sub_metricool.py が更新）")
        if not item["month_base"]:
            item.pop("month_base")           # YouTube 以外には不要
        items.append(item)

    return {"updated": today, "items": items}


def update_dashboard(actuals_dict: dict, daily_subs: dict = None, sub_channels: dict = None):
    """
    mimei_dashboard.html 内の ACTUALS オブジェクトを更新する。
    """
    if not os.path.exists(DASHBOARD_FILE):
        print(f"⚠️  {DASHBOARD_FILE} が見つかりません。同じフォルダに置いてください。")
        return

    with open(DASHBOARD_FILE, "r", encoding="utf-8") as f:
        html = f.read()

    # ACTUALS を更新
    pattern_actuals = r"(let ACTUALS\s*=\s*)\{[\s\S]*?\};"
    new_actuals = f"let ACTUALS = {json.dumps(actuals_dict, ensure_ascii=False, indent=2)};"

    if not re.search(pattern_actuals, html):
        print(f"⚠️  {DASHBOARD_FILE} 内に ACTUALS が見つかりません。手動で確認してください。")
        return

    new_html = re.sub(pattern_actuals, new_actuals, html)

    # DAILY_SUBS を更新（データがある場合）
    if daily_subs is not None:
        pattern_daily = r"(let DAILY_SUBS\s*=\s*)\{[\s\S]*?\};"
        new_daily = f"let DAILY_SUBS = {json.dumps(daily_subs, ensure_ascii=False, indent=2)};"
        if re.search(pattern_daily, new_html):
            new_html = re.sub(pattern_daily, new_daily, new_html)
        else:
            print("⚠️  DAILY_SUBS が見つかりません。index.html を最新版に更新してください。")

    # SUB_CHANNELS（サブチャンネル欄）を更新
    if sub_channels is not None:
        new_sub = f"let SUB_CHANNELS = {json.dumps(sub_channels, ensure_ascii=False, indent=2)};"
        if re.search(SUB_BLOCK_PATTERN, new_html):
            new_html = re.sub(SUB_BLOCK_PATTERN, lambda _m: new_sub, new_html, count=1)
        else:
            print("⚠️  SUB_CHANNELS が見つかりません。index.html を最新版に更新してください。")

    with open(DASHBOARD_FILE, "w", encoding="utf-8") as f:
        f.write(new_html)

    print(f"\n✅ {DASHBOARD_FILE} を更新しました！")


def main():
    parser = argparse.ArgumentParser(description="未明シアター YouTube データ取得")
    parser.add_argument("--all", action="store_true", help="全月分を強制再取得")
    parser.add_argument("--reauth", action="store_true", help="token.json を無視して再ログイン（別のYouTubeアカウントに切り替える時に使用）")
    parser.add_argument("--debug", action="store_true", help="API の生レスポンスや内部状態を表示")
    args = parser.parse_args()

    print("=" * 52)
    print("  未明シアター YouTube データ取得スクリプト")
    print("=" * 52)

    # 認証
    creds   = get_credentials(force_reauth=args.reauth)
    youtube  = build("youtube",          "v3",  credentials=creds)
    analytics = build("youtubeAnalytics", "v2", credentials=creds)

    # チャンネル ID 取得
    channel_id = get_channel_id(youtube, debug=args.debug)
    print()

    # 既存の ACTUALS を読み込む（差分更新のため）
    actuals = {
        "revenue": [None] * 12,
        "hview":   [None] * 12,
        "sview":   [None] * 12,
        "sub":     [None] * 12,
    }

    if os.path.exists(DASHBOARD_FILE):
        with open(DASHBOARD_FILE, "r", encoding="utf-8") as f:
            html = f.read()
        m = re.search(r"let ACTUALS\s*=\s*(\{[\s\S]*?\});", html)
        if m:
            try:
                actuals = json.loads(m.group(1))
            except Exception:
                pass

    # データ取得
    print("📊 データを取得しています...\n")
    for idx, (year, month) in enumerate(FISCAL_MONTHS):
        # --all 指定または値が null の月のみ取得（当月は常に再取得）
        today = date.today()
        is_current = (year == today.year and month == today.month)
        has_data   = actuals["revenue"][idx] not in (None, 0)
        # 月末直後に取得した値は確定前（Analyticsは2〜3日遅れ、収益はさらに後で確定）なので、
        # 月末から40日以内の月（＝前月）は毎回再取得して確定値に上書きする
        month_end  = date(year, month, calendar.monthrange(year, month)[1])
        is_recent  = 0 <= (today - month_end).days <= 40

        if not args.all and has_data and not is_current and not is_recent:
            print(f"  📅 {year}年{month}月 スキップ（既存データあり）")
            continue

        result = fetch_month(youtube, analytics, channel_id, year, month, force=args.all, debug=args.debug)
        if result:
            actuals["revenue"][idx] = result["revenue"]
            actuals["hview"][idx]   = result["hview"]
            actuals["sview"][idx]   = result["sview"]
            actuals["sub"][idx]     = result["sub"]

    # 日次チャンネル登録者数推移を取得
    print("\n📅 日次チャンネル登録者数を取得しています...")
    daily_subs = get_daily_subscribers(youtube, analytics, debug=args.debug)

    # サブチャンネル（更新リスト）の現在値を取得
    print("\n📡 サブチャンネルを取得しています...")
    try:
        sub_channels = get_sub_channels(youtube, debug=args.debug)
    except Exception as e:   # サブチャンネル側の不具合で本体の更新を止めない
        print(f"  ⚠️  サブチャンネルの処理でエラー（今回は更新しません）: {e}")
        sub_channels = None

    # HTML を更新
    print()
    update_dashboard(actuals, daily_subs=daily_subs, sub_channels=sub_channels)

    # ブラウザで開く（対話実行のときだけ。自動実行ではChromeへのAppleEventが
    # タイムアウトして処理が止まることがあるため開かない）
    if sys.stdout.isatty() and not os.environ.get("MIMEI_NO_BROWSER"):
        dashboard_path = os.path.abspath(DASHBOARD_FILE)
        print(f"🌐 ダッシュボードを開きます: {dashboard_path}")
        webbrowser.open(f"file://{dashboard_path}")


if __name__ == "__main__":
    main()
