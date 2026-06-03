import asyncio
import os
import re
import html
import uvicorn
from dotenv import load_dotenv
import sys
import enum

# Monkey-patch StrEnum for Python 3.10 compatibility with moviebox-api
if not hasattr(enum, "StrEnum"):
    class StrEnum(str, enum.Enum):
        pass
    enum.StrEnum = StrEnum
    sys.modules["enum"] = enum


# Monkey patch aiohttp to disable SSL verification globally (fixes RDP certificate issues)
try:
    import aiohttp
    _orig_init = aiohttp.TCPConnector.__init__
    def _patched_init(self, *args, **kwargs):
        if 'ssl' not in kwargs:
            kwargs['ssl'] = False
        _orig_init(self, *args, **kwargs)
    aiohttp.TCPConnector.__init__ = _patched_init
    print("[PATCH] Globally disabled aiohttp SSL verification for RDP environment compatibility.")
except Exception as e:
    print(f"[PATCH] Failed to patch aiohttp: {e}")

# Add project root directory to Python search path
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.append(PROJECT_ROOT)

# Explicitly load .env file from project root
ENV_PATH = os.path.join(PROJECT_ROOT, ".env")
load_dotenv(dotenv_path=ENV_PATH)

from aiogram import Bot, Dispatcher

from bot.database.db_helper import init_db
from bot.handlers.main_handlers import router
from bot.web_player.server import app

if sys.platform.startswith("win"):
    CLOUDFLARED_PATH = os.path.join(PROJECT_ROOT, "cloudflared.exe")
else:
    CLOUDFLARED_PATH = os.path.join(PROJECT_ROOT, "cloudflared")

def update_env_play_domain(new_url: str):
    """Update PLAY_DOMAIN value in .env file and os.environ."""
    try:
        with open(ENV_PATH, "r", encoding="utf-8") as f:
            lines = f.readlines()
        updated = []
        found = False
        for line in lines:
            if line.startswith("PLAY_DOMAIN="):
                updated.append(f"PLAY_DOMAIN={new_url}\n")
                found = True
            else:
                updated.append(line)
        if not found:
            updated.append(f"PLAY_DOMAIN={new_url}\n")
        with open(ENV_PATH, "w", encoding="utf-8") as f:
            f.writelines(updated)
        os.environ["PLAY_DOMAIN"] = new_url
        print(f"[TUNNEL] PLAY_DOMAIN updated to: {new_url}")
    except Exception as e:
        print(f"[TUNNEL] Failed to update .env: {e}")

