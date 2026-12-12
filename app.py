from __future__ import annotations

import datetime
import html
import json
import logging
import os
import random
import re
import smtplib
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from email.message import EmailMessage
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import feedparser
import icalendar
import recurring_ical_events
import requests
from jinja2 import Template
from playwright.sync_api import sync_playwright
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("daily_paper")

BASE_DIR = Path(__file__).resolve().parent

# ================= 設定區 =================
TIMEZONE_NAME = os.getenv("TZ", "Asia/Taipei").strip() or "Asia/Taipei"
HTTP_TIMEOUT = max(3, int(os.getenv("HTTP_TIMEOUT", "15")))
HTTP_RETRIES = max(0, int(os.getenv("HTTP_RETRIES", "2")))

WEATHER_LOCATION = os.getenv("WEATHER_LOCATION", "花蓮縣吉安鄉").strip() or "花蓮縣吉安鄉"
WEATHER_LAT = float(os.getenv("WEATHER_LAT", "23.9690"))
WEATHER_LON = float(os.getenv("WEATHER_LON", "121.5680"))

PRINT_MODE = os.getenv("PRINT_MODE", "lp").strip().lower()
PRINTER_NAME = os.getenv("PRINTER_NAME", "HomePrinter").strip() or "HomePrinter"
PRINTER_URI = os.getenv("PRINTER_URI", "").strip()
PRINT_WAIT_SECONDS = max(0, int(os.getenv("PRINT_WAIT_SECONDS", "120")))

NEWS_PER_FEED = max(1, int(os.getenv("NEWS_PER_FEED", "2")))
NEWS_SUMMARY_MAX_LEN = max(40, int(os.getenv("NEWS_SUMMARY_MAX_LEN", "240")))
SUB_NEWS_LIMIT = max(1, int(os.getenv("SUB_NEWS_LIMIT", "10")))

SMTP_SERVER = os.getenv("SMTP_SERVER", "smtp.gmail.com").strip()
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USER = os.getenv("SMTP_USER", "").strip()
SMTP_PASS = os.getenv("SMTP_PASS", "").strip()
PRINTER_EMAIL = (os.getenv("PRINTER_EMAIL") or os.getenv("MAIL_TO") or "").strip()

TEMPLATE_PATH = Path(os.getenv("TEMPLATE_PATH", str(BASE_DIR / "template.html")))
OUTPUT_DIR = Path(os.getenv("OUTPUT_DIR", str(BASE_DIR / "output")))

RSS_FEEDS = [
    ("國內焦點", "https://feeds.feedburner.com/rsscna/politics"),
    ("科技趨勢", "https://feeds.feedburner.com/rsscna/technology"),
    ("財經動態", "https://feeds.feedburner.com/rsscna/finance"),
    ("生活氣象", "https://feeds.feedburner.com/rsscna/lifehealth"),
    ("國際快訊", "https://feeds.feedburner.com/rsscna/intworld"),
    ("娛樂消息", "https://feeds.feedburner.com/rsscna/stars"),
]

# 每日一句語錄庫（可依需求保留原版完整 200 句）
DAILY_QUOTES = [
    {"text": "不必急著把所有事一次看清，先踏實走好眼前這一步，路就會慢慢展開。", "author": "晨間隨筆"},
    {"text": "真正的從容，不是事情都照劇本走，而是就算有風浪，心裡也留得住一份定力。", "author": "生活智慧"},
    {"text": "每天只要比昨天的自己多往前一點點，時間就會在不知不覺中替你累積出力量。", "author": "前行微光"},
    {"text": "照顧好自己的作息與心情，才有餘裕去接住生活中的忙碌與牽掛。", "author": "致自己"},
    {"text": "今天也是值得好好對待自己的一天，記得喝口水、深呼吸，再出發。", "author": "小默晨報"},
    # ...（此處請貼回原版剩餘 195 句語錄）...
]

WMO_CODE_MAP = {
    0: "晴朗", 1: "晴時多雲", 2: "多雲", 3: "陰天",
    45: "霧", 48: "霧淞",
    51: "微雨", 53: "小雨", 55: "毛雨", 56: "凍毛雨", 57: "強凍毛雨",
    61: "小雨", 63: "中雨", 65: "大雨", 66: "凍雨", 67: "強凍雨",
    71: "小雪", 73: "中雪", 75: "大雪", 77: "冰粒",
    80: "陣雨", 81: "中陣雨", 82: "強陣雨", 85: "陣雪", 86: "強陣雪",
    95: "雷雨", 96: "雷雨冰雹", 99: "強雷雨雹",
}
# ==========================================


