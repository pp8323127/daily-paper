# 📰 每日個人訂製晨報自動排版與列印系統 (Daily Personal Morning Newspaper)

這是一套基於 **Python + Jinja2 + Playwright (Chromium) + Docker** 的個人化晨報生成系統。它將 RSS 新聞、Open-Meteo 天氣預報、今日到後天的 iCal 行程與每日語錄排成 A4 雙欄 PDF，可存檔、透過 CUPS 送印，或以 Email 附件寄送。

每次啟動容器會產出一期晨報。若要每天清晨自動執行，請用 Synology 任務排程表或主機的排程工具定時執行 `docker run`。

---

## ✨ 功能特色

- **A4 單頁報紙版面**支援繁體中文與彩色 Emoji。新聞或行程超出版面容量時，部分內容可能裁切。
- **多分類新聞自動彙整**：支援國內、科技、財經、生活、國際、娛樂等 6 大分類 RSS 抓取與摘要整理。
- **逐 3 小時天氣預報**：串接 Open-Meteo 氣象資料，呈現未來 24 小時（每 3 小時一格，共 8 時段）之天氣狀況、氣溫與降雨機率。
- **三日行事曆同步**：支援多組 `.ics`（iCal / Google Calendar / Apple Calendar）連結，自動展開週期性活動並區分「今日、明日、後日」行程。
- **三種輸出模式**可保留本機檔案、透過 CUPS 與 IPP 送印，或寄送 PDF 附件。列印模式會查詢 CUPS 工作結果及印表機回報的狀態。

---

## 📁 專案目錄結構

