import os
import sys
import enum

# Monkey-patch StrEnum for Python 3.10 compatibility with moviebox-api
if not hasattr(enum, "StrEnum"):
    class StrEnum(str, enum.Enum):
        pass
    enum.StrEnum = StrEnum
    sys.modules["enum"] = enum

import logging
os.makedirs("logs", exist_ok=True)
error_log_path = "logs/error.log"
root_logger = logging.getLogger()
has_file_handler = False
for h in root_logger.handlers:
    if isinstance(h, logging.FileHandler) and h.baseFilename.endswith("error.log"):
        has_file_handler = True
        break
if not has_file_handler:
    file_handler = logging.FileHandler(error_log_path, encoding="utf-8")
    file_handler.setLevel(logging.WARNING)
    formatter = logging.Formatter('%(asctime)s - %(name)s - %(levelname)s - %(message)s')
    file_handler.setFormatter(formatter)
    root_logger.addHandler(file_handler)

import re
import base64
import urllib.parse
import asyncio
import aiohttp
import platform
import shutil
from fastapi import FastAPI, Request, Query, HTTPException, BackgroundTasks, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, StreamingResponse, Response, FileResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
import json
from bot.utils.crypto import decrypt_watch_token, generate_watch_token
from bot.database.db_helper import (
    get_history_item, update_watch_history, get_or_create_user, 
    update_user_subtitle_lang, update_user_quality, get_user_level, get_db,
    get_china_drama, upsert_china_drama,
    ban_user, unban_user, add_user_time, get_stats,
    get_param_mapping, save_param_mapping
)
from bot.database.models import User, WatchHistory, WatchRoom
from bot.services.source_router import fetch_media_detail
from bot.services.nobar.websocket_manager import manager
from bot.services.nobar.room_manager import (
    get_watch_room, add_room_member, set_member_active_status,
    update_room_playback, save_chat_message, get_room_chat_history,
    get_room_members, create_watch_room, update_room_episode,
    get_voice_preferences, set_voice_preference, get_public_rooms,
    delete_watch_room, delete_rooms_by_host, count_active_members
)
import uuid
import time as _time

# In-memory store for pending join requests
# {request_id: {room_code, requester_user_id, requester_username, join_url, status, expires_at}}
_pending_join_requests: dict = {}
from bot.scraper.china_episode_scraper import fetch_china_episode_sources
from bot.scraper.china_stream_extractor import extract_direct_m3u8
from bot.scraper.china_subtitle_extractor import fetch_china_subtitles
from bot.scraper.china_drama_scraper import fetch_china_drama_detail
from bot.services.nobar.moderator import moderator

_START_MONO = _time.monotonic()

def _fmt_duration(seconds: float) -> str:
    seconds = max(0, int(seconds))
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, _ = divmod(rem, 60)
    return f"{days}d {hours}h {minutes}m"

def _read_linux_mem() -> tuple[int, int] | None:
    try:
        values = {}
        with open("/proc/meminfo", "r", encoding="utf-8") as f:
            for line in f:
                key, raw = line.split(":", 1)
                values[key] = int(raw.strip().split()[0]) * 1024
        total = values.get("MemTotal", 0)
        available = values.get("MemAvailable", 0)
        if total:
            return total - available, total
    except Exception:
        return None
    return None

def _read_linux_cpu_percent() -> float | None:
    try:
        def snap():
            with open("/proc/stat", "r", encoding="utf-8") as f:
                parts = [int(x) for x in f.readline().split()[1:]]
            idle = parts[3] + (parts[4] if len(parts) > 4 else 0)
            return idle, sum(parts)
        idle1, total1 = snap()
        _time.sleep(0.12)
        idle2, total2 = snap()
        total_delta = total2 - total1
        idle_delta = idle2 - idle1
        if total_delta <= 0:
            return 0.0
        return round(max(0.0, min(100.0, (1 - idle_delta / total_delta) * 100)), 1)
    except Exception:
        return None

def _get_vps_status() -> dict:
    mem = _read_linux_mem()
    if mem:
        ram_used, ram_total = mem
    else:
        ram_used, ram_total = 0, 0

    cpu_percent = _read_linux_cpu_percent()
    cpu_count = os.cpu_count() or 1
    disk = shutil.disk_usage(os.getenv("VPS_DISK_PATH", "/"))

    expires_at = os.getenv("VPS_EXPIRES_AT", "").strip()
    expired_text = os.getenv("VPS_EXPIRES_TEXT", "").strip()
    if not expired_text and expires_at:
        try:
            from datetime import datetime, timezone
            dt = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
            remaining = dt - datetime.now(timezone.utc)
            days = max(0, remaining.days)
            expired_text = f"{days} Hari Lagi"
        except Exception:
            expired_text = expires_at
    if not expired_text:
        expired_text = "29 Hari Lagi"

    ram_percent = round((ram_used / ram_total) * 100, 1) if ram_total else 0.0
    disk_percent = round((disk.used / disk.total) * 100, 1) if disk.total else 0.0
    return {
        "name": os.getenv("VPS_PANEL_NAME", "LEBO"),
        "status": "RUNNING",
        "uptime": _fmt_duration(_time.monotonic() - _START_MONO),
        "expired": expired_text,
        "ram": {
            "used_gb": round(ram_used / (1024 ** 3), 1),
            "total_gb": round(ram_total / (1024 ** 3), 1),
            "percent": ram_percent
        },
        "cpu": {
            "percent": cpu_percent if cpu_percent is not None else 0.0,
            "cores": cpu_count
        },
        "disk": {
            "used_gb": round(disk.used / (1024 ** 3), 1),
            "total_gb": round(disk.total / (1024 ** 3), 1),
            "percent": disk_percent
        },
        "host": platform.node() or "server",
        "os": platform.platform()
    }

def _tail_log_file(path: str, limit: int = 200) -> str:
    if not os.path.exists(path):
        return ""
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        lines = f.readlines()
    return "".join(lines[-max(1, min(limit, 500)):])

class HttpClient:
    session: aiohttp.ClientSession = None

    @classmethod
    def get_session(cls) -> aiohttp.ClientSession:
        if cls.session is None or cls.session.closed:
            # Increased limits and timeouts for better streaming support
            connector = aiohttp.TCPConnector(
                limit=200,  # Increased from 100 to handle more concurrent streams
                keepalive_timeout=90,  # Increased from 30 to maintain long connections
                force_close=False,  # Keep connections alive
                enable_cleanup_closed=True
            )
            timeout = aiohttp.ClientTimeout(
                total=None,  # No total timeout for streaming
                connect=30,  # 30s to connect
                sock_read=120,  # 120s to read (important for slow streams)
                sock_connect=30
            )
            cls.session = aiohttp.ClientSession(connector=connector, timeout=timeout)
        return cls.session

    @classmethod
    async def close(cls):
        if cls.session and not cls.session.closed:
            await cls.session.close()

async def is_stream_url_live(url: str) -> bool:
    """
    Checks if a stream URL is active and reachable (returns HTTP 200).
    """
    try:
        session = HttpClient.get_session()
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
            'Referer': 'https://minochinos.com/'
        }
        if 'googleusercontent' in url or 'turbosplayer' in url or 'turboviplay' in url:
            headers['Referer'] = 'https://emturbovid.com/'
        elif 'hakunaymatata.com' in url or 'aoneroom.com' in url:
            headers['Referer'] = 'https://videodownloader.site/'
            headers['Origin'] = 'https://videodownloader.site/'
            headers['User-Agent'] = 'Mozilla/5.0 (X11; Linux x86_64; rv:137.0) Gecko/20100101 Firefox/137.0'
            
        async with session.get(url, headers=headers, timeout=5) as resp:
            return resp.status == 200
    except Exception as e:
        print(f"Error checking stream URL {url}: {e}")
        return False

app = FastAPI(title="TeamDL Secure Proxy Server")

from fastapi.middleware.cors import CORSMiddleware

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.middleware("http")
async def maintenance_middleware(request: Request, call_next):
    path = request.url.path
    if path.startswith("/watch/") or path.startswith("/china/watch/") or path.startswith("/room/"):
        from bot.database.db_helper import get_param_mapping
        if get_param_mapping("system_offline") == "1":
            from fastapi.responses import HTMLResponse
            maintenance_html = """
            <!DOCTYPE html>
            <html lang="id">
            <head>
                <meta charset="UTF-8">
                <meta name="viewport" content="width=device-width, initial-scale=1.0">
                <title>Layanan Nonaktif - TeamDL</title>
                <style>
                    body {
                        background-color: #181818;
                        color: #ffffff;
                        font-family: 'Arial', sans-serif;
                        display: flex;
                        flex-direction: column;
                        justify-content: center;
                        align-items: center;
                        height: 100vh;
                        margin: 0;
                        text-align: center;
                    }
                    .container {
                        background: rgba(255, 255, 255, 0.05);
                        backdrop-filter: blur(10px);
                        border: 1px solid rgba(255, 255, 255, 0.1);
                        padding: 40px;
                        border-radius: 16px;
                        box-shadow: 0 8px 32px rgba(0, 0, 0, 0.5);
                        max-width: 450px;
                    }
                    h1 {
                        color: #ff7735;
                        font-size: 24px;
                        margin-bottom: 20px;
                    }
                    p {
                        color: #aaaaaa;
                        font-size: 14px;
                        line-height: 1.6;
                        margin-bottom: 30px;
                    }
                    .logo {
                        font-size: 48px;
                        margin-bottom: 10px;
                    }
                </style>
            </head>
            <body>
                <div class="container">
                    <div class="logo">⚠️</div>
                    <h1>Layanan Sedang Dinonaktifkan</h1>
                    <p>Sistem saat ini sedang dinonaktifkan oleh administrator untuk pemeliharaan layanan berkala. Silakan coba kembali beberapa saat lagi.</p>
                </div>
            </body>
            </html>
            """
            return HTMLResponse(content=maintenance_html, status_code=503)
    return await call_next(request)

from fastapi.staticfiles import StaticFiles
app.mount("/static", StaticFiles(directory="bot/web_player/static"), name="static")

@app.on_event("startup")
async def startup_event():
    HttpClient.get_session()

@app.on_event("shutdown")
async def shutdown_event():
    await HttpClient.close()

# Initialize Templates
templates = Jinja2Templates(directory="bot/web_player/templates")

def render_template(request, template_name, context, status_code=200):
    import inspect
    if "request" not in context:
        context["request"] = request
    sig = inspect.signature(templates.TemplateResponse)
    params = list(sig.parameters.keys())
    if params and params[0] == "request":
        return templates.TemplateResponse(request, template_name, context, status_code=status_code)
    else:
        return templates.TemplateResponse(template_name, context, status_code=status_code)

class HistoryUpdateRequest(BaseModel):
    token: str
    position: int
    duration: int

class SettingsUpdateRequest(BaseModel):
    token: str
    subtitle: str = None
    quality: str = None

# Helpers
def encode_url(url: str) -> str:
    return base64.urlsafe_b64encode(url.encode('utf-8')).decode('utf-8')

def decode_url(encoded_url: str) -> str:
    return base64.urlsafe_b64decode(encoded_url.encode('utf-8')).decode('utf-8')

def srt_to_vtt(srt_content: str) -> str:
    """Simple converter from SRT subtitle format to WebVTT format"""
    vtt = "WEBVTT\n\n"
    # Convert timings comma to dots (e.g. 00:01:20,000 -> 00:01:20.000)
    cleaned = re.sub(r'(\d{2}:\d{2}:\d{2}),(\d{3})', r'\1.\2', srt_content)
    # Remove numberings if wanted, but standard WebVTT supports them.
    vtt += cleaned
    return vtt

# Valid Veraflix locale codes accepted by the API
_VERAFLIX_LOCALES = {'en', 'zh_CN', 'zh_TW', 'in_ID', 'ms', 'th', 'vi', 'es', 'pt', 'fr', 'ar'}

def normalize_sub_lang(lang: str) -> str:
    """
    Normalize any user-saved language/locale code to a valid Veraflix API locale.
    The Veraflix API accepts: en, zh_CN, zh_TW, in_ID, ms, th, vi, es, pt, fr, ar
    Unknown codes fall back to 'en'.
    """
    if not lang:
        return 'en'
    l = lang.lower().replace('-', '_')
    # Indonesian variants -> in_ID
    if l in ('in_id', 'id_id', 'id', 'in', 'ind', 'indonesian', 'bahasa', 'bahasa_indonesia'):
        return 'in_ID'
    # Chinese Simplified
    if l in ('zh_cn', 'zh_hans', 'chs', 'chi'):
        return 'zh_CN'
    # Chinese Traditional
    if l in ('zh_tw', 'zh_hant', 'cht'):
        return 'zh_TW'
    # Malay
    if l in ('ms', 'msa', 'malay'):
        return 'ms'
    # Thai
    if l in ('th', 'tha', 'thai'):
        return 'th'
    # Vietnamese
    if l in ('vi', 'vie', 'vietnamese'):
        return 'vi'
    # Check direct match (may already be valid)
    if lang in _VERAFLIX_LOCALES:
        return lang
    # Strip locale suffix and try base language
    base = l.split('_')[0]
    base_map = {'en': 'en', 'es': 'es', 'pt': 'pt', 'fr': 'fr', 'ar': 'ar'}
    return base_map.get(base, 'en')