async def auto_tunnel():
    """Automatically start cloudflared tunnel and capture the public URL."""
    if not os.path.exists(CLOUDFLARED_PATH):
        print("[TUNNEL] cloudflared.exe not found, skipping tunnel.")
        return

    token = os.getenv("CLOUDFLARE_TUNNEL_TOKEN")
    if token:
        domain = os.getenv("DOMAIN", "teamdl.my.id")
        play_url = f"https://{domain}"
        update_env_play_domain(play_url)
        print(f"[TUNNEL] Starting Custom Cloudflare Tunnel for domain: {play_url}")
        
        try:
            proc = await asyncio.create_subprocess_exec(
                CLOUDFLARED_PATH, "tunnel", "run", "--token", token,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
            while True:
                line_bytes = await proc.stdout.readline()
                if not line_bytes:
                    break
                line = line_bytes.decode("utf-8", errors="ignore").strip()
                if line:
                    print(f"[TUNNEL] {line}")
        except Exception as e:
            print(f"[TUNNEL] Error running cloudflared: {e}")
    else:
        port = int(os.getenv("PORT", 8000))
        print(f"[TUNNEL] Starting Cloudflare Tunnel on port {port}...")

        try:
            proc = await asyncio.create_subprocess_exec(
                CLOUDFLARED_PATH, "tunnel", "--url", f"http://localhost:{port}",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )

            # Read output lines until we find the tunnel URL
            url_pattern = re.compile(r"https://[a-z0-9\-]+\.trycloudflare\.com")
            tunnel_url = None

            while True:
                line_bytes = await proc.stdout.readline()
                if not line_bytes:
                    break
                line = line_bytes.decode("utf-8", errors="ignore").strip()
                if line:
                    print(f"[TUNNEL] {line}")

                match = url_pattern.search(line)
                if match and tunnel_url is None:
                    tunnel_url = match.group(0)
                    update_env_play_domain(tunnel_url)
                    print(f"[TUNNEL] OK Tunnel aktif: {tunnel_url}")

        except Exception as e:
            print(f"[TUNNEL] Error running cloudflared: {e}")

async def run_china_updater(bot: Bot):
    """
    Background scheduler checking for C-Drama updates every 5 minutes
    and sending Telegram notifications to users who favorited them.
    """
    # Wait a bit before first check to allow system initialization
    await asyncio.sleep(10)
    while True:
        try:
            print("[SCHEDULER] Checking for C-Drama updates...")
            from bot.scraper.china_update_checker import check_china_drama_updates
            from bot.database.db_helper import get_china_drama, upsert_china_drama, get_db
            from bot.database.models import Favorite, User, Follow
            from bot.scraper.china_drama_scraper import fetch_china_drama_detail
            
            updates = await check_china_drama_updates()
            for update in updates:
                slug = update["id"]
                title = update["title"]
                latest_ep = update["latest_episode"]
                
                db_drama = get_china_drama(slug)
                is_new_ep = False
                
                if not db_drama:
                    # New drama!
                    details = await fetch_china_drama_detail(slug)
                    if details:
                        upsert_china_drama(
                            drama_id=slug,
                            title=details["name"],
                            china_title=details["china_title"],
                            description=details["description"],
                            genre=",".join(details["genres"]),
                            status=details["status"],
                            episode_count=len(details["episodes"]),
                            poster=details["cover_vertical"]
                        )
                        is_new_ep = True
                elif latest_ep > db_drama.episode_count:
                    # New episode released!
                    details = await fetch_china_drama_detail(slug)
                    if details:
                        upsert_china_drama(
                            drama_id=slug,
                            title=details["name"],
                            china_title=details["china_title"],
                            description=details["description"],
                            genre=",".join(details["genres"]),
                            status=details["status"],
                            episode_count=len(details["episodes"]),
                            poster=details["cover_vertical"]
                        )
                        is_new_ep = True
                        
                if is_new_ep:
                    # Send updates to private channel if configured
                    from bot.database.db_helper import get_param_mapping
                    update_channel_id = get_param_mapping("update_channel_id")
                    if update_channel_id:
                        try:
                            update_thread_id = get_param_mapping("update_thread_id")
                            thread_id = int(update_thread_id) if update_thread_id else None
                            if details:
                                name = details.get("name") or title
                                score = details.get("score") or "N/A"
                                genres = details.get("genres") or []
                                genres_str = ", ".join(genres) if genres else "N/A"
                                synopsis = details.get("description") or "Tidak ada sinopsis."
                                poster_url = details.get("cover_vertical") or details.get("cover_horizontal")
                                
                                if len(synopsis) > 350:
                                    synopsis = synopsis[:347] + "..."
                                
                                bot_me = await bot.get_me()
                                bot_username = bot_me.username
                                clean_name = re.sub(r'[^a-zA-Z0-9\s]', '', name)
                                slug_param = clean_name.replace(" ", "_")
                                deep_link = f"https://t.me/{bot_username}?start={slug_param}"
                                
                                from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
                                markup = InlineKeyboardMarkup(inline_keyboard=[[
                                    InlineKeyboardButton(text="🔍 Tonton Drama di Bot", url=deep_link)
                                ]])
                                
                                caption = (
                                    f"🎬 <b>UPDATE DRAMA BARU! (C-Drama)</b> 🎬\n\n"
                                    f"🔥 <b>{html.escape(name)} [SUB IDN]</b>\n"
                                    f"📺 <b>Episode:</b> {latest_ep}\n"
                                    f"⭐ <b>Rating:</b> {score}\n"
                                    f"🏷️ <b>Genre:</b> {html.escape(genres_str)}\n\n"
                                    f"📝 <b>Sinopsis:</b>\n"
                                    f"<i>{html.escape(synopsis)}</i>\n\n"
                                    f"✨ Nikmati streaming lancar dengan sub Indo hanya di bot kami! 👇"
                                )
                                
                                if poster_url:
                                    await bot.send_photo(
                                        chat_id=update_channel_id,
                                        message_thread_id=thread_id,
                                        photo=poster_url,
                                        caption=caption,
                                        parse_mode="HTML",
                                        reply_markup=markup,
                                        disable_notification=False
                                    )
                                else:
                                    await bot.send_message(
                                        chat_id=update_channel_id,
                                        message_thread_id=thread_id,
                                        text=caption,
                                        parse_mode="HTML",
                                        reply_markup=markup,
                                        disable_notification=False
                                    )
                                print(f"[SCHEDULER] Successfully sent C-Drama update for '{name}' Ep {latest_ep} to channel {update_channel_id} (thread: {thread_id})")
                        except Exception as ec:
                            print(f"[SCHEDULER] Error sending C-Drama update to channel: {ec}")

                    # Send notifications to users who followed this C-Drama (respect global opt-out)
                    db = get_db()
                    try:
                        # Find all followers of this drama
                        follows = db.query(Follow).filter(Follow.movie_id == f"china:{slug}").all()
                        for foll in follows:
                            try:
                                # Query user notification setting (respect global opt-out)
                                u = db.query(User).filter(User.user_id == foll.user_id).first()
                                if u and getattr(u, "notifications_enabled", 1) == 0:
                                    continue
                                    
                                msg = (
                                    f"🔔 <b>Episode Baru Rilis!</b>\n\n"
                                    f"🎬 <b>{title} [SUB IDN]</b>\n"
                                    f"📺 <b>Episode {latest_ep}</b> sekarang sudah tersedia untuk ditonton!\n\n"
                                    f"Klik menu di bot untuk mulai menonton sekarang. Selamat menyaksikan! 🎉"
                                )
                                await bot.send_message(chat_id=foll.user_id, text=msg, parse_mode="HTML")
                                await asyncio.sleep(0.05) # Rate-limit protection
                            except Exception as ex:
                                print(f"[SCHEDULER] Error notifying user {foll.user_id}: {ex}")
                    except Exception as e:
                        print(f"[SCHEDULER] Error in C-Drama update notification: {e}")
                    finally:
                        db.close()
                        
        except Exception as e:
            print(f"[SCHEDULER] Error in C-Drama updates check: {e}")
            
        await asyncio.sleep(300)  # Check every 5 minutes

async def run_snssb_updater(bot: Bot):
    """
    Background scheduler checking for SNSSB updates every 5 minutes
    and sending Telegram notifications to users who followed them.
    """
    # Wait a bit before first check to allow system initialization (staggered with china updater)
    await asyncio.sleep(20)
    while True:
        try:
            print("[SCHEDULER] Checking for SNSSB updates...")
            from bot.database.db_helper import get_snssb_drama, upsert_snssb_drama, get_db
            from bot.database.models import User, Follow, SnssbDrama
            from bot.scraper.snssb.detail_scraper import fetch_snssb_detail
            
            # Fetch recently updated SNSSB dramas/shows
            url = "https://h5-api.snssb.com/cms/app/homePage/getHome?page=1"
            headers = {
                'User-Agent': 'okhttp/3.12.1',
                'clientType': 'android_tem3',
                'versionCode': '33',
                'lang': 'en',
                'deviceid': 'fe80::1'
            }
            
            import aiohttp
            updates = []
            async with aiohttp.ClientSession() as session:
                try:
                    async with session.get(url, headers=headers, timeout=10) as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            sections = data.get("data", {}).get("recommendItems", [])
                            for x in sections:
                                sec_name = x.get("homeSectionName")
                                if sec_name == "New Episodes Today":
                                    items = x.get("recommendContentVOList", [])
                                    for item in items:
                                        content_id = item.get("id")
                                        category = item.get("category") or 1
                                        title = item.get("title")
                                        latest_ep = item.get("resourceNum") or 1
                                        if content_id and title:
                                            updates.append({
                                                "id": f"{content_id}_{category}",
                                                "title": title,
                                                "latest_episode": latest_ep,
                                                "poster": item.get("imageUrl", "")
                                            })
                except Exception as ex:
                    print(f"[SCHEDULER] Error calling SNSSB home updates: {ex}")
            
            for update in updates:
                slug = update["id"] # e.g. "131543_1"
                title = update["title"]
                latest_ep = update["latest_episode"]
                
                db_drama = get_snssb_drama(slug)
                is_new_ep = False
                
                if not db_drama:
                    # New SNSSB drama tracked!
                    details = await fetch_snssb_detail(slug)
                    if details:
                        upsert_snssb_drama(
                            drama_id=slug,
                            title=details["name"],
                            description=details.get("description", ""),
                            genre=",".join(details.get("genres", [])),
                            status=details.get("status", "Ongoing"),
                            episode_count=len(details.get("episodes", [])),
                            poster=details.get("cover_vertical")
                        )
                        is_new_ep = True
                elif latest_ep > db_drama.episode_count:
                    # New episode released!
                    details = await fetch_snssb_detail(slug)
                    if details:
                        upsert_snssb_drama(
                            drama_id=slug,
                            title=details["name"],
                            description=details.get("description", ""),
                            genre=",".join(details.get("genres", [])),
                            status=details.get("status", "Ongoing"),
                            episode_count=len(details.get("episodes", [])),
                            poster=details.get("cover_vertical")
                        )
                        is_new_ep = True
                        
                if is_new_ep:
                    # Send updates to private channel if configured
                    from bot.database.db_helper import get_param_mapping
                    update_channel_id = get_param_mapping("update_channel_id")
                    if update_channel_id:
                        try:
                            update_thread_id = get_param_mapping("update_thread_id")
                            thread_id = int(update_thread_id) if update_thread_id else None
                            if details:
                                name = details.get("name") or title
                                score = details.get("score") or "N/A"
                                genres = details.get("genres") or []
                                genres_str = ", ".join(genres) if genres else "N/A"
                                synopsis = details.get("description") or "Tidak ada sinopsis."
                                poster_url = details.get("cover_vertical") or details.get("cover_horizontal")
                                
                                if len(synopsis) > 350:
                                    synopsis = synopsis[:347] + "..."
                                
                                bot_me = await bot.get_me()
                                bot_username = bot_me.username
                                clean_name = re.sub(r'[^a-zA-Z0-9\s]', '', name)
                                slug_param = clean_name.replace(" ", "_")
                                deep_link = f"https://t.me/{bot_username}?start={slug_param}"
                                
                                from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
                                markup = InlineKeyboardMarkup(inline_keyboard=[[
                                    InlineKeyboardButton(text="🔍 Tonton Drama di Bot", url=deep_link)
                                ]])
                                
                                caption = (
                                    f"🎬 <b>UPDATE DRAMA BARU! (Short Drama)</b> 🎬\n\n"
                                    f"🔥 <b>{html.escape(name)}</b>\n"
                                    f"📺 <b>Episode:</b> {latest_ep}\n"
                                    f"⭐ <b>Rating:</b> {score}\n"
                                    f"🏷️ <b>Genre:</b> {html.escape(genres_str)}\n\n"
                                    f"📝 <b>Sinopsis:</b>\n"
                                    f"<i>{html.escape(synopsis)}</i>\n\n"
                                    f"✨ Nikmati streaming lancar dengan sub Indo hanya di bot kami! 👇"
                                )
                                
                                if poster_url:
                                    await bot.send_photo(
                                        chat_id=update_channel_id,
                                        message_thread_id=thread_id,
                                        photo=poster_url,
                                        caption=caption,
                                        parse_mode="HTML",
                                        reply_markup=markup,
                                        disable_notification=False
                                    )
                                else:
                                    await bot.send_message(
                                        chat_id=update_channel_id,
                                        message_thread_id=thread_id,
                                        text=caption,
                                        parse_mode="HTML",
                                        reply_markup=markup,
                                        disable_notification=False
                                    )
                                print(f"[SCHEDULER] Successfully sent SNSSB update for '{name}' Ep {latest_ep} to channel {update_channel_id} (thread: {thread_id})")
                        except Exception as ec:
                            print(f"[SCHEDULER] Error sending SNSSB update to channel: {ec}")

                    # Send notifications to users who followed this SNSSB Drama (respect global opt-out)
                    db = get_db()
                    try:
                        # Find all followers of this drama
                        follows = db.query(Follow).filter(Follow.movie_id == f"snssb:{slug}").all()
                        for foll in follows:
                            try:
                                # Query user notification setting (respect global opt-out)
                                u = db.query(User).filter(User.user_id == foll.user_id).first()
                                if u and getattr(u, "notifications_enabled", 1) == 0:
                                    continue
                                    
                                msg = (
                                    f"🔔 <b>Episode Baru Rilis! (Short/Series)</b>\n\n"
                                    f"🎬 <b>{title}</b>\n"
                                    f"📺 <b>Episode {latest_ep}</b> sekarang sudah tersedia untuk ditonton!\n\n"
                                    f"Klik menu di bot untuk mulai menonton sekarang. Selamat menyaksikan! 🎉"
                                )
                                await bot.send_message(chat_id=foll.user_id, text=msg, parse_mode="HTML")
                                await asyncio.sleep(0.05) # Rate-limit protection
                            except Exception as ex:
                                print(f"[SCHEDULER] Error notifying user {foll.user_id} of SNSSB: {ex}")
                    except Exception as e:
                        print(f"[SCHEDULER] Error in SNSSB update notification: {e}")
                    finally:
                        db.close()
                        
        except Exception as e:
            print(f"[SCHEDULER] Error in SNSSB updates check: {e}")
            
        await asyncio.sleep(300)  # Check every 5 minutes

async def post_daily_calendar(bot: Bot):
    """
    Fetch the today's Loklok release schedule, format it in Indonesian,
    and post a beautiful calendar photo card to the private channel.
    """
    from bot.database.db_helper import get_param_mapping
    update_channel_id = get_param_mapping("update_channel_id")
    if not update_channel_id:
        print("[CALENDAR] No update_channel_id configured, skipping calendar post.")
        return
        
    url = "https://h5-api.snssb.com/cms/app/homePage/getHome?page=1"
    headers = {
        'User-Agent': 'okhttp/3.12.1',
        'clientType': 'android_tem3',
        'versionCode': '33',
        'lang': 'en',
        'deviceid': 'fe80::1'
    }
    
    import aiohttp
    new_episodes = []
    coming_soon = []
    
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url, headers=headers, timeout=15) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    sections = data.get("data", {}).get("recommendItems", [])
                    for x in sections:
                        name = x.get("homeSectionName")
                        items = x.get("recommendContentVOList", [])
                        if name == "New Episodes Today":
                            for item in items:
                                title = item.get("title") or item.get("videoName")
                                ep = item.get("resourceNum") or 1
                                score = item.get("score") or "N/A"
                                type_name = item.get("dramaTypeVo", {}).get("dramaName") or "Drama"
                                if title:
                                    new_episodes.append({
                                        "title": title,
                                        "episode": ep,
                                        "score": score,
                                        "type": type_name
                                    })
                        elif name == "Coming Soon":
                            for item in items:
                                title = item.get("title")
                                online_time = item.get("onlineTime")
                                if title and online_time == "Today":
                                    coming_soon.append({
                                        "title": title,
                                        "online_time": online_time
                                    })
    except Exception as ex:
        print(f"[CALENDAR] Error fetching Loklok calendar schedule: {ex}")
        
    if not new_episodes and not coming_soon:
        print("[CALENDAR] No releases found for today, skipping post.")
        return
        
    # Format Indonesian Date
    from datetime import datetime
    days_idn = ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"]
    months_idn = [
        "Januari", "Februari", "Maret", "April", "Mei", "Juni",
        "Juli", "Agustus", "September", "Oktober", "November", "Desember"
    ]
    now = datetime.now()
    day_name = days_idn[now.weekday()]
    month_name = months_idn[now.month - 1]
    date_str = f"{day_name}, {now.day} {month_name} {now.year}"
    
    caption = (
        f"📅 <b>JADWAL RILIS HARI INI (Loklok)</b> 📅\n"
        f"🗓️ <i>{date_str}</i>\n\n"
    )
    
    if new_episodes:
        caption += "📺 <b>EPISODE BARU RILIS HARI INI:</b>\n"
        for item in new_episodes[:12]:  # Limit to 12 items to prevent text overflow
            title = item["title"]
            ep = item["episode"]
            score = item["score"]
            cat_name = item["type"].title()
            caption += f"• <b>{html.escape(title)}</b> ({cat_name}) - Ep {ep} [⭐ {score}]\n"
        caption += "\n"
        
    if coming_soon:
        caption += "🚀 <b>SEGERA TAYANG HARI INI (COMING SOON):</b>\n"
        for item in coming_soon[:8]:
            title = item["title"]
            caption += f"• <b>{html.escape(title)}</b> - Tayang Hari Ini!\n"
        caption += "\n"
        
    caption += "🔍 Cari & tonton semua judul di atas secara instan di bot kami! 👇"
    
    try:
        bot_me = await bot.get_me()
        bot_username = bot_me.username
    except Exception:
        bot_username = "botvlix"
        
    from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
    markup = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🔍 Cari & Tonton di Bot", url=f"https://t.me/{bot_username}")
    ]])
    
    try:
        banner = "https://img.veraflix.com/cover/20250630/1751274529773_1a7cb4eecb7c88cfd3978d9f78850ad9横.webp"
        await bot.send_photo(
            chat_id=update_channel_id,
            photo=banner,
            caption=caption,
            parse_mode="HTML",
            reply_markup=markup,
            disable_notification=False
        )
        print(f"[CALENDAR] Successfully posted daily calendar schedule for {date_str} to channel {update_channel_id}")
    except Exception as e:
        print(f"[CALENDAR] Error sending calendar post to channel: {e}")

