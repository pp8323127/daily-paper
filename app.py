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
from email.message import EmailMessage
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import feedparser
import icalendar
import recurring_ical_events
import requests
from jinja2 import Template
from playwright.sync_api import sync_playwright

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


def _get_timezone(tz_name: str = TIMEZONE_NAME) -> datetime.tzinfo:
    """安全取得時區物件；若無效則退回系統本地時區"""
    try:
        return ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        logger.warning("無效的時區設定 %r，退回系統本地時區", tz_name)
        local_tz = datetime.datetime.now().astimezone().tzinfo
        return local_tz or datetime.timezone.utc


ICAL_SOURCES: list[tuple[str, str]] = []
raw_urls = [u.strip() for u in os.getenv("ICAL_URLS", "").split(",") if u.strip()]
for idx, item in enumerate(raw_urls, start=1):
    if "|" in item:
        label, url = item.split("|", 1)
        ICAL_SOURCES.append((label.strip() or f"行事曆{idx}", url.strip()))
    else:
        ICAL_SOURCES.append((f"行事曆{idx}", item))

# 花蓮縣吉安鄉座標與 24 小時天氣設定（免 API Key 即可使用 Open-Meteo）
WEATHER_LOCATION = os.getenv("WEATHER_LOCATION", "花蓮縣吉安鄉").strip() or "花蓮縣吉安鄉"
WEATHER_LAT = float(os.getenv("WEATHER_LAT", "23.9690"))
WEATHER_LON = float(os.getenv("WEATHER_LON", "121.5680"))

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

# RSS 新聞來源（第 1 則為頭條，其餘為次要新聞）
RSS_FEEDS = [
    ("國內焦點", "https://feeds.feedburner.com/rsscna/politics"),
    ("科技趨勢", "https://feeds.feedburner.com/rsscna/technology"),
    ("財經動態", "https://feeds.feedburner.com/rsscna/finance"),
    ("生活氣象", "https://feeds.feedburner.com/rsscna/lifehealth"),
    ("國際快訊", "https://feeds.feedburner.com/rsscna/intworld"),
    ("娛樂消息", "https://feeds.feedburner.com/rsscna/stars"),
]

# 列印模式："lp"（透過 CUPS 網路印表機）、"email"（寄送至印表機 Email）或 "none"（僅產出 PDF，不列印）
PRINT_MODE = os.getenv("PRINT_MODE", "lp").strip().lower()

# PRINT_MODE = "lp" 設定
PRINTER_NAME = os.getenv("PRINTER_NAME", "HomePrinter").strip() or "HomePrinter"
PRINTER_URI = os.getenv("PRINTER_URI", "").strip()
PRINT_WAIT_SECONDS = max(0, int(os.getenv("PRINT_WAIT_SECONDS", "120")))

# 新聞顯示數量與摘要長度設定
NEWS_PER_FEED = max(1, int(os.getenv("NEWS_PER_FEED", "2")))
NEWS_SUMMARY_MAX_LEN = max(40, int(os.getenv("NEWS_SUMMARY_MAX_LEN", "240")))
SUB_NEWS_LIMIT = max(1, int(os.getenv("SUB_NEWS_LIMIT", "10")))

# PRINT_MODE = "email" 設定
SMTP_SERVER = os.getenv("SMTP_SERVER", "smtp.gmail.com").strip()
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USER = os.getenv("SMTP_USER", "").strip()
SMTP_PASS = os.getenv("SMTP_PASS", "").strip()
PRINTER_EMAIL = (os.getenv("PRINTER_EMAIL") or os.getenv("MAIL_TO") or "").strip()

TEMPLATE_PATH = Path(os.getenv("TEMPLATE_PATH", str(BASE_DIR / "template.html")))
OUTPUT_DIR = Path(os.getenv("OUTPUT_DIR", str(BASE_DIR / "output")))
# ==========================================

WMO_CODE_MAP = {
    0: "晴朗",
    1: "晴時多雲",
    2: "多雲",
    3: "陰天",
    45: "霧",
    48: "霧淞",
    51: "微雨",
    53: "小雨",
    55: "毛雨",
    56: "凍毛雨",
    57: "強凍毛雨",
    61: "小雨",
    63: "中雨",
    65: "大雨",
    66: "凍雨",
    67: "強凍雨",
    71: "小雪",
    73: "中雪",
    75: "大雪",
    77: "冰粒",
    80: "陣雨",
    81: "中陣雨",
    82: "強陣雨",
    85: "陣雪",
    86: "強陣雪",
    95: "雷雨",
    96: "雷雨冰雹",
    99: "強雷雨雹",
}