# Endpoints
@app.get("/watch/{token}", response_class=HTMLResponse)
async def watch_video(request: Request, token: str, dub: str = Query(None)):
    """
    Renders custom media player for a video item.
    """
    payload = decrypt_watch_token(token)
    if not payload:
        raise HTTPException(status_code=403, detail="Invalid or expired playback token")
        
    user_id = payload.get("user_id")
    movie_id = payload.get("movie_id")
    season = payload.get("season", 1)
    episode = payload.get("episode", 1)
    raw_sub_lang = payload.get("subtitle", "en")
    # Normalize to a valid Veraflix API locale code
    default_sub_lang = normalize_sub_lang(raw_sub_lang)
    
    # If a specific dub (audio language) websiteParam was selected, query that instead!
    website_param = dub if dub else movie_id
    
    # Fetch details with normalized locale via unified router
    media_type = payload.get("type", "drama")
    details = await fetch_media_detail(media_type, website_param, episode, default_sub_lang)
    if not details:
        raise HTTPException(status_code=404, detail="Media content not found")
        
    # Get last position from history
    hist = get_history_item(user_id, movie_id, season, episode)
    last_position = hist.last_position if hist else 0
    
    # Format qualities with secure proxy URLs
    qualities = []
    for q in details.get("qualities", []):
        q_url = q["url"]
        if q_url.startswith("moviebox_stream:"):
            from bot.scraper.moviebox_scraper import fetch_moviebox_stream
            parts = q_url.split(":")
            m_type = parts[1]
            detail_path = parts[2]
            episode_num = int(parts[3])
            resolution = int(parts[4])
            resolved = await fetch_moviebox_stream(m_type, detail_path, episode_num, resolution)
            if resolved:
                q_url = resolved
        elif q_url.startswith("pinedrama_stream:"):
            from bot.scraper.pinedrama_scraper import fetch_pinedrama_stream
            parts = q_url.split(":")
            c_id = parts[1]
            ep_num = int(parts[2])
            resolved = await fetch_pinedrama_stream(c_id, ep_num)
            if resolved:
                q_url = resolved
        elif q_url.startswith("dracinema_stream:"):
            from bot.scraper.dracinema_scraper import fetch_dracinema_stream
            parts = q_url.split(":")
            c_id = parts[1]
            ep_num = int(parts[2])
            resolved = await fetch_dracinema_stream(c_id, ep_num)
            if resolved:
                q_url = resolved
        elif q_url.startswith("drachin_stream:"):
            from bot.scraper.drachin_scraper import fetch_drachin_stream
            parts = q_url.split(":")
            c_id = parts[1]
            ep_num = int(parts[2])
            resolved = await fetch_drachin_stream(c_id, ep_num)
            if resolved:
                q_url = resolved
                
        encoded_q_url = encode_url(q_url)
        if "m3u8" in q_url.lower():
            proxy_url = f"/proxy/m3u8?url={encoded_q_url}&token={token}"
        else:
            proxy_url = f"/proxy/ts?url={encoded_q_url}"
            
        qualities.append({
            "title": q["title"],
            "url": q_url,
            "proxy_url": proxy_url,
            "is_active": q.get("is_active", False)
        })
        
    # Fallback default play link if quality list is empty
    if not qualities and details.get("default_play_link"):
        q_url = details["default_play_link"]
        if q_url.startswith("moviebox_stream:"):
            from bot.scraper.moviebox_scraper import fetch_moviebox_stream
            parts = q_url.split(":")
            m_type = parts[1]
            detail_path = parts[2]
            episode_num = int(parts[3])
            resolution = int(parts[4])
            resolved = await fetch_moviebox_stream(m_type, detail_path, episode_num, resolution)
            if resolved:
                q_url = resolved
        elif q_url.startswith("pinedrama_stream:"):
            from bot.scraper.pinedrama_scraper import fetch_pinedrama_stream
            parts = q_url.split(":")
            c_id = parts[1]
            ep_num = int(parts[2])
            resolved = await fetch_pinedrama_stream(c_id, ep_num)
            if resolved:
                q_url = resolved
        elif q_url.startswith("dracinema_stream:"):
            from bot.scraper.dracinema_scraper import fetch_dracinema_stream
            parts = q_url.split(":")
            c_id = parts[1]
            ep_num = int(parts[2])
            resolved = await fetch_dracinema_stream(c_id, ep_num)
            if resolved:
                q_url = resolved
        elif q_url.startswith("drachin_stream:"):
            from bot.scraper.drachin_scraper import fetch_drachin_stream
            parts = q_url.split(":")
            c_id = parts[1]
            ep_num = int(parts[2])
            resolved = await fetch_drachin_stream(c_id, ep_num)
            if resolved:
                q_url = resolved
                
        encoded_url = encode_url(q_url)
        if "m3u8" in q_url.lower():
            proxy_url = f"/proxy/m3u8?url={encoded_url}&token={token}"
        else:
            proxy_url = f"/proxy/ts?url={encoded_url}"
            
        qualities.append({
            "title": "AUTO",
            "url": q_url,
            "proxy_url": proxy_url,
            "is_active": True
        })
        
    # Format Next Episode URL and all episodes list
    next_episode_url = None
    episodes = details.get("episodes", [])
    current_ep_idx = -1
    formatted_episodes = []
    
    for i, ep in enumerate(episodes):
        try:
            ep_val = int(float(ep["title"]))
        except ValueError:
            dig = re.search(r'\d+', ep["title"])
            ep_val = int(dig.group(0)) if dig else 1
            
        if ep_val == episode:
            current_ep_idx = i
            
        # Pre-generate watch token and URL for each episode
        ep_payload = payload.copy()
        ep_payload["episode"] = ep_val
        ep_token = generate_watch_token(ep_payload)
        watch_url = f"/watch/{ep_token}"
        
        formatted_episodes.append({
            "title": ep["title"],
            "episode_num": ep_val,
            "url": watch_url,
            "is_active": (ep_val == episode)
        })
            
    prev_episode_url = None
    if current_ep_idx > 0:
        prev_ep = episodes[current_ep_idx - 1]
        prev_payload = payload.copy()
        try:
            prev_ep_val = int(float(prev_ep["title"]))
        except ValueError:
            dig = re.search(r'\d+', prev_ep["title"])
            prev_ep_val = int(dig.group(0)) if dig else 1
        prev_payload["episode"] = prev_ep_val
        prev_token = generate_watch_token(prev_payload)
        prev_episode_url = f"/watch/{prev_token}"

    next_episode_url = None
    if current_ep_idx != -1 and current_ep_idx + 1 < len(episodes):
        next_ep = episodes[current_ep_idx + 1]
        next_payload = payload.copy()
        try:
            next_ep_val = int(float(next_ep["title"]))
        except ValueError:
            dig = re.search(r'\d+', next_ep["title"])
            next_ep_val = int(dig.group(0)) if dig else 1
        next_payload["episode"] = next_ep_val
        next_token = generate_watch_token(next_payload)
        next_episode_url = f"/watch/{next_token}"
        
    # Determine active audio language
    active_audio = "original"
    for aud in details.get("audios", []):
        if aud["website_param"] == website_param:
            active_audio = aud["language"]
            
    response = render_template(request, "player.html", {
        "request": request,
        "name": details.get("name"),
        "score": details.get("score"),
        "season": season,
        "episode": episode,
        "genres": details.get("genres", []),
        "description": details.get("description"),
        "qualities": qualities,
        "subtitles": details.get("subtitles", []),
        "audios": details.get("audios", []),
        "active_audio": active_audio,
        "token": token,
        "user_id": user_id,
        "last_position": last_position,
        "default_sub": default_sub_lang,
        "prev_episode_url": prev_episode_url,
        "next_episode_url": next_episode_url,
        "episodes": formatted_episodes,
        "media_type": media_type
    })
    response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    return response

@app.get("/proxy/m3u8")
async def proxy_m3u8(url: str, token: str):
    """
    Secure proxy for .m3u8 files. Rewrites TS segment paths to route via proxy.
    """
    payload = decrypt_watch_token(token)
    if not payload:
        raise HTTPException(status_code=403, detail="Invalid streaming session")
        
    real_url = decode_url(url)
    
    # Resolve lazy SNSSB streams on-the-fly
    if real_url.startswith("snssb_stream:"):
        from bot.scraper.snssb.detail_scraper import fetch_snssb_stream
        parts = real_url.split(":")
        # snssb_stream:content_id:category:episode_id:definition
        content_id = parts[1]
        category = parts[2]
        episode_id = parts[3]
        definition = parts[4]
        
        resolved_stream = await fetch_snssb_stream(category, content_id, episode_id, definition)
        if not resolved_stream:
            raise HTTPException(status_code=502, detail="Failed to resolve SNSSB stream link")
        real_url = resolved_stream
    elif real_url.startswith("pinedrama_stream:"):
        from bot.scraper.pinedrama_scraper import fetch_pinedrama_stream
        parts = real_url.split(":")
        # pinedrama_stream:collection_id:episode_num
        c_id = parts[1]
        ep_num = int(parts[2])
        resolved_stream = await fetch_pinedrama_stream(c_id, ep_num)
        if not resolved_stream:
            raise HTTPException(status_code=502, detail="Failed to resolve PineDrama stream link")
        real_url = resolved_stream
    elif real_url.startswith("dracinema_stream:"):
        from bot.scraper.dracinema_scraper import fetch_dracinema_stream
        parts = real_url.split(":")
        # dracinema_stream:collection_id:episode_num
        c_id = parts[1]
        ep_num = int(parts[2])
        print(f"[PROXY_M3U8] Resolving Dracinema stream: collection={c_id}, episode={ep_num}")
        resolved_stream = await fetch_dracinema_stream(c_id, ep_num)
        if not resolved_stream:
            error_msg = f"Failed to resolve Dracinema stream for episode {ep_num}"
            print(f"[PROXY_M3U8] ERROR: {error_msg}")
            raise HTTPException(status_code=502, detail=error_msg)
        print(f"[PROXY_M3U8] Successfully resolved to: {resolved_stream[:150]}...")
        real_url = resolved_stream
    elif real_url.startswith("drachin_stream:"):
        from bot.scraper.drachin_scraper import fetch_drachin_stream
        parts = real_url.split(":")
        # drachin_stream:collection_id:episode_num
        c_id = parts[1]
        ep_num = int(parts[2])
        print(f"[PROXY_M3U8] Resolving Drachin stream: collection={c_id}, episode={ep_num}")
        resolved_stream = await fetch_drachin_stream(c_id, ep_num)
        if not resolved_stream:
            error_msg = f"Failed to resolve Drachin stream for episode {ep_num}"
            print(f"[PROXY_M3U8] ERROR: {error_msg}")
            raise HTTPException(status_code=502, detail=error_msg)
        print(f"[PROXY_M3U8] Successfully resolved to: {resolved_stream[:150]}...")
        real_url = resolved_stream
        
    # If the resolved url is actually an MP4 or non-m3u8 stream (e.g. from TikTok, Dramapops, etc.)
    if "m3u8" not in real_url.lower():
        from fastapi.responses import RedirectResponse
        encoded_real = encode_url(real_url)
        return RedirectResponse(url=f"/proxy/ts?url={encoded_real}", status_code=307)
    
    # Parse base URL to resolve relative TS paths
    parsed_base = urllib.parse.urlparse(real_url)
    base_path = os.path.dirname(parsed_base.path)
    base_origin = f"{parsed_base.scheme}://{parsed_base.netloc}"
    
    is_snssb = 'subplayts' in real_url.lower() or 'loklok' in real_url.lower() or 'snssb' in real_url.lower()
    if is_snssb:
        headers = {
            'User-Agent': 'okhttp/3.12.1',
            'clientType': 'android_tem3',
            'versionCode': '33',
            'lang': 'en',
            'deviceid': 'fe80::1'
        }
    else:
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/115.0.0.0 Safari/537.36',
            'Referer': 'https://minochinos.com/'
        }
        if 'googleusercontent' in real_url or 'turbosplayer' in real_url or 'turboviplay' in real_url:
            headers['Referer'] = 'https://emturbovid.com/'

    session = HttpClient.get_session()
    try:
        # Use longer timeout for playlist fetching
        async with session.get(real_url, headers=headers, timeout=aiohttp.ClientTimeout(total=None, sock_read=60)) as resp:
            if resp.status != 200:
                print(f"[PROXY_M3U8] Failed to fetch playlist: status={resp.status}, url={real_url[:100]}")
                raise HTTPException(status_code=502, detail="Failed to fetch playlist from source")
            content = await resp.text()
            print(f"[PROXY_M3U8] Successfully fetched playlist from {real_url[:100]}, length={len(content)}")
    except Exception as e:
        print(f"[PROXY_M3U8] Exception while fetching: {e}")
        raise HTTPException(status_code=502, detail=f"Source server unreachable: {e}")
            
    # Rewrite lines
    lines = content.splitlines()
    rewritten_lines = []
    
    for line in lines:
        line = line.strip()
        if not line:
            continue
            
        if line.startswith("#"):
            # Check for URI keys or alternative streams in master lists
            if 'URI="' in line:
                # e.g., #EXT-X-KEY:METHOD=AES-128,URI="key.key"
                # Or #EXT-X-MEDIA:TYPE=AUDIO,URI="audio.m3u8"
                # Rewrite keys and media playlists as well to proxy them safely
                uri_match = re.search(r'URI="([^"]+)"', line)
                if uri_match:
                    media_url = uri_match.group(1)
                    # Resolve relative path
                    if not media_url.startswith("http"):
                        media_url = urllib.parse.urljoin(f"{base_origin}{base_path}/", media_url)
                    encoded_media = encode_url(media_url)
                    
                    # If it's a playlist (.m3u8), route through /proxy/m3u8, otherwise /proxy/ts
                    if ".m3u8" in media_url.lower():
                        proxied_media_url = f"https://teamdl.web.id/proxy/m3u8?url={encoded_media}&token={token}"
                    else:
                        proxied_media_url = f"https://teamdl.web.id/proxy/ts?url={encoded_media}"
                    
                    line = line.replace(uri_match.group(1), proxied_media_url)
            rewritten_lines.append(line)
        else:
            # Resolving TS segment URL or Sub-playlist
            segment_url = line
            if not segment_url.startswith("http"):
                segment_url = urllib.parse.urljoin(f"{base_origin}{base_path}/", segment_url)
            encoded_segment = encode_url(segment_url)
            
            # Check if this is a nested m3u8 playlist (even if it's .aac.m3u8 or .mp4.m3u8)
            if ".m3u8" in segment_url.lower():
                rewritten_lines.append(f"https://teamdl.web.id/proxy/m3u8?url={encoded_segment}&token={token}")
            else:
                rewritten_lines.append(f"https://teamdl.web.id/proxy/ts?url={encoded_segment}")
            
    # Keep original #EXTM3U header if exists, otherwise add it
    if not any(line.startswith("#EXTM3U") for line in rewritten_lines):
        rewritten_lines.insert(0, "#EXTM3U")
    
    rewritten_playlist = "\n".join(rewritten_lines)
    
    # Debug: Log first few lines of rewritten playlist to check URLs
    preview_lines = rewritten_playlist.split('\n')[:15]
    print(f"[PROXY_M3U8] Rewritten playlist preview (first 15 lines):")
    for i, line in enumerate(preview_lines, 1):
        print(f"  {i}: {line}")
    
    # Add Content-Base header to help HLS.js understand absolute URL base
    response = Response(content=rewritten_playlist, media_type="application/x-mpegURL")
    response.headers["Content-Base"] = "https://teamdl.web.id/"
    return response

