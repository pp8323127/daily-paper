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


def _env_int(name: str, default: int) -> int:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        logger.warning("環境變數 %s=%r 格式無效，改用預設值 %d", name, raw, default)
        return default


def _env_float(name: str, default: float) -> float:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        logger.warning("環境變數 %s=%r 格式無效，改用預設值 %s", name, raw, default)
        return default


# ================= 設定區 =================
TIMEZONE_NAME = (os.getenv("TZ") or "").strip() or "Asia/Taipei"
HTTP_TIMEOUT = max(3, _env_int("HTTP_TIMEOUT", 15))
HTTP_RETRIES = max(0, _env_int("HTTP_RETRIES", 2))

WEATHER_LOCATION = (os.getenv("WEATHER_LOCATION") or "").strip() or "花蓮縣吉安鄉"
WEATHER_LAT = _env_float("WEATHER_LAT", 23.9690)
WEATHER_LON = _env_float("WEATHER_LON", 121.5680)

PRINT_MODE = ((os.getenv("PRINT_MODE") or "").strip() or "lp").lower()
PRINTER_NAME = (os.getenv("PRINTER_NAME") or "").strip() or "HomePrinter"
PRINTER_URI = (os.getenv("PRINTER_URI") or "").strip()
PRINT_WAIT_SECONDS = max(0, _env_int("PRINT_WAIT_SECONDS", 120))

NEWS_PER_FEED = max(1, _env_int("NEWS_PER_FEED", 2))
NEWS_SUMMARY_MAX_LEN = max(40, _env_int("NEWS_SUMMARY_MAX_LEN", 240))
SUB_NEWS_LIMIT = max(1, _env_int("SUB_NEWS_LIMIT", 10))

SMTP_SERVER = (os.getenv("SMTP_SERVER") or "").strip() or "smtp.gmail.com"
SMTP_PORT = _env_int("SMTP_PORT", 587)
SMTP_USER = (os.getenv("SMTP_USER") or "").strip()
SMTP_PASS = (os.getenv("SMTP_PASS") or "").strip()
PRINTER_EMAIL = (os.getenv("PRINTER_EMAIL") or os.getenv("MAIL_TO") or "").strip()

TEMPLATE_PATH = Path((os.getenv("TEMPLATE_PATH") or "").strip() or str(BASE_DIR / "template.html"))
OUTPUT_DIR = Path((os.getenv("OUTPUT_DIR") or "").strip() or str(BASE_DIR / "output"))

RSS_FEEDS = [
    ("國內焦點", "https://feeds.feedburner.com/rsscna/politics"),
    ("科技趨勢", "https://feeds.feedburner.com/rsscna/technology"),
    ("財經動態", "https://feeds.feedburner.com/rsscna/finance"),
    ("生活氣象", "https://feeds.feedburner.com/rsscna/lifehealth"),
    ("國際快訊", "https://feeds.feedburner.com/rsscna/intworld"),
    ("娛樂消息", "https://feeds.feedburner.com/rsscna/stars"),
]