def _wmo_icon(code: int) -> str:
    """依據 WMO 天氣代碼回傳對應的天氣符號"""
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
    """將風向角度轉為中文方位"""
    dirs = ["北風", "東北風", "東風", "東南風", "南風", "西南風", "西風", "西北風"]
    idx = int((deg + 22.5) // 45) % 8
    return dirs[idx]


def _http_get(
    url: str,
    *,
    params: dict | None = None,
    timeout: int = HTTP_TIMEOUT,
    retries: int = HTTP_RETRIES,
) -> requests.Response:
    """發送帶逾時、重試與 User-Agent 的 HTTP GET 請求"""
    headers = {"User-Agent": "DailyMorningPaper/1.2"}
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        try:
            resp = requests.get(url, params=params, headers=headers, timeout=timeout)
            resp.raise_for_status()
            return resp
        except Exception as exc:
            last_exc = exc
            if attempt < retries:
                time.sleep(0.5 * (2 ** attempt))
    assert last_exc is not None
    raise last_exc


def _truncate_text(text: str, max_len: int) -> str:
    """依最大字數截斷文字並加上省略號"""
    if len(text) <= max_len:
        return text
    return text[:max_len].rstrip() + "..."


def clean_html(text: str) -> str:
    """移除 HTML 標籤、還原跳脫字元並正規化空白"""
    unescaped = html.unescape(text or "")
    stripped = re.sub(r"<[^>]+>", "", unescaped)
    return " ".join(stripped.split())


def pick_daily_quote(
    quotes: list[dict] = DAILY_QUOTES,
    state_dir: str | Path = OUTPUT_DIR,
    persist_history: bool = True,
) -> dict:
    """挑選每日一句；若啟用持久化紀錄，則在整輪語錄用完前不重複"""
    if not quotes:
        return {"text": "今天也穩穩往前走。", "author": "日常提醒"}

    rng = random.SystemRandom()
    if not persist_history:
        return rng.choice(quotes)

    total = len(quotes)
    state_path = Path(state_dir) / "quote_history.json"
    used_indices: list[int] = []

    try:
        Path(state_dir).mkdir(parents=True, exist_ok=True)
        if state_path.exists():
            raw = json.loads(state_path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                used_indices = [i for i in raw if isinstance(i, int) and 0 <= i < total]
    except Exception as exc:
        logger.debug("讀取語錄歷史紀錄失敗，改以空白紀錄重新開始：%s", exc)
        used_indices = []

    used_set = set(used_indices)
    available = [i for i in range(total) if i not in used_set]
    if not available:
        used_indices = []
        available = list(range(total))

    picked_idx = rng.choice(available)
    used_indices.append(picked_idx)

    try:
        tmp_path = state_path.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(used_indices, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp_path.replace(state_path)
    except Exception as exc:
        logger.warning("寫入語錄歷史紀錄失敗（不影響本次產出）：%s", exc)

    return quotes[picked_idx]


def generate_weather_tip(
    win_times: list[str],
    win_temps: list[float],
    win_apparent: list[float],
    win_rains: list[int],
    win_precips: list[float],
    win_codes: list[int],
    win_vis: list[float],
    win_gusts: list[float],
    win_dirs: list[float],
    win_hum: list[float],
    win_uv: list[float],
) -> str:
    """根據未來 24 小時逐時數據，生成約 90-140 字的豐富白話氣象叮嚀"""
    paragraphs: list[str] = []

    # 1. 濃霧與低能見度時段分析
    fog_hours = [
        win_times[i][-5:]
        for i in range(len(win_times))
        if (i < len(win_codes) and win_codes[i] in (45, 48))
        or (i < len(win_vis) and win_vis[i] < 1000)
    ]
    if fog_hours:
        min_vis_m = round(min(win_vis)) if win_vis else 500
        start_fog, end_fog = fog_hours[0], fog_hours[-1]
        if start_fog == end_fog:
            paragraphs.append(
                f"{start_fog} 前後局部易有霧氣（能見度約 {min_vis_m} 公尺），早起外出或騎車請減速留意視線。"
            )
        else:
            paragraphs.append(
                f"{start_fog} 至 {end_fog} 期間易有濃霧籠罩，能見度最低僅約 {min_vis_m} 公尺，清晨通勤或騎車務必放慢車速、開啟車燈。"
            )

    # 2. 降雨時段、累積雨量與雨具建議
    rainy_hours = [
        win_times[i][-5:]
        for i in range(len(win_times))
        if i < len(win_rains) and win_rains[i] >= 35
    ]
    max_rain = max(win_rains) if win_rains else 0
    total_precip = round(sum(win_precips), 1) if win_precips else 0.0
    if rainy_hours:
        r_start, r_end = rainy_hours[0], rainy_hours[-1]
        time_span = f"{r_start} 前後" if r_start == r_end else f"{r_start} 至 {r_end}"
        rain_detail = f"（最高 {max_rain}%，累積約 {total_precip} mm）" if total_precip > 0 else f"（最高 {max_rain}%）"
        paragraphs.append(
            f"降雨機率集中於 {time_span}{rain_detail}，出門請隨身攜帶折疊傘或防雨外套。"
        )
    elif max_rain >= 20:
        paragraphs.append(f"局部時段雲量增多、偶有零星飄雨機會（機率 {max_rain}%），遠行可備把輕便雨傘。")
    else:
        paragraphs.append("未來 24 小時整體降雨機率低、天氣乾爽，相當適合安排戶外活動或採買行程。")

    # 3. 氣溫起伏、體感溫度與穿衣建議
    if win_temps:
        min_t = round(min(win_temps))
        max_t = round(max(win_temps))
        diff_t = max_t - min_t
        max_app = round(max(win_apparent)) if win_apparent else max_t
        min_app = round(min(win_apparent)) if win_apparent else min_t

        if diff_t >= 7:
            app_note = f"（中午體感上看 {max_app}°）" if max_app - max_t >= 2 else ""
            paragraphs.append(
                f"今日氣溫起伏明顯，低溫 {min_t}°、白天回升至 {max_t}°{app_note}，日夜溫差達 {diff_t}°，建議採洋蔥式穿法方便隨時增減衣物。"
            )
        elif max_app >= 31:
            paragraphs.append(
                f"白天氣溫可達 {max_t}°、中午體感悶熱達 {max_app}°，戶外活動請多補充水分並留意防曬。"
            )
        elif min_t <= 16:
            paragraphs.append(
                f"全天氣溫偏涼（{min_t}° ~ {max_t}°，體感最低 {min_app}°），早晚寒意較重，外出請穿好保暖防風外套。"
            )
        else:
            paragraphs.append(
                f"氣溫介於 {min_t}° 至 {max_t}° 之間，整體體感舒適宜人，穿著薄長袖搭配輕便外搭即可。"
            )

    # 4. 風勢、紫外線與濕度補充提醒
    max_gust = round(max(win_gusts)) if win_gusts else 0
    max_uv = max(win_uv) if win_uv else 0
    avg_hum = round(sum(win_hum) / len(win_hum)) if win_hum else 0

    if max_gust >= 30:
        dom_dir = _deg_to_dir(win_dirs[len(win_dirs) // 2]) if win_dirs else "陣風"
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
    """抓取指定地點未來 24 小時天氣概況（溫度區間、體感溫度、降雨機率、濕度、8 個逐 3 小時時段與豐富氣象叮嚀）"""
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
        temps = hourly.get("temperature_2m", [])
        apparent_temps = hourly.get("apparent_temperature", [])
        humidities = hourly.get("relative_humidity_2m", [])
        rain_probs = hourly.get("precipitation_probability", [])
        precips = hourly.get("precipitation", [])
        codes = hourly.get("weather_code", [])
        visibilities = hourly.get("visibility", [])
        wind_gusts = hourly.get("wind_gusts_10m", [])
        wind_dirs = hourly.get("wind_direction_10m", [])
        uvs = hourly.get("uv_index", [])

        if not times or not temps:
            return fallback

        local_tz = _get_timezone(tz_name)
        now_naive = datetime.datetime.now(local_tz).replace(tzinfo=None)
        start_idx = max(0, len(times) - 24)
        for idx, t_str in enumerate(times):
            try:
                if datetime.datetime.fromisoformat(t_str) >= now_naive:
                    start_idx = idx
                    break
            except ValueError:
                continue

        end_idx = min(len(times), start_idx + 24)
        window_indices = list(range(start_idx, end_idx)) or list(range(min(len(times), 24)))

        win_times = [times[i] for i in window_indices]
        win_temps = [temps[i] for i in window_indices if i < len(temps) and temps[i] is not None]
        win_apparent = [apparent_temps[i] for i in window_indices if i < len(apparent_temps) and apparent_temps[i] is not None]
        win_rains = [rain_probs[i] for i in window_indices if i < len(rain_probs) and rain_probs[i] is not None]
        win_precips = [precips[i] for i in window_indices if i < len(precips) and precips[i] is not None]
        win_codes = [int(codes[i]) for i in window_indices if i < len(codes) and codes[i] is not None]
        win_vis = [visibilities[i] for i in window_indices if i < len(visibilities) and visibilities[i] is not None]
        win_gusts = [wind_gusts[i] for i in window_indices if i < len(wind_gusts) and wind_gusts[i] is not None]
        win_dirs = [wind_dirs[i] for i in window_indices if i < len(wind_dirs) and wind_dirs[i] is not None]
        win_hum = [humidities[i] for i in window_indices if i < len(humidities) and humidities[i] is not None]
        win_uv = [uvs[i] for i in window_indices if i < len(uvs) and uvs[i] is not None]

        temp_range = f"{round(min(win_temps))}° ~ {round(max(win_temps))}°" if win_temps else "--° ~ --°"
        max_rain = int(max(win_rains)) if win_rains else "--"
        avg_hum = round(sum(win_hum) / len(win_hum)) if win_hum else "--"

        slots = []
        for offset in (0, 3, 6, 9, 12, 15, 18, 21):
            idx = start_idx + offset
            if idx >= len(times):
                break
            try:
                slot_time = datetime.datetime.fromisoformat(times[idx]).strftime("%H:%M")
            except ValueError:
                slot_time = str(times[idx])[-5:]

            code_val = int(codes[idx]) if idx < len(codes) and codes[idx] is not None else -1
            t_val = temps[idx] if idx < len(temps) and temps[idx] is not None else None
            app_val = apparent_temps[idx] if idx < len(apparent_temps) and apparent_temps[idx] is not None else t_val
            r_val = rain_probs[idx] if idx < len(rain_probs) and rain_probs[idx] is not None else 0

            slots.append({
                "time": slot_time,
                "condition": WMO_CODE_MAP.get(code_val, "多雲"),
                "temp": f"{round(t_val)}°" if t_val is not None else "--°",
                "apparent_temp": f"{round(app_val)}°" if app_val is not None else "--°",
                "rain_prob": int(r_val),
            })

        tip_text = generate_weather_tip(
            win_times=win_times,
            win_temps=win_temps,
            win_apparent=win_apparent,
            win_rains=win_rains,
            win_precips=win_precips,
            win_codes=win_codes,
            win_vis=win_vis,
            win_gusts=win_gusts,
            win_dirs=win_dirs,
            win_hum=win_hum,
            win_uv=win_uv,
        )

        first_code = int(codes[start_idx]) if start_idx < len(codes) and codes[start_idx] is not None else -1
        return {
            "location": location,
            "icon": _wmo_icon(first_code),
            "source": "Open-Meteo",
            "temp_range": temp_range,
            "max_rain_prob": max_rain,
            "humidity": avg_hum,
            "slots": slots,
            "tip": tip_text,
            "note": "",
        }
    except Exception as exc:
        logger.warning("抓取 24H 天氣失敗：%s", exc)
        return {
            **fallback,
            "note": f"天氣讀取失敗：{clean_html(str(exc))[:36]}",
        }


def _expand_event_days(
    ev,
    source_name: str,
    target_days: list[datetime.date],
    local_tz: datetime.tzinfo,
) -> list[tuple[datetime.date, dict]]:
    """將單一 iCal 事件展開到目標日期（支援時區轉換與跨日/全天事件）"""
    dtstart_prop = ev.get("DTSTART")
    if not dtstart_prop:
        return []

    dtstart = dtstart_prop.dt
    dtend_prop = ev.get("DTEND")
    dtend = dtend_prop.dt if dtend_prop else None
    summary = clean_html(str(ev.get("SUMMARY") or "")) or "未命名行程"
    location = clean_html(str(ev.get("LOCATION") or ""))

    is_timed = isinstance(dtstart, datetime.datetime)
    dtend_local: datetime.datetime | None = None

    if is_timed:
        dt_local = dtstart.astimezone(local_tz) if dtstart.tzinfo is not None else dtstart.replace(tzinfo=local_tz)
        start_date = dt_local.date()
        start_time = dt_local.strftime("%H:%M")

        if isinstance(dtend, datetime.datetime):
            dtend_local = dtend.astimezone(local_tz) if dtend.tzinfo is not None else dtend.replace(tzinfo=local_tz)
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

    results: list[tuple[datetime.date, dict]] = []
    for day in target_days:
        if not (start_date <= day <= end_date):
            continue
        sort_key = "00:00"

        if not is_timed:
            time_str = "全天"
        elif day == start_date:
            time_str = start_time
            sort_key = start_time
        elif dtend_local is not None and day == dtend_local.date():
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
    """抓取並解析單一 iCal 訂閱來源"""
    try:
        resp = _http_get(url)
        cal = icalendar.Calendar.from_ical(resp.content)
        events = recurring_ical_events.of(cal).between(start_dt, end_dt)
        items: list[tuple[datetime.date, dict]] = []
        for ev in events:
            items.extend(_expand_event_days(ev, source_name, target_days, local_tz))
        return items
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
    """並行抓取多組 iCal 網址的『今天』、『明天』與『後日』行事曆事件，分別依時間排序"""
    local_tz = _get_timezone(tz_name)
    today = datetime.datetime.now(local_tz).date()
    tomorrow = today + datetime.timedelta(days=1)
    day3 = today + datetime.timedelta(days=2)
    target_days = [today, tomorrow, day3]

    start_dt = datetime.datetime.combine(today, datetime.time.min, tzinfo=local_tz)
    end_dt = datetime.datetime.combine(day3, datetime.time.max, tzinfo=local_tz)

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
        "today": buckets[today],
        "tomorrow": buckets[tomorrow],
        "day3": buckets[day3],
    }


def _extract_entry_summary(entry: dict) -> str:
    """從 RSS entry 擷取最合適的摘要文字"""
    for key in ("summary", "description"):
        val = entry.get(key)
        if isinstance(val, str) and val.strip():
            return clean_html(val)
    content = entry.get("content")
    if isinstance(content, list) and content:
        first_val = content[0].get("value") if isinstance(content[0], dict) else ""
        if first_val:
            return clean_html(str(first_val))
    return ""


def _fetch_single_feed(category: str, url: str) -> tuple[str, list, Exception | None]:
    """抓取並解析單一 RSS 來源"""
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
    """並行抓取各分類 RSS 前 N 則不重複新聞並限制摘要字數"""
    safe_per_feed = max(1, per_feed)
    safe_max_len = max(40, max_len)
    short_len = max(25, safe_max_len // 2)

    if not feeds:
        return []

    with ThreadPoolExecutor(max_workers=min(6, len(feeds))) as executor:
        feed_results = list(executor.map(lambda pair: _fetch_single_feed(pair[0], pair[1]), feeds))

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
    """填入 Jinja2 模板並轉出單頁 A4 PDF"""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    tpl_text = Path(template_path).read_text(encoding="utf-8")
    tpl = Template(tpl_text, autoescape=True)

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

    today_date = now.date()
    tomorrow_date = today_date + datetime.timedelta(days=1)
    day3_date = today_date + datetime.timedelta(days=2)

    today_label = f"{today_date.month}/{today_date.day}({cn_weekdays[today_date.weekday()]})今日行事曆"
    tomorrow_label = f"{tomorrow_date.month}/{tomorrow_date.day}({cn_weekdays[tomorrow_date.weekday()]})明日行事曆"
    day3_label = f"{day3_date.month}/{day3_date.day}({cn_weekdays[day3_date.weekday()]})後日行事曆"

    today_calendar = calendar_data.get("today", [])
    tomorrow_calendar = calendar_data.get("tomorrow", [])
    day3_calendar = calendar_data.get("day3", [])

    html_content = tpl.render(
        date_str=date_str,
        headline=headline,
        sub_news=sub_news,
        weather=weather_data or {},
        daily_quote=daily_quote or {},
        today_label=today_label,
        tomorrow_label=tomorrow_label,
        day3_label=day3_label,
        today_calendar=today_calendar,
        tomorrow_calendar=tomorrow_calendar,
        day3_calendar=day3_calendar,
        calendar_list=today_calendar + tomorrow_calendar + day3_calendar,
    )

    html_path = out_dir / "today_news.html"
    pdf_path = out_dir / "today_news.pdf"
    html_path.write_text(html_content, encoding="utf-8")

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
    """啟動 CUPS 並將 A4 PDF 送往 Wi-Fi 網路印表機"""
    subprocess.run(["service", "cups", "start"], check=False)

    if PRINTER_URI and PRINTER_NAME:
        subprocess.run(
            ["lpadmin", "-p", PRINTER_NAME, "-E", "-v", PRINTER_URI, "-m", "everywhere"],
            check=True,
        )

    subprocess.run(["cupsenable", PRINTER_NAME], check=False)

    cmd = [
        "lp",
        "-d",
        PRINTER_NAME,
        "-o",
        "media=A4",
        "-o",
        "fit-to-page",
        "-o",
        "sides=one-sided",
        pdf_path,
    ]
    subprocess.run(cmd, check=True)

    if PRINT_WAIT_SECONDS > 0:
        time.sleep(PRINT_WAIT_SECONDS)

    status = subprocess.run(
        ["lpstat", "-t"],
        capture_output=True,
        text=True,
        check=False,
    )
    if status.stdout:
        print(status.stdout)


def print_via_email(pdf_path: str) -> None:
    """將 A4 PDF 寄送至印表機專屬 Email 信箱進行列印"""
    if not (SMTP_USER and SMTP_PASS and PRINTER_EMAIL):
        raise ValueError("使用 email 列印模式時，必須設定 SMTP_USER、SMTP_PASS 與 PRINTER_EMAIL（或 MAIL_TO）。")

    msg = EmailMessage()
    msg["Subject"] = f"Daily Newspaper {datetime.date.today().isoformat()}"
    msg["From"] = SMTP_USER
    msg["To"] = PRINTER_EMAIL
    msg.set_content("Automated daily A4 newspaper PDF.")

    with open(pdf_path, "rb") as f:
        msg.add_attachment(
            f.read(),
            maintype="application",
            subtype="pdf",
            filename="today_news.pdf",
        )

    if SMTP_PORT == 465:
        with smtplib.SMTP_SSL(SMTP_SERVER, SMTP_PORT, timeout=30) as server:
            server.login(SMTP_USER, SMTP_PASS)
            server.send_message(msg)
    else:
        with smtplib.SMTP(SMTP_SERVER, SMTP_PORT, timeout=30) as server:
            server.starttls()
            server.login(SMTP_USER, SMTP_PASS)
            server.send_message(msg)


def main() -> None:
    """並行取得新聞、行事曆、天氣並渲染產出 PDF 與執行輸出模式"""
    with ThreadPoolExecutor(max_workers=3) as executor:
        news_fut = executor.submit(fetch_news, RSS_FEEDS)
        cal_fut = executor.submit(fetch_multi_calendar, ICAL_SOURCES)
        weather_fut = executor.submit(fetch_24h_weather, WEATHER_LOCATION, WEATHER_LAT, WEATHER_LON)
        news = news_fut.result()
        cal = cal_fut.result()
        weather = weather_fut.result()

    quote = pick_daily_quote(DAILY_QUOTES, OUTPUT_DIR, persist_history=True)
    pdf_path = render_pdf(news, cal, weather, quote)

    now_str = datetime.datetime.now(_get_timezone()).strftime("%Y-%m-%d %H:%M:%S")
    if PRINT_MODE == "none":
        print(f"[{now_str}] 已產出 PDF（略過列印）：{pdf_path}")
    elif PRINT_MODE == "email":
        print_via_email(pdf_path)
        print(f"[{now_str}] 完成產出與 Email 送印：{pdf_path}")
    else:
        print_via_lp(pdf_path)
        print(f"[{now_str}] 完成產出與送印：{pdf_path}")


if __name__ == "__main__":
    main()