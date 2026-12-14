# 📰 每日個人訂製晨報自動排版與列印系統 (Daily Personal Morning Newspaper)

這是一套基於 **Python + Jinja2 + Playwright (Chromium) + Docker** 打造的個人化 A4 報紙版面晨報生成系統。每日清晨自動彙整 RSS 新聞、Open-Meteo 逐 3 小時天氣預報、多組 iCal 行事曆（今日／明日／後日行程）與每日語錄，排版為高質感雙欄報紙風格 PDF，並支援透過 CUPS 網路印表機自動列印或寄送 Email。

---

## ✨ 功能特色

- **A4 單頁報紙版面**：使用 HTML/CSS 精準控制 A4 單頁比例與繁體中文／彩色 Emoji 字型渲染，不跨頁、不跑版。
- **多分類新聞自動彙整**：支援國內、科技、財經、生活、國際、娛樂等 6 大分類 RSS 抓取與摘要整理。
- **逐 3 小時天氣預報**：串接 Open-Meteo 氣象資料，呈現未來 24 小時（每 3 小時一格，共 8 時段）之天氣狀況、氣溫與降雨機率。
- **三日行事曆同步**：支援多組 `.ics`（iCal / Google Calendar / Apple Calendar）連結，自動展開週期性活動並區分「今日、明日、後日」行程。
- **彈性輸出與智慧列印偵測**：支援僅產出 PDF 存檔、透過 CUPS + IPP 自動送印至區域網路印表機（具備佇列與硬體 `idle` 雙重完成確認，印完即刻關閉容器），或以 Email 附件寄出。

---

## 📁 專案目錄結構

```text
daily-paper/
├── app.py               # 主程式：抓取 RSS、天氣、行事曆並渲染 PDF 與處理列印
├── template.html        # A4 報紙版面 HTML/CSS 樣板
├── requirements.txt     # Python 相依套件清單
├── Dockerfile           # Docker 映像檔建置檔（含 Python、Playwright、中文字型與 Emoji 字型）
├── .dockerignore        # Docker 建置忽略清單（排除 .git、output 與暫存檔）
├── output/              # 產出的 PDF 檔案存放目錄（掛載至遠端主機）
└── README.md            # 專案說明與安裝指引
```

---

## 🛠️ 環境需求

- **作業系統**：Linux / macOS / Synology NAS (DSM 7.2+ 搭配 Container Manager)
- **容器環境**：Docker 20.10+
- **網路印表機（選用）**：支援 IPP / AirPrint 之區域網路印表機（本專案預設適配 Canon PIXMA 系列）

---

## 🚀 安裝與建置步驟

### 1. 取得專案程式碼

```bash
git clone https://github.com/pp8323127/daily-paper.git
cd daily-paper
mkdir -p output
```

### 2. 建置 Docker 映像檔

`Dockerfile` 已內建繁體中文字型（`fonts-noto-cjk`）、彩色 Emoji 字型（`fonts-noto-color-emoji`）、`fontconfig`、`cups`（含 `ipptool`）與 Playwright Chromium 執行環境。

請在專案根目錄執行以下指令建置映像檔（建議首次建置或更新字型設定時加上 `--no-cache`）：

```bash
docker build --no-cache -t daily-paper:latest .
```

> **Synology NAS 使用者注意**：若透過 SSH 連線至 NAS 執行，請在指令前加上 `sudo`（例如 `sudo docker build --no-cache -t daily-paper:latest .`）。

---

## ⚙️ 環境變數與參數設定

執行容器時可透過 `-e` 傳入以下環境變數進行客製化設定：