```text
daily-paper/
├── app.py               # 主程式：抓取 RSS、天氣、行事曆並渲染 PDF 與處理列印
├── template.html        # A4 報紙版面 HTML/CSS 樣板
├── requirements.txt     # Python 相依套件清單
├── Dockerfile           # Docker 映像檔建置檔（含 Python、Playwright、中文字型與 Emoji 字型）
├── .dockerignore        # Docker 建置忽略清單（排除 .git、output 與暫存檔）
├── output/              # 主機上的輸出目錄，存放 PDF、HTML 與語錄歷史
├── LICENSE              # MIT 授權條款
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

`Dockerfile` 會安裝繁體中文字型（`fonts-noto-cjk`）、彩色 Emoji 字型（`fonts-noto-color-emoji`）、`fontconfig`、CUPS 列印工具與 Playwright Chromium，並將主程式和版面樣板一併放進映像檔。

請在專案根目錄建置映像檔。

```bash
docker build -t daily-paper:latest .
```

需要強制重建所有映像層時，可執行 `docker build --no-cache -t daily-paper:latest .`。透過 SSH 在 Synology NAS 上操作時，若帳號需要提權才能執行 Docker，請在指令前加上 `sudo`。

---

## ⚙️ 環境變數與參數設定

執行容器時，可用 `-e` 個別設定環境變數，也可以用 `--env-file` 讀取設定檔。

| 參數名稱 | 必填 | 預設值 | 說明 |
| :--- | :---: | :--- | :--- |
| `TZ` | 選填 | `Asia/Taipei` | 影響晨報日期、天氣時段與三日行事曆計算 |
| `PRINT_MODE` | 選填 | `lp` | `lp` 透過 CUPS 送印，`email` 寄送 PDF 附件，`none` 只保留本機產出的檔案 |
| `PRINTER_URI` | `lp` 模式新建佇列時必填 | — | 網路印表機的 IPP 位址，例如 `ipp://192.168.1.100/ipp/print`。已有 CUPS 佇列時可省略，省略時程式會跳過 IPP 狀態查詢 |
| `PRINTER_NAME` | 選填 | `HomePrinter` | CUPS 註冊之印表機名稱 |
| `PRINT_WAIT_SECONDS` | 選填 | `120` | 送入 CUPS 後，確認列印結果的總等待秒數，由 CUPS 佇列輪詢和 IPP 查詢共用。設為 `0` 時使用預設值 |
| `ICAL_URLS` | 選填 | — | 行事曆 `.ics` 訂閱網址，可加上標籤。多組網址請以半形逗號 `,` 分隔，格式見下方範例 |
| `WEATHER_LAT` | 選填 | `23.9690` | 天氣預報緯度（預設為花蓮縣吉安鄉） |
| `WEATHER_LON` | 選填 | `121.5680` | 天氣預報經度（預設為花蓮縣吉安鄉） |
| `WEATHER_LOCATION` | 選填 | `花蓮縣吉安鄉` | 報紙右上角天氣區塊顯示之地名 |
| `SMTP_SERVER` | 選填 | `smtp.gmail.com` | SMTP 伺服器位址（當 `PRINT_MODE=email` 時使用） |
| `SMTP_PORT` | 選填 | `587` | `465` 使用 SSL 連線，其餘連接埠使用 STARTTLS |
| `SMTP_USER` | `email` 模式必填 | — | SMTP 登入帳號，同時作為寄件地址 |
| `SMTP_PASS` | `email` 模式必填 | — | SMTP 密碼或郵件服務提供的應用程式密碼 |
| `PRINTER_EMAIL` / `MAIL_TO` | `email` 模式擇一必填 | — | 收件人 Email 位址。兩者都有設定時優先取 `PRINTER_EMAIL` |
| `NEWS_PER_FEED` | 選填 | `2` | 每個 RSS 來源最多收錄的新聞篇數 |
| `NEWS_SUMMARY_MAX_LEN` | 選填 | `240` | 新聞摘要截斷前保留的字元數上限 |
| `SUB_NEWS_LIMIT` | 選填 | `10` | 頭條以外最多排入的新聞篇數 |
| `HTTP_TIMEOUT` | 選填 | `15` | 抓取 RSS、天氣與行事曆的 HTTP 請求逾時（秒），最低 `3` |
| `HTTP_RETRIES` | 選填 | `2` | 可重試的 HTTP 請求最多重試次數。設為 `0` 可關閉重試 |
| `LOG_LEVEL` | 選填 | `INFO` | 日誌層級。排查問題時可設為 `DEBUG` |
| `OUTPUT_DIR` | 選填 | `/app/output` | 容器內存放 PDF、HTML 與語錄歷史的路徑。自訂時請同步調整掛載位置 |
| `TEMPLATE_PATH` | 選填 | `/app/template.html` | 容器內的 HTML 樣板路徑 |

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

### 模式 A：儲存檔案（`none`）

初次部署時可先用此模式預覽。以下指令使用映像檔內的程式和樣板，將檔案存到專案根目錄下的 `output/`。

```bash
docker run --rm \
  -e PRINT_MODE=none \
  -v "$PWD/output:/app/output" \
  daily-paper:latest
```

輸出目錄內有三個檔案。

- `today_news.pdf` 是供預覽、列印與寄送的 A4 晨報。
- `today_news.html` 是產生 PDF 時使用的 HTML。
- `quote_history.json` 記錄已使用的語錄，供下次執行參考。

三種模式都使用同一套輸出檔名。每次成功產出都會覆蓋原目錄中的 PDF 和 HTML。若要保留歷史晨報，請先另存一份。

若要直接測試本機修改過的程式或樣板，可掛載這兩個檔案。

```bash
docker run --rm \
  -e PRINT_MODE=none \
  -v "$PWD/app.py:/app/app.py:ro" \
  -v "$PWD/template.html:/app/template.html:ro" \
  -v "$PWD/output:/app/output" \
  daily-paper:latest
```

### 模式 B：透過 CUPS 網路列印（`lp`）

把 `PRINTER_URI` 換成你的印表機 IPP 位址。全新容器會用這個位址建立 CUPS 佇列，並在產出 PDF 後送印。要同步行事曆時，可另外傳入 `ICAL_URLS`。