# 每日一句語錄庫（共 200 句現代生活、勵志與處世智慧，不含詩詞與古文）
DAILY_QUOTES = [
    {"text": "不必急著把所有事一次看清，先踏實走好眼前這一步，路就會慢慢展開。", "author": "晨間隨筆"},
    {"text": "真正的從容，不是事情都照劇本走，而是就算有風浪，心裡也留得住一份定力。", "author": "生活智慧"},
    {"text": "每天只要比昨天的自己多往前一點點，時間就會在不知不覺中替你累積出力量。", "author": "前行微光"},
    {"text": "照顧好自己的作息與心情，才有餘裕去接住生活中的忙碌與牽掛。", "author": "致自己"},
    {"text": "我們無法改變風的方向，但可以調整揚帆的角度。", "author": "生活格言"},
    {"text": "慢一點沒關係，重要的是方向對了，而且你一直在路上。", "author": "給自己的話"},
    {"text": "把平凡的日子過得認真、把在意的人放在心上，這本身就是一種很棒的成就。", "author": "日常筆記"},
    {"text": "機會總是留給有準備的人，而平靜的累積，就是最好的準備。", "author": "勵志箴言"},
    {"text": "今天也是值得好好對待自己的一天，記得喝口水、深呼吸，再出發。", "author": "小默晨報"},
    {"text": "凡是過去，皆為序章；眼前所見，皆是風景。", "author": "《暴風雨》"},
    {"text": "不因小事耗盡心神，也不在難關前輕言放棄，溫柔而堅定地走下去。", "author": "處世之道"},
    {"text": "高山不言自高，深水不語自深；默默耕耘的人，自有收穫的季節。", "author": "靜水流深"},
    {"text": "當你覺得疲憊時，允許自己停下來喘口氣，休息不是退縮，而是為了走更遠。", "author": "身心平衡"},
    {"text": "人與人之間最舒服的靠近，是彼此理解卻不勉強，各自安好又相互照應。", "author": "人際溫度"},
    {"text": "別把別人的眼光當成自己的牢籠，你的人生，自己才是唯一的執筆人。", "author": "自我對話"},
    {"text": "困難像彈簧，你弱它就強；只要心裡還有火光，就沒有跨不過去的坎。", "author": "韌性信念"},
    {"text": "小事做得穩，大事才扛得住；日常裡的自律，就是底氣的來源。", "author": "日常修練"},
    {"text": "有些答案不在急著追問的當下，而在時間走過之後慢慢浮現。", "author": "時間印記"},
    {"text": "保持好奇心與善意，世界或許不總完美，但總有值得留戀的片段。", "author": "生活視角"},
    {"text": "不羨慕別人的花期，每朵花都有自己的節氣與綻放時刻。", "author": "各自花期"},
    {"text": "把情緒放回該在的位置，事情才能回到原本的大小。", "author": "理性與感性"},
    {"text": "真正的成長，往往發生在那些沒有掌聲、卻依然選擇負責的時刻。", "author": "成熟瞬間"},
    {"text": "願你既有披荊斬棘的勇氣，也有安放柔軟心事的港灣。", "author": "晨光寄語"},
    {"text": "水滴石穿，非一日之功；把微小的行動做成習慣，就是複利。", "author": "複利思維"},
    {"text": "不要因為走得太快而忘了為什麼出發，也不要因為走得太慢而否定努力。", "author": "初心提醒"},
    {"text": "在喧囂的世界裡，能替自己留下一小塊安靜的角落，就是一種幸福。", "author": "寧靜時光"},
    {"text": "每一次挫折都在幫你篩選真正重要的事，留下來的都是精華。", "author": "轉念之間"},
    {"text": "對自己寬容一點，對責任認真一點，生活會回報你剛好的溫度。", "author": "溫柔自律"},
    {"text": "很多時候，我們不是缺少機會，而是缺少開始的第一步。", "author": "行動力"},
    {"text": "雲散了天就藍了，心開了事就順了。", "author": "豁達心境"},
    {"text": "把今天該做的事做好，明天自然少一分慌張、多一分從容。", "author": "今日課題"},
    {"text": "真正的強大，不是從不跌倒，而是跌倒後還能拍拍灰塵繼續前行。", "author": "堅韌之心"},
    {"text": "感恩身邊每一份默默的陪伴與支持，那些都是前行的力量。", "author": "心懷感恩"},
    {"text": "不要用昨天的雨，淋濕今天的陽光。", "author": "晴朗心態"},
    {"text": "專注在你能控制的事上，其餘的交給時間與緣分。", "author": "課題分離"},
    {"text": "一本好書、一杯熱茶、一段安靜的獨處，都是給靈魂的充電。", "author": "慢活片刻"},
    {"text": "黑夜再長，也擋不住黎明的腳步；熬過低谷，便是上坡。", "author": "黎明之前"},
    {"text": "別害怕改變，真正的安全感，來自於你隨時都有重新開始的能力。", "author": "改變勇氣"},
    {"text": "把焦慮化為行動，把期待化為準備，心就不會懸在半空。", "author": "踏實前行"},
    {"text": "家人的平安與笑聲，永遠是疲憊時最踏實的歸處。", "author": "家與牽掛"},
    {"text": "少一點比較，多一點看見自己已經擁有的美好。", "author": "知足常樂"},
    {"text": "每一天都是全新的空白頁，寫下什麼，由你決定。", "author": "新的一天"},
    {"text": "沉住氣，靜下心，該來的不會遲到，該走的也不必強留。", "author": "順其自然"},
    {"text": "在細節裡講究，在原則裡堅守，這就是做人的份量。", "author": "處事原則"},
    {"text": "哪怕只是一點微小的進步，也值得為今天的自己點個頭。", "author": "肯定自己"},
    {"text": "風雨過後，空氣會更清新；走過考驗，心會更通透。", "author": "雨後天晴"},
    {"text": "不急不躁，穩紮穩打，把每一份努力都變成未來的鋪墊。", "author": "穩健前行"},
    {"text": "心中有光，所到之處便皆是溫暖。", "author": "心光引路"},
    {"text": "把生活過成自己喜歡的樣子，不需要向誰證明什麼。", "author": "自在生活"},
    {"text": "每一次選擇都塑造著未來的模樣，慎重而勇敢地做決定。", "author": "選擇的力量"},
    {"text": "聽得進建議，守得住底線，這是在複雜世界裡清醒的方式。", "author": "清醒與柔軟"},
    {"text": "早起一點、整理一點、微笑一點，好狀態往往從小事開始。", "author": "晨間儀式"},
    {"text": "不怨天，不尤人，做好手邊每一件小事，就是最好的修行。", "author": "躬自厚而薄責於人"},
    {"text": "願今天的你，既有解決問題的清醒，也有享受當下的輕鬆。", "author": "今日祝福"},
    {"text": "不慌不忙，把手邊的事一件件理清，混亂就會慢慢退去。", "author": "清醒日常"},
    {"text": "你不需要每天都光芒萬丈，只要在自己的軌道上穩穩發光就夠了。", "author": "微光絮語"},
    {"text": "真正能陪你走過低潮的，往往是平日裡養成的規律與好習慣。", "author": "底氣養成"},
    {"text": "遇到難題時，先問自己這件事一年後還重不重要，答案往往很清楚。", "author": "抽離視角"},
    {"text": "善待努力的自己，也允許偶爾的放空，張弛有度才走得長久。", "author": "生活節奏"},
    {"text": "言出必行，行必有果；把承諾放在心上，別人自然會信任你。", "author": "立身之本"},
    {"text": "不要因為別人的一句話，就否定自己一路走來的付出。", "author": "自我肯定"},
    {"text": "靜能生慧，淡能明志；心安靜了，看事情才不會偏。", "author": "修心筆記"},
    {"text": "好運不是憑空掉下來的，而是你一直在準備、一直在往前走。", "author": "累積的力量"},
    {"text": "把今天的煩惱留在今天，明天的太陽升起時，又是新的開始。", "author": "日日新"},
    {"text": "面對選擇時，聽從內心最踏實的聲音，通常不會差太遠。", "author": "直覺與清醒"},
    {"text": "再小的齒輪，只要咬合得準，也能帶動整台機器的運轉。", "author": "角色價值"},
    {"text": "別急著否定還未發芽的種子，有些努力正在土裡悄悄扎根。", "author": "等待花開"},
    {"text": "能笑著面對難處，是一種溫柔的強大。", "author": "豁達力量"},
    {"text": "把時間花在值得的人與事上，生命自然會變得厚實。", "author": "時間選擇"},
    {"text": "不求一步登天，只求每一步都踩得穩、踩得實。", "author": "穩健步伐"},
    {"text": "當你願意轉念，原本卡住的地方，往往就多了一條出路。", "author": "轉念智慧"},
    {"text": "一頓好飯、一覺好眠、一句問候，都是日常裡的小確幸。", "author": "日常幸福"},
    {"text": "路再遠，只要腳步不停，終究會抵達想去的所在。", "author": "前行信念"},
    {"text": "別把所有重擔都往心裡攬，適時放下，才能走得更輕快。", "author": "學會放下"},
    {"text": "真正的成熟，是看清生活的真相後，依然選擇溫柔與善良。", "author": "成熟底色"},
    {"text": "專注當下，把眼前這一刻做好，未來自然會給你回應。", "author": "當下課題"},
    {"text": "少說多做，把實力留在行動裡，讓結果自己說話。", "author": "務實態度"},
    {"text": "情緒來了就接住它，但不被它牽著走，這是一種練習。", "author": "情緒覺察"},
    {"text": "每一次重新開始，都是把過去的經驗變成新的養分。", "author": "重啟力量"},
    {"text": "在平凡的崗位上守好分寸、盡好本分，就是一種踏實的光榮。", "author": "本分與擔當"},
    {"text": "不要怕走彎路，彎路上的風景，有時候正是你需要的禮物。", "author": "旅途風景"},
    {"text": "心裡有方向，風吹過來也只是順勢推你一把。", "author": "順勢而為"},
    {"text": "對世界保持溫柔，對自己保持誠實，日子就會越來越順。", "author": "誠實與溫柔"},
    {"text": "把複雜的事情簡單化，把簡單的事情重複做，做到極致就是專業。", "author": "專注與重複"},
    {"text": "願你忙碌時有依靠，獨處時有陪伴，疲憊時有歸處。", "author": "晨間祝福"},
    {"text": "有些事不必爭贏，心裡明白就好；留一點餘地，也是留給自己。", "author": "留白智慧"},
    {"text": "今天的努力，是為了讓未來的自己多一份選擇的自由。", "author": "自由的代價"},
    {"text": "別讓猶豫消耗太多能量，想清楚了就勇敢往前踏出一步。", "author": "果斷前行"},
    {"text": "安靜地變強，是給自己最穩固的安全感。", "author": "靜默成長"},
    {"text": "無論走到哪裡，記得回頭看看那些陪你走過的人與時光。", "author": "飲水思源"},
    {"text": "先完成再求完美，把第一步踏出去，很多原本卡住的想法就會自然浮現。", "author": "行動筆記"},
    {"text": "真正的安全感，來自於你對自己能力與節奏的掌握，而不是外界的承諾。", "author": "內在底氣"},
    {"text": "每天留十分鐘整理思緒與環境，腦袋會清楚很多，心也會跟著安定下來。", "author": "日常整理"},
    {"text": "情緒只是當下的訊號，不是命令；看懂它就好，不必急著跟著失控。", "author": "情緒覺察"},
    {"text": "把重要的事排在精力最好的時候，日子就不會總是被瑣事追著跑。", "author": "時間管理"},
    {"text": "不需要每件事都立刻有答案，給自己一點時間，很多事會自己理出頭緒。", "author": "耐心陪伴"},
    {"text": "健康的作息與穩定的睡眠，是撐起所有努力與熱忱最實在的地基。", "author": "生活習慣"},
    {"text": "面對不確定的局勢時，穩住手邊能掌握的環節，就是最好的應對。", "author": "沉著應對"},
    {"text": "別把別人的隨口一說，變成自己心裡的長期內耗，你的能量很珍貴。", "author": "能量守護"},
    {"text": "願意承認不足並持續修正，比死守面子更能帶你走得長遠。", "author": "成長心態"},
    {"text": "每一次把複雜流程簡化的嘗試，都在替未來的自己省下更多心力。", "author": "系統思維"},
    {"text": "好關係不是沒有摩擦，而是彼此都願意退半步、好好把話說清楚。", "author": "溝通智慧"},
    {"text": "在忙碌的日子裡，記得給家人與自己在乎的人留一點真實的陪伴。", "author": "家人時光"},
    {"text": "不要小看每天一點點的累積，複利往往在你看不太見的地方悄悄發酵。", "author": "長期主義"},
    {"text": "當事情超出負荷時，先挑最關鍵的一兩件做好，其餘的排隊等待。", "author": "抓大放小"},
    {"text": "迷惘的時候去走走、吹吹風，換個視角，常常比坐在原地苦想更有用。", "author": "換個視角"},
    {"text": "守住自己的底線與原則，不需要大聲咆哮，態度堅定就已經很有力量。", "author": "原則與分寸"},
    {"text": "把每一次失誤當成低成本的測試，記住教訓，然後繼續往前走。", "author": "復盤學習"},
    {"text": "生活不需要天天精彩，平穩、順心、沒有太多驚嚇，就是很棒的日常。", "author": "平穩幸福"},
    {"text": "對自己誠實一點，知道什麼時候該衝刺，也知道什麼時候該踩煞車。", "author": "自我調節"},
    {"text": "別用別人的時間表來催促自己，每個人出發的時間與路況都不一樣。", "author": "自己的節奏"},
    {"text": "把承諾看重一點，該做到的事盡力做到，信用會成為你最穩的資產。", "author": "信用累積"},
    {"text": "遇到難搞的狀況時，先處理情緒，再處理事情，順序對了就少一半阻力。", "author": "處事順序"},
    {"text": "保持對新事物的好奇，哪怕只是多懂一個小工具，也是在擴充自己的工具箱。", "author": "終身學習"},
    {"text": "休息不是偷懶，而是讓電池充飽，這樣回到崗位上才更有精神。", "author": "合理休息"},
    {"text": "有些事看破不說破，留一點空間給彼此，日子會少很多不必要的紛爭。", "author": "留白分寸"},
    {"text": "不要把希望全押在單一選項上，多準備一條退路，心裡會踏實很多。", "author": "風險意識"},
    {"text": "今天能做好的事不拖到明天，讓明天的自己少背一點債，心情會輕鬆許多。", "author": "今日事今日畢"},
    {"text": "真正的成熟，是在委屈與失望之後，依然能理性地為自己做選擇。", "author": "成熟選擇"},
    {"text": "把注意力放回自己身上，少猜測、少比較，生活品質立刻會提升。", "author": "專注自我"},
    {"text": "再難的關卡也是一天一天過的，把眼光放近一點，先過好今天這一關。", "author": "眼前一步"},
    {"text": "學會說不，不是變得冷漠，而是把有限的時間留給真正重要的事。", "author": "界線感"},
    {"text": "工具是拿來幫人的，挑適合自己習慣的就好，不必盲目追逐最新最貴。", "author": "務實選擇"},
    {"text": "當心裡覺得煩躁時，先喝杯水、伸個懶腰，讓身體幫大腦降降溫。", "author": "身心微調"},
    {"text": "每一次主動爭取與準備，都是在替未來的自己增加選擇權。", "author": "掌握選擇"},
    {"text": "把抱怨轉成具體的下一步，哪怕只是一通電話或一行筆記，都比原地停留好。", "author": "解決導向"},
    {"text": "與其羨慕別人的成果，不如看看人家在看不見的地方下了多少苦功。", "author": "看見努力"},
    {"text": "生活裡的驚喜往往藏在細節裡，多留心身邊的小事，幸福感會更高。", "author": "覺察美好"},
    {"text": "做決定前多想一步，做決定後少回頭看，把精力放在把路走穩。", "author": "果斷與穩健"},
    {"text": "當壓力大的時候，允許自己有一段完全不想任何正事的放空時間。", "author": "心理喘息"},
    {"text": "把規律當成習慣，把習慣當成自然，很多事就不用每天靠意志力硬撐。", "author": "習慣力量"},
    {"text": "遇到意見不同的時候，先聽懂對方的出發點，溝通會順利很多。", "author": "傾聽理解"},
    {"text": "別讓過去的遺憾綁架現在的快樂，能改的就改，不能改的就學著放下。", "author": "活在當下"},
    {"text": "每一次把事情做到位，都是在替自己的專業與口碑加分。", "author": "專業態度"},
    {"text": "在疲憊的時候，記得提醒自己已經撐過很多個不容易的時刻了。", "author": "溫柔鼓勵"},
    {"text": "好的環境能讓人靜下心來，花點時間整理桌面與生活空間很值得。", "author": "環境整理"},
    {"text": "不要怕慢，最怕的是停在原地卻一直在消耗自己的情緒。", "author": "持續前進"},
    {"text": "把期待放合理一點，很多煩惱其實是自己給自己設了太高的標準。", "author": "合理期待"},
    {"text": "每一次新的嘗試都是一次經驗值累積，就算結果不如預期也不算白費。", "author": "經驗累積"},
    {"text": "照顧好自己，就是對愛你的人最基本也最長情的交代。", "author": "愛自己"},
    {"text": "當事情一團亂時，先寫下來列成清單，看清楚了就不會那麼慌。", "author": "清單思維"},
    {"text": "保持冷靜的頭腦與溫暖的心，這兩樣加起來，能走過很多風雨。", "author": "冷靜與溫暖"},
    {"text": "別把所有責任都往自己身上扛，分清楚哪些是你的事、哪些不是。", "author": "責任界線"},
    {"text": "每天給自己一個小目標，達成了就給自己一點小小的肯定。", "author": "微目標"},
    {"text": "真正的從容，是就算計畫被打亂，也能迅速找到替代方案繼續走。", "author": "應變能力"},
    {"text": "把時間留給能讓你充電的人與事，遠離只會消耗你的雜音。", "author": "能量篩選"},
    {"text": "很多時候，穩定的狀態比短暫的爆發更能撐到最後。", "author": "耐力賽思維"},
    {"text": "遇到低潮別急著否定整個人生，這只是其中一段比較顛簸的路。", "author": "低潮視角"},
    {"text": "把每一份經驗都好好消化，未來的某一天，你會感謝現在的自己。", "author": "沉澱轉化"},
    {"text": "簡單的生活、清楚的目標、安心的睡眠，就是很踏實的富足。", "author": "踏實富足"},
    {"text": "不盲從、不輕信，多查證、多思考，讓判斷力成為你的護身符。", "author": "獨立思考"},
    {"text": "當你開始善待自己的時間，生活也會開始對你溫柔起來。", "author": "時間善待"},
    {"text": "有時候退一步不是輸，而是看清全局後選擇更聰明的走法。", "author": "全局思維"},
    {"text": "把每一次出發都當作新的旅程，帶著好心情與準備再出發。", "author": "重新出發"},
    {"text": "不要害怕問問題，搞懂一件小事，就少一個未來的盲點。", "author": "提問習慣"},
    {"text": "把生活節奏調慢一點，聽聽身體與心裡真正想說的話。", "author": "慢下腳步"},
    {"text": "穩住腳步、看準方向，就算風再大，也能一步一步往前挪。", "author": "穩步向前"},
    {"text": "每一次把小事做好，都是為大事鋪路，沒有白費的功夫。", "author": "鋪墊力量"},
    {"text": "願你今天順順利利，心裡有光，腳下有路，身邊有暖。", "author": "晨間問候"},
    {"text": "把今天該處理的事排好順序，一件一件完成，心裡就會越來越踏實。", "author": "順序思維"},
    {"text": "面對突發狀況時，先深呼吸十秒，讓理智回來再做決定。", "author": "冷靜應對"},
    {"text": "不需要向每個人解釋你的選擇，走穩自己的路就是最好的回應。", "author": "自我決定"},
    {"text": "定期檢視自己的作息與習慣，微調一下，往往能換來更好的狀態。", "author": "習慣微調"},
    {"text": "把難題拆成小步驟，一步一步解決，再大的事也變得好處理。", "author": "拆解問題"},
    {"text": "尊重自己的感受，也尊重別人的節奏，相處起來會輕鬆許多。", "author": "互相尊重"},
    {"text": "在忙碌中偷得一點安靜，哪怕只是十分鐘，也能幫心神回血。", "author": "片刻寧靜"},
    {"text": "別讓一時的情緒毀了長期的計畫，穩住情緒才守得住成果。", "author": "情緒管理"},
    {"text": "每一次把細節顧好，都是在替未來的自己減少麻煩。", "author": "細節意識"},
    {"text": "相信努力的意義，也接受事情有它的節奏，不急不躁往前走。", "author": "從容信念"},
    {"text": "當你覺得卡關時，不妨先放一放，去處理別的事，靈感常在轉身時出現。", "author": "暫停與轉換"},
    {"text": "把身邊重要的事記下來、排進日程，別全靠大腦死記硬背。", "author": "系統記錄"},
    {"text": "對自己說一句鼓勵的話，你已經比昨天更懂得照顧自己了。", "author": "自我鼓勵"},
    {"text": "遇到不同聲音時，先別急著反駁，想想裡面有沒有值得參考的地方。", "author": "開放心態"},
    {"text": "穩定的輸出比偶爾的衝刺更重要，把步調調成可以長久維持的樣子。", "author": "可持續節奏"},
    {"text": "把生活過得清爽一點，少一點雜物與雜念，日子會自在很多。", "author": "斷捨離心法"},
    {"text": "每一個選擇都有代價，選了就好好承擔、好好經營，不輕易後悔。", "author": "選擇負責"},
    {"text": "在有限的條件下做到最好，就是一種很值得肯定的務實。", "author": "務實精神"},
    {"text": "記得適時關掉通知與干擾，把整塊時間留給真正重要的事。", "author": "專注時間"},
    {"text": "走過這段路，你會發現自己比想像中更有韌性。", "author": "看見韌性"},
    {"text": "把日常的善意留給家人與身邊的人，溫暖會在互動中慢慢流動。", "author": "日常善意"},
    {"text": "遇到不順心的事，試著問自己這件事能帶給我什麼經驗。", "author": "經驗視角"},
    {"text": "保持清醒的頭腦，不被短暫的熱鬧或焦慮帶著跑。", "author": "保持清醒"},
    {"text": "每一天都是重新調整狀態的機會，從今天起好好善待自己。", "author": "日日調整"},
    {"text": "把該準備的先準備好，機會來的時候才不會手忙腳亂。", "author": "提前準備"},
    {"text": "少一點情緒化反應，多一點冷靜觀察，很多問題自己會變小。", "author": "冷靜觀察"},
    {"text": "珍惜能安心吃飯、好好睡覺的日子，這些都是最實在的福氣。", "author": "日常福氣"},
    {"text": "別拿自己的短處跟別人的長處比，把焦點放回自己的成長。", "author": "比較放下"},
    {"text": "每次完成一件拖了很久的事，心裡那塊石頭落下的感覺特別好。", "author": "完成感"},
    {"text": "遇到瓶頸時先調整呼吸與步調，穩住再出發，比硬衝更有效。", "author": "步調調整"},
    {"text": "把對未來的期待化為今天的行動，日子就會一步步往想去的方向走。", "author": "行動落地"},
    {"text": "懂得適時抽離，才能看清楚事情的全貌，不被眼前的細節困住。", "author": "抽離看全貌"},
    {"text": "不管外面的節奏多快，記得幫自己留一點喘息與思考的空間。", "author": "留出空間"},
    {"text": "把每一次經驗都當作養分，日子久了，你會更有底氣面對未知。", "author": "養分累積"},
    {"text": "今日份的努力已經到位，剩下的就交給時間慢慢發酵。", "author": "今日收尾"},
    {"text": "把今天該做的事一件件收尾，心裡沒有掛念，晚上才能睡得安穩。", "author": "安心收尾"},
    {"text": "面對變化時，調整方向比抱怨風向更能讓你穩住腳步。", "author": "順勢調整"},
    {"text": "在忙碌的排程裡留一點緩衝，突發狀況來時才不會全盤打亂。", "author": "時間緩衝"},
    {"text": "把每一次看似平凡的日常過好，累積起來就是厚實的生活。", "author": "日常厚實"},
    {"text": "遇到難題先問清楚規則與條件，搞懂框架就少走一半冤枉路。", "author": "看清規則"},
    {"text": "別用一時的衝動換取短暫的痛快，長遠的安心更值得守住。", "author": "長遠安心"},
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
    rainy_hours = [
        p.time_str[-5:] for p in points
        if p.rain_prob is not None and p.rain_prob >= 35
    ]
    max_rain = max(rain_vals, default=None)
    total_precip = round(sum(p.precip or 0.0 for p in points), 1)

    if max_rain is None:
        paragraphs.append("降雨機率暫無資料。")
    elif rainy_hours:
        time_span = f"{rainy_hours[0]} 前後" if rainy_hours[0] == rainy_hours[-1] else f"{rainy_hours[0]} 至 {rainy_hours[-1]}"
        detail = f"（最高 {max_rain}%，累積約 {total_precip} mm）" if total_precip > 0 else f"（最高 {max_rain}%）"
        paragraphs.append(f"預報顯示 {time_span} 降雨機率偏高{detail}，出門請隨身攜帶折疊傘或防雨外套。")
    elif max_rain >= 20:
        paragraphs.append(f"局部時段雲量增多、偶有零星飄雨機會（機率 {max_rain}%），遠行可備把輕便雨傘。")
    elif len(rain_vals) < 24:
        paragraphs.append("降雨機率資料不完整，請留意後續預報。")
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
                code=int(raw_code) if (raw_code := _get_val("weather_code", i)) is not None else -1,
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
                "rain_prob": int(pt.rain_prob) if pt.rain_prob is not None else "—",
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
        logger.warning("行事曆 %r 讀取失敗（%s）", source_name, type(exc).__name__)
        return [(
            target_days[0],
            {
                "source": source_name,
                "time": "提醒",
                "title": f"{source_name}行事曆讀取失敗",
                "location": "請檢查訂閱設定或網路連線。",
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


class PrintConfirmationTimeout(TimeoutError):
    """列印工作已送入 CUPS，但在期限內無法確認結果。"""


def _wait_for_print_job(job_id: str, cups_env: dict[str, str], deadline: float) -> None:
    """輪詢 CUPS，直到工作有結果或到達列印確認期限。"""
    job_record = re.compile(
        rf"^{re.escape(job_id)}[ \t][^\n]*(?:\n\t[^\n]*)*", re.MULTILINE
    )
    next_log_at = time.monotonic()
    while (remaining := deadline - time.monotonic()) > 0:
        try:
            status = subprocess.run(
                ["lpstat", "-W", "completed", "-l", "-o"],
                check=True,
                capture_output=True,
                text=True,
                env=cups_env,
                timeout=min(10, remaining),
            )
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            wait_message = f"CUPS 狀態查詢失敗（{exc}），繼續等候"
        else:
            if time.monotonic() >= deadline:
                break
            record = job_record.search(status.stdout)
            if record:
                alerts = re.search(r"^\tAlerts:[ \t]*(.*)$", record[0], re.MULTILINE)
                reasons = alerts[1].split() if alerts else []
                if "job-completed-with-errors" in reasons:
                    raise RuntimeError(f"CUPS 列印工作 {job_id} 回報錯誤（{', '.join(reasons)}）")
                if "queued-in-device" in reasons:
                    logger.info("CUPS 已將工作 %s 交給印表機佇列", job_id)
                elif "job-completed-with-warnings" in reasons:
                    logger.warning("CUPS 工作 %s 已完成，但有警告", job_id)
                elif "job-completed-successfully" not in reasons:
                    details = ", ".join(reasons) or "CUPS 未提供完成原因"
                    raise RuntimeError(f"CUPS 列印工作 {job_id} 未成功完成（{details}）")
                return
            wait_message = "尚在等待 CUPS 回報工作結束"

        now = time.monotonic()
        if now >= next_log_at:
            logger.info("列印工作 %s：%s", job_id, wait_message)
            next_log_at = now + 30
        time.sleep(max(0, min(2, deadline - time.monotonic())))

    raise PrintConfirmationTimeout(f"等待 CUPS 回報工作 {job_id} 的結果逾時")


def _wait_until_printer_idle(
    printer_uri: str,
    cups_env: dict[str, str],
    deadline: float,
) -> None:
    """透過 IPP 確認印表機在期限內回報待機。"""
    if not printer_uri:
        return

    next_log_at = time.monotonic() + 10
    logger.info("開始查詢印表機的 IPP 狀態。")

    while (remaining := deadline - time.monotonic()) > 0:
        try:
            ipp = subprocess.run(
                ["ipptool", "-t", printer_uri, "get-printer-attributes.test"],
                capture_output=True,
                text=True,
                env=cups_env,
                timeout=min(10, remaining),
                check=False,
            )
            if time.monotonic() >= deadline:
                break
            output = ipp.stdout or ""
            # 確認印表機狀態為 idle（3），且若裝置有回報 queued-job-count 則需為 0
            is_idle = "printer-state (enum) = idle" in output
            job_count_match = re.search(r"queued-job-count \(integer\) = (\d+)", output)
            no_queued_jobs = (job_count_match is None) or (int(job_count_match.group(1)) == 0)

            if is_idle and no_queued_jobs:
                time.sleep(max(0, min(2, deadline - time.monotonic())))
                logger.info("印表機已回報待機（idle）狀態。")
                return

            if "printer-state (enum) = stopped" in output:
                logger.warning("偵測到印表機處於 stopped 狀態（可能缺紙、卡紙或蓋子開啟）。")
        except subprocess.TimeoutExpired:
            logger.debug("ipptool 查詢印表機屬性逾時，稍後重試")
        except FileNotFoundError:
            logger.warning("系統找不到 ipptool 指令，改以最多 15 秒的緩衝時間代替")
            remaining = deadline - time.monotonic()
            time.sleep(max(0, min(15, remaining)))
            if remaining >= 15:
                return
            break

        now = time.monotonic()
        if now >= next_log_at:
            logger.info("印表機仍在處理或出紙中，繼續等待回到 idle...")
            next_log_at = now + 10
        time.sleep(max(0, min(2, deadline - time.monotonic())))

    raise PrintConfirmationTimeout("等待印表機回報待機（idle）狀態逾時")


def print_via_lp(pdf_path: str) -> None:
    subprocess.run(["service", "cups", "start"], check=False)

    if PRINTER_URI and PRINTER_NAME:
        subprocess.run(
            ["lpadmin", "-p", PRINTER_NAME, "-E", "-v", PRINTER_URI, "-m", "everywhere"],
            check=True,
        )

    subprocess.run(["cupsenable", PRINTER_NAME], check=False)
    # The CUPS command output below is parsed by its English field labels.
    cups_env = dict(os.environ, LC_ALL="C", LC_MESSAGES="C")
    submission = subprocess.run(
        [
            "lp", "-d", PRINTER_NAME,
            "-o", "media=A4",
            "-o", "fit-to-page",
            "-o", "sides=one-sided",
            pdf_path,
        ],
        check=True,
        stdout=subprocess.PIPE,
        text=True,
        env=cups_env,
    )
    deadline = time.monotonic() + (PRINT_WAIT_SECONDS or 120)
    job = re.search(r"^request id is (\S+-[0-9]+)\s", submission.stdout, re.MULTILINE)
    if job is None:
        raise RuntimeError(f"無法從 lp 回應取得 CUPS 工作編號：{submission.stdout.strip()}")
    job_id = job[1]
    logger.info("已將列印工作 %s 送入 CUPS", job_id)

    _wait_for_print_job(job_id, cups_env, deadline)
    _wait_until_printer_idle(PRINTER_URI, cups_env, deadline)


def print_via_email(pdf_path: str) -> None:
    if not (SMTP_USER and SMTP_PASS and PRINTER_EMAIL):
        raise ValueError("使用 email 列印模式時，必須設定 SMTP_USER、SMTP_PASS 與 PRINTER_EMAIL（或 MAIL_TO）。")

    today_str = datetime.datetime.now(_get_timezone(TIMEZONE_NAME)).date().isoformat()
    msg = EmailMessage()
    msg["Subject"] = f"Daily Newspaper {today_str}"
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
    if PRINT_MODE not in {"lp", "email", "none"}:
        raise ValueError(
            f"無效的 PRINT_MODE：{PRINT_MODE!r}。請設定為 lp、email 或 none。"
        )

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
        try:
            print_via_lp(pdf_path)
        except PrintConfirmationTimeout as exc:
            logger.error("列印工作已送入 CUPS，列印結果未確認。%s。PDF 已保留於 %s", exc, pdf_path)
            raise SystemExit(1) from None
        logger.info("完成產出與送印：%s", pdf_path)


if __name__ == "__main__":
    main()