@app.get("/proxy/ts")
async def proxy_ts(url: str, request: Request):
    """
    Secure streaming proxy for TS segments, MP4 files, and key files with full Range support.
    """
    real_url = decode_url(url)
    print(f"[PROXY_TS] Decoded URL: {real_url[:150]}")
    
    if real_url.startswith("pinedrama_stream:"):
        from bot.scraper.pinedrama_scraper import fetch_pinedrama_stream
        parts = real_url.split(":")
        # pinedrama_stream:collection_id:episode_num
        c_id = parts[1]
        ep_num = int(parts[2])
        resolved_stream = await fetch_pinedrama_stream(c_id, ep_num)
        if not resolved_stream:
            raise HTTPException(status_code=502, detail="Failed to resolve PineDrama stream link")
        real_url = resolved_stream
    elif real_url.startswith("dracinema_stream:"):
        from bot.scraper.dracinema_scraper import fetch_dracinema_stream
        parts = real_url.split(":")
        # dracinema_stream:collection_id:episode_num
        c_id = parts[1]
        ep_num = int(parts[2])
        print(f"[PROXY_TS] Resolving Dracinema stream: collection={c_id}, episode={ep_num}")
        resolved_stream = await fetch_dracinema_stream(c_id, ep_num)
        if not resolved_stream:
            error_msg = f"Failed to resolve Dracinema stream for episode {ep_num}"
            print(f"[PROXY_TS] ERROR: {error_msg}")
            raise HTTPException(status_code=502, detail=error_msg)
        print(f"[PROXY_TS] Successfully resolved to: {resolved_stream[:150]}...")
        real_url = resolved_stream
    elif real_url.startswith("drachin_stream:"):
        from bot.scraper.drachin_scraper import fetch_drachin_stream
        parts = real_url.split(":")
        # drachin_stream:collection_id:episode_num
        c_id = parts[1]
        ep_num = int(parts[2])
        print(f"[PROXY_TS] Resolving Drachin stream: collection={c_id}, episode={ep_num}")
        resolved_stream = await fetch_drachin_stream(c_id, ep_num)
        if not resolved_stream:
            error_msg = f"Failed to resolve Drachin stream for episode {ep_num}"
            print(f"[PROXY_TS] ERROR: {error_msg}")
            raise HTTPException(status_code=502, detail=error_msg)
        print(f"[PROXY_TS] Successfully resolved to: {resolved_stream[:150]}...")
        real_url = resolved_stream
    
    is_snssb = 'subplayts' in real_url.lower() or 'loklok' in real_url.lower() or 'snssb' in real_url.lower()
    is_moviebox = 'hakunaymatata.com' in real_url.lower() or 'aoneroom.com' in real_url.lower()
    if is_snssb:
        headers = {
            'User-Agent': 'okhttp/3.12.1',
            'clientType': 'android_tem3',
            'versionCode': '33',
            'lang': 'en',
            'deviceid': 'fe80::1'
        }
    elif is_moviebox:
        headers = {
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:137.0) Gecko/20100101 Firefox/137.0",
            "Origin": "https://videodownloader.site/",
            "Referer": "https://videodownloader.site/"
        }
    else:
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/115.0.0.0 Safari/537.36',
            'Referer': 'https://minochinos.com/'
        }
        if 'googleusercontent' in real_url or 'turbosplayer' in real_url or 'turboviplay' in real_url:
            headers['Referer'] = 'https://emturbovid.com/'
            
    # Forward the Range header from the client request if present
    client_range = request.headers.get("range")
    if client_range:
        headers["Range"] = client_range
        
    is_mp4 = "mp4" in real_url.lower()
    media_type = "video/mp4" if is_mp4 else "video/MP2T"
    
    session = HttpClient.get_session()
    try:
        # Use longer timeout for streaming (300 seconds = 5 minutes for slow sources)
        resp = await session.get(real_url, headers=headers, timeout=aiohttp.ClientTimeout(total=None, sock_read=120))
        status_code = resp.status
        
        # Log non-200 status codes
        if status_code != 200 and status_code != 206:
            print(f"[PROXY_TS] Warning: status={status_code} for {real_url[:100]}")
        
        # Forward relevant headers from the source server
        response_headers = {}
        for h in ["Content-Range", "Accept-Ranges", "Content-Length", "Content-Type"]:
            if h in resp.headers:
                response_headers[h] = resp.headers[h]
                
        # Force correct Content-Type for MP4
        if is_mp4:
            response_headers["Content-Type"] = "video/mp4"
            response_headers["Accept-Ranges"] = "bytes"
            
        async def stream_generator():
            try:
                # Read in larger chunks (256KB) for smoother streaming
                async for chunk in resp.content.iter_chunked(262144):
                    if chunk:
                        yield chunk
            except asyncio.TimeoutError:
                print("Stream read timeout - client may have disconnected")
            except Exception as e:
                print(f"Error streaming chunk: {e}")
            finally:
                resp.close()
                
        return StreamingResponse(
            stream_generator(), 
            status_code=status_code, 
            headers=response_headers, 
            media_type=media_type
        )
    except Exception as e:
        print(f"Error proxying TS/MP4: {e}")
        raise HTTPException(status_code=502, detail=f"Proxy error: {e}")

@app.get("/proxy/sub")
async def proxy_sub(url: str):
    """
    CORS-friendly subtitle proxy that automatically converts SRT to WebVTT.
    """
    session = HttpClient.get_session()
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=None, sock_read=30)) as resp:
            if resp.status != 200:
                raise HTTPException(status_code=502, detail="Subtitles download failed")
            content = await resp.text(encoding="utf-8", errors="ignore")
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Source server unreachable: {e}")
            
    # Automatically convert SRT to WebVTT
    vtt_content = srt_to_vtt(content)
    return Response(content=vtt_content, media_type="text/vtt")

