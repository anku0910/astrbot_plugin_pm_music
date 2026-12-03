# MCP 服務對外開放說明

`astrbot_plugin_pm_music` 的 MCP 服務原本只綁定 `127.0.0.1`，只有本機能連。
這份說明是如何讓**其他電腦／其他人**連進來的設定與注意事項。

> **目前狀態（2026-12-03）**
>
> - 服務執行中：`0.0.0.0:25565`，有 Bearer token
> - 區網網址：`http://<你的內網IP>:25565/mcp`
> - 外網路徑：ngrok `https://reverend-imprudent-available.ngrok-free.dev/mcp` ✅（見第 9 節）
> - 直連公網 `<你的公網IP>:25565`：**不通**（分享器 `<分享器IP>` 沒有做 port forwarding）

---

## 1. 已經幫你改好的部分

`mcp_server.py` 現在支援三種環境變數：

| 變數 | 預設值 | 說明 |
| --- | --- | --- |
| `MCP_HOST` | `127.0.0.1` | 改成 `0.0.0.0` 才會接受外部連線 |
| `MCP_PORT` | `5002` | 對外時建議用你已開好的 `25565` |
| `MCP_AUTH_TOKEN` | 無 | 對外時**必填**，否則程式拒絕啟動 |

另外加了：

- **Bearer token 驗證**：沒帶 token 一律 `401`
- **流量限制**：每個 IP 每分鐘最多 180 次請求
- **`/healthz`**：不需要 token 的健康檢查，方便確認 port 打通沒
- 對外模式**不會**自動換 port（避免 port 映射對不上）

> 只要 `MCP_HOST` 不是 loopback 又沒設 token，服務會直接拒絕啟動。
> 這是刻意的，避免把沒有密碼的服務丟到網路上。

---

## 2. 啟動

```powershell
cd C:\Users\STU\Documents\預設專案\astrbot_plugin_pm_music
.\start_public_mcp.ps1
```

第一次執行會：

1. 自動產生一組 token，存到 `mcp_public_token.txt`
2. 綁定 `0.0.0.0:25565`
3. 印出區網 URL、對外 URL，以及可以直接貼給別人的 client 設定

背景執行（關掉視窗也繼續跑）：

```powershell
.\start_public_mcp.ps1 -Background
```

換 token（舊 token 立刻失效）：

```powershell
.\start_public_mcp.ps1 -RotateToken
```

---

## 3. 只開區網（目前採用）

同一個網路（同一個 Wi-Fi／交換器）的裝置可以直接連：

```powershell
# 取得 token
Get-Content .\mcp_public_token.txt
```

- URL：`http://<你的內網IP>:25565/mcp`
- Header：`Authorization: Bearer <token>`

### 手機或別台電腦快速驗證

用瀏覽器開：

```
http://<你的內網IP>:25565/healthz
```

看到 `{"status": "ok", ...}` 就代表區網通了。
再開 `http://<你的內網IP>:25565/mcp` 應該會回 `401`，代表 token 保護有生效
（有 token 保護才是正常的，不是壞掉）。

> 如果 `<你的內網IP>` 之後變了（DHCP 重新配發），在分享器上把這台電腦設成
> 「固定 IP / DHCP 保留」會比較穩定。查目前 IP：
> `Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notlike '127.*' }`

---

## 4. 你的網路現況

- 公網 IP：`<你的公網IP>`（HiNet，可能會變動，建議申請 DDNS）
- Windows 防火牆：TCP/UDP `25565` 已有 Allow 規則
- 分享器：`<分享器IP>`，**尚未**設定 port forwarding（外部節點實測 timeout）
- 本機內網 IP：`<你的內網IP>`

要對外時的目標網址會是：

```
http://<你的公網IP>:25565/mcp
```

健康檢查（不用 token，直接在手機 4G 瀏覽器開）：

```
http://<你的公網IP>:25565/healthz
```

看到 `{"status": "ok", ...}` 就代表外面連得進來。

> 注意：`25565` 是 Minecraft 預設埠，網路上每天都有大量掃描機器人會戳這個埠。
> 有 token 不會被盜用，但 log 會比較吵。之後想換成 `25566` 之類的冷門埠也可以，
> 只要同步改分享器的 port forwarding。

---

## 5. 別人怎麼連

### OpenCode（`opencode.jsonc`）

```jsonc
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "astrbot-pm-music": {
        "type": "remote",
        "url": "http://<你的公網IP>:25565/mcp",
        "headers": {
          "Authorization": "Bearer <貼上 mcp_public_token.txt 的內容>"
        }
      }
    }
  }
}
```

### 其他 MCP Client

任何支援 Streamable HTTP 的 client 都適用：

- URL：`http://<你的公網IP>:25565/mcp`
- Header：`Authorization: Bearer <token>`
- 若 client 只能填 URL，可暫時用 `http://<你的公網IP>:25565/mcp?token=<token>`
  （token 會出現在日誌裡，能用 header 就優先用 header）

### 用 MCP Inspector 測試

```powershell
npx @modelcontextprotocol/inspector
```

Transport 選 `Streamable HTTP`，URL 填上面那串，並在 Headers 加上
`Authorization: Bearer <token>`。

---

## 6. 安全性：請務必看

目前是**直接曝露到 Internet 的 HTTP**，代表：

- 流量沒有加密，token 與查詢內容在中間節點可能被看到
- 只有「一組共用密碼」，沒有使用者帳號概念
- 任何拿到 token 的人都能呼叫 `music_search` / `music_recommend`