async def run_calendar_scheduler(bot: Bot):
    """
    Daily background scheduler checking every 5 minutes.
    At 09:00 AM local time, posts today's Loklok release schedule.
    """
    # Wait 30 seconds before first check to let system initialize
    await asyncio.sleep(30)
    while True:
        try:
            from datetime import datetime
            now = datetime.now()
            # If the current hour is 9
            if now.hour == 9:
                from bot.database.db_helper import get_param_mapping, save_param_mapping
                today_str = now.strftime("%Y-%m-%d")
                last_posted = get_param_mapping("last_calendar_post_date")
                
                if last_posted != today_str:
                    print(f"[SCHEDULER] Time is 09:00 AM. Posting daily release calendar for {today_str}...")
                    await post_daily_calendar(bot)
                    save_param_mapping("last_calendar_post_date", today_str)
        except Exception as e:
            print(f"[SCHEDULER] Error in calendar scheduler loop: {e}")
            
        await asyncio.sleep(300)  # Check every 5 minutes

async def run_bot(bot: Bot):
    dp = Dispatcher()
    dp.include_router(router)
    
    print("[BOT] Telegram Bot starting up...")
    try:
        # Clear any pending updates and start polling
        await bot.delete_webhook(drop_pending_updates=True)
        await dp.start_polling(bot)
    except Exception as e:
        print(f"Error in Bot loop: {e}")