```bash
docker run --rm \
  -e PRINT_MODE=lp \
  -e PRINTER_URI=ipp://192.168.1.100/ipp/print \
  -v "$PWD/output:/app/output" \
  daily-paper:latest
```

#### 列印狀態與等待時間

1. 程式先用 `lpstat` 輪詢 CUPS 工作，直到 CUPS 回報已交給印表機佇列或工作已完成。完成時若有警告會記錄在日誌中，若回報錯誤則會結束程式。
2. 接著用 `ipptool` 查詢印表機。當設備回報 `idle`，而且它回報的佇列工作數為 `0`（或它沒有提供工作數）時，程式結束這一階段。程式以設備回報的狀態判定，實際出紙情況請查看印表機。

兩個階段共用 `PRINT_WAIT_SECONDS`，從工作送入 CUPS 後開始計時。若等待逾時，程式會保留 PDF、記錄列印結果未確認，並以結束碼 `1` 退出。重新送印前，請先查看印表機或 CUPS 工作狀態，以免重複列印。

若容器找不到 `ipptool`，程式會記錄警告並改用 15 秒的緩衝時間。剩餘時間不足 15 秒時，程式會在期限到達後以逾時處理。

### 模式 C：寄送 PDF 附件（`email`）

在專案根目錄建立 `.env`，填入 SMTP 設定和收件地址。下例使用 Gmail，請替換帳號、應用程式密碼和收件人。`.env` 已列入 Git 忽略清單。

```dotenv
PRINT_MODE=email
SMTP_SERVER=smtp.gmail.com
SMTP_PORT=587
SMTP_USER=sender@example.com
SMTP_PASS=你的應用程式密碼
MAIL_TO=recipient@example.com
```

```bash
docker run --rm \
  --env-file .env \
  -v "$PWD/output:/app/output" \
  daily-paper:latest
```

---

## 🕒 Synology NAS 每日自動排程設定

先在 NAS 上建置 `daily-paper:latest`，再透過 **任務排程表** 讓容器每日執行一次。

1. 登入 Synology DSM，前往 **控制台** ＞ **任務排程表**。
2. 點選 **新增** ＞ **排程任務** ＞ **使用者定義的腳本**。
3. **一般設定**：
   - 任務名稱：`每日自動列印晨報`
   - 使用者帳號：`root`
4. **排程**：
   - 設定為 **每日執行**，時間設為起床前（例如 `06:30`）。
5. 在 **任務設定** ＞ **執行命令** 貼上下列腳本。請依 NAS 上的專案位置與印表機位址調整。

```bash
mkdir -p /volume1/docker/daily-paper/output

docker run --rm \
  -e PRINT_MODE=lp \
  -e PRINTER_URI=ipp://192.168.1.100/ipp/print \
  -v /volume1/docker/daily-paper/output:/app/output \
  daily-paper:latest
```

---

## ❓ 常見問題排除 (FAQ)

### 1. 產出的 PDF 右欄位 Emoji 無法顯示或變成空白？
- 請確認 `Dockerfile` 中已同時安裝 `fonts-noto-color-emoji` 與 `fontconfig`，並在建置時執行 `fc-cache -fv`。
- 建議重新建置映像檔時加上 `--no-cache` 參數，避免使用到舊版快取層。

### 2. 行事曆或天氣時段與台灣時間差 8 小時？
- 請確認執行 `docker run` 時有正確帶入 `-e TZ="Asia/Taipei"` 環境變數。

### 3. 無法送印，或容器等候許久？

- 確認主機可連到印表機、`PRINTER_URI` 正確，且印表機已開啟 IPP 服務。
- 若日誌顯示「等待 CUPS 回報工作」逾時，請用日誌中的工作編號查看 CUPS 佇列。
- 若日誌顯示印表機處於 `stopped`，請檢查是否缺紙、卡紙或蓋子未關閉。若日誌顯示等待 `idle` 逾時，請到印表機確認出紙狀況。

---

## 📄 License

本專案採用 [MIT 授權](LICENSE)。