| 參數名稱 | 必填 | 預設值 | 說明 |
| :--- | :---: | :--- | :--- |
| `TZ` | 是 | `Asia/Taipei` | 容器時區設定，影響新聞日期、天氣時段與三日行事曆計算 |
| `PRINT_MODE` | 否 | `lp` | 輸出模式：`lp`（透過 CUPS 送印）、`email`（寄送電子郵件）、`none`（僅存檔 PDF） |
| `PRINTER_URI` | 選填 | - | 網路印表機 IPP 位址（當 `PRINT_MODE=lp` 時使用，例：`ipp://192.168.1.100/ipp/print`） |
| `PRINTER_NAME` | 選填 | `HomePrinter` | CUPS 註冊之印表機名稱 |
| `PRINT_WAIT_SECONDS` | 選填 | `120` | 列印最大安全逾時上限（秒）。系統會動態偵測印表機狀態，印完即立刻退出容器；僅在卡紙、缺紙等異常時達此上限才會強制結束 |
| `ICAL_URLS` | 選填 | - | 行事曆 `.ics` 訂閱網址，多組網址請以半形逗號 `,` 分隔（格式：`標籤\|網址`） |
| `WEATHER_LAT` | 選填 | `23.9690` | 天氣預報緯度（預設為花蓮縣吉安鄉） |
| `WEATHER_LON` | 選填 | `121.5680` | 天氣預報經度（預設為花蓮縣吉安鄉） |
| `WEATHER_LOCATION` | 選填 | `花蓮縣吉安鄉` | 報紙右上角天氣區塊顯示之地名 |
| `SMTP_SERVER` | 選填 | `smtp.gmail.com` | SMTP 伺服器位址（當 `PRINT_MODE=email` 時使用） |
| `SMTP_PORT` | 選填 | `587` | SMTP 連線埠號（支援 `587` STARTTLS 與 `465` SSL） |
| `SMTP_USER` | 選填 | - | 發信人 Email 帳號 |
| `SMTP_PASS` | 選填 | - | 發信人 Email 應用程式密碼 |
| `PRINTER_EMAIL` / `MAIL_TO` | 選填 | - | 收件人 Email 位址（設定任一即可） |

---

## 📅 取得 Google 日曆 `.ics` 訂閱網址步驟

若要將 Google 日曆的行程同步顯示於晨報右側，請依照以下步驟取得專屬 `.ics` 連結（建議使用電腦版網頁操作）：