def _parse_ical_sources(raw_env: str) -> list[tuple[str, str]]:
    sources = []
    for idx, item in enumerate((u.strip() for u in raw_env.split(",") if u.strip()), start=1):
        if "|" in item:
            label, url = item.split("|", 1)
            sources.append((label.strip() or f"行事曆{idx}", url.strip()))
        else:
            sources.append((f"行事曆{idx}", item))
    return sources


ICAL_SOURCES = _parse_ical_sources(os.getenv("ICAL_URLS", ""))


def _build_http_session(retries: int = HTTP_RETRIES) -> requests.Session:
    """建立具備自動退避重試與連線池的 HTTP Session"""
    session = requests.Session()
    session.headers.update({"User-Agent": "DailyMorningPaper/2.0"})
    retry_strategy = Retry(
        total=retries,
        backoff_factor=0.6,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET"],
    )
    adapter = HTTPAdapter(max_retries=retry_strategy, pool_connections=10, pool_maxsize=10)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    return session


HTTP_SESSION = _build_http_session()


def _http_get(url: str, *, params: dict | None = None, timeout: int = HTTP_TIMEOUT) -> requests.Response:
    resp = HTTP_SESSION.get(url, params=params, timeout=timeout)
    resp.raise_for_status()
    return resp


def _get_timezone(tz_name: str = TIMEZONE_NAME) -> datetime.tzinfo:
    try:
        return ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        logger.warning("無效的時區設定 %r，退回系統本地時區", tz_name)
        return datetime.datetime.now().astimezone().tzinfo or datetime.timezone.utc


def clean_html(text: str) -> str:
    unescaped = html.unescape(text or "")
    stripped = re.sub(r"<[^>]+>", "", unescaped)
    return " ".join(stripped.split())


def _truncate_text(text: str, max_len: int) -> str:
    return text if len(text) <= max_len else f"{text[:max_len].rstrip()}..."