async def run_server():
    port = int(os.getenv("PORT", 8000))
    # Configure uvicorn configuration
    config = uvicorn.Config(
        app, 
        host="0.0.0.0", 
        port=port, 
        log_level="info",
        loop="asyncio"
    )
    server = uvicorn.Server(config)
    print(f"[WEB] FastAPI Web Server starting on port {port}...")
    try:
        await server.serve()
    except Exception as e:
        print(f"Error in Web Server loop: {e}")

async def send_online_notifications(bot: Bot):
    """
    Startup task that checks if a restart occurred via system_restart_pending flag
    and sends online notifications to all registered users and room hosts.
    """
    await asyncio.sleep(5) # Let systems initialize first
    try:
        from bot.database.db_helper import get_param_mapping, get_db
        from bot.database.models import ParamMap
    except Exception as e:
        print(f"[STARTUP] Error importing DB modules: {e}")
        return

    try:
        pending_notice = get_param_mapping("system_restart_pending")
    except Exception as e:
        print(f"[STARTUP] Error getting restart flag: {e}")
        return

    if pending_notice:
        print("[STARTUP] System restart recovery detected! Sending online notifications...")
        
        # Delete flag immediately to prevent repeat broadcasts
        db = get_db()
        try:
            db.query(ParamMap).filter(ParamMap.short_id == "system_restart_pending").delete()
            db.commit()
        except Exception as e:
            print(f"[STARTUP] Error deleting system_restart_pending flag: {e}")
        finally:
            db.close()
            
        # Query users & active room hosts
        user_ids = []
        host_ids = set()
        try:
            db = get_db()
            from bot.database.models import User, WatchRoom
            db_users = db.query(User).filter((User.notifications_enabled == 1) | (User.notifications_enabled == None)).all()
            user_ids = [u.user_id for u in db_users]
            
            db_rooms = db.query(WatchRoom).all()
            host_ids = {r.host_user_id for r in db_rooms if r.host_user_id}
        except Exception as e:
            print(f"[STARTUP] Error querying DB: {e}")
        finally:
            db.close()

        # Compile messages
        user_online_msg = (
            "✅ <b>Sistem Kembali Online</b>\n\n"
            "Maintenance / penyegaran sistem telah selesai.\n"
            "Seluruh fitur sekarang dapat digunakan kembali.\n\n"
            "Terima kasih atas kesabaran Anda!"
        )
        
        room_online_msg = (
            "✅ <b>System Online: Nobar Room</b>\n\n"
            "Restart sistem telah selesai.\n"
            "Seluruh layanan room telah kembali normal.\n\n"
            "Selamat menikmati layanan kembali!"
        )

        # Notify hosts
        for hid in host_ids:
            try:
                await bot.send_message(chat_id=hid, text=room_online_msg, parse_mode="HTML")
                await asyncio.sleep(0.05)
            except Exception:
                pass

        # Notify users
        for uid in user_ids:
            if uid in host_ids:
                continue
            try:
                await bot.send_message(chat_id=uid, text=user_online_msg, parse_mode="HTML")
                await asyncio.sleep(0.05)
            except Exception:
                pass

