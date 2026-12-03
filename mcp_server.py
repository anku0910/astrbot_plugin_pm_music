r"""
astrbot_plugin_pm_music  ->  MCP 工具 (Streamable HTTP)

直接重用原始專案 main.py 中的 MusicIndex / 翻譯 / 檢索邏輯，不修改既有檔案。

兩種啟動模式：
  1) 本機（預設）：只綁 127.0.0.1，不需要密碼。
         .\.venv\Scripts\python.exe mcp_server.py
         -> http://127.0.0.1:5002/mcp

  2) 對外（LAN / Internet）：綁 0.0.0.0，且必須提供 Bearer token。
         $env:MCP_HOST="0.0.0.0"; $env:MCP_PORT="25565";
         $env:MCP_AUTH_TOKEN="<很長很亂的密碼>"; .\.venv\Scripts\python.exe mcp_server.py
         -> http://<你的IP>:25565/mcp

安全規則：只要 MCP_HOST 不是 loopback 且沒有設定 MCP_AUTH_TOKEN，程式會直接拒絕啟動。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import sys
import types
import importlib.machinery
from pathlib import Path

# ---------------------------------------------------------------------------
# 1. 自動 stub 無法在本機匯入的 discord / astrbot，僅為了讓 main.py 可被匯入。
#    這個 MCP 服務只複用 main.MusicIndex 與其純 Python 檢索邏輯，
#    不碰觸 Discord、不碰觸 AstrBot LLM、不需要任何金鑰。
# ---------------------------------------------------------------------------
_PREFIXES = ("discord", "astrbot")


class _StubLoader:
    def create_module(self, spec):
        return None

    def exec_module(self, module):
        pass


class _AutoStubFinder:
    def __init__(self, prefixes):
        self.prefixes = tuple(prefixes)

    def find_spec(self, fullname, path, target=None):
        if any(fullname == p or fullname.startswith(p + ".") for p in self.prefixes):
            mod = types.ModuleType(fullname)
            mod.__loader__ = _StubLoader()
            spec = importlib.machinery.ModuleSpec(fullname, _StubLoader(), origin="stub")
            mod.__spec__ = spec
            return spec
        return None


sys.meta_path.insert(0, _AutoStubFinder(_PREFIXES))

# discord
_discord = types.ModuleType("discord")
_discord.Embed = type("Embed", (), {})
_discord.ui = types.ModuleType("discord.ui")
_discord.ui.View = type("View", (), {})
_discord.ui.Button = type("Button", (), {})
_discord.ButtonStyle = type("ButtonStyle", (), {"secondary": 1, "primary": 2, "link": 5})
_discord.SelectOption = type("SelectOption", (), {})
_discord.Interaction = type("Interaction", (), {})
_discord.Messageable = type("Messageable", (), {})
_discord.abc = types.ModuleType("discord.abc")
_discord.abc.Messageable = _discord.Messageable
sys.modules["discord"] = _discord
sys.modules["discord.ui"] = _discord.ui
sys.modules["discord.abc"] = _discord.abc

# astrbot
_astrbot = types.ModuleType("astrbot")
_astrbot.logger = logging.getLogger("astrbot")
_astrbot.api = types.ModuleType("astrbot.api")
sys.modules["astrbot"] = _astrbot
sys.modules["astrbot.api"] = _astrbot.api

_evt = types.ModuleType("astrbot.api.event")
_evt.AstrMessageEvent = type("AstrMessageEvent", (), {})
_evt_filter = type("filter", (), {})
_evt_filter.command = lambda *a, **k: (lambda f: f)
_evt.filter = _evt_filter
sys.modules["astrbot.api.event"] = _evt

_star = types.ModuleType("astrbot.api.star")
_star.Context = type("Context", (), {})
_star.Star = type("Star", (), {})
_star.register = lambda *a, **k: (lambda cls: cls)
sys.modules["astrbot.api.star"] = _star

_astrbot.api.event = _evt
_astrbot.api.star = _star

_cmd = types.ModuleType("astrbot.core.star.filter.command")
_cmd.GreedyStr = str
sys.modules["astrbot.core.star.filter.command"] = _cmd

# ---------------------------------------------------------------------------
# 2. 索引目錄：優先尊重既有環境變數 MUSIC_INDEX_DIR；否則預設指向本專案的
#    data/music_index（與 README 所載索引位置一致），保留原本設定/金鑰存放方式。
#    必須在 import main 之前設定，因為 main.py 在匯入時會依讀取 MUSIC_INDEX_DIR。
# ---------------------------------------------------------------------------
_HERE = Path(__file__).resolve().parent
os.environ.setdefault("MUSIC_INDEX_DIR", str(_HERE / "data" / "music_index"))

# ---------------------------------------------------------------------------
# 3. 匯入原始專案（不做任何修改）。
# ---------------------------------------------------------------------------
import main  # noqa: E402  (must come after stubs)

MusicIndex = main.MusicIndex
translate_query_to_english = main.translate_query_to_english

# 建立索引（複用原始建構式，會讀 index.json + index_v2.json，無向量時自動降級詞袋）
_INDEX = MusicIndex()

# ---------------------------------------------------------------------------
# 4. MCP 伺服器（官方 Python SDK mcp==2.3.0，MCPServer / Streamable HTTP）
# ---------------------------------------------------------------------------
from mcp.server.mcpserver import MCPServer  # noqa: E402
from mcp.server.transport_security import TransportSecuritySettings  # noqa: E402

SERVER_NAME = "astrbot-pm-music"
SERVER_DESCRIPTION = (
    "Project Moon 三部曲（腦葉公司 / 廢墟圖書館 / 邊獄巴士 / Mili）官方 OST 音樂搜尋與推薦 MCP 工具。"
    "複用 astrbot_plugin_pm_music 原有 MusicIndex 檢索（關鍵字＋標籤＋詞袋語意），"
    "無需 AstrBot、無需 Discord、無需 LLM 金鑰。"
)
server = MCPServer(
    name=SERVER_NAME,
    instructions=SERVER_DESCRIPTION,
    version="3.2.4",
)


def _tokens(text: str) -> list[str]:
    """將查詢拆成英文單字/數字權杖（長度>=2），供 zh->en 之後的多關鍵字 OR 檢索用。"""
    return [w for w in re.findall(r"[A-Za-z0-9]+", text.lower()) if len(w) >= 2]


def _norm_track(t, reason: str = "") -> dict:
    return {
        "title": t.title,
        "url": t.url,
        "playlist": t.playlist,
        "video_id": t.video_id,
        "reason": reason or "檢索命中",
    }


def _retrieve(keywords: list[str], limit: int) -> list[dict]:
    """複用原始 get_tracks_for_search（關鍵字＋標籤加權），多關鍵字 OR 合併去重。"""
    seen = set()
    out = []
    for kw in keywords:
        for r in _INDEX.get_tracks_for_search([kw], limit=limit):
            key = r["title"] + "|" + r["url"]
            if key in seen:
                continue
            seen.add(key)
            out.append(
                {
                    "title": r["title"],
                    "url": r["url"],
                    "playlist": r["playlist"],
                    "video_id": r["video_id"],
                    "reason": "關鍵字／標籤檢索命中",
                }
            )
    return out


_BRACKETS = re.compile(r"[\(\[\{][^)\]\}]*[\)\]\}]")
_VERSION_WORDS = re.compile(r"\b(old version|instrumental|remix|ver\.?|version)\b", re.I)


def _series_key(title: str) -> str:
    """曲名正規化成「系列鍵」：去括號註記、版本字樣、結尾編號/階段字母。"""
    t = _BRACKETS.sub(" ", title.lower())
    t = _VERSION_WORDS.sub(" ", t)
    t = re.sub(r"\s+", " ", t).strip()
    t = re.sub(r"\s+[a-z]?\d+$", "", t)
    t = re.sub(r"\s+[a-z]$", "", t)
    t = re.sub(r"\s+", " ", t).strip(" -–—:·")
    return t


def _sections(tracks: list[dict], related_limit: int = 8) -> dict:
    """把檢索結果分成 主結果 / 同系列 / 接近的（同歌單）。"""
    if not tracks:
        return {"primary": None, "same_series": [], "related": []}
    primary = tracks[0]
    key = _series_key(primary["title"])
    seen = {primary["video_id"]}
    same_series: list[dict] = []
    # 同系列：直接掃全索引，避免檢索筆數不足時漏掉 Theme 2/3、Old Version
    for t in getattr(_INDEX, "tracks", []):
        if t.video_id in seen:
            continue
        if _series_key(t.title) == key:
            seen.add(t.video_id)
            same_series.append(_norm_track(t, "同系列"))
    for t in tracks[1:]:
        if t["video_id"] in seen:
            continue
        if _series_key(t["title"]) == key:
            seen.add(t["video_id"])
            same_series.append(t)
    # 接近的：先放本次檢索的其他命中，再用同歌單補滿
    related: list[dict] = []
    for t in tracks[1:]:
        if t["video_id"] in seen or len(related) >= related_limit:
            continue
        seen.add(t["video_id"])
        related.append(t)
    for t in getattr(_INDEX, "tracks", []):
        if len(related) >= related_limit:
            break
        if t.playlist != primary["playlist"] or t.video_id in seen:
            continue
        seen.add(t.video_id)
        related.append(_norm_track(t, "同歌單相近"))
    return {"primary": primary, "same_series": same_series, "related": related}


@server.tool(
    name="music_search",
    description="搜尋 Project Moon 三部曲（腦葉公司、廢墟圖書館、邊獄巴士、Mili）的官方 OST。"
    " 支援關鍵字或自然語言（例如：Mili、圖書館大廳、Ricardo、悲傷療癒）。"
    " 回傳分組結果：primary（主結果）、same_series（同系列：Theme 1/2/3、Old Version、Instrumental）、"
    "related（接近的：同歌單其他曲目），每筆含標題、YouTube 連結、歌單、video_id。"
    " 當使用者想找歌曲、OST、戰鬥音樂、場景音樂時使用。",
)
def music_search(query: str, limit: int = 10) -> dict:
    """快路徑：精確歌單／標題子字串匹配（與原始 /music_search 快路徑相同）；
    未命中則退回原始 get_tracks_for_search 關鍵字／標籤檢索，並做中英權杖展開。"""
    if not query or not query.strip():
        return {"query": query, "count": 0, "tracks": [], "mode": "empty"}

    q = query.strip()

    # 原始快路徑：idx.search (精確歌單名或標題包含)
    direct = _INDEX.search(q)
    if direct:
        tracks = [_norm_track(t, "精確匹配") for t in direct[:limit]]
        return {"query": q, "count": len(tracks), "mode": "exact", **_sections(tracks)}

    # 退回：原始 get_tracks_for_search + 中英權杖展開
    en = translate_query_to_english(q)
    keywords = list(dict.fromkeys([q, en] + _tokens(en)))
    results = _retrieve(keywords, limit)
    if not results:
        # 詞袋語意兜底（原始 bag_scores，無 embedding 時仍可用）
        for vid, _score in _INDEX.bag_scores(q, k=limit):
            t = _INDEX.by_vid.get(vid)
            if t:
                results.append(_norm_track(t, "詞袋語意兜底"))
    return {"query": q, "count": len(results[:limit]), "mode": "hybrid-lite", **_sections(results[:limit])}


@server.tool(
    name="music_recommend",
    description="依心情／場景推薦 Project Moon OST（例如：深夜獨處、專注寫代碼、悲傷療癒、戰鬥熱血）。"
    " 回傳 primary（主推薦）、same_series（同系列）、related（接近的）三組曲目與推薦理由。"
    " 當使用者想依氛圍找音樂時使用。",
)
def music_recommend(mood: str, limit: int = 10) -> dict:
    """複用原始檢索管線以心情/場景關鍵字回傳推薦曲目。"""
    if not mood or not mood.strip():
        return {"mood": mood, "count": 0, "primary": None, "same_series": [], "related": [], "mode": "empty"}
    m = mood.strip()
    en = translate_query_to_english(m)
    keywords = list(dict.fromkeys([m, en] + _tokens(en)))
    results = _retrieve(keywords, limit)
    for r in results:
        r["reason"] = f"心情/場景推薦：{m}"
    picked = results[:limit]
    return {"mood": m, "count": len(picked), "mode": "recommend", **_sections(picked)}


# ---------------------------------------------------------------------------
# 5. Streamable HTTP 入口
#    預設只綁 loopback（127.0.0.1:5002），只有本機能連線。
#    要對外時設定 MCP_HOST / MCP_PORT，並「必須」設定 MCP_AUTH_TOKEN；
#    沒有 token 的對外綁定會被拒絕啟動，避免把無驗證的服務暴露到網路上。
# ---------------------------------------------------------------------------
HOST = (os.environ.get("MCP_HOST") or "127.0.0.1").strip()
PORT = int(os.environ.get("MCP_PORT") or "5002")
PORT_EXPLICIT = "MCP_PORT" in os.environ and bool(os.environ["MCP_PORT"].strip())
AUTH_TOKEN = (os.environ.get("MCP_AUTH_TOKEN") or "").strip()
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
IS_PUBLIC = HOST not in LOOPBACK_HOSTS


def _find_free_port(start: int, ceiling: int, host: str) -> int:
    import socket

    bind_host = "127.0.0.1" if host in LOOPBACK_HOSTS else "0.0.0.0"
    for port in range(start, ceiling + 1):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind((bind_host, port))
                return port
            except OSError:
                continue
    raise RuntimeError(f"找不到可用本機埠（範圍 {start}~{ceiling}）")


class _BearerAuthMiddleware:
    """純 ASGI 中介層：Bearer token 驗證 + 極簡流量限制 + /healthz。

    接受的憑證（任一即可）：
      Authorization: Bearer <token>
      X-API-Key: <token>
      ?token=<token>   （給只能填 URL 的客戶端；token 會出現在日誌，較不安全）
    """

    WINDOW_SECONDS = 60.0
    MAX_REQUESTS = 180
    HEALTH_PATHS = {"/healthz", "/health"}

    def __init__(self, app, token: str):
        self.app = app
        self.token = token
        self._hits: dict[str, list[float]] = {}
        # token 太短時代表可被暴力猜測，流量上限收緊到 60/min
        self.max_requests = self.MAX_REQUESTS if len(token) >= 16 else 60

    # -- helpers ---------------------------------------------------------
    @staticmethod
    def _header(scope, name: bytes) -> str:
        for key, value in scope.get("headers", []):
            if key.lower() == name:
                return value.decode("latin-1")
        return ""

    def _query_token(self, scope) -> str:
        qs = scope.get("query_string", b"").decode("latin-1")
        for part in qs.split("&"):
            key, _, value = part.partition("=")
            if key == "token" and value:
                from urllib.parse import unquote_plus

                return unquote_plus(value)
        return ""

    def _client_ip(self, scope) -> str:
        forwarded = self._header(scope, b"x-forwarded-for")
        if forwarded:
            return forwarded.split(",")[0].strip()
        client = scope.get("client")
        return client[0] if client else "unknown"

    def _rate_limited(self, ip: str) -> bool:
        import time

        now = time.monotonic()
        bucket = [t for t in self._hits.get(ip, []) if now - t < self.WINDOW_SECONDS]
        bucket.append(now)
        self._hits[ip] = bucket
        # 偶爾清掉過期資料，避免長期執行時字典無限成長
        if len(self._hits) > 512:
            self._hits = {
                k: [t for t in v if now - t < self.WINDOW_SECONDS]
                for k, v in self._hits.items()
            }
            self._hits = {k: v for k, v in self._hits.items() if v}
        return len(bucket) > self.max_requests

    async def _send_json(self, send, status: int, payload: dict, extra_headers=None):
        import json as _json

        body = _json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = [
            (b"content-type", b"application/json; charset=utf-8"),
            (b"content-length", str(len(body)).encode()),
            (b"cache-control", b"no-store"),
        ]
        headers.extend(extra_headers or [])
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": body})

    # -- ASGI ------------------------------------------------------------
    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "/")

        if path in self.HEALTH_PATHS:
            await self._send_json(send, 200, {"status": "ok", "server": SERVER_NAME})
            return

        if scope.get("method") == "OPTIONS":
            await self._send_json(
                send,
                204,
                {},
                [
                    (b"access-control-allow-origin", b"*"),
                    (b"access-control-allow-headers", b"authorization, content-type, x-api-key, mcp-session-id, mcp-protocol-version"),
                    (b"access-control-allow-methods", b"GET, POST, DELETE, OPTIONS"),
                ],
            )
            return

        ip = self._client_ip(scope)
        if self._rate_limited(ip):
            await self._send_json(send, 429, {"error": "too_many_requests"}, [(b"retry-after", b"60")])
            return

        auth = self._header(scope, b"authorization").strip()
        api_key = self._header(scope, b"x-api-key").strip()
        supplied = ""
        if auth.lower().startswith("bearer "):
            supplied = auth[7:].strip()
        elif api_key:
            supplied = api_key
        else:
            supplied = self._query_token(scope)

        import hmac

        if not supplied or not hmac.compare_digest(supplied, self.token):
            await self._send_json(
                send,
                401,
                {"error": "unauthorized", "hint": "Authorization: Bearer <token>"},
                [(b"www-authenticate", b'Bearer realm="astrbot-pm-music"')],
            )
            return

        await self.app(scope, receive, send)


def _lan_ip() -> str:
    import socket

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


async def _amain():
    if IS_PUBLIC and not AUTH_TOKEN:
        raise SystemExit(
            "[MCP] 拒絕啟動：MCP_HOST 設為對外位址時必須同時設定 MCP_AUTH_TOKEN。\n"
            "      例如：$env:MCP_AUTH_TOKEN=\"$(python -c \"import secrets;print(secrets.token_urlsafe(32))\")"
        )
    if AUTH_TOKEN and len(AUTH_TOKEN) < 4:
        raise SystemExit("[MCP] 拒絕啟動：MCP_AUTH_TOKEN 太短，至少要 4 個字元。")
    if 0 < len(AUTH_TOKEN) < 16:
        print("[MCP] [警告] token 少於 16 字元，容易被暴力猜測；已把流量上限收緊到 60/min。")

    if PORT_EXPLICIT:
        port = PORT
    else:
        port = _find_free_port(5002, 5100, HOST)

    scheme = "http"
    local_url = f"{scheme}://127.0.0.1:{port}/mcp"
    lan_url = f"{scheme}://{_lan_ip()}:{port}/mcp"
    public_url = f"{scheme}://<你的公網IP或網域>:{port}/mcp"

    # 只有本機模式才回寫 mcp_config.json，避免對外實例蓋掉本機設定
    if not IS_PUBLIC:
        cfg_path = _HERE / "mcp_config.json"
        cfg_path.write_text(
            json.dumps(
                {"url": local_url, "port": port, "path": "/mcp", "sdk": "mcp 2.3.0", "server": SERVER_NAME},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    auth_state = "Bearer token（已啟用）" if AUTH_TOKEN else "無（僅限 loopback）"
    print(f"[MCP] 伺服器：{SERVER_NAME}")
    print(f"[MCP] SDK：mcp 2.3.0 (MCPServer / Streamable HTTP)")
    print(f"[MCP] 綁定：{HOST}:{port}")
    print(f"[MCP] 認證：{auth_state}")
    if IS_PUBLIC:
        print(f"[MCP] 本機測試：{local_url}")
        print(f"[MCP] 區網 URL：{lan_url}")
        print(f"[MCP] 對外 URL：{public_url}")
        print(f"[MCP] 健康檢查：http://127.0.0.1:{port}/healthz")
        print("[MCP] 提醒：直接暴露 Internet 時流量未加密，token 可能被攔截；")
        print("[MCP]       建議改用 Cloudflare Tunnel / Tailscale 或加上 HTTPS 反向代理。")
    else:
        print(f"[MCP] URL：{local_url}")
        print(f"[MCP] 工具：music_search, music_recommend")
    print(f"[MCP] 索引：{_HERE / 'data' / 'music_index'}（{len(_INDEX.tracks)} 首，{len(_INDEX.playlists)} 歌單）")

    import uvicorn

    app = server.streamable_http_app(
        streamable_http_path="/mcp",
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
        host=HOST,
    )
    if AUTH_TOKEN:
        app = _BearerAuthMiddleware(app, AUTH_TOKEN)

    config = uvicorn.Config(
        app,
        host=HOST,
        port=port,
        log_level="info",
        access_log=IS_PUBLIC,
        proxy_headers=True,
        forwarded_allow_ips="127.0.0.1",
    )
    await uvicorn.Server(config).serve()


def main_entry():
    try:
        asyncio.run(_amain())
    except KeyboardInterrupt:
        print("[MCP] 已停止")


if __name__ == "__main__":
    main_entry()
