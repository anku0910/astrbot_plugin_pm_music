r"""
astrbot_plugin_pm_music  ->  本機 MCP 工具 (Streamable HTTP)

直接重用原始專案 main.py 中的 MusicIndex / 翻譯 / 檢索邏輯，不修改既有檔案。
僅在本機以 Streamable HTTP 對外提供 MCP 工具，預設 http://127.0.0.1:5002/mcp。

使用方式（由使用者執行，本代理人不自行啟動服務）：
    cd astrbot_plugin_pm_music-main
    .\.venv\Scripts\python.exe mcp_server.py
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


@server.tool(
    name="music_search",
    description="搜尋 Project Moon 三部曲（腦葉公司、廢墟圖書館、邊獄巴士、Mili）的官方 OST。"
    " 支援關鍵字或自然語言（例如：Mili、圖書館大廳、Ricardo、悲傷療癒）。"
    " 回傳曲目標題、YouTube 連結、所屬歌單與 video_id。"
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
        return {"query": q, "count": len(tracks), "tracks": tracks, "mode": "exact"}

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
    return {"query": q, "count": len(results[:limit]), "tracks": results[:limit], "mode": "hybrid-lite"}


@server.tool(
    name="music_recommend",
    description="依心情／場景推薦 Project Moon OST（例如：深夜獨處、專注寫代碼、悲傷療癒、戰鬥熱血）。"
    " 回傳曲目與推薦理由。當使用者想依氛圍找音樂時使用。",
)
def music_recommend(mood: str, limit: int = 10) -> dict:
    """複用原始檢索管線以心情/場景關鍵字回傳推薦曲目。"""
    if not mood or not mood.strip():
        return {"mood": mood, "count": 0, "tracks": [], "mode": "empty"}
    m = mood.strip()
    en = translate_query_to_english(m)
    keywords = list(dict.fromkeys([m, en] + _tokens(en)))
    results = _retrieve(keywords, limit)
    for r in results:
        r["reason"] = f"心情/場景推薦：{m}"
    return {"mood": m, "count": len(results[:limit]), "tracks": results[:limit], "mode": "recommend"}


# ---------------------------------------------------------------------------
# 5. Streamable HTTP 入口（由使用者執行；本代理人不自行啟動）
#    預設 http://127.0.0.1:5002/mcp；若 5002 被佔用，自動遞迴尋找可用本機埠。
# ---------------------------------------------------------------------------
def _find_free_port(start: int = 5002, ceiling: int = 5100) -> int:
    import socket

    for port in range(start, ceiling + 1):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise RuntimeError(f"找不到可用本機埠（範圍 {start}~{ceiling}）")


async def _amain():
    port = _find_free_port(5002, 5100)
    url = f"http://127.0.0.1:{port}/mcp"
    # 寫回供操作卡 / OpenCode 設定參考（僅紀錄實際可用 URL，不改既有設定檔）
    cfg_path = _HERE / "mcp_config.json"
    cfg_path.write_text(
        json.dumps(
            {"url": url, "port": port, "path": "/mcp", "sdk": "mcp 2.3.0", "server": SERVER_NAME},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"[MCP] 伺服器：{SERVER_NAME}")
    print(f"[MCP] SDK：mcp 2.3.0 (MCPServer / Streamable HTTP)")
    print(f"[MCP] URL：{url}")
    print(f"[MCP] 工具：music_search, music_recommend")
    print(f"[MCP] 索引：{_HERE / 'data' / 'music_index'}（{len(_INDEX.tracks)} 首，{len(_INDEX.playlists)} 歌單）")
    print("[MCP] 請用 MCP Client（如 Inspector）連線上述 URL 使用。")
    # 本服務只綁定 loopback（127.0.0.1），關閉 DNS 重繫綁保護，
    # 避免部分 MCP Client / Inspector 代理送出的 Host 標頭不含埠而被擋成 HTTP 421。
    await server.run_streamable_http_async(
        host="127.0.0.1",
        port=port,
        streamable_http_path="/mcp",
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )


def main_entry():
    try:
        asyncio.run(_amain())
    except KeyboardInterrupt:
        print("[MCP] 已停止")


if __name__ == "__main__":
    main_entry()