def silence_windows_errors(loop, context):
    """Silence Windows-specific ProactorEventLoop ConnectionResetError [WinError 10054] warnings gracefully."""
    exception = context.get("exception")
    if isinstance(exception, ConnectionResetError):
        return
    if isinstance(exception, OSError) and exception.errno == 10054:
        return
    loop.default_exception_handler(context)

async def main():
    print("[START] Initializing TeamDL Streaming Bot system...")
    
    # Register Windows Proactor event loop exception handler to suppress connection resets
    try:
        loop = asyncio.get_running_loop()
        loop.set_exception_handler(silence_windows_errors)
        print("[PATCH] Suppressing Windows socket ConnectionResetError noise.")
    except Exception as e:
        print(f"[PATCH] Failed to register loop exception handler: {e}")
        
    # Initialize DB tables and configure WAL
    init_db()
    
    bot_token = os.getenv("BOT_TOKEN")
    if not bot_token:
        print("Error: BOT_TOKEN not found in environment!")
        return
        
    bot = Bot(token=bot_token)
    app.state.bot = bot
    
    # Schedule startup online notifications if recovering from restart
    asyncio.create_task(send_online_notifications(bot))
    
    # Run bot, web server, auto tunnel, china updater, snssb updater, and calendar scheduler concurrently
    await asyncio.gather(
        run_bot(bot),
        run_server(),
        auto_tunnel(),
        run_china_updater(bot),
        run_snssb_updater(bot),
        run_calendar_scheduler(bot),
    )

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n[STOP] System stopped by user. Goodbye!")