def _atomic_write_text(path: Path, content: str) -> None:
    """透過暫存檔進行原子寫入，避免檔案損毀"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(f"{path.suffix}.tmp")
    tmp_path.write_text(content, encoding="utf-8")
    tmp_path.replace(path)


def pick_daily_quote(
    quotes: list[dict] = DAILY_QUOTES,
    state_dir: str | Path = OUTPUT_DIR,
    persist_history: bool = True,
) -> dict:
    """挑選每日一句；整輪用完前不重複"""
    if not quotes:
        return {"text": "今天也穩穩往前走。", "author": "日常提醒"}

    rng = random.SystemRandom()
    if not persist_history:
        return rng.choice(quotes)

    total = len(quotes)
    state_path = Path(state_dir) / "quote_history.json"
    used_indices: list[int] = []

    try:
        if state_path.exists():
            raw = json.loads(state_path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                used_indices = [i for i in raw if isinstance(i, int) and 0 <= i < total]
    except Exception as exc:
        logger.debug("讀取語錄歷史失敗，重新初始化：%s", exc)

    available = [i for i in range(total) if i not in set(used_indices)]
    if not available:
        used_indices = []
        available = list(range(total))

    picked_idx = rng.choice(available)
    used_indices.append(picked_idx)

    try:
        _atomic_write_text(state_path, json.dumps(used_indices, ensure_ascii=False, indent=2))
    except Exception as exc:
        logger.warning("寫入語錄歷史失敗（不影響本次產出）：%s", exc)

    return quotes[picked_idx]


# ================= 天氣模組 =================
@dataclass(slots=True)
class HourlyPoint:
    time_str: str
    temp: float | None
    apparent: float | None
    humidity: float | None
    rain_prob: int | None
    precip: float | None
    code: int
    visibility: float | None
    gust: float | None
    wind_dir: float | None
    uv: float | None


def _wmo_icon(code: int) -> str:
    if code == 0:
        return "☀️"
    if code in (1, 2):
        return "⛅"
    if code == 3:
        return "☁️"
    if code in (45, 48):
        return "🌫️"
    if code in (71, 73, 75, 77, 85, 86):
        return "❄️"
    if code in (95, 96, 99):
        return "⛈️"
    if 51 <= code <= 67 or 80 <= code <= 82:
        return "🌧️"
    return "🌤️"


def _deg_to_dir(deg: float) -> str:
    dirs = ["北風", "東北風", "東風", "東南風", "南風", "西南風", "西風", "西北風"]
    return dirs[int((deg + 22.5) // 45) % 8]


def generate_weather_tip(points: list[HourlyPoint]) -> str:
    """根據未來 24 小時逐時資料生成白話氣象叮嚀"""
    if not points:
        return ""

    paragraphs: list[str] = []

    # 1. 濃霧與低能見度
    fog_hours = [
        p.time_str[-5:] for p in points
        if p.code in (45, 48) or (p.visibility is not None and p.visibility < 1000)
    ]
    if fog_hours:
        vis_vals = [p.visibility for p in points if p.visibility is not None]
        min_vis_m = round(min(vis_vals)) if vis_vals else 500
        span = f"{fog_hours[0]} 前後局部易有霧氣（能見度約 {min_vis_m} 公尺），早起外出或騎車請減速留意視線。" if fog_hours[0] == fog_hours[-1] else (
            f"{fog_hours[0]} 至 {fog_hours[-1]} 期間易有濃霧籠罩，能見度最低僅約 {min_vis_m} 公尺，清晨通勤或騎車務必放慢車速、開啟車燈。"
        )
        paragraphs.append(span)

    # 2. 降雨與雨具建議
    rain_vals = [p.rain_prob for p in points if p.rain_prob is not None]
    rainy_hours = [p.time_str[-5:] for p in points if (p.rain_prob or 0) >= 35]
    max_rain = max(rain_vals) if rain_vals else 0
    total_precip = round(sum(p.precip or 0.0 for p in points), 1)

    if rainy_hours:
        time_span = f"{rainy_hours[0]} 前後" if rainy_hours[0] == rainy_hours[-1] else f"{rainy_hours[0]} 至 {rainy_hours[-1]}"
        detail = f"（最高 {max_rain}%，累積約 {total_precip} mm）" if total_precip > 0 else f"（最高 {max_rain}%）"
        paragraphs.append(f"降雨機率集中於 {time_span}{detail}，出門請隨身攜帶折疊傘或防雨外套。")
    elif max_rain >= 20:
        paragraphs.append(f"局部時段雲量增多、偶有零星飄雨機會（機率 {max_rain}%），遠行可備把輕便雨傘。")
    else:
        paragraphs.append("未來 24 小時整體降雨機率低、天氣乾爽，相當適合安排戶外活動或採買行程。")

    # 3. 氣溫起伏與穿衣建議
    temps = [p.temp for p in points if p.temp is not None]
    apparents = [p.apparent for p in points if p.apparent is not None]
    if temps:
        min_t, max_t = round(min(temps)), round(max(temps))
        diff_t = max_t - min_t
        max_app = round(max(apparents)) if apparents else max_t
        min_app = round(min(apparents)) if apparents else min_t

        if diff_t >= 7:
            app_note = f"（中午體感上看 {max_app}°）" if max_app - max_t >= 2 else ""
            paragraphs.append(f"今日氣溫起伏明顯，低溫 {min_t}°、白天回升至 {max_t}°{app_note}，日夜溫差達 {diff_t}°，建議採洋蔥式穿法方便隨時增減衣物。")
        elif max_app >= 31:
            paragraphs.append(f"白天氣溫可達 {max_t}°、中午體感悶熱達 {max_app}°，戶外活動請多補充水分並留意防曬。")
        elif min_t <= 16:
            paragraphs.append(f"全天氣溫偏涼（{min_t}° ~ {max_t}°，體感最低 {min_app}°），早晚寒意較重，外出請穿好保暖防風外套。")
        else:
            paragraphs.append(f"氣溫介於 {min_t}° 至 {max_t}° 之間，整體體感舒適宜人，穿著薄長袖搭配輕便外搭即可。")

    # 4. 風勢、紫外線與濕度
    gusts = [p.gust for p in points if p.gust is not None]
    uvs = [p.uv for p in points if p.uv is not None]
    hums = [p.humidity for p in points if p.humidity is not None]
    dirs = [p.wind_dir for p in points if p.wind_dir is not None]

    max_gust = round(max(gusts)) if gusts else 0
    max_uv = max(uvs) if uvs else 0
    avg_hum = round(sum(hums) / len(hums)) if hums else 0

    if max_gust >= 30:
        dom_dir = _deg_to_dir(dirs[len(dirs) // 2]) if dirs else "陣風"
        paragraphs.append(f"部分時段{dom_dir}增強，最大陣風可達 {max_gust} km/h，騎車經過空曠路段請留意側風。")
    elif max_uv >= 6:
        paragraphs.append(f"中午紫外線指數偏強（最高 {round(max_uv)}），正午外出建議做好防曬遮陽。")
    elif avg_hum >= 85:
        paragraphs.append(f"環境平均濕度高達 {avg_hum}%，體感較為潮濕悶重，室內可適時開啟除濕。")

    return "".join(paragraphs[:4])


def fetch_24h_weather(
    location: str = WEATHER_LOCATION,
    lat: float = WEATHER_LAT,
    lon: float = WEATHER_LON,
    tz_name: str = TIMEZONE_NAME,
) -> dict:
    fallback = {
        "location": location,
        "icon": "🌤️",
        "source": "Open-Meteo",
        "temp_range": "--° ~ --°",
        "max_rain_prob": "--",
        "humidity": "--",
        "slots": [],
        "tip": "",
        "note": "目前無法取得天氣資料，請稍後再試。",
    }
    try:
        resp = _http_get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": lat,
                "longitude": lon,
                "hourly": (
                    "temperature_2m,apparent_temperature,relative_humidity_2m,"
                    "precipitation_probability,precipitation,weather_code,visibility,"
                    "wind_gusts_10m,wind_direction_10m,uv_index"
                ),
                "timezone": tz_name,
                "forecast_days": 2,
            },
        )
        hourly = resp.json().get("hourly", {})
        times = hourly.get("time", [])
        if not times:
            return fallback

        def _get_val(key: str, idx: int):
            arr = hourly.get(key, [])
            return arr[idx] if idx < len(arr) else None

        all_points = [
            HourlyPoint(
                time_str=t,
                temp=_get_val("temperature_2m", i),
                apparent=_get_val("apparent_temperature", i),
                humidity=_get_val("relative_humidity_2m", i),
                rain_prob=_get_val("precipitation_probability", i),
                precip=_get_val("precipitation", i),
                code=int(_get_val("weather_code", i) or -1),
                visibility=_get_val("visibility", i),
                gust=_get_val("wind_gusts_10m", i),
                wind_dir=_get_val("wind_direction_10m", i),
                uv=_get_val("uv_index", i),
            )
            for i, t in enumerate(times)
        ]

        now_naive = datetime.datetime.now(_get_timezone(tz_name)).replace(tzinfo=None)
        start_idx = max(0, len(all_points) - 24)
        for idx, pt in enumerate(all_points):
            try:
                if datetime.datetime.fromisoformat(pt.time_str) >= now_naive:
                    start_idx = idx
                    break
            except ValueError:
                continue

        window = all_points[start_idx : start_idx + 24] or all_points[:24]
        temps = [p.temp for p in window if p.temp is not None]
        rains = [p.rain_prob for p in window if p.rain_prob is not None]
        hums = [p.humidity for p in window if p.humidity is not None]

        slots = []
        for offset in range(0, 24, 3):
            if offset >= len(window):
                break
            pt = window[offset]
            try:
                slot_time = datetime.datetime.fromisoformat(pt.time_str).strftime("%H:%M")
            except ValueError:
                slot_time = pt.time_str[-5:]

            app_val = pt.apparent if pt.apparent is not None else pt.temp
            slots.append({
                "time": slot_time,
                "condition": WMO_CODE_MAP.get(pt.code, "多雲"),
                "temp": f"{round(pt.temp)}°" if pt.temp is not None else "--°",
                "apparent_temp": f"{round(app_val)}°" if app_val is not None else "--°",
                "rain_prob": int(pt.rain_prob or 0),
            })

        return {
            "location": location,
            "icon": _wmo_icon(window[0].code if window else -1),
            "source": "Open-Meteo",
            "temp_range": f"{round(min(temps))}° ~ {round(max(temps))}°" if temps else "--° ~ --°",
            "max_rain_prob": int(max(rains)) if rains else "--",
            "humidity": round(sum(hums) / len(hums)) if hums else "--",
            "slots": slots,
            "tip": generate_weather_tip(window),
            "note": "",
        }
    except Exception as exc:
        logger.warning("抓取 24H 天氣失敗：%s", exc)
        return {**fallback, "note": f"天氣讀取失敗：{clean_html(str(exc))[:36]}"}


# ================= 行事曆模組 =================
def _expand_event_days(
    ev,
    source_name: str,
    target_days: list[datetime.date],
    local_tz: datetime.tzinfo,
) -> list[tuple[datetime.date, dict]]:
    dtstart_prop = ev.get("DTSTART")
    if not dtstart_prop:
        return []

    dtstart = dtstart_prop.dt
    dtend = ev.get("DTEND").dt if ev.get("DTEND") else None
    summary = clean_html(str(ev.get("SUMMARY") or "")) or "未命名行程"
    location = clean_html(str(ev.get("LOCATION") or ""))

    is_timed = isinstance(dtstart, datetime.datetime)
    dtend_local: datetime.datetime | None = None

    if is_timed:
        dt_local = dtstart.astimezone(local_tz) if dtstart.tzinfo else dtstart.replace(tzinfo=local_tz)
        start_date = dt_local.date()
        start_time = dt_local.strftime("%H:%M")

        if isinstance(dtend, datetime.datetime):
            dtend_local = dtend.astimezone(local_tz) if dtend.tzinfo else dtend.replace(tzinfo=local_tz)
            if dtend_local > dt_local and dtend_local.time() == datetime.time.min:
                end_date = (dtend_local - datetime.timedelta(seconds=1)).date()
            else:
                end_date = max(start_date, dtend_local.date())
        elif isinstance(dtend, datetime.date):
            end_date = max(start_date, dtend - datetime.timedelta(days=1))
        else:
            end_date = start_date
    else:
        start_date = dtstart
        end_date = max(start_date, dtend - datetime.timedelta(days=1)) if isinstance(dtend, datetime.date) else start_date
        start_time = "全天"

    results = []
    for day in target_days:
        if not (start_date <= day <= end_date):
            continue
        sort_key = "00:00"
        if not is_timed:
            time_str = "全天"
        elif day == start_date:
            time_str = sort_key = start_time
        elif dtend_local and day == dtend_local.date():
            time_str = f"至 {dtend_local:%H:%M}"
        else:
            time_str = "跨日續行"

        results.append((
            day,
            {
                "source": source_name,
                "time": time_str,
                "title": summary,
                "location": location,
                "sort_key": sort_key,
            },
        ))
    return results


def _fetch_single_calendar(
    source_name: str,
    url: str,
    start_dt: datetime.datetime,
    end_dt: datetime.datetime,
    target_days: list[datetime.date],
    local_tz: datetime.tzinfo,
) -> list[tuple[datetime.date, dict]]:
    try:
        resp = _http_get(url)
        cal = icalendar.Calendar.from_ical(resp.content)
        events = recurring_ical_events.of(cal).between(start_dt, end_dt)
        return [item for ev in events for item in _expand_event_days(ev, source_name, target_days, local_tz)]
    except Exception as exc:
        logger.warning("行事曆 %r 讀取失敗：%s", source_name, exc)
        return [(
            target_days[0],
            {
                "source": source_name,
                "time": "提醒",
                "title": f"{source_name}行事曆讀取失敗",
                "location": clean_html(str(exc))[:50],
                "sort_key": "99:99",
            },
        )]


def fetch_multi_calendar(
    sources: list[tuple[str, str]] = ICAL_SOURCES,
    tz_name: str = TIMEZONE_NAME,
) -> dict[str, list[dict]]:
    local_tz = _get_timezone(tz_name)
    today = datetime.datetime.now(local_tz).date()
    target_days = [today + datetime.timedelta(days=i) for i in range(3)]

    start_dt = datetime.datetime.combine(target_days[0], datetime.time.min, tzinfo=local_tz)
    end_dt = datetime.datetime.combine(target_days[2], datetime.time.max, tzinfo=local_tz)

    buckets: dict[datetime.date, list[dict]] = {day: [] for day in target_days}
    valid_sources = [(name, url) for name, url in sources if url]

    if valid_sources:
        with ThreadPoolExecutor(max_workers=min(4, len(valid_sources))) as executor:
            futures = [
                executor.submit(_fetch_single_calendar, name, url, start_dt, end_dt, target_days, local_tz)
                for name, url in valid_sources
            ]
            for fut in futures:
                for day, item in fut.result():
                    buckets[day].append(item)

    for day in target_days:
        buckets[day].sort(key=lambda x: (x["sort_key"], x["source"]))

    return {
        "today": buckets[target_days[0]],
        "tomorrow": buckets[target_days[1]],
        "day3": buckets[target_days[2]],
    }


# ================= 新聞模組 =================
def _extract_entry_summary(entry: dict) -> str:
    for key in ("summary", "description"):
        val = entry.get(key)
        if isinstance(val, str) and val.strip():
            return clean_html(val)
    content = entry.get("content")
    if isinstance(content, list) and content and isinstance(content[0], dict):
        return clean_html(str(content[0].get("value") or ""))
    return ""


def _fetch_single_feed(category: str, url: str) -> tuple[str, list, Exception | None]:
    try:
        resp = _http_get(url)
        feed = feedparser.parse(resp.content)
        if getattr(feed, "bozo", False) and not feed.entries:
            raise ValueError(str(getattr(feed, "bozo_exception", "RSS 解析失敗")))
        return category, list(feed.entries), None
    except Exception as exc:
        logger.warning("RSS 分類 %r 抓取失敗：%s", category, exc)
        return category, [], exc


def fetch_news(
    feeds: list[tuple[str, str]] = RSS_FEEDS,
    *,
    per_feed: int = NEWS_PER_FEED,
    max_len: int = NEWS_SUMMARY_MAX_LEN,
) -> list[dict]:
    if not feeds:
        return []

    safe_per_feed = max(1, per_feed)
    safe_max_len = max(40, max_len)
    short_len = max(25, safe_max_len // 2)

    with ThreadPoolExecutor(max_workers=min(6, len(feeds))) as executor:
        feed_results = list(executor.map(lambda p: _fetch_single_feed(p[0], p[1]), feeds))

    articles: list[dict] = []
    seen_titles: set[str] = set()

    for category, entries, err in feed_results:
        if err is not None:
            articles.append({
                "category": category,
                "title": f"{category}新聞抓取失敗",
                "summary": clean_html(str(err))[:100],
                "short_summary": "暫無資料",
            })
            continue

        collected = 0
        for entry in entries:
            title = clean_html(str(entry.get("title") or "")) or "無標題"
            norm_title = title.casefold()
            if title != "無標題" and norm_title in seen_titles:
                continue
            seen_titles.add(norm_title)

            summary = _extract_entry_summary(entry)
            articles.append({
                "category": category,
                "title": title,
                "summary": _truncate_text(summary, safe_max_len),
                "short_summary": _truncate_text(summary, short_len),
            })
            collected += 1
            if collected >= safe_per_feed:
                break

    return articles


# ================= 渲染與列印模組 =================
def render_pdf(
    news_list: list[dict],
    calendar_data: dict[str, list[dict]],
    weather_data: dict | None = None,
    daily_quote: dict | None = None,
    *,
    template_path: str | Path = TEMPLATE_PATH,
    output_dir: str | Path = OUTPUT_DIR,
    tz_name: str = TIMEZONE_NAME,
    sub_news_limit: int = SUB_NEWS_LIMIT,
) -> str:
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    tpl = Template(Path(template_path).read_text(encoding="utf-8"), autoescape=True)
    local_tz = _get_timezone(tz_name)
    now = datetime.datetime.now(local_tz)

    weekdays = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]
    cn_weekdays = ["一", "二", "三", "四", "五", "六", "日"]
    date_str = f"{now.year}年{now.month:02d}月{now.day:02d}日 {weekdays[now.weekday()]}"

    headline = news_list[0] if news_list else {
        "category": "今日焦點",
        "title": "今日尚無新聞資料",
        "summary": "請檢查 RSS 來源或網路連線。",
    }
    sub_news = news_list[1 : 1 + max(1, sub_news_limit)]

    days = [now.date() + datetime.timedelta(days=i) for i in range(3)]
    labels = [
        f"{d.month}/{d.day}({cn_weekdays[d.weekday()]}){name}"
        for d, name in zip(days, ("今日行事曆", "明日行事曆", "後日行事曆"))
    ]

    today_cal = calendar_data.get("today", [])
    tomorrow_cal = calendar_data.get("tomorrow", [])
    day3_cal = calendar_data.get("day3", [])

    html_content = tpl.render(
        date_str=date_str,
        headline=headline,
        sub_news=sub_news,
        weather=weather_data or {},
        daily_quote=daily_quote or {},
        today_label=labels[0],
        tomorrow_label=labels[1],
        day3_label=labels[2],
        today_calendar=today_cal,
        tomorrow_calendar=tomorrow_cal,
        day3_calendar=day3_cal,
        calendar_list=today_cal + tomorrow_cal + day3_cal,
    )

    html_path = out_dir / "today_news.html"
    pdf_path = out_dir / "today_news.pdf"
    _atomic_write_text(html_path, html_content)

    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--no-sandbox"])
        try:
            page = browser.new_page()
            page.set_default_timeout(30000)
            page.goto(html_path.resolve().as_uri(), wait_until="networkidle")
            page.pdf(path=str(pdf_path), format="A4", print_background=True)
        finally:
            browser.close()

    return str(pdf_path)


def print_via_lp(pdf_path: str) -> None:
    subprocess.run(["service", "cups", "start"], check=False)

    if PRINTER_URI and PRINTER_NAME:
        subprocess.run(
            ["lpadmin", "-p", PRINTER_NAME, "-E", "-v", PRINTER_URI, "-m", "everywhere"],
            check=True,
        )

    subprocess.run(["cupsenable", PRINTER_NAME], check=False)
    subprocess.run(
        [
            "lp", "-d", PRINTER_NAME,
            "-o", "media=A4",
            "-o", "fit-to-page",
            "-o", "sides=one-sided",
            pdf_path,
        ],
        check=True,
    )

    if PRINT_WAIT_SECONDS > 0:
        time.sleep(PRINT_WAIT_SECONDS)

    status = subprocess.run(["lpstat", "-t"], capture_output=True, text=True, check=False)
    if status.stdout:
        logger.info("CUPS 印表機狀態：\n%s", status.stdout.strip())


def print_via_email(pdf_path: str) -> None:
    if not (SMTP_USER and SMTP_PASS and PRINTER_EMAIL):
        raise ValueError("使用 email 列印模式時，必須設定 SMTP_USER、SMTP_PASS 與 PRINTER_EMAIL（或 MAIL_TO）。")

    msg = EmailMessage()
    msg["Subject"] = f"Daily Newspaper {datetime.date.today().isoformat()}"
    msg["From"] = SMTP_USER
    msg["To"] = PRINTER_EMAIL
    msg.set_content("Automated daily A4 newspaper PDF.")
    msg.add_attachment(
        Path(pdf_path).read_bytes(),
        maintype="application",
        subtype="pdf",
        filename="today_news.pdf",
    )

    smtp_cls = smtplib.SMTP_SSL if SMTP_PORT == 465 else smtplib.SMTP
    with smtp_cls(SMTP_SERVER, SMTP_PORT, timeout=30) as server:
        if SMTP_PORT != 465:
            server.starttls()
        server.login(SMTP_USER, SMTP_PASS)
        server.send_message(msg)


def main() -> None:
    with ThreadPoolExecutor(max_workers=3) as executor:
        news_fut = executor.submit(fetch_news, RSS_FEEDS)
        cal_fut = executor.submit(fetch_multi_calendar, ICAL_SOURCES)
        weather_fut = executor.submit(fetch_24h_weather, WEATHER_LOCATION, WEATHER_LAT, WEATHER_LON)
        news, cal, weather = news_fut.result(), cal_fut.result(), weather_fut.result()

    quote = pick_daily_quote(DAILY_QUOTES, OUTPUT_DIR, persist_history=True)
    pdf_path = render_pdf(news, cal, weather, quote)

    if PRINT_MODE == "none":
        logger.info("已產出 PDF（略過列印）：%s", pdf_path)
    elif PRINT_MODE == "email":
        print_via_email(pdf_path)
        logger.info("完成產出與 Email 送印：%s", pdf_path)
    else:
        print_via_lp(pdf_path)
        logger.info("完成產出與送印：%s", pdf_path)


if __name__ == "__main__":
    main()