1. 開啟電腦瀏覽器並前往 [Google 日曆](https://calendar.google.com/)。
2. 在左側「我的日曆」或「其他日曆」清單中，將滑鼠移至要匯出的日曆名稱上，點擊右側的 **`⋮`（選項）** ＞ **設定和共用**。
3. 向下捲動至 **「整合日曆」** 區塊，找到以下任一網址並點擊複製：
   - **iCal 格式的私人網址（推薦）**：適合個人或未公開的私人日曆，無需將日曆設為公開即可讀取行程。
   - **iCal 格式的公開網址**：僅在該日曆已勾選「設為公開」時有效。
4. 取得的網址格式如下（結尾必為 `basic.ics`）：
   ```text
   https://calendar.google.com/calendar/ical/你的日曆ID/private-xxxxxxxxxx/basic.ics
   ```
5. 將複製的網址填入 `ICAL_URLS` 環境變數中，前方可加上 `標籤|` 作為報紙上的分類標記，多組日曆請以半形逗號 `,` 串接：
   ```text
   工作|https://calendar.google.com/calendar/ical/.../basic.ics,生活|https://calendar.google.com/calendar/ical/.../basic.ics
   ```

> **安全性提醒**：**「iCal 格式的私人網址」** 包含存取權杖，任何人取得該網址都能檢視你的行程，請妥善保存並避免直接公開上傳至公開的 Git 儲存庫。若不慎外洩，可回到 Google 日曆「整合日曆」頁面點擊 **重設** 讓舊網址失效。

---

## ▶️ 執行方式

### 模式 A：測試模式（僅產出 PDF 至本機資料夾）

適合初次部署或調整版面時測試，不會觸發實體列印：

```bash
docker run --rm \
  -e TZ="Asia/Taipei" \
  -e PRINT_MODE="none" \
  -v $(pwd)/app.py:/app/app.py \
  -v $(pwd)/template.html:/app/template.html \
  -v $(pwd)/output:/app/output \
  daily-paper:latest
```

執行完成後，即可在 `./output/today_news.pdf` 檢視產出結果。

### 模式 B：自動列印模式（透過 CUPS 網路列印）

若要讓容器產出 PDF 後直接送往區域網路印表機列印（無需額外指定 `PRINT_WAIT_SECONDS`）：

```bash
docker run --rm \
  -e TZ="Asia/Taipei" \
  -e PRINT_MODE="lp" \
  -e PRINTER_URI="ipp://你的印表機IP/ipp/print" \
  -e PRINTER_NAME="HomePrinter" \
  -e ICAL_URLS="工作|你的ICS連結1,生活|你的ICS連結2" \
  -v $(pwd)/output:/app/output \
  daily-paper:latest
```

**自動列印完成偵測機制**：
1. **CUPS 佇列確認**：送印後每 2 秒查詢 `lpstat` 工作狀態，確認資料已完整推送給印表機且無錯誤回報。
2. **印表機硬體確認**：接著透過 `ipptool` 輪詢印表機屬性，確認印表機緩衝區已完全出紙並從 `processing` 回到 `idle`（待機）狀態後，程式才退出並由 `docker run --rm` 清理容器（若達 `PRINT_WAIT_SECONDS` 上限亦會安全結束）。

---

## 🕒 Synology NAS 每日自動排程設定

若部署於 Synology NAS，可透過 **任務排程表** 實現每日清晨自動列印晨報：

1. 登入 Synology DSM，前往 **控制台** ＞ **任務排程表**。
2. 點選 **新增** ＞ **排程任務** ＞ **使用者定義的腳本**。
3. **一般設定**：
   - 任務名稱：`每日自動列印晨報`
   - 使用者帳號：`root`
4. **排程**：
   - 設定為 **每日執行**，時間設為起床前（例如 `06:30`）。
5. **任務設定** ＞ **執行命令**，貼上以下腳本（請依實際路徑修改）：

```bash
docker run --rm \
  -e TZ="Asia/Taipei" \
  -e PRINT_MODE="lp" \
  -e PRINTER_URI="ipp://你的印表機IP/ipp/print" \
  -e PRINTER_NAME="HomePrinter" \
  -e ICAL_URLS="工作|你的ICS連結1,生活|你的ICS連結2" \
  -v /volume1/docker/daily-morning-paper/app.py:/app/app.py \
  -v /volume1/docker/daily-morning-paper/template.html:/app/template.html \
  -v /volume1/docker/daily-morning-paper/output:/app/output \
  daily-paper:latest
```

---

## ❓ 常見問題排除 (FAQ)

### 1. 產出的 PDF 右欄位 Emoji 無法顯示或變成空白？
- 請確認 `Dockerfile` 中已同時安裝 `fonts-noto-color-emoji` 與 `fontconfig`，並在建置時執行 `fc-cache -fv`。
- 建議重新建置映像檔時加上 `--no-cache` 參數，避免使用到舊版快取層。

### 2. 行事曆或天氣時段與台灣時間差 8 小時？
- 請確認執行 `docker run` 時有正確帶入 `-e TZ="Asia/Taipei"` 環境變數。

### 3. 無法連線至網路印表機列印，或容器等滿 120 秒才退出？
- 確認 NAS 與印表機位於同一個區域網路（建議於路由器 DHCP 為印表機綁定固定 IP）。
- 確認印表機後台已開啟 **IPP (Internet Printing Protocol)** 服務。
- 若容器日誌提示印表機處於 `stopped` 狀態，請檢查印表機是否缺紙、卡紙或墨水蓋未關閉；排除後即可恢復自動偵測 `idle` 退出。

---

## 📄 License

MIT License