這個服務只回傳公開的 OST 資訊，風險不算高，但如果你在意，建議改成下面任一做法：

### 方案 A：Cloudflare Tunnel（推薦，免費）

不用開任何 port，自動有 HTTPS 與網域：

```powershell
winget install Cloudflare.cloudflared
cloudflared tunnel login
cloudflared tunnel create pm-music
cloudflared tunnel route dns pm-music pm-music.你的網域.com
cloudflared tunnel run --url http://127.0.0.1:5002 pm-music
```

此時 `MCP_HOST` 維持 `127.0.0.1` 就好，對外網址是
`https://pm-music.你的網域.com/mcp`，還可以在 Cloudflare Access 加上 Google 登入。

### 方案 B：Tailscale（只給自己人）

只有加入 tailnet 的裝置能連，等於把服務關在私人網路裡：

```
http://<你的-tailscale-ip>:25565/mcp
```

### 方案 C：反向代理 + TLS

用 Caddy 之類的服務幫 `25565` 加上憑證，再把 `http://` 換成 `https://`。

---

## 7. 常見問題

| 症狀 | 原因 / 處理 |
| --- | --- |
| `/healthz` 外面打不開 | port forwarding 沒生效、IP 變了、或 ISP 是 CGNAT（問客服能否給實體 IP） |
| `401 unauthorized` | 沒帶 token，或 token 跟 `mcp_public_token.txt` 不一致 |
| `421 Misdirected Request` | 中間有代理改了 `Host`；已關閉 DNS rebinding 保護，通常不會出現 |
| Client 連上但工具叫不出來 | 確認 client 有送 `Accept: application/json, text/event-stream` |
| 啟動就說「拒絕啟動」 | `MCP_HOST=0.0.0.0` 但沒設 `MCP_AUTH_TOKEN` |
| 想關掉對外服務 | `Stop-Process -Id (Get-Content logs\public_mcp.pid)` 或關掉前景視窗 |
| ngrok：`ERR_NGROK_121` agent too old | winget 版（3.3.1）太舊，改用 `%LOCALAPPDATA%\Programs\ngrok\ngrok.exe` |
| ngrok：`ERR_NGROK_4018` not authenticated | 先 `ngrok config add-authtoken <token>` |
| ngrok 網址打開是警告頁 | 免費方案對瀏覽器流量會插頁，點 Visit Site，或加 `ngrok-skip-browser-warning: true` |

---

## 8. 本機與對外可以並存

- 本機（給這台電腦的 OpenCode 用）：`127.0.0.1:5002`，不需要 token
- 對外（給別人用）：`0.0.0.0:25565`，需要 token

兩者是**兩個獨立 process**，互不影響。對外那只讀同一份 `data/music_index`，
所以更新索引後兩邊都會拿到新資料（要重啟 process 才會重讀）。

---

## 9. ngrok 通道（目前對外方式）

社群網路常擋 inbound 或沒法設定分享器，所以改用 ngrok 反向通道：
由本機主動連出去，不需要分享器開 port。

### 目前設定

| 項目 | 值 |
| --- | --- |
| 對外網址 | `https://reverend-imprudent-available.ngrok-free.dev/mcp` |
| 健康檢查 | `https://reverend-imprudent-available.ngrok-free.dev/healthz` |
| 本機目標 | `http://localhost:25565`（`start_public_mcp.ps1` 那個服務） |
| 傳輸 | HTTPS（ngrok 邊緣終結 TLS） |
| 驗證 | 仍需 Bearer token |

### 啟動

要**兩個 process**一起跑：

```powershell
cd C:\Users\STU\Documents\預設專案\astrbot_plugin_pm_music

# 1) MCP 服務（有 token 保護）
.\start_public_mcp.ps1 -Background

# 2) ngrok 通道（含固定網域）
.\start_ngrok.ps1 -Background
```

停止：

```powershell
Stop-Process -Id (Get-Content .\logs\ngrok.pid)
Stop-Process -Id (Get-Content .\logs\public_mcp.pid)
```

ngrok 的即時請求記錄：<http://127.0.0.1:4040>

### Client 設定

```jsonc
{
  "mcp": {
    "servers": {
      "astrbot-pm-music": {
        "type": "remote",
        "url": "https://reverend-imprudent-available.ngrok-free.dev/mcp",
        "headers": {
          "Authorization": "Bearer <token>",
          "ngrok-skip-browser-warning": "true"
        }
      }
    }
  }
}
```

### 注意事項

- **免費方案的瀏覽器警告頁**：用瀏覽器開 `/healthz` 會先看到 ngrok 的
  「You are about to visit…」頁面，點 `Visit Site` 即可。MCP client 送的是
  `Accept: application/json, text/event-stream`，不會被插頁；若遇到，加
  `ngrok-skip-browser-warning: true` 標頭。
- **agent 版本**：winget 安裝的是 `3.3.1`，ngrok 伺服器已拒絕，改用
  `%LOCALAPPDATA%\Programs\ngrok\ngrok.exe`（3.39.13）。`start_ngrok.ps1` 會自動優先用這個。
- **authtoken** 存在 `%LOCALAPPDATA%\ngrok\ngrok.yml`，是帳號憑證，不要外流。
- 免費方案的流量與連線數有上限，超量會斷線；長期使用建議付費方案或 Cloudflare Tunnel。
- ngrok 只負責「通道」，**不會**取代 token；沒有 token 一樣是 `401`。