@app.post("/api/history/update")
async def update_history(req: HistoryUpdateRequest):
    """
    Updates watch progress database fields in real time from player.
    """
    payload = decrypt_watch_token(req.token)
    if not payload:
        raise HTTPException(status_code=403, detail="Invalid token")
        
    user_id = payload.get("user_id")
    movie_id = payload.get("movie_id")
    season = payload.get("season", 1)
    episode = payload.get("episode", 1)
    
    db_movie_id = f"china:{movie_id}" if payload.get("type") == "china" else (f"snssb:{movie_id}" if payload.get("type") == "snssb" else (f"pinedrama:{movie_id}" if payload.get("type") == "pinedrama" else (f"moviebox:{movie_id}" if payload.get("type") == "moviebox" else movie_id)))
    # Save to history
    update_watch_history(
        user_id=user_id,
        movie_id=db_movie_id,
        season=season,
        episode=episode,
        title=payload.get("title", "Title"),
        thumbnail=payload.get("thumbnail", ""),
        last_position=req.position,
        watch_time=req.position,
        quality=payload.get("quality", "AUTO")
    )
    
    # Award XP if completed (watch progress >= 90% of total duration)
    if req.duration > 0 and req.position >= req.duration * 0.9:
        db = get_db()
        try:
            user = db.query(User).filter(User.user_id == user_id).first()
            hist = db.query(WatchHistory).filter(
                WatchHistory.user_id == user_id,
                WatchHistory.movie_id == db_movie_id,
                WatchHistory.season == season,
                WatchHistory.episode == episode
            ).first()
            
            if user and hist and getattr(hist, 'xp_awarded', 0) == 0:
                user.xp = (user.xp or 0) + 100
                old_lvl = user.level or 1
                new_lvl = (user.xp // 100) + 1
                user.level = new_lvl
                hist.xp_awarded = 1
                db.commit()
                
                if new_lvl > old_lvl:
                    # Broadcast level up notification to the active watch room
                    room_code = None
                    for r_code, users in manager.active_connections.items():
                        if user_id in users:
                            room_code = r_code
                            break
                    if room_code:
                        username = user.username or f"User-{user_id}"
                        import asyncio
                        asyncio.create_task(manager.broadcast_to_room(room_code, {
                            "event": "system_message",
                            "message": f"🎉 {username} telah naik ke Level {new_lvl}!"
                        }))
        except Exception as e:
            print(f"Error checking level up: {e}")
        finally:
            db.close()
            
    return {"status": "ok"}

@app.post("/api/settings/update")
async def update_settings(req: SettingsUpdateRequest):
    """
    Updates user's subtitle or quality preferences in the database.
    """
    payload = decrypt_watch_token(req.token)
    if not payload:
        raise HTTPException(status_code=403, detail="Invalid token")
        
    user_id = payload.get("user_id")
    if user_id:
        if req.subtitle:
            # Map BCP47 code 'id' to DB code 'in_ID' for consistency
            db_sub = req.subtitle
            if db_sub == 'id':
                db_sub = 'in_ID'
            update_user_subtitle_lang(user_id, db_sub)
        if req.quality:
            update_user_quality(user_id, req.quality)
            
    return {"status": "ok"}


@app.get("/avatar/{user_id}")
async def get_user_avatar(user_id: int, username: str = "U"):
    # Target path in cache
    cache_dir = "bot/web_player/static/avatars"
    os.makedirs(cache_dir, exist_ok=True)
    avatar_path = os.path.join(cache_dir, f"{user_id}.jpg")
    
    # If cache exists and is fresh (e.g. < 1 day)
    import time
    if os.path.exists(avatar_path) and (time.time() - os.path.getmtime(avatar_path) < 86400):
        return FileResponse(avatar_path)
        
    # Otherwise try fetching from Telegram API
    bot_token = os.getenv("BOT_TOKEN")
    if bot_token and bot_token != "default_secret_key_placeholder_12345":
        session = HttpClient.get_session()
        try:
            # 1. Get user profile photos
            photos_url = f"https://api.telegram.org/bot{bot_token}/getUserProfilePhotos?user_id={user_id}&limit=1"
            async with session.get(photos_url, timeout=5) as resp:
                if resp.status == 200:
                    res_data = await resp.json()
                    if res_data.get("ok") and res_data["result"]["total_count"] > 0:
                        # Get smallest size of first photo
                        photo_sizes = res_data["result"]["photos"][0]
                        file_id = photo_sizes[0]["file_id"]
                        
                        # 2. Get file path
                        file_url = f"https://api.telegram.org/bot{bot_token}/getFile?file_id={file_id}"
                        async with session.get(file_url, timeout=5) as file_resp:
                            if file_resp.status == 200:
                                file_data = await file_resp.json()
                                if file_data.get("ok"):
                                    file_path = file_data["result"]["file_path"]
                                    
                                    # 3. Download file
                                    download_url = f"https://api.telegram.org/file/bot{bot_token}/{file_path}"
                                    async with session.get(download_url, timeout=10) as img_resp:
                                        if img_resp.status == 200:
                                            with open(avatar_path, "wb") as f:
                                                f.write(await img_resp.read())
                                            return FileResponse(avatar_path)
        except Exception as e:
            print(f"Error downloading avatar: {e}")
            
    # Serve fallback SVG avatar if download fails or doesn't exist
    # Draw initials from username
    initials = username[0].upper() if username else "U"
    svg_content = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">
      <defs>
        <linearGradient id="grad" x1="0%" y1="0%" x2="100%" y2="100%">
          <stop offset="0%" style="stop-color:#FFDA22;stop-opacity:1" />
          <stop offset="100%" style="stop-color:#FF7735;stop-opacity:1" />
        </linearGradient>
      </defs>
      <circle cx="50" cy="50" r="50" fill="url(#grad)" />
      <text x="50%" y="54%" dominant-baseline="middle" text-anchor="middle" font-family="'Outfit', sans-serif" font-size="45" font-weight="800" fill="#0d0d0d">{initials}</text>
    </svg>"""
    return Response(content=svg_content, media_type="image/svg+xml")

@app.get("/room/{room_code}", response_class=HTMLResponse)
async def watch_room(request: Request, room_code: str, token: str = Query(...)):
    """
    Renders custom media player for a Watch Party (Nobar) session.
    """
    payload = decrypt_watch_token(token)
    if not payload:
        raise HTTPException(status_code=403, detail="Invalid playback token")

    # Guard: dummy tokens issued for the rooms list page cannot open a room
    if payload.get("movie_id") == "rooms_list":
        from fastapi.responses import RedirectResponse
        return RedirectResponse(url=f"/rooms?token={token}", status_code=302)

    room = get_watch_room(room_code)
    if not room:
        raise HTTPException(status_code=404, detail="Watch Room not found")
        
    user_id = payload.get("user_id")
    movie_id = room.movie_id
    season = room.season
    episode = room.episode
    
    # Normalize subtitle language for the room
    raw_room_sub = room.subtitle_language or payload.get("subtitle", "en")
    room_sub_lang = normalize_sub_lang(raw_room_sub)
    
    media_type = payload.get("type", "drama")
    if media_type == "china":
        clean_movie_id = movie_id.replace("china:", "") if movie_id.startswith("china:") else movie_id
        details = await fetch_china_drama_detail(clean_movie_id)
        if not details:
            return render_template(request, "error.html", {
                "request": request,
                "title": "Gagal Memuat Drama",
                "message": "Server sumber sedang tidak merespon atau koneksi terputus. Halaman akan otomatis mencoba ulang.",
                "detail": f"fetch_china_drama_detail('{clean_movie_id}') returned empty"
            }, status_code=503)
        
        episodes = details.get("episodes", [])
        current_ep_slug = ""
        for ep in episodes:
            if str(ep["title"]) == str(episode):
                current_ep_slug = ep["id"]
                break
        if not current_ep_slug and len(episodes) > 0:
            try:
                idx = int(episode) - 1
                if 0 <= idx < len(episodes):
                    current_ep_slug = episodes[idx]["id"]
                else:
                    current_ep_slug = episodes[0]["id"]
            except ValueError:
                current_ep_slug = episodes[0]["id"]
                
        direct_m3u8 = ""
        if current_ep_slug:
            servers = await fetch_china_episode_sources(current_ep_slug)
            for srv in servers:
                extracted = await extract_direct_m3u8(srv["iframe_url"])
                if extracted and await is_stream_url_live(extracted):
                    direct_m3u8 = extracted
                    break
        if not direct_m3u8:
            return render_template(request, "error.html", {
                "request": request,
                "title": "Gagal Memuat Stream",
                "message": "Tidak dapat mengekstrak URL streaming dari server sumber. Halaman akan otomatis mencoba ulang.",
                "detail": f"extract_direct_m3u8 failed for episode {episode}"
            }, status_code=503)
            
        encoded_m3u8 = encode_url(direct_m3u8)
        proxy_m3u8_url = f"/proxy/china/m3u8?url={encoded_m3u8}&token={token}"
        
        qualities = [{
            "title": "AUTO",
            "url": direct_m3u8,
            "proxy_url": proxy_m3u8_url,
            "is_active": True
        }]
    else:
        # Fetch details with normalized locale via unified router
        clean_movie_id = movie_id
        for prefix in ["snssb:", "china:", "moviebox:", "pinedrama:", "dracinema:", "drachin:", "ca3d:"]:
            if clean_movie_id.startswith(prefix):
                clean_movie_id = clean_movie_id.replace(prefix, "")
        details = await fetch_media_detail(media_type, clean_movie_id, episode, room_sub_lang)
        if not details:
            raise HTTPException(status_code=404, detail="Media content not found")
            
        # Format qualities with secure proxy URLs
        qualities = []
        for q in details.get("qualities", []):
            q_url = q["url"]
            if q_url.startswith("moviebox_stream:"):
                from bot.scraper.moviebox_scraper import fetch_moviebox_stream
                parts = q_url.split(":")
                m_type = parts[1]
                detail_path = parts[2]
                episode_num = int(parts[3])
                resolution = int(parts[4])
                resolved = await fetch_moviebox_stream(m_type, detail_path, episode_num, resolution)
                if resolved:
                    q_url = resolved
            elif q_url.startswith("pinedrama_stream:"):
                from bot.scraper.pinedrama_scraper import fetch_pinedrama_stream
                parts = q_url.split(":")
                c_id = parts[1]
                ep_num = int(parts[2])
                resolved = await fetch_pinedrama_stream(c_id, ep_num)
                if resolved:
                    q_url = resolved
            elif q_url.startswith("dracinema_stream:"):
                from bot.scraper.dracinema_scraper import fetch_dracinema_stream
                parts = q_url.split(":")
                c_id = parts[1]
                ep_num = int(parts[2])
                resolved = await fetch_dracinema_stream(c_id, ep_num)
                if resolved:
                    q_url = resolved
            elif q_url.startswith("drachin_stream:"):
                from bot.scraper.drachin_scraper import fetch_drachin_stream
                parts = q_url.split(":")
                c_id = parts[1]
                ep_num = int(parts[2])
                resolved = await fetch_drachin_stream(c_id, ep_num)
                if resolved:
                    q_url = resolved
                    
            encoded_q_url = encode_url(q_url)
            if "mp4" in q_url.lower():
                proxy_url = f"/proxy/ts?url={encoded_q_url}"
            else:
                proxy_url = f"/proxy/m3u8?url={encoded_q_url}&token={token}"
                
            qualities.append({
                "title": q["title"],
                "url": q_url,
                "proxy_url": proxy_url,
                "is_active": q.get("is_active", False)
            })
            
        if not qualities and details.get("default_play_link"):
            q_url = details["default_play_link"]
            if q_url.startswith("moviebox_stream:"):
                from bot.scraper.moviebox_scraper import fetch_moviebox_stream
                parts = q_url.split(":")
                m_type = parts[1]
                detail_path = parts[2]
                episode_num = int(parts[3])
                resolution = int(parts[4])
                resolved = await fetch_moviebox_stream(m_type, detail_path, episode_num, resolution)
                if resolved:
                    q_url = resolved
            elif q_url.startswith("pinedrama_stream:"):
                from bot.scraper.pinedrama_scraper import fetch_pinedrama_stream
                parts = q_url.split(":")
                c_id = parts[1]
                ep_num = int(parts[2])
                resolved = await fetch_pinedrama_stream(c_id, ep_num)
                if resolved:
                    q_url = resolved
            elif q_url.startswith("dracinema_stream:"):
                from bot.scraper.dracinema_scraper import fetch_dracinema_stream
                parts = q_url.split(":")
                c_id = parts[1]
                ep_num = int(parts[2])
                resolved = await fetch_dracinema_stream(c_id, ep_num)
                if resolved:
                    q_url = resolved
            elif q_url.startswith("drachin_stream:"):
                from bot.scraper.drachin_scraper import fetch_drachin_stream
                parts = q_url.split(":")
                c_id = parts[1]
                ep_num = int(parts[2])
                resolved = await fetch_drachin_stream(c_id, ep_num)
                if resolved:
                    q_url = resolved
                    
            encoded_url = encode_url(q_url)
            if "mp4" in q_url.lower():
                proxy_url = f"/proxy/ts?url={encoded_url}"
            else:
                proxy_url = f"/proxy/m3u8?url={encoded_url}&token={token}"
                
            qualities.append({
                "title": "AUTO",
                "url": q_url,
                "proxy_url": proxy_url,
                "is_active": True
            })
        
    # Get host user details
    host_user = get_or_create_user(room.host_user_id)
    host_username = host_user.username or f"User-{room.host_user_id}"

    user = get_or_create_user(user_id)
    username = user.username or f"User-{user_id}"
    is_host = (user_id == room.host_user_id)

    # Check if user is admin or owner (can close any room)
    user_role_str = (user.role or 'user').strip().lower()
    is_admin_or_owner = user_role_str in ('owner', 'admin')

    # Build rooms list URL for JS redirect after room close
    rooms_list_url = f"/rooms?token={token}"

    formatted_episodes = []
    current_ep_idx = -1
    for idx, ep in enumerate(details.get("episodes", [])):
        ep_title = str(ep.get("title", idx + 1))
        try:
            ep_num = int(float(ep_title))
        except ValueError:
            dig = re.search(r'\d+', ep_title)
            ep_num = int(dig.group(0)) if dig else idx + 1

        ep_payload = payload.copy()
        ep_payload["episode"] = ep_num
        ep_token = generate_watch_token(ep_payload)

        is_active_ep = str(ep_num) == str(episode) or ep_title == str(episode)
        if is_active_ep:
            current_ep_idx = idx

        formatted_episodes.append({
            "title": ep_title,
            "episode_num": ep_num,
            "url": f"/room/{room_code}?token={ep_token}",
            "is_active": is_active_ep
        })

    prev_episode_url = ""
    next_episode_url = ""
    if current_ep_idx > 0:
        prev_episode_url = formatted_episodes[current_ep_idx - 1]["url"]
    if current_ep_idx != -1 and current_ep_idx + 1 < len(formatted_episodes):
        next_episode_url = formatted_episodes[current_ep_idx + 1]["url"]

    response = render_template(request, "room_player.html", {
        "request": request,
        "room_code": room_code,
        "name": details.get("name"),
        "season": season,
        "episode": episode,
        "qualities": qualities,
        "subtitles": details.get("subtitles", []),
        "audios": details.get("audios", []),
        "active_audio": room.audio_language or "original",
        "token": token,
        "is_host": is_host,
        "is_admin_or_owner": is_admin_or_owner,
        "rooms_list_url": rooms_list_url,
        "host_username": host_username,
        "user_id": user_id,
        "username": username,
        "default_sub": room_sub_lang,
        "initial_time": room.current_time,
        "last_position": room.current_time,
        "prev_episode_url": prev_episode_url,
        "next_episode_url": next_episode_url,
        "episodes": formatted_episodes,
        "media_type": payload.get("type", "drama")
    })
    response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    return response

def get_user_tier(user_id: int) -> str:
    user = get_or_create_user(user_id)
    role = (user.role or "user").strip().lower() if user else "user"
    if role == "owner":
        return "LEGEND"
    elif role == "admin":
        return "TOP 1"
    elif role == "vip":
        return "VIP"
    else:
        return "NEW"

@app.websocket("/ws/room/{room_code}")
async def room_websocket(websocket: WebSocket, room_code: str, token: str = Query(...)):
    payload = decrypt_watch_token(token)
    if not payload:
        await websocket.close(code=4003)
        return
        
    user_id = payload.get("user_id")
    user = get_or_create_user(user_id)
    username = user.username or f"User-{user_id}"
    
    room = get_watch_room(room_code)
    if not room:
        await websocket.close(code=4004)
        return
        
    # Connect
    await manager.connect(room_code, user_id, websocket)
    add_room_member(room_code, user_id, username)
    
    # helper function to build member details list
    def get_serialized_members():
        m_list = get_room_members(room_code)
        return [{"user_id": m.user_id, "username": m.username, "is_active": m.is_active == 1, "level": get_user_level(m.user_id)} for m in m_list]
        
    # Broadcast member list change
    await manager.broadcast_to_room(room_code, {
        "event": "member_update",
        "members": get_serialized_members(),
        "host_id": room.host_user_id
    })
    
    # Send historical chats to the newly connected user
    chats = get_room_chat_history(room_code, limit=50)
    for chat in chats:
        await manager.send_personal_message({
            "event": "chat_message",
            "user_id": chat.user_id,
            "username": chat.username,
            "message": chat.message,
            "tier": get_user_tier(chat.user_id),
            "level": get_user_level(chat.user_id),
            "self": chat.user_id == user_id
        }, websocket)

    # Send personal system reminder to the user who just connected (with a 30-minute cooldown)
    import time
    now_time = time.time()
    if not hasattr(app, "last_system_reminders"):
        app.last_system_reminders = {}
    
    last_sent = app.last_system_reminders.get((room_code, user_id), 0)
    if now_time - last_sent >= 1800:  # 30 minutes
        await manager.send_personal_message({
            "event": "system_message",
            "message": "⚠️ System Reminder\n\nPlease follow community rules. Spam, harassment, explicit sexual content, illegal activities, and harmful content are not allowed. Violations may result in content filtering or account restrictions."
        }, websocket)
        app.last_system_reminders[(room_code, user_id)] = now_time

    # Broadcast join notification to other users in the room
    await manager.broadcast_to_room(room_code, {
        "event": "system_message",
        "message": f"👋 {username} bergabung dalam Nobar."
    }, exclude_user_id=user_id)
        
    try:
        while True:
            data = await websocket.receive_text()
            message = json.loads(data)
            ev = message.get("event")
            
            if ev == "get_sync_state":
                # Refresh room metadata from DB
                room_ref = get_watch_room(room_code)
                await manager.send_personal_message({
                    "event": "sync_state",
                    "is_playing": bool(room_ref.is_playing),
                    "current_time": room_ref.current_time
                }, websocket)
                
            elif ev in ["play", "pause", "seek", "sync_time"]:
                # Realtime synchronization events (only accepted if host triggers them)
                if user_id == room.host_user_id:
                    t = message.get("time", 0)
                    is_playing = (ev == "play" or (ev == "sync_time" and room.is_playing == 1))
                    
                    update_room_playback(room_code, current_time=t, is_playing=is_playing)
                    
                    # Broadcast to everyone else in the room
                    await manager.broadcast_to_room(room_code, {
                        "event": ev,
                        "time": t
                    }, exclude_user_id=user_id)
                    
            elif ev == "change_episode":
                if user_id == room.host_user_id:
                    raw_ep = message.get("episode")
                    try:
                        ep_num = int(raw_ep) if raw_ep is not None else 1
                    except (ValueError, TypeError):
                        ep_num = 1
                    # Update room episode and reset playback in DB
                    update_room_episode(room_code, ep_num)
                    
                    # Broadcast change_episode to everyone in the room (including host to trigger reload)
                    await manager.broadcast_to_room(room_code, {
                        "event": "change_episode",
                        "episode": ep_num
                    })
                    
            elif ev == "chat":
                msg_text = message.get("message", "")
                reply_to = message.get("reply_to")
                if msg_text.strip():
                    user_tier = get_user_tier(user_id)
                    is_admin_or_owner = user_tier in ["TOP 1", "LEGEND"]
                    
                    censored_msg = msg_text
                    is_censored = False
                    if not is_admin_or_owner:
                        censored_msg, is_censored = moderator.censor_text(msg_text, user_id, username, room_code)
                    
                    save_chat_message(room_code, user_id, username, censored_msg)
                    
                    # Broadcast chat message to all connected screens
                    broadcast_payload = {
                        "event": "chat_message",
                        "user_id": user_id,
                        "username": username,
                        "message": censored_msg,
                        "tier": user_tier,
                        "level": get_user_level(user_id),
                        "self": False
                    }
                    if reply_to:
                        broadcast_payload["reply_to"] = reply_to
                        
                    await manager.broadcast_to_room(room_code, broadcast_payload, exclude_user_id=user_id)
                    
                    # Send self confirmation
                    self_payload = {
                        "event": "chat_message",
                        "user_id": user_id,
                        "username": username,
                        "message": censored_msg,
                        "tier": user_tier,
                        "level": get_user_level(user_id),
                        "self": True
                    }
                    if reply_to:
                        self_payload["reply_to"] = reply_to
                        
                    await manager.send_personal_message(self_payload, websocket)
                    
                    if is_censored:
                        await manager.send_personal_message({
                            "event": "system_message",
                            "message": "⚠️ Sebagian isi pesan Anda telah disensor karena melanggar aturan komunitas."
                        }, websocket)
                    
            elif ev == 'voice_join':
                # Track voice participant and notify others
                if not hasattr(manager, 'voice_participants'):
                    manager.voice_participants = {}
                if room_code not in manager.voice_participants:
                    manager.voice_participants[room_code] = {}
                manager.voice_participants[room_code][user_id] = username
                await manager.broadcast_to_room(room_code, {
                    'event': 'voice_participants',
                    'participants': manager.voice_participants.get(room_code, {})
                })

            elif ev == 'voice_leave':
                if hasattr(manager, 'voice_participants') and room_code in manager.voice_participants:
                    manager.voice_participants[room_code].pop(user_id, None)
                await manager.broadcast_to_room(room_code, {
                    'event': 'voice_participants',
                    'participants': manager.voice_participants.get(room_code, {})
                })

            elif ev == 'voice_offer':
                target_id = message.get('target_user_id')
                if target_id:
                    await manager.send_to_user(room_code, int(target_id), {
                        'event': 'voice_offer',
                        'sdp': message.get('sdp'),
                        'from_user_id': user_id,
                        'from_username': username
                    })

            elif ev == 'voice_answer':
                target_id = message.get('target_user_id')
                if target_id:
                    await manager.send_to_user(room_code, int(target_id), {
                        'event': 'voice_answer',
                        'sdp': message.get('sdp'),
                        'from_user_id': user_id
                    })

            elif ev == 'voice_ice':
                target_id = message.get('target_user_id')
                if target_id:
                    await manager.send_to_user(room_code, int(target_id), {
                        'event': 'voice_ice',
                        'candidate': message.get('candidate'),
                        'from_user_id': user_id
                    })

            elif ev == 'get_voice_prefs':
                prefs = get_voice_preferences(user_id)
                await manager.send_personal_message({
                    'event': 'voice_prefs',
                    'preferences': {str(k): v for k, v in prefs.items()}
                }, websocket)

            elif ev == 'set_voice_pref':
                target_id = message.get('target_user_id')
                volume = message.get('volume_level', 1.0)
                if target_id:
                    set_voice_preference(user_id, int(target_id), float(volume))

            elif ev == 'join_request_response':
                # Only the host can respond to join requests
                if user_id == room.host_user_id:
                    req_id = message.get('request_id')
                    action = message.get('action', 'reject')  # 'accept' or 'reject'
                    if req_id and req_id in _pending_join_requests:
                        req = _pending_join_requests[req_id]
                        if req['room_code'] == room_code:
                            req['status'] = 'accepted' if action == 'accept' else 'rejected'
                            req['expires_at'] = _time.time() + 60  # keep result 60s for polling

            elif ev == 'close_room':
                # Host OR admin/owner can dissolve the room
                is_admin_closer = False
                closer_user = get_or_create_user(user_id)
                closer_role = (closer_user.role or 'user').strip().lower()
                if closer_role in ('owner', 'admin'):
                    is_admin_closer = True

                if user_id == room.host_user_id or is_admin_closer:
                    # Broadcast room_closed to everyone first
                    await manager.broadcast_to_room(room_code, {
                        'event': 'room_closed',
                        'reason': 'Host membubarkan room.' if user_id == room.host_user_id else 'Admin menutup room ini.'
                    })
                    # Delete from DB
                    delete_watch_room(room_code)

    except WebSocketDisconnect:
        manager.disconnect(room_code, user_id)
        set_member_active_status(room_code, user_id, False)

        # Clean up voice participants
        if hasattr(manager, 'voice_participants') and room_code in manager.voice_participants:
            manager.voice_participants[room_code].pop(user_id, None)
            await manager.broadcast_to_room(room_code, {
                'event': 'voice_participants',
                'participants': manager.voice_participants.get(room_code, {})
            })

        # ── Auto-disband: if no active members remain, close the room ──
        remaining = count_active_members(room_code)
        if remaining == 0:
            # Small grace delay: check again in 10s to avoid false-positive on page reload
            import asyncio
            await asyncio.sleep(10)
            # Re-check after delay (user might have reconnected)
            remaining_after = count_active_members(room_code)
            if remaining_after == 0:
                # Room is truly empty — broadcast close then delete
                await manager.broadcast_to_room(room_code, {
                    'event': 'room_closed',
                    'reason': 'Room otomatis dibubarkan karena tidak ada anggota yang tersisa.'
                })
                delete_watch_room(room_code)
                return  # Done, skip member_update broadcast

        # Broadcast member list change to remaining members
        await manager.broadcast_to_room(room_code, {
            "event": "member_update",
            "members": get_serialized_members(),
            "host_id": room.host_user_id
        })

@app.get("/china/watch/{token}", response_class=HTMLResponse)
async def watch_china_video(request: Request, token: str):
    """
    Renders custom media player for a Chinese drama episode.
    """
    payload = decrypt_watch_token(token)
    if not payload:
        raise HTTPException(status_code=403, detail="Invalid or expired playback token")
        
    user_id = payload.get("user_id")
    movie_id = payload.get("movie_id")
    episode = payload.get("episode", 1)
    
    # Fetch drama details
    details = await fetch_china_drama_detail(movie_id)
    if not details:
        return render_template(request, "error.html", {
            "request": request,
            "title": "Gagal Memuat Drama",
            "message": "Server sumber sedang tidak merespon atau koneksi terputus. Halaman akan otomatis mencoba ulang.",
            "detail": f"fetch_china_drama_detail('{movie_id}') returned empty"
        }, status_code=503)
        
    # Cache detail in SQLite DB
    upsert_china_drama(
        drama_id=movie_id,
        title=details["name"],
        china_title=details["china_title"],
        description=details["description"],
        genre=",".join(details["genres"]),
        status=details["status"],
        episode_count=len(details["episodes"]),
        poster=details["cover_vertical"]
    )
    
    episodes = details.get("episodes", [])
    
    # Find matching episode slug
    current_ep_slug = ""
    for ep in episodes:
        if str(ep["title"]) == str(episode):
            current_ep_slug = ep["id"]
            break
            
    if not current_ep_slug and len(episodes) > 0:
        try:
            idx = int(episode) - 1
            if 0 <= idx < len(episodes):
                current_ep_slug = episodes[idx]["id"]
            else:
                current_ep_slug = episodes[0]["id"]
        except ValueError:
            current_ep_slug = episodes[0]["id"]
            
    # Fetch streaming links for this episode
    servers = await fetch_china_episode_sources(current_ep_slug)
    if not servers:
        return render_template(request, "error.html", {
            "request": request,
            "title": "Gagal Memuat Episode",
            "message": "Tidak dapat memuat sumber streaming untuk episode ini. Halaman akan otomatis mencoba ulang.",
            "detail": f"fetch_china_episode_sources('{current_ep_slug}') returned empty"
        }, status_code=503)
        
    # Extract direct m3u8
    direct_m3u8 = ""
    for srv in servers:
        extracted = await extract_direct_m3u8(srv["iframe_url"])
        if extracted and await is_stream_url_live(extracted):
            direct_m3u8 = extracted
            break
            
    if not direct_m3u8:
        return render_template(request, "error.html", {
            "request": request,
            "title": "Gagal Memuat Stream",
            "message": "Tidak dapat mengekstrak URL streaming dari server sumber. Halaman akan otomatis mencoba ulang.",
            "detail": f"extract_direct_m3u8 failed for episode {episode}"
        }, status_code=503)
        
    # Format secure proxy URL
    encoded_m3u8 = encode_url(direct_m3u8)
    proxy_m3u8_url = f"/proxy/china/m3u8?url={encoded_m3u8}&token={token}"
    
    qualities = [{
        "title": "AUTO",
        "url": direct_m3u8,
        "proxy_url": proxy_m3u8_url,
        "is_active": True
    }]
    
    # Retrieve last position history
    hist = get_history_item(user_id, f"china:{movie_id}", 1, episode)
    last_position = hist.last_position if hist else 0
    
    # Format Next Episode URL & Episodes List
    next_episode_url = None
    current_ep_idx = -1
    formatted_episodes = []
    
    for i, ep in enumerate(episodes):
        try:
            ep_val = int(float(ep["title"]))
        except ValueError:
            dig = re.search(r'\d+', ep["title"])
            ep_val = int(dig.group(0)) if dig else 1
            
        if str(ep["title"]) == str(episode):
            current_ep_idx = i
            
        # Pre-generate watch token and URL for each episode in Chinese drama route
        ep_payload = payload.copy()
        ep_payload["episode"] = ep_val
        ep_token = generate_watch_token(ep_payload)
        watch_url = f"/china/watch/{ep_token}"
        
        formatted_episodes.append({
            "title": ep["title"],
            "episode_num": ep_val,
            "url": watch_url,
            "is_active": (str(ep["title"]) == str(episode))
        })
            
    if current_ep_idx != -1 and current_ep_idx + 1 < len(episodes):
        next_ep = episodes[current_ep_idx + 1]
        next_payload = payload.copy()
        try:
            next_payload["episode"] = int(next_ep["title"])
        except ValueError:
            next_payload["episode"] = current_ep_idx + 2
        next_token = generate_watch_token(next_payload)
        next_episode_url = f"/china/watch/{next_token}"
        
    response = render_template(request, "player.html", {
        "request": request,
        "name": f"{details.get('name')} - Episode {episode}",
        "score": details.get("score"),
        "season": 1,
        "episode": episode,
        "genres": details.get("genres", []),
        "description": details.get("description"),
        "qualities": qualities,
        "subtitles": [],
        "audios": [],
        "active_audio": "original",
        "token": token,
        "user_id": user_id,
        "last_position": last_position,
        "default_sub": "id",
        "next_episode_url": next_episode_url,
        "episodes": formatted_episodes,
        "media_type": "drachin"
    })
    response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    return response


@app.get("/proxy/china/m3u8")
async def proxy_china_m3u8(url: str, token: str):
    """
    Secure proxy for China Drama .m3u8 playlists.
    """
    payload = decrypt_watch_token(token)
    if not payload:
        raise HTTPException(status_code=403, detail="Invalid streaming session")
        
    real_url = decode_url(url)
    parsed_base = urllib.parse.urlparse(real_url)
    base_path = os.path.dirname(parsed_base.path)
    base_origin = f"{parsed_base.scheme}://{parsed_base.netloc}"
    
    session = HttpClient.get_session()
    try:
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
            'Referer': 'https://minochinos.com/'
        }
        if 'googleusercontent' in real_url or 'turbosplayer' in real_url or 'turboviplay' in real_url:
            headers['Referer'] = 'https://emturbovid.com/'
            
        async with session.get(real_url, headers=headers, timeout=10) as resp:
            if resp.status != 200:
                raise HTTPException(status_code=502, detail="Failed to fetch playlist from source")
            content = await resp.text()
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Source server unreachable: {e}")
            
    lines = content.splitlines()
    rewritten_lines = []
    
    for line in lines:
        line = line.strip()
        if not line:
            continue
            
        if line.startswith("#"):
            if 'URI="' in line:
                uri_match = re.search(r'URI="([^"]+)"', line)
                if uri_match:
                    key_url = uri_match.group(1)
                    if not key_url.startswith("http"):
                        key_url = urllib.parse.urljoin(f"{base_origin}{base_path}/", key_url)
                    encoded_key = encode_url(key_url)
                    proxied_key_url = f"/proxy/china/ts?url={encoded_key}"
                    line = line.replace(uri_match.group(1), proxied_key_url)
            rewritten_lines.append(line)
        else:
            segment_url = line
            if not segment_url.startswith("http"):
                segment_url = urllib.parse.urljoin(f"{base_origin}{base_path}/", segment_url)
            encoded_segment = encode_url(segment_url)
            if ".m3u8" in segment_url or "m3u8" in segment_url.lower():
                rewritten_lines.append(f"/proxy/china/m3u8?url={encoded_segment}&token={token}")
            else:
                rewritten_lines.append(f"/proxy/china/ts?url={encoded_segment}")
            
    rewritten_playlist = "\n".join(rewritten_lines)
    return Response(content=rewritten_playlist, media_type="application/x-mpegURL")


@app.get("/proxy/china/ts")
async def proxy_china_ts(url: str):
    """
    Secure TS segment proxy for China Drama.
    """
    real_url = decode_url(url)
    session = HttpClient.get_session()
    async def stream_generator():
        try:
            headers = {
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
                'Referer': 'https://minochinos.com/'
            }
            if 'googleusercontent' in real_url or 'turbosplayer' in real_url or 'turboviplay' in real_url:
                headers['Referer'] = 'https://emturbovid.com/'
                
            async with session.get(real_url, headers=headers, timeout=30) as resp:
                if resp.status == 200:
                    buffer = bytearray()
                    stripped = False
                    async for chunk, _ in resp.content.iter_chunks():
                        if not stripped:
                            buffer.extend(chunk)
                            if len(buffer) >= 4096:
                                if buffer.startswith(b'\x89PNG'):
                                    ts_start = -1
                                    iend_pos = buffer.find(b'IEND')
                                    start_search = iend_pos + 8 if iend_pos != -1 else 0
                                    for offset in range(start_search, len(buffer) - 376):
                                        if buffer[offset] == 0x47 and buffer[offset + 188] == 0x47 and buffer[offset + 376] == 0x47:
                                            ts_start = offset
                                            break
                                    if ts_start != -1:
                                        yield bytes(buffer[ts_start:])
                                        stripped = True
                                        buffer.clear()
                                    else:
                                        # Keep buffering
                                        pass
                                else:
                                    # Standard TS segment
                                    yield bytes(buffer)
                                    stripped = True
                                    buffer.clear()
                            else:
                                # Keep buffering to reach 4096 bytes threshold
                                pass
                        else:
                            yield chunk
                            
                    # Clean up remaining buffer if stream ended before threshold or was not stripped
                    if not stripped and len(buffer) > 0:
                        if buffer.startswith(b'\x89PNG'):
                            ts_start = -1
                            for offset in range(0, len(buffer)):
                                if buffer[offset] == 0x47:
                                    is_sync = True
                                    step = 188
                                    while offset + step < len(buffer):
                                        if buffer[offset + step] != 0x47:
                                            is_sync = False
                                            break
                                        step += 188
                                    if is_sync:
                                        ts_start = offset
                                        break
                            if ts_start != -1:
                                yield bytes(buffer[ts_start:])
                            else:
                                yield bytes(buffer)
                        else:
                            yield bytes(buffer)
        except Exception as e:
            print(f"Error streaming China TS chunk: {e}")
                
    return StreamingResponse(stream_generator(), media_type="video/MP2T")

@app.get("/api/user/devices")
async def get_user_devices_api(user_id: int):
    """
    Returns user paired devices for the Cast UI panel.
    """
    from bot.database.db_helper import get_user_devices
    devices = get_user_devices(user_id)
    return [{"id": d.id, "name": d.device_name, "code": d.pair_code} for d in devices]


# ==========================================
# PERSONAL STREAMING & TV CAST SYSTEM
# ==========================================

class TVSessionManager:
    def __init__(self):
        # Maps pair_code -> {"receiver": WebSocket, "controllers": Set[WebSocket], "status": Dict}
        self.sessions = {}
        # Maps user_id -> pair_code (active casting target)
        self.active_casts = {}

    def register(self, pair_code: str, role: str, ws: WebSocket):
        if pair_code not in self.sessions:
            self.sessions[pair_code] = {"receiver": None, "controllers": set(), "status": None}
        
        if role == "receiver":
            self.sessions[pair_code]["receiver"] = ws
        else:
            self.sessions[pair_code]["controllers"].add(ws)

    def unregister(self, pair_code: str, role: str, ws: WebSocket):
        if pair_code in self.sessions:
            if role == "receiver":
                if self.sessions[pair_code]["receiver"] == ws:
                    self.sessions[pair_code]["receiver"] = None
            else:
                self.sessions[pair_code]["controllers"].discard(ws)
                
            # Clean up empty sessions
            if not self.sessions[pair_code]["receiver"] and not self.sessions[pair_code]["controllers"]:
                del self.sessions[pair_code]

tv_registry = TVSessionManager()

@app.get("/receiver", response_class=HTMLResponse)
async def get_receiver(request: Request):
    """
    Renders the Smart TV / Browser Cast Receiver page.
    """
    response = render_template(request, "receiver.html", {"request": request})
    response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate, max-age=0"
    return response

@app.websocket("/ws/tv/{pair_code}")
async def ws_tv_receiver(websocket: WebSocket, pair_code: str):
    """
    WebSocket channel for the Smart TV cast receiver (role=receiver) 
    and phone controllers (role=controller).
    """
    role = websocket.query_params.get("role", "receiver")
    await websocket.accept()
    
    tv_registry.register(pair_code, role, websocket)
    print(f"[WS_TV] Client connected: {pair_code} | Role: {role}")
    
    # If a controller connects, immediately send current TV status if available
    if role == "controller" and pair_code in tv_registry.sessions:
        status = tv_registry.sessions[pair_code].get("status")
        if status:
            try:
                await websocket.send_json(status)
            except Exception:
                pass
                
    try:
        while True:
            data_str = await websocket.receive_text()
            try:
                data = json.loads(data_str)
                event = data.get("event")
                
                if role == "receiver":
                    # TV Receiver reports status -> Forward to all phone controllers!
                    if event == "status":
                        state = data.get("state")
                        time_pos = data.get("time", 0)
                        duration = data.get("duration", 0)
                        token = data.get("token")
                        
                        # Cache status
                        if pair_code in tv_registry.sessions:
                            tv_registry.sessions[pair_code]["status"] = data
                            
                        # Broadcast status to all controllers
                        if pair_code in tv_registry.sessions:
                            for controller_ws in list(tv_registry.sessions[pair_code]["controllers"]):
                                try:
                                    await controller_ws.send_text(data_str)
                                except Exception:
                                    tv_registry.sessions[pair_code]["controllers"].discard(controller_ws)
                        
                        # Process watch history updates on server
                        if token:
                            payload = decrypt_watch_token(token)
                            if payload:
                                user_id = payload.get("user_id")
                                movie_id = payload.get("movie_id")
                                season = payload.get("season", 1)
                                episode = payload.get("episode", 1)
                                title = payload.get("title", movie_id)
                                thumbnail = payload.get("thumbnail", "")
                                
                                tv_registry.active_casts[user_id] = pair_code
                                
                                update_watch_history(
                                    user_id=user_id,
                                    movie_id=movie_id,
                                    season=season,
                                    episode=episode,
                                    title=title,
                                    thumbnail=thumbnail,
                                    last_position=time_pos,
                                    watch_time=duration
                                )
                                
                                if state == "ended":
                                    print(f"[WS_TV] Playback ended on TV {pair_code} for user {user_id}. Checking auto-next...")
                                    db = get_db()
                                    try:
                                        user = db.query(User).filter(User.user_id == user_id).first()
                                        auto_next_enabled = user.auto_next if (user and user.auto_next is not None) else 1
                                    finally:
                                        db.close()
                                        
                                    if auto_next_enabled:
                                        await cast_next_episode_automatically(user_id, movie_id, season, episode, pair_code)
                else:
                    # Phone controller sends a play or control command -> Forward to TV receiver!
                    if pair_code in tv_registry.sessions:
                        receiver_ws = tv_registry.sessions[pair_code]["receiver"]
                        if receiver_ws:
                            try:
                                await receiver_ws.send_text(data_str)
                            except Exception:
                                print(f"[WS_TV] Failed forwarding command to TV: {pair_code}")
                                
            except Exception as e:
                print(f"[WS_TV] Error parsing incoming message: {e}")
                
    except WebSocketDisconnect:
        print(f"[WS_TV] Client disconnected: {pair_code} | Role: {role}")
    except Exception as e:
        print(f"[WS_TV] Exception in TV connection {pair_code}: {e}")
    finally:
        tv_registry.unregister(pair_code, role, websocket)

async def cast_next_episode_automatically(user_id: int, movie_id: str, season: int, episode: int, pair_code: str):
    """
    Extracts the next episode's stream and automatically casts it to the active TV.
    """
    try:
        # Determine media type based on movie_id prefix
        media_type = "drama"
        clean_movie_id = movie_id
        if movie_id.startswith("china:"):
            media_type = "china"
            clean_movie_id = movie_id.replace("china:", "")
        elif movie_id.startswith("snssb:"):
            media_type = "snssb"
            clean_movie_id = movie_id.replace("snssb:", "")
        elif movie_id.startswith("pinedrama:"):
            media_type = "pinedrama"
            clean_movie_id = movie_id.replace("pinedrama:", "")
        elif movie_id.startswith("dracinema:"):
            media_type = "dracinema"
            clean_movie_id = movie_id.replace("dracinema:", "")
        elif movie_id.startswith("drachin:"):
            media_type = "drachin"
            clean_movie_id = movie_id.replace("drachin:", "")
            
        db = get_db()
        try:
            user = db.query(User).filter(User.user_id == user_id).first()
            if not user:
                return
            sub_lang = user.subtitle_language or "en"
            quality = user.preferred_quality or "720P"
            sub_settings = {
                "font": user.sub_font or "Arial",
                "size": user.sub_size or "24px",
                "color": user.sub_color or "White",
                "bg": user.sub_bg or "Semi Transparent",
                "opacity": "50%",
                "position": user.sub_position or "Bottom",
                "outline": user.sub_outline or "OFF",
                "shadow": user.sub_shadow or "OFF"
            }
        finally:
            db.close()
            
        details = await fetch_media_detail(media_type, clean_movie_id, episode_num=episode, locale=sub_lang)
        if not details:
            return
            
        ep_list = details.get("episodes", [])
        next_ep = None
        current_ep_idx = -1
        
        # Find next episode in list
        for i, ep in enumerate(ep_list):
            try:
                ep_val = int(float(ep["title"]))
            except ValueError:
                dig = re.search(r'\d+', ep["title"])
                ep_val = int(dig.group(0)) if dig else 1
            if ep_val == episode:
                current_ep_idx = i
                break
                
        if current_ep_idx != -1 and current_ep_idx + 1 < len(ep_list):
            next_ep = ep_list[current_ep_idx + 1]
            
        if not next_ep:
            return
            
        try:
            next_ep_val = int(float(next_ep["title"]))
        except ValueError:
            dig = re.search(r'\d+', next_ep["title"])
            next_ep_val = int(dig.group(0)) if dig else 1
            
        # Fetch details for the next episode
        next_details = await fetch_media_detail(media_type, clean_movie_id, episode_num=next_ep_val, locale=sub_lang)
        if not next_details:
            return
            
        # Get stream link
        stream_url = ""
        if media_type == "china":
            servers = await fetch_china_episode_sources(next_ep["id"])
            for srv in servers:
                extracted = await extract_direct_m3u8(srv["iframe_url"])
                if extracted and await is_stream_url_live(extracted):
                    stream_url = extracted
                    break
        else:
            q_list = next_details.get("qualities", [])
            for q in q_list:
                if q["title"].upper() == quality.upper():
                    stream_url = q["url"]
                    break
            if not stream_url and q_list:
                stream_url = q_list[0]["url"]
            if not stream_url and next_details.get("default_play_link"):
                stream_url = next_details["default_play_link"]

        if stream_url and stream_url.startswith("snssb_stream:"):
            from bot.scraper.snssb.detail_scraper import fetch_snssb_stream
            parts = stream_url.split(":")
            resolved = await fetch_snssb_stream(parts[2], parts[1], parts[3], parts[4])
            if resolved:
                stream_url = resolved
        elif stream_url and stream_url.startswith("pinedrama_stream:"):
            from bot.scraper.pinedrama_scraper import fetch_pinedrama_stream
            parts = stream_url.split(":")
            resolved = await fetch_pinedrama_stream(parts[1], int(parts[2]))
            if resolved:
                stream_url = resolved
        elif stream_url and stream_url.startswith("dracinema_stream:"):
            from bot.scraper.dracinema_scraper import fetch_dracinema_stream
            parts = stream_url.split(":")
            resolved = await fetch_dracinema_stream(parts[1], int(parts[2]))
            if resolved:
                stream_url = resolved
        elif stream_url and stream_url.startswith("drachin_stream:"):
            from bot.scraper.drachin_scraper import fetch_drachin_stream
            parts = stream_url.split(":")
            resolved = await fetch_drachin_stream(parts[1], int(parts[2]))
            if resolved:
                stream_url = resolved

        if not stream_url:
            return

        # Prepare subtitle
        subtitle_url = ""
        subtitles = next_details.get("subtitles", [])
        if subtitles:
            matched_sub = next(
                (s for s in subtitles if normalize_sub_lang(s["language"]) == normalize_sub_lang(sub_lang)),
                subtitles[0]
            )
            subtitle_url = f"/proxy/sub?url={urllib.parse.quote(matched_sub['url'])}"
        elif media_type == "china":
            subs = await fetch_china_subtitles(next_ep["id"])
            if subs:
                matched_sub = next(
                    (s for s in subs if normalize_sub_lang(s["language"]) == normalize_sub_lang(sub_lang)),
                    subs[0]
                )
                subtitle_url = f"/proxy/sub?url={urllib.parse.quote(matched_sub['url'])}"

        # Build proxy stream URL
        token_payload = {
            "user_id": user_id,
            "movie_id": clean_movie_id,
            "season": season,
            "episode": next_ep_val,
            "type": media_type,
            "title": details["name"],
            "thumbnail": details.get("cover_vertical", ""),
            "subtitle": sub_lang,
            "quality": quality
        }
        token = generate_watch_token(token_payload)
        
        play_domain = os.getenv("PLAY_DOMAIN", "https://teamdl.my.id")
        encoded_stream = encode_url(stream_url)
        
        if media_type == "china":
            proxy_stream_url = f"{play_domain}/proxy/china/m3u8?url={encoded_stream}&token={token}"
        else:
            proxy_stream_url = f"{play_domain}/proxy/m3u8?url={encoded_stream}&token={token}"

        if subtitle_url:
            if not subtitle_url.startswith("http"):
                subtitle_url = f"{play_domain}{subtitle_url}"

        # Send WebSocket event to TV
        ws = tv_registry.sessions.get(pair_code, {}).get("receiver")
        if ws:
            try:
                await ws.send_text(json.dumps({
                    "event": "play",
                    "url": proxy_stream_url,
                    "title": f"{details['name']} - Episode {next_ep_val}",
                    "subtitle": subtitle_url,
                    "token": token,
                    "sub_settings": sub_settings
                }))
                
                # Send Bot notification to user
                bot = getattr(app.state, "bot", None)
                if bot:
                    msg_text = (
                        f"⏭ <b>Auto Next Episode</b>\n\n"
                        f"🎬 Memutar episode berikutnya secara otomatis di TV:\n"
                        f"📺 <b>{details['name']} - Episode {next_ep_val}</b>"
                    )
                    await bot.send_message(chat_id=user_id, text=msg_text, parse_mode="HTML")
            except Exception as e:
                print(f"[WS_TV] Auto-next cast send error: {e}")
    except Exception as e:
        print(f"[WS_TV] Auto-next error: {e}")


# ──────────────────────────────────────────────────────────────────
# List Room Nobar – Public Room Discovery
# ──────────────────────────────────────────────────────────────────

@app.get("/rooms", response_class=HTMLResponse)
async def rooms_list_page(request: Request, token: str = Query(None)):
    """
    Public room discovery page. Embeds the user token so join requests
    can generate proper per-user access tokens.
    """
    play_domain = os.getenv("PLAY_DOMAIN", "https://teamdl.my.id")
    return render_template(request, "rooms_list.html", {
        "request": request,
        "token": token or "",
        "play_domain": play_domain
    })


@app.get("/api/rooms")
async def api_list_rooms():
    """
    Return JSON list of up to 10 public active rooms.
    Enriches each room with host_username and title from DB user data.
    """
    # Purge expired pending requests opportunistically
    now = _time.time()
    expired = [k for k, v in _pending_join_requests.items() if v['expires_at'] < now]
    for k in expired:
        _pending_join_requests.pop(k, None)

    rooms = get_public_rooms(limit=10)
    enriched = []
    for r in rooms:
        host = get_or_create_user(r['host_user_id'])
        host_username = host.username or f"User-{r['host_user_id']}"

        # Try to get a readable title from the movie_id
        movie_id = r['movie_id']
        title = movie_id
        if movie_id.startswith("china:"):
            clean_id = movie_id.replace("china:", "")
            from bot.database.db_helper import get_china_drama
            drama = get_china_drama(clean_id)
            title = drama.title if drama else clean_id
        elif movie_id.startswith("snssb:"):
            title = movie_id.replace("snssb:", "").replace("-", " ").title()
        elif movie_id.startswith("pinedrama:"):
            title = movie_id.replace("pinedrama:", "").replace("-", " ").title()
        elif movie_id.startswith("dracinema:"):
            title = movie_id.replace("dracinema:", "").replace("-", " ").title()
        elif movie_id.startswith("drachin:"):
            title = movie_id.replace("drachin:", "").replace("-", " ").title()
        elif movie_id.startswith("ca3d:"):
            title = movie_id.replace("ca3d:", "").replace("-", " ").title()
        else:
            # Try to make it human-readable if it looks like a slug
            title = movie_id.replace("-", " ").replace("_", " ").title()

        enriched.append({
            "room_code": r['room_code'],
            "host_user_id": r['host_user_id'],
            "host_username": host_username,
            "title": title,
            "movie_id": r['movie_id'],
            "season": r['season'],
            "episode": r['episode'],
            "member_count": r['member_count'],
            "is_playing": r['is_playing'],
            "room_limit": r['room_limit'],
        })
    return {"rooms": enriched}


@app.post("/api/rooms/{room_code}/request")
async def api_request_join(room_code: str, token: str = Query(...)):
    """
    A user requests to join a room. Sends a WebSocket join_request event
    to the host and returns a request_id for polling.
    """
    payload = decrypt_watch_token(token)
    if not payload:
        raise HTTPException(status_code=403, detail="Invalid token")

    room = get_watch_room(room_code)
    if not room:
        raise HTTPException(status_code=404, detail="Room not found")

    user_id = payload.get("user_id")
    user = get_or_create_user(user_id)
    username = user.username or f"User-{user_id}"

    # Admin/owner bypass — auto-accept without host approval
    user_role = (user.role or 'user').strip().lower()
    is_admin_or_owner = user_role in ('owner', 'admin')

    # Generate a join token for this requester
    play_domain = os.getenv("PLAY_DOMAIN", "https://teamdl.my.id")
    movie_id = room.movie_id
    is_china = movie_id.startswith("china:")
    is_snssb = movie_id.startswith("snssb:")
    is_pinedrama = movie_id.startswith("pinedrama:")
    is_dracinema = movie_id.startswith("dracinema:")
    is_drachin = movie_id.startswith("drachin:")
    is_moviebox = movie_id.startswith("moviebox:")
    is_ca3d = movie_id.startswith("ca3d:")
    clean_movie_id = movie_id.replace("china:", "").replace("snssb:", "").replace("pinedrama:", "").replace("dracinema:", "").replace("drachin:", "").replace("moviebox:", "").replace("ca3d:", "") if (is_china or is_snssb or is_pinedrama or is_dracinema or is_drachin or is_moviebox or is_ca3d) else movie_id
    media_type = "china" if is_china else ("snssb" if is_snssb else ("pinedrama" if is_pinedrama else ("dracinema" if is_dracinema else ("drachin" if is_drachin else ("moviebox" if is_moviebox else ("ca3d" if is_ca3d else "drama"))))))

    join_token_payload = {
        "user_id": user_id,
        "movie_id": clean_movie_id,
        "season": room.season,
        "episode": room.episode,
        "type": media_type,
        "title": room.movie_id,
        "thumbnail": "",
        "subtitle": payload.get("subtitle", "en"),
        "quality": payload.get("quality", "720P")
    }
    join_token = generate_watch_token(join_token_payload)
    join_url = f"{play_domain}/room/{room_code}?token={join_token}"

    if is_admin_or_owner:
        # Admins bypass host approval — return accepted immediately
        return {"status": "accepted", "join_url": join_url, "bypass": True}

    # Store in pending requests with 90-second expiry
    request_id = str(uuid.uuid4())
    _pending_join_requests[request_id] = {
        "room_code": room_code,
        "requester_user_id": user_id,
        "requester_username": username,
        "join_url": join_url,
        "status": "pending",
        "expires_at": _time.time() + 90
    }

    # Broadcast join_request event to the host only
    await manager.send_to_user(room_code, room.host_user_id, {
        "event": "join_request",
        "request_id": request_id,
        "requester_user_id": user_id,
        "requester_username": username,
    })

    return {"status": "pending", "request_id": request_id}


@app.post("/api/rooms/create")
async def api_create_room(token: str = Query(...)):
    payload = decrypt_watch_token(token)
    if not payload:
        raise HTTPException(status_code=403, detail="Invalid token")
    
    user_id = payload.get("user_id")
    movie_id = payload.get("movie_id")
    season = payload.get("season", 1)
    episode = payload.get("episode", 1)
    media_type = payload.get("type", "drama")
    
    if not user_id or not movie_id:
        raise HTTPException(status_code=400, detail="Missing user_id or movie_id in token")
        
    # Auto-close any previous rooms by this host
    try:
        delete_rooms_by_host(user_id)
    except Exception as e:
        print(f"[Nobar API] Failed to clear previous rooms for {user_id}: {e}")
        
    db_movie_id = f"{media_type}:{movie_id}" if media_type in ["china", "snssb", "pinedrama", "dracinema", "drachin", "moviebox", "ca3d"] else movie_id

    # Create room
    room = create_watch_room(
        host_user_id=user_id,
        movie_id=db_movie_id,
        season=season,
        episode=episode
    )
    
    host_token_payload = {
        "user_id": user_id,
        "movie_id": movie_id,
        "season": season,
        "episode": episode,
        "type": media_type,
        "title": payload.get("title", ""),
        "thumbnail": payload.get("thumbnail", ""),
        "subtitle": payload.get("subtitle", "en"),
        "quality": payload.get("quality", "AUTO")
    }
    host_token = generate_watch_token(host_token_payload)
    play_domain = os.getenv("PLAY_DOMAIN", "https://teamdl.my.id")
    room_url = f"{play_domain}/room/{room.room_code}?token={host_token}"
    
    # Try sending notification via bot
    bot = getattr(app.state, "bot", None)
    if not bot:
        bot_token = os.getenv("BOT_TOKEN")
        if bot_token:
            from aiogram import Bot
            bot = Bot(token=bot_token)
            
    if bot:
        try:
            import html
            title_esc = html.escape(payload.get("title", movie_id))
            nobar_msg = (
                f"🎉 <b>Room Nobar Berhasil Dibuat via Web!</b>\n\n"
                f"🎥 Konten: <b>{title_esc}</b>\n"
                f"🗂 Season {season} \u2022 Episode {episode}\n"
                f"🔑 Kode Room: <code>{room.room_code}</code>\n\n"
                f"Bagikan <b>Kode Room</b> ke teman-temanmu.\n\n"
                f"🔗 Link host (hanya untukmu):\n<a href='{room_url}'>{room_url}</a>"
            )
            await bot.send_message(chat_id=user_id, text=nobar_msg, parse_mode="HTML")
        except Exception as e:
            print(f"[Nobar API] Failed to send bot message to user {user_id}: {e}")
            
    return {"room_code": room.room_code, "room_url": room_url}


@app.post("/api/rooms/create_from_catalog")
async def api_create_room_from_catalog(
    token: str = Query(...),
    movie_id: str = Query(...),
    episode: str = Query(...),
    title: str = Query(...),
    cover: str = Query(""),
    media_type: str = Query("drama"),
    season: int = Query(1)
):
    payload = decrypt_watch_token(token)
    if not payload:
        raise HTTPException(status_code=403, detail="Invalid user token")
        
    user_id = payload.get("user_id")
    if not user_id:
        raise HTTPException(status_code=403, detail="User ID not found in token")
        
    # Auto-close any previous rooms by this host
    try:
        delete_rooms_by_host(user_id)
    except Exception as e:
        print(f"[Nobar Catalog API] Failed to clear previous rooms for {user_id}: {e}")
        
    db_movie_id = f"{media_type}:{movie_id}" if media_type in ["china", "snssb", "pinedrama", "dracinema", "drachin", "moviebox", "ca3d"] else movie_id
    
    try:
        ep_val = int(float(episode))
    except ValueError:
        dig = re.search(r'\d+', episode)
        ep_val = int(dig.group(0)) if dig else 1
        
    # Create room
    room = create_watch_room(
        host_user_id=user_id,
        movie_id=db_movie_id,
        season=season,
        episode=ep_val
    )
    
    # Generate host watch token
    host_token_payload = {
        "user_id": user_id,
        "movie_id": movie_id,
        "season": season,
        "episode": ep_val,
        "type": media_type,
        "title": title,
        "thumbnail": cover,
        "subtitle": payload.get("subtitle", "id") or "id",
        "quality": payload.get("quality", "AUTO") or "AUTO"
    }
    host_token = generate_watch_token(host_token_payload)
    play_domain = os.getenv("PLAY_DOMAIN", "https://teamdl.my.id")
    room_url = f"{play_domain}/room/{room.room_code}?token={host_token}"
    
    # Try sending notification via bot
    bot = getattr(app.state, "bot", None)
    if not bot:
        bot_token = os.getenv("BOT_TOKEN")
        if bot_token:
            from aiogram import Bot
            bot = Bot(token=bot_token)
            
    if bot:
        try:
            import html
            title_esc = html.escape(title)
            nobar_msg = (
                f"🎉 <b>Room Nobar Berhasil Dibuat via Web!</b>\n\n"
                f"🎥 Konten: <b>{title_esc}</b>\n"
                f"🗂 Season {season} \u2022 Episode {ep_val}\n"
                f"🔑 Kode Room: <code>{room.room_code}</code>\n\n"
                f"Bagikan <b>Kode Room</b> ke teman-temanmu.\n\n"
                f"🔗 Link host (hanya untukmu):\n<a href='{room_url}'>{room_url}</a>"
            )
            await bot.send_message(chat_id=user_id, text=nobar_msg, parse_mode="HTML")
        except Exception as e:
            print(f"[Nobar Catalog API] Failed to send bot message to user {user_id}: {e}")
            
    return {"room_code": room.room_code, "room_url": room_url}


@app.post("/api/rooms/{room_code}/close")
async def api_admin_close_room(room_code: str, token: str = Query(...)):
    """
    Admin/Owner-only endpoint to forcefully close any room.
    Broadcasts a room_closed event to all connected members then deletes from DB.
    """
    payload = decrypt_watch_token(token)
    if not payload:
        raise HTTPException(status_code=403, detail="Invalid token")

    user_id = payload.get("user_id")
    user = get_or_create_user(user_id)
    user_role = (user.role or 'user').strip().lower()
    if user_role not in ('owner', 'admin'):
        raise HTTPException(status_code=403, detail="Admin access required")

    room = get_watch_room(room_code)
    if not room:
        raise HTTPException(status_code=404, detail="Room not found")

    # Broadcast room closed to all members before deleting
    await manager.broadcast_to_room(room_code, {
        'event': 'room_closed',
        'reason': 'Admin menutup room ini.'
    })
    delete_watch_room(room_code)
    return {"status": "closed", "room_code": room_code}


@app.get("/api/rooms/{room_code}/request/status")
async def api_request_join_status(room_code: str, request_id: str = Query(...)):
    """
    Poll the status of a pending join request.
    Returns: {status: pending|accepted|rejected, join_url: str|null}
    """
    req = _pending_join_requests.get(request_id)
    if not req:
        return {"status": "expired"}
    if req["room_code"] != room_code:
        return {"status": "invalid"}

    now = _time.time()
    if req["expires_at"] < now:
        _pending_join_requests.pop(request_id, None)
        return {"status": "expired"}

    if req["status"] == "accepted":
        join_url = req["join_url"]
        _pending_join_requests.pop(request_id, None)
        return {"status": "accepted", "join_url": join_url}
    elif req["status"] == "rejected":
        _pending_join_requests.pop(request_id, None)
        return {"status": "rejected"}

    # Still pending – calculate remaining time
    remaining = max(0, int(req["expires_at"] - now))
    return {"status": "pending", "remaining": remaining}


# ─── Web Admin Panel Routes ───

@app.get("/admin-panel", response_class=HTMLResponse)
async def get_admin_panel(request: Request, token: str = Query(...)):
    payload = decrypt_watch_token(token)
    if not payload or payload.get("role") not in ['owner', 'admin']:
        raise HTTPException(status_code=403, detail="Akses ditolak")
        
    is_offline = get_param_mapping("system_offline") == "1"
    stats = get_stats()
    
    db = get_db()
    try:
        active_rooms = db.query(WatchRoom).count()
    except Exception:
        active_rooms = 0
    finally:
        db.close()
        
    return render_template(request, "admin_panel.html", {
        "request": request,
        "token": token,
        "is_offline": is_offline,
        "stats": stats,
        "active_rooms": active_rooms,
        "play_domain": os.getenv("PLAY_DOMAIN", "https://teamdl.my.id")
    })

@app.get("/api/admin/stats")
async def get_admin_stats(token: str = Query(...)):
    payload = decrypt_watch_token(token)
    if not payload or payload.get("role") not in ['owner', 'admin']:
        raise HTTPException(status_code=403, detail="Akses ditolak")
        
    stats = get_stats()
    db = get_db()
    try:
        active_rooms = db.query(WatchRoom).count()
    except Exception:
        active_rooms = 0
    finally:
        db.close()
        
    return {
        "stats": stats,
        "active_rooms": active_rooms
    }

@app.post("/api/admin/toggle-maintenance")
async def toggle_maintenance(token: str = Query(...), active: int = Query(...)):
    payload = decrypt_watch_token(token)
    if not payload or payload.get("role") not in ['owner', 'admin']:
        raise HTTPException(status_code=403, detail="Akses ditolak")
        
    save_param_mapping("system_offline", str(active))
    return {"status": "ok"}

@app.get("/api/admin/logs")
async def get_admin_logs(token: str = Query(...)):
    payload = decrypt_watch_token(token)
    if not payload or payload.get("role") not in ['owner', 'admin']:
        raise HTTPException(status_code=403, detail="Akses ditolak")
        
    log_content = ""
    try:
        if os.path.exists("logs/error.log"):
            with open("logs/error.log", "r", encoding="utf-8") as f:
                lines = f.readlines()
                log_content = "".join(lines[-150:])
    except Exception as e:
        log_content = f"Error reading logs: {e}"
        
    return {"logs": log_content}

@app.get("/api/admin/vps/status")
async def get_admin_vps_status(token: str = Query(...)):
    payload = decrypt_watch_token(token)
    if not payload or payload.get("role") not in ['owner', 'admin']:
        raise HTTPException(status_code=403, detail="Akses ditolak")

    return _get_vps_status()

@app.get("/api/admin/vps/logs")
async def get_admin_vps_logs(
    token: str = Query(...),
    source: str = Query("server"),
    limit: int = Query(200)
):
    payload = decrypt_watch_token(token)
    if not payload or payload.get("role") not in ['owner', 'admin']:
        raise HTTPException(status_code=403, detail="Akses ditolak")

    sources = {
        "server": "logs/web_server.out.log",
        "error": "logs/web_server.err.log",
        "bot": "logs/error.log",
    }
    path = sources.get(source, sources["server"])
    return {"source": source, "logs": _tail_log_file(path, limit=limit)}

@app.get("/api/admin/platform-logs")
async def get_admin_platform_logs(token: str = Query(...), limit: int = 100):
    payload = decrypt_watch_token(token)
    if not payload or payload.get("role") not in ['owner', 'admin']:
        raise HTTPException(status_code=403, detail="Akses ditolak")
        
    from bot.database.db_helper import get_platform_logs
    try:
        logs = get_platform_logs(limit)
        return {"logs": logs}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/admin/ban")
async def admin_ban_user(token: str = Query(...), user_id: int = Query(...)):
    payload = decrypt_watch_token(token)
    if not payload or payload.get("role") not in ['owner', 'admin']:
        raise HTTPException(status_code=403, detail="Akses ditolak")
        
    ban_user(user_id)
    return {"status": "ok"}

@app.post("/api/admin/unban")
async def admin_unban_user(token: str = Query(...), user_id: int = Query(...)):
    payload = decrypt_watch_token(token)
    if not payload or payload.get("role") not in ['owner', 'admin']:
        raise HTTPException(status_code=403, detail="Akses ditolak")
        
    unban_user(user_id)
    return {"status": "ok"}

@app.post("/api/admin/add-vip")
async def admin_add_vip(token: str = Query(...), user_id: int = Query(...), days: int = Query(...)):
    payload = decrypt_watch_token(token)
    if not payload or payload.get("role") not in ['owner', 'admin']:
        raise HTTPException(status_code=403, detail="Akses ditolak")
        
    add_user_time(user_id, days)
    return {"status": "ok"}

class BroadcastRequest(BaseModel):
    message: str

@app.post("/api/admin/broadcast")
async def admin_broadcast(req: BroadcastRequest, token: str = Query(...)):
    payload = decrypt_watch_token(token)
    if not payload or payload.get("role") not in ['owner', 'admin']:
        raise HTTPException(status_code=403, detail="Akses ditolak")
        
    from bot.database.models import User
    db = get_db()
    try:
        users = db.query(User).all()
        user_ids = [u.user_id for u in users]
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {e}")
    finally:
        db.close()
        
    bot = getattr(app.state, "bot", None)
    if not bot:
        bot_token = os.getenv("BOT_TOKEN")
        if bot_token:
            from aiogram import Bot
            bot = Bot(token=bot_token)
            
    if not bot:
        raise HTTPException(status_code=500, detail="Bot instance not found")
        
    success = 0
    failed = 0
    
    for uid in user_ids:
        try:
            await bot.send_message(chat_id=uid, text=req.message, parse_mode="HTML")
            success += 1
            await asyncio.sleep(0.04)
        except Exception:
            failed += 1
            
    return {"success": success, "failed": failed}


@app.get("/collections")
async def get_collections_page(request: Request):
    from fastapi.responses import RedirectResponse
    return RedirectResponse(url="/drachin-collections", status_code=307)

@app.get("/dracinema")
async def redirect_dracinema():
    from fastapi.responses import RedirectResponse
    return RedirectResponse(url="/drachin-collections", status_code=307)

@app.get("/api/dracinema/home")
async def api_dracinema_home(scene: int = 1, page: int = 1, count: int = 16, lang: str = "id"):
    from bot.scraper.dracinema_scraper import get_dracinema_home
    res = await get_dracinema_home(scene=int(scene), page=int(page), count=int(count), lang=lang)
    return res

@app.get("/api/dracinema/categories")
async def api_dracinema_categories(lang: str = "id"):
    from bot.scraper.dracinema_scraper import get_dracinema_categories
    res = await get_dracinema_categories(lang=lang)
    return res

@app.get("/api/dracinema/browse")
async def api_dracinema_browse(category_id: str, page: int = 1, count: int = 16, lang: str = "id"):
    from bot.scraper.dracinema_scraper import get_dracinema_browse_category
    res = await get_dracinema_browse_category(category_id=category_id, page=int(page), count=int(count), lang=lang)
    return res

@app.get("/api/dracinema/search")
async def api_dracinema_search(q: str, lang: str = "id"):
    from bot.scraper.dracinema_scraper import search_dracinema
    results = await search_dracinema(q, lang)
    return {"results": results}

@app.get("/api/dracinema/detail")
async def api_dracinema_detail(id: str, lang: str = "id"):
    from bot.scraper.dracinema_scraper import fetch_dracinema_detail
    details = await fetch_dracinema_detail(id, episode_num=1, lang=lang)
    return {"details": details}

@app.get("/api/dracinema/play")
async def api_dracinema_play(id: str, episode: str, user_id: int = 0):
    from bot.scraper.dracinema_scraper import fetch_dracinema_stream
    try:
        url = await fetch_dracinema_stream(id, int(episode))
        return {
            "success": True,
            "video_url": url,
            "subtitle_url": "",
            "title": f"Episode {episode}",
            "quality": ["AUTO"]
        }
    except Exception as e:
        return {"success": False, "error": str(e)}

@app.get("/api/dracinema/token")
async def api_dracinema_token(movie_id: str, episode: int, title: str, cover: str = ""):
    token_payload = {
        "user_id": 0,
        "movie_id": movie_id,
        "season": 1,
        "episode": int(episode),
        "type": "dracinema",
        "title": title,
        "thumbnail": cover,
        "subtitle": "id",
        "quality": "AUTO"
    }
    token = generate_watch_token(token_payload)
    return {"token": token, "watch_url": f"/watch/{token}"}


@app.get("/drachin-collections", response_class=HTMLResponse)
async def get_drachin_collections_page(request: Request):
    from bot.scraper.drachin_scraper import get_drachin_home
    try:
        # Load some initial collections (default Semua)
        initial_data = await get_drachin_home(page=1, count=24)
        collections = initial_data.get("collections", []) if initial_data else []
    except Exception as e:
        print(f"Error loading initial collections: {e}")
        collections = []
        
    return render_template(request, "drachin_collections.html", {
        "request": request,
        "collections": collections
    })

@app.get("/drachin")
async def redirect_drachin():
    from fastapi.responses import RedirectResponse
    return RedirectResponse(url="/drachin-collections", status_code=307)

@app.get("/api/drachin/home")
async def api_drachin_home(scene: int = 1, page: int = 1, count: int = 16, lang: str = "id", platform: str = "pinedrama"):
    from bot.scraper.drachin_scraper import get_drachin_home
    res = await get_drachin_home(scene=int(scene), page=int(page), count=int(count), lang=lang, platform=platform)
    return res

@app.get("/api/drachin/categories")
async def api_drachin_categories(lang: str = "id"):
    from bot.scraper.drachin_scraper import scrape_drachin_categories
    res = await scrape_drachin_categories()
    return {"categories": res}

@app.get("/api/drachin/browse")
async def api_drachin_browse(category_id: str, page: int = 1, count: int = 16, lang: str = "id", platform: str = "pinedrama"):
    from bot.scraper.drachin_scraper import get_drachin_browse_category
    res = await get_drachin_browse_category(category_id=category_id, page=int(page), count=int(count), lang=lang, platform=platform)
    return res

@app.get("/api/drachin/platforms")
async def api_drachin_platforms():
    return {
        "platforms": [
            {"id": "pinedrama", "name": "PineDrama", "icon": "https://drachin.vip/image/platforms/pinedrama.png"},
            {"id": "dramabox", "name": "DramaBox", "icon": "https://drachin.vip/image/platforms/dramaboxv4.png"},
            {"id": "goodshort", "name": "GoodShort", "icon": "https://drachin.vip/image/platforms/goodshort.png"},
            {"id": "shortmax", "name": "ShortMax", "icon": "https://drachin.vip/image/platforms/shortmax.png"},
            {"id": "dramawave", "name": "DramaWave", "icon": "https://drachin.vip/image/platforms/dramawave.png"},
            {"id": "flextv", "name": "FlexTV", "icon": "https://drachin.vip/image/platforms/flextv.png"},
            {"id": "flickshort", "name": "FlickShort", "icon": "https://drachin.vip/image/platforms/flickshort.png"},
            {"id": "netshort", "name": "NetShort", "icon": "https://drachin.vip/image/platforms/netshort.png"},
            {"id": "vigloo", "name": "Vigloo", "icon": "https://drachin.vip/image/platforms/vigloo.png"},
            {"id": "bilitv", "name": "BiliTV", "icon": "https://drachin.vip/image/platforms/bilitv.png"},
            {"id": "idrama", "name": "iDrama", "icon": "https://drachin.vip/image/platforms/idrama.png"},
            {"id": "cubetv", "name": "CubeTV", "icon": "https://drachin.vip/image/platforms/cubetv.png"},
            {"id": "shotshort", "name": "ShotShort", "icon": "https://drachin.vip/image/platforms/shotshort.png"},
            {"id": "dramabite", "name": "DramaBite", "icon": "https://drachin.vip/image/platforms/dramabite.png"},
            {"id": "dramarush", "name": "DramaRush", "icon": "https://drachin.vip/image/platforms/dramarush.png"},
            {"id": "dramapops", "name": "DramaPops", "icon": "https://drachin.vip/image/platforms/dramapops.png"},
            {"id": "happyshort", "name": "HappyShort", "icon": "https://drachin.vip/image/platforms/happyshort.png"},
            {"id": "hishort", "name": "HiShort", "icon": "https://drachin.vip/image/platforms/hishort.png"},
            {"id": "sodareels", "name": "SodaReels", "icon": "https://drachin.vip/image/platforms/sodareels.png"},
            {"id": "radreels", "name": "RadReels", "icon": "https://drachin.vip/image/platforms/radreels.png"},
            {"id": "snackshort", "name": "SnackShort", "icon": "https://drachin.vip/image/platforms/snackshort.png"},
            {"id": "shorten", "name": "Shorten", "icon": "https://drachin.vip/image/platforms/shorten.png"},
            {"id": "shortsky", "name": "ShortSky", "icon": "https://drachin.vip/image/platforms/shortsky.png"},
            {"id": "shortbox", "name": "ShortBox", "icon": "https://drachin.vip/image/platforms/shortbox.png"},
            {"id": "moviebox", "name": "Movies", "icon": "https://drachin.vip/image/moviebox-official.png"}
        ]
    }

@app.get("/api/drachin/search")
async def api_drachin_search(q: str, lang: str = "id", platform: str = "pinedrama"):
    from bot.scraper.drachin_scraper import search_drachin
    results = await search_drachin(q, lang, platform)
    return {"results": results}

@app.get("/api/drachin/detail")
async def api_drachin_detail(id: str, lang: str = "id"):
    from bot.scraper.drachin_scraper import fetch_drachin_detail
    details = await fetch_drachin_detail(id, episode_num=1, lang=lang)
    return {"details": details}

@app.get("/api/drachin/play")
async def api_drachin_play(id: str, episode: str, user_id: int = 0):
    from bot.scraper.drachin_scraper import fetch_drachin_stream
    try:
        url = await fetch_drachin_stream(id, int(episode))
        return {
            "success": True,
            "video_url": url,
            "subtitle_url": "",
            "title": f"Episode {episode}",
            "quality": ["AUTO"]
        }
    except Exception as e:
        return {"success": False, "error": str(e)}

@app.get("/api/drachin/token")
async def api_drachin_token(movie_id: str, episode: int, title: str, cover: str = ""):
    token_payload = {
        "user_id": 0,
        "movie_id": movie_id,
        "season": 1,
        "episode": int(episode),
        "type": "drachin",
        "title": title,
        "thumbnail": cover,
        "subtitle": "id",
        "quality": "AUTO"
    }
    token = generate_watch_token(token_payload)
    return {"token": token, "watch_url": f"/watch/{token}"}


# ==============================================================================
# SNSSB MINI-WEB PLATFORM ROUTES
# ==============================================================================

@app.get("/snssb-collections", response_class=HTMLResponse)
async def get_snssb_collections_page(request: Request):
    from bot.scraper.snssb_scraper import get_snssb_home
    try:
        initial_data = await get_snssb_home(page=1, count=24)
        collections = initial_data.get("collections", []) if initial_data else []
    except Exception as e:
        print(f"Error loading initial SNSSB collections: {e}")
        collections = []
        
    return render_template(request, "snssb_collections.html", {
        "request": request,
        "collections": collections
    })

@app.get("/api/snssb/home")
async def api_snssb_home(scene: int = 1, page: int = 1, count: int = 16, lang: str = "id"):
    from bot.scraper.snssb_scraper import get_snssb_home
    res = await get_snssb_home(scene=int(scene), page=int(page), count=int(count), lang=lang)
    return res

@app.get("/api/snssb/categories")
async def api_snssb_categories(lang: str = "id"):
    from bot.scraper.snssb_scraper import scrape_snssb_categories
    res = await scrape_snssb_categories()
    return {"categories": res}

@app.get("/api/snssb/browse")
async def api_snssb_browse(category_id: str, page: int = 1, count: int = 16, lang: str = "id"):
    from bot.scraper.snssb_scraper import get_snssb_browse_category
    res = await get_snssb_browse_category(category_id=category_id, page=int(page), count=int(count), lang=lang)
    return res

@app.get("/api/snssb/search")
async def api_snssb_search(q: str, lang: str = "id"):
    from bot.scraper.snssb_scraper import search_snssb
    results = await search_snssb(q)
    return {"results": results}

@app.get("/api/snssb/detail")
async def api_snssb_detail(id: str, lang: str = "id"):
    from bot.scraper.snssb.detail_scraper import fetch_snssb_detail
    details = await fetch_snssb_detail(id, episode_num=1)
    return {"details": details}

@app.get("/api/snssb/play")
async def api_snssb_play(id: str, episode: str, user_id: int = 0):
    from bot.scraper.snssb.detail_scraper import fetch_snssb_stream
    try:
        parts = id.split("_")
        content_id = parts[0]
        category = parts[1] if len(parts) > 1 else "1"
        url = await fetch_snssb_stream(category, content_id, episode)
        return {
            "success": True,
            "video_url": url,
            "subtitle_url": "",
            "title": f"Episode",
            "quality": ["AUTO"]
        }
    except Exception as e:
        return {"success": False, "error": str(e)}

@app.get("/api/snssb/token")
async def api_snssb_token(movie_id: str, episode: int, title: str, cover: str = ""):
    token_payload = {
        "user_id": 0,
        "movie_id": movie_id,
        "season": 1,
        "episode": int(episode),
        "type": "snssb",
        "title": title,
        "thumbnail": cover,
        "subtitle": "id",
        "quality": "AUTO"
    }
    token = generate_watch_token(token_payload)
    return {"token": token, "watch_url": f"/watch/{token}"}


# ==============================================================================
# PINEDRAMA MINI-WEB PLATFORM ROUTES
# ==============================================================================

@app.get("/pinedrama-collections", response_class=HTMLResponse)
async def get_pinedrama_collections_page(request: Request):
    from bot.scraper.pinedrama_scraper import get_pinedrama_home
    try:
        initial_data = await get_pinedrama_home(scene=1, page=1, count=24)
        collections = initial_data.get("collections", []) if initial_data else []
    except Exception as e:
        print(f"Error loading initial PineDrama collections: {e}")
        collections = []
        
    return render_template(request, "pinedrama_collections.html", {
        "request": request,
        "collections": collections
    })

@app.get("/api/pinedrama/home")
async def api_pinedrama_home(scene: int = 1, page: int = 1, count: int = 16, lang: str = "id"):
    from bot.scraper.pinedrama_scraper import get_pinedrama_home
    res = await get_pinedrama_home(scene=int(scene), page=int(page), count=int(count), lang=lang)
    collections = res.get("collections") or []
    if len(collections) > count:
        start = (page - 1) * count
        end = start + count
        paginated_collections = collections[start:end]
        has_more = len(collections) > end
    else:
        paginated_collections = collections
        has_more = res.get("has_more") or res.get("hasMore") or False
    return {
        "collections": paginated_collections,
        "has_more": has_more,
        "page": page,
        "total": res.get("total") or len(collections)
    }

@app.get("/api/pinedrama/categories")
async def api_pinedrama_categories(lang: str = "id"):
    from bot.scraper.pinedrama_scraper import get_pinedrama_categories
    res = await get_pinedrama_categories(lang=lang)
    return res

@app.get("/api/pinedrama/browse")
async def api_pinedrama_browse(category_id: str, page: int = 1, count: int = 16, lang: str = "id"):
    from bot.scraper.pinedrama_scraper import get_pinedrama_browse_category
    res = await get_pinedrama_browse_category(category_id=category_id, page=int(page), count=int(count), lang=lang)
    collections = res.get("collections") or []
    if len(collections) > count:
        start = (page - 1) * count
        end = start + count
        paginated_collections = collections[start:end]
        has_more = len(collections) > end
    else:
        paginated_collections = collections
        has_more = res.get("has_more") or res.get("hasMore") or False
    return {
        "category_id": category_id,
        "collections": paginated_collections,
        "has_more": has_more,
        "page": page,
        "total": res.get("total") or len(collections)
    }

@app.get("/api/pinedrama/search")
async def api_pinedrama_search(q: str, lang: str = "id"):
    from bot.scraper.pinedrama_scraper import search_pinedrama
    results = await search_pinedrama(q, lang=lang)
    return {"results": results}

@app.get("/api/pinedrama/detail")
async def api_pinedrama_detail(id: str, lang: str = "id"):
    from bot.scraper.pinedrama_scraper import fetch_pinedrama_detail
    details = await fetch_pinedrama_detail(id, episode_num=1, lang=lang)
    return {"details": details}

@app.get("/api/pinedrama/token")
async def api_pinedrama_token(movie_id: str, episode: int, title: str, cover: str = ""):
    token_payload = {
        "user_id": 0,
        "movie_id": movie_id,
        "season": 1,
        "episode": int(episode),
        "type": "pinedrama",
        "title": title,
        "thumbnail": cover,
        "subtitle": "id",
        "quality": "AUTO"
    }
    token = generate_watch_token(token_payload)
    return {"token": token, "watch_url": f"/watch/{token}"}


@app.get("/moviebox-collections", response_class=HTMLResponse)
async def get_moviebox_collections_page(request: Request):
    return render_template(request, "moviebox_collections.html", {
        "request": request,
        "collections": []
    })

@app.get("/oppadrama", response_class=HTMLResponse)
async def redirect_oppadrama():
    from fastapi.responses import RedirectResponse
    return RedirectResponse(url="/moviebox-collections?platform=oppadrama", status_code=307)


@app.get("/ca3d-collections", response_class=HTMLResponse)
async def get_ca3d_collections_page(request: Request):
    return render_template(request, "ca3d_collections.html", {
        "request": request,
        "collections": []
    })

@app.get("/donghua-indo", response_class=HTMLResponse)
async def redirect_donghua_indo():
    from fastapi.responses import RedirectResponse
    return RedirectResponse(url="/ca3d-collections", status_code=307)

@app.get("/api/ca3d/home")
async def api_ca3d_home(section: str = "home", status: str = "all", day: str = "all", page: int = 1, count: int = 24, lang: str = "id"):
    from bot.scraper.ca3d_scraper import get_ca3d_home
    return await get_ca3d_home(section=section, status=status, day=day, page=int(page), count=int(count), lang=lang)

@app.get("/api/ca3d/search")
async def api_ca3d_search(q: str, lang: str = "id"):
    from bot.scraper.ca3d_scraper import search_ca3d
    return {"results": await search_ca3d(q, lang=lang)}

@app.get("/api/ca3d/detail")
async def api_ca3d_detail(id: str, lang: str = "id"):
    from bot.scraper.ca3d_scraper import fetch_ca3d_detail
    return {"details": await fetch_ca3d_detail(id, episode_num=1, lang=lang)}

@app.get("/api/ca3d/embed-token")
async def api_ca3d_embed_token(movie_id: str, episode: str, title: str, cover: str = ""):
    token_payload = {
        "user_id": 0,
        "movie_id": movie_id,
        "season": 1,
        "episode": episode,
        "type": "ca3d",
        "title": title,
        "thumbnail": cover,
        "subtitle": "id",
        "quality": "AUTO"
    }
    token = generate_watch_token(token_payload)
    return {"token": token, "watch_url": f"/ca3d/watch/{token}"}

@app.get("/ca3d/watch/{token}", response_class=HTMLResponse)
async def watch_ca3d_embed(request: Request, token: str):
    payload = decrypt_watch_token(token)
    if not payload:
        raise HTTPException(status_code=403, detail="Invalid or expired playback token")
    from bot.scraper.ca3d_scraper import fetch_ca3d_detail
    details = await fetch_ca3d_detail(payload.get("movie_id"), episode_num=payload.get("episode", 1), lang="id")
    if not details:
        raise HTTPException(status_code=404, detail="Media content not found")
    sources = details.get("embed_sources") or []
    return render_template(request, "ca3d_embed_player.html", {
        "request": request,
        "title": payload.get("title") or details.get("name") or "CA3D",
        "episode": payload.get("episode", ""),
        "sources_json": json.dumps(sources)
    })

@app.get("/api/moviebox/home")
async def api_moviebox_home(
    scene: int = 1,
    page: int = 1,
    count: int = 24,
    lang: str = "id",
    platform: str = "all",
    section: str = "tv-series",
    genre: str = "All",
    country: str = "All",
    year: str = "All",
    language: str = "All",
    sort_by: str = "All",
    upcoming_kind: str = "all",
):
    from bot.scraper.moviebox_scraper import get_moviebox_filtered, get_moviebox_home, get_moviebox_upcoming
    if section == "upcoming":
        return await get_moviebox_upcoming(kind=upcoming_kind, page=int(page), count=int(count), lang=lang)
    if section == "all" or any(v != "All" for v in (genre, country, year, language)) or sort_by not in ("All", "ForYou") or section not in ("all", ""):
        return await get_moviebox_filtered(
            section=section,
            genre=genre,
            country=country,
            year=year,
            language=language,
            sort_by=sort_by,
            page=int(page),
            count=int(count),
            lang=lang,
        )
    return await get_moviebox_home(scene=int(scene), page=int(page), count=int(count), lang=lang, platform=platform)

@app.get("/api/moviebox/categories")
async def api_moviebox_categories(lang: str = "id"):
    from bot.scraper.moviebox_scraper import get_moviebox_categories
    return await get_moviebox_categories(lang=lang)

@app.get("/api/moviebox/browse")
async def api_moviebox_browse(category_id: str, page: int = 1, count: int = 24, lang: str = "id", platform: str = "all"):
    from bot.scraper.moviebox_scraper import get_moviebox_browse_category
    return await get_moviebox_browse_category(category_id=category_id, page=int(page), count=int(count), lang=lang, platform=platform)

@app.get("/api/moviebox/search")
async def api_moviebox_search(q: str, lang: str = "id", platform: str = "all"):
    from bot.scraper.moviebox_scraper import search_moviebox, _moviebox_result_to_collection, _moviebox_fallback_collections
    results = await search_moviebox(q)
    card_platform = "oppadrama" if platform == "oppadrama" else "moviebox"
    cards = [_moviebox_result_to_collection(item, platform=card_platform) for item in results]
    if not cards:
        return {"results": _moviebox_fallback_collections("all", platform=card_platform, page=1, count=24, query=q).get("collections", []), "fallback": True}
    return {"results": cards}

@app.get("/api/moviebox/detail")
async def api_moviebox_detail(id: str, lang: str = "id"):
    from bot.scraper.moviebox_scraper import fetch_moviebox_detail
    details = await fetch_moviebox_detail(id, episode_num=1)
    return {"details": details}

@app.get("/api/moviebox/token")
async def api_moviebox_token(movie_id: str, episode: int, title: str, cover: str = ""):
    token_payload = {
        "user_id": 0,
        "movie_id": movie_id,
        "season": 1,
        "episode": int(episode),
        "type": "moviebox",
        "title": title,
        "thumbnail": cover,
        "subtitle": "id",
        "quality": "AUTO"
    }
    token = generate_watch_token(token_payload)
    return {"token": token, "watch_url": f"/watch/{token}"}
