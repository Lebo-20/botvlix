import os
import asyncio
import html
import re
from datetime import datetime
from aiogram import Router, F
from aiogram.filters import Command, CommandObject
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton, InputMediaPhoto, FSInputFile, WebAppInfo, ErrorEvent, ChatMemberUpdated
from aiogram.exceptions import TelegramBadRequest
from bot.database.db_helper import (
    get_or_create_user, update_user_lang, get_message_cache, set_message_cache,
    get_watch_history, get_favorites, is_favorite, add_favorite, remove_favorite,
    update_user_subtitle_lang, update_user_quality, delete_watch_history, get_stats,
    ban_user, unban_user, add_user_time, get_china_drama, upsert_china_drama,
    search_china_dramas_db, get_dramas_by_genre, get_ongoing_dramas, get_all_china_dramas,
    get_param_mapping, save_param_mapping,
    pair_device, get_user_devices, remove_device, update_user_cast_settings, get_db,
    is_following, add_follow, remove_follow
)
from bot.database.models import Device
from bot.web_player.server import tv_registry, is_stream_url_live
from bot.locales.translations import get_text
from bot.services.source_router import perform_combined_search, fetch_media_detail
from bot.scraper.china_episode_scraper import fetch_china_episode_sources
from bot.scraper.china_stream_extractor import extract_direct_m3u8
from bot.utils.crypto import generate_watch_token
from bot.services.nobar.room_manager import create_watch_room, get_watch_room, delete_rooms_by_host
from bot.services.telegram_uploader import process_and_upload_video
import urllib.parse

from aiogram import Router, F, BaseMiddleware
from aiogram.types import TelegramObject

class MaintenanceMiddleware(BaseMiddleware):
    async def __call__(self, handler, event: TelegramObject, data: dict):
        user_id = None
        if hasattr(event, "from_user") and event.from_user:
            user_id = event.from_user.id
            
        if user_id:
            from bot.database.db_helper import get_param_mapping, get_or_create_user
            user = get_or_create_user(user_id)
            is_offline = get_param_mapping("system_offline") == "1"
            
            if is_offline and user.role not in ['owner', 'admin']:
                from aiogram.types import Message, CallbackQuery
                if isinstance(event, Message):
                    if event.text and event.text.startswith("/"):
                        if event.text.startswith("/start"):
                            await event.answer("⚠️ <b>LAYANAN NONAKTIF</b>\n\nSistem saat ini sedang dinonaktifkan oleh administrator untuk pemeliharaan. Silakan hubungi admin atau coba lagi nanti.", parse_mode="HTML")
                        return
                    await event.answer("⚠️ <b>LAYANAN NONAKTIF</b>\n\nSistem saat ini sedang dinonaktifkan oleh administrator untuk pemeliharaan. Silakan hubungi admin atau coba lagi nanti.", parse_mode="HTML")
                    return
                elif isinstance(event, CallbackQuery):
                    await event.answer("⚠️ Layanan saat ini dinonaktifkan oleh admin.", show_alert=True)
                    return
                    
        return await handler(event, data)

router = Router()
router.message.outer_middleware(MaintenanceMiddleware())
router.callback_query.outer_middleware(MaintenanceMiddleware())

import logging

@router.errors()
async def telegram_error_handler(event: ErrorEvent):
    exception = event.exception
    if isinstance(exception, TelegramBadRequest):
        msg = str(exception).lower()
        if "query is too old" in msg or "query id is invalid" in msg:
            # Silence query timeout errors gracefully (harmless warning)
            logging.warning(f"[TELEGRAM] Ignored expired callback query: {exception}")
            return True
        if "message is not modified" in msg:
            # Silence message not modified errors gracefully
            logging.info("[TELEGRAM] Message is not modified, skipped.")
            return True
    return False

@router.my_chat_member()
async def bot_member_updated(update: ChatMemberUpdated):
    """
    Automatically capture the chat ID when the bot is added to a channel
    or group as an administrator, and save it under update_channel_id.
    """
    chat = update.chat
    new_member = update.new_chat_member
    
    if new_member.status == "administrator":
        chat_id = chat.id
        save_param_mapping("update_channel_id", str(chat_id))
        
        # Send confirmation message to the channel
        try:
            await update.bot.send_message(
                chat_id=chat_id,
                text=(
                    f"✅ <b>Bot Terkoneksi!</b>\n\n"
                    f"Channel ini (<code>{html.escape(chat.title or 'Private Channel')}</code>) "
                    f"sekarang akan menerima update drama otomatis dari <b>Botvlix</b>.\n"
                    f"Notifikasi dan tombol pencarian bot telah aktif! 🚀"
                ),
                parse_mode="HTML"
            )
            print(f"[BOT] Connected as admin to channel: {chat.title} ({chat_id})")
        except Exception as e:
            print(f"[BOT] Error sending welcome message to channel {chat_id}: {e}")

BANNER_URL = "https://img.veraflix.com/cover/20250630/1751274529773_1a7cb4eecb7c88cfd3978d9f78850ad9横.webp"
BANNER_FILE_ID = None

pending_restart_notices = {}

import hashlib

def get_short_param(long_param: str) -> str:
    if not long_param or len(long_param) <= 25:
        return long_param
    short_id = "sh_" + hashlib.md5(long_param.encode('utf-8')).hexdigest()[:8]
    existing = get_param_mapping(short_id)
    if not existing:
        save_param_mapping(short_id, long_param)
    return short_id
    
def get_long_param(short_param: str) -> str:
    if not short_param:
        return short_param
    existing = get_param_mapping(short_param)
    return existing if existing else short_param

def _clean_search_result_title(item: dict) -> str:
    title = item.get("raw_name") or item.get("name") or ""
    return re.sub(r"^[^\w\d]+", "", title).strip()

def _mini_web_url_for_search_item(item: dict, user, lang: str) -> str | None:
    media_type = item.get("type")
    if media_type not in {"snssb", "moviebox", "pinedrama", "drachin", "dracinema"}:
        return None

    play_domain = os.getenv("PLAY_DOMAIN", "https://teamdl.my.id")
    catalog_token = generate_watch_token({
        "user_id": user.user_id,
        "movie_id": f"{media_type}_catalog",
        "season": 1,
        "episode": 1,
        "type": media_type,
        "title": "",
        "thumbnail": "",
        "subtitle": user.subtitle_language or "id",
        "quality": user.preferred_quality or "AUTO"
    })

    q = urllib.parse.quote(_clean_search_result_title(item))
    url_lang = "en" if lang == "en" else "id"
    if media_type == "snssb":
        return f"{play_domain}/snssb-collections?v=1.0.5&token={catalog_token}&lang={url_lang}&q={q}"
    if media_type == "moviebox":
        platform = item.get("platform") or "moviebox"
        if platform not in {"moviebox", "oppadrama"}:
            platform = "moviebox"
        return f"{play_domain}/moviebox-collections?v=1.0.2&platform={platform}&token={catalog_token}&lang={url_lang}&q={q}"
    if media_type == "pinedrama":
        return f"{play_domain}/pinedrama-collections?v=1.0.4&token={catalog_token}&lang={url_lang}&q={q}"
    if media_type in {"drachin", "dracinema"}:
        return f"{play_domain}/drachin-collections?v=1.0.1&token={catalog_token}&lang={url_lang}&q={q}"
    return None

def _search_result_button(item: dict, user, lang: str) -> InlineKeyboardButton | None:
    web_url = _mini_web_url_for_search_item(item, user, lang)
    if web_url:
        return InlineKeyboardButton(text=item["name"], web_app=WebAppInfo(url=web_url))

    short_wp = get_short_param(item['website_param'])
    callback_data = f"detail:{item['type']}:{short_wp}"
    if len(callback_data.encode('utf-8')) <= 64:
        return InlineKeyboardButton(text=item['name'], callback_data=callback_data)
    return None

def get_banner_media():
    global BANNER_FILE_ID
    if BANNER_FILE_ID:
        return BANNER_FILE_ID
    
    logo_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "logo.jpg"))
    if os.path.exists(logo_path):
        return FSInputFile(logo_path)
    return BANNER_URL

# Keyboards
def get_language_keyboard() -> InlineKeyboardMarkup:
    buttons = [
        [InlineKeyboardButton(text="🇮🇩 Bahasa Indonesia", callback_data="lang:in_ID")],
        [InlineKeyboardButton(text="🇺🇸 English", callback_data="lang:en")],
        [InlineKeyboardButton(text="🇹🇭 ภาษาไทย", callback_data="lang:th")],
        [InlineKeyboardButton(text="🇨🇳 简体中文", callback_data="lang:zh_CN")],
        [InlineKeyboardButton(text="🇲🇾 Bahasa Melayu", callback_data="lang:ms")],
        [InlineKeyboardButton(text=" Tiếng Việt", callback_data="lang:vi")],
        [InlineKeyboardButton(text="🇫🇷 Français", callback_data="lang:fr")],
        [InlineKeyboardButton(text="🇪🇸 Español", callback_data="lang:es")],
        [InlineKeyboardButton(text="🇵🇹 Português", callback_data="lang:pt")],
        [InlineKeyboardButton(text="🇸🇦 العربية", callback_data="lang:ar")]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)

def get_main_keyboard(user_role: str, lang: str) -> InlineKeyboardMarkup:
    buttons = [
        [
            InlineKeyboardButton(text=get_text("search_btn", lang), callback_data="menu:search"),
            InlineKeyboardButton(text=get_text("trending_btn", lang), callback_data="menu:trending")
        ],
        [
            InlineKeyboardButton(text=get_text("history_btn", lang), callback_data="menu:history"),
            InlineKeyboardButton(text=get_text("fav_btn", lang), callback_data="menu:fav")
        ],
        [
            InlineKeyboardButton(text=get_text("china_drama_btn", lang), callback_data="china_menu:main"),
            InlineKeyboardButton(text=get_text("short_drama_btn", lang), callback_data="short_menu:main")
        ],
        [
            InlineKeyboardButton(text="📋 List Room Nobar", callback_data="menu:list_rooms")
        ],
        [
            InlineKeyboardButton(text="📅 Jadwal Rilis", callback_data="menu:calendar"),
            InlineKeyboardButton(text="📢 INFO UPDATE", url="https://t.me/+uzJBYdJ3NFwxNTFl")
        ],
        [
            InlineKeyboardButton(text=get_text("settings_btn", lang), callback_data="menu:settings"),
            InlineKeyboardButton(text=get_text("account_btn", lang), callback_data="menu:account")
        ]
    ]
    if user_role in ['owner', 'admin']:
        buttons.append([InlineKeyboardButton(text=get_text("admin_btn", lang), callback_data="menu:admin")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)

def get_china_menu_keyboard(lang: str) -> InlineKeyboardMarkup:
    buttons = [
        [
            InlineKeyboardButton(text=get_text("china_trending_btn", lang), callback_data="china_menu:category:trending"),
            InlineKeyboardButton(text=get_text("china_new_btn", lang), callback_data="china_menu:category:new")
        ],
        [
            InlineKeyboardButton(text=get_text("china_romance_btn", lang), callback_data="china_menu:category:Romance"),
            InlineKeyboardButton(text=get_text("china_wuxia_btn", lang), callback_data="china_menu:category:Wuxia")
        ],
        [
            InlineKeyboardButton(text=get_text("china_historical_btn", lang), callback_data="china_menu:category:Historical"),
            InlineKeyboardButton(text=get_text("china_fantasy_btn", lang), callback_data="china_menu:category:Fantasy")
        ],
        [
            InlineKeyboardButton(text=get_text("china_school_btn", lang), callback_data="china_menu:category:School"),
            InlineKeyboardButton(text=get_text("china_modern_btn", lang), callback_data="china_menu:category:Modern")
        ],
        [
            InlineKeyboardButton(text=get_text("china_comedy_btn", lang), callback_data="china_menu:category:Comedy"),
            InlineKeyboardButton(text=get_text("china_sad_btn", lang), callback_data="china_menu:category:Sad")
        ],
        [
            InlineKeyboardButton(text=get_text("china_search_btn", lang), callback_data="china_menu:search")
        ],
        [
            InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="menu:main")
        ]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)

# Handlers


@router.message(Command("start"))
async def start_cmd(message: Message, command: CommandObject = None):
    global BANNER_FILE_ID
    user = get_or_create_user(message.from_user.id, message.from_user.username)
    lang = user.language_code
    
    # Try to delete the user's /start text command to keep chat clean
    try:
        await message.delete()
    except Exception:
        pass
        
    # Delete the previous bot menu message if it exists in cache
    cache = get_message_cache(message.from_user.id)
    if cache:
        try:
            await message.bot.delete_message(chat_id=cache.chat_id, message_id=cache.message_id)
        except Exception:
            pass
            
    # Check if there is a command payload / query argument
    query = command.args if command else None
    if query:
        # Replace underscores back to spaces to decode deep-linked search slugs
        query = query.replace("_", " ").strip()
        # Perform combined search immediately!
        results = await perform_combined_search(query, lang)
        caption = get_text("search_results_title", lang, query=query)
        buttons = []
        for item in results[:10]:
            button = _search_result_button(item, user, lang)
            if button:
                buttons.append([button])
        buttons.append([InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="menu:main")])
        
        photo_to_send = get_banner_media()
        msg = await message.answer_photo(
            photo=photo_to_send,
            caption=caption,
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
        )
        set_message_cache(message.from_user.id, msg.message_id, message.chat.id, current_menu="search_results")
        return
        
    photo_to_send = get_banner_media()
    
    # Send main starting banner with language options
    msg = await message.answer_photo(
        photo=photo_to_send,
        caption=get_text("welcome", lang, name=message.from_user.full_name),
        reply_markup=get_language_keyboard()
    )
    
    # Cache file_id if local file was sent
    if not BANNER_FILE_ID and msg.photo:
        BANNER_FILE_ID = msg.photo[-1].file_id
        
    # Cache message id
    set_message_cache(message.from_user.id, msg.message_id, message.chat.id, current_menu="start")

@router.callback_query(F.data.startswith("lang:"))
async def select_lang_callback(callback: CallbackQuery):
    selected_lang = callback.data.split(":")[1]
    update_user_lang(callback.from_user.id, selected_lang)
    
    user = get_or_create_user(callback.from_user.id)
    # Edit starting message to Main Menu
    await callback.message.edit_caption(
        caption=get_text("main_menu", selected_lang),
        reply_markup=get_main_keyboard(user.role, selected_lang)
    )
    set_message_cache(callback.from_user.id, callback.message.message_id, callback.message.chat.id, current_menu="main")
    await callback.answer()

@router.callback_query(F.data == "menu:main")
async def back_to_main(callback: CallbackQuery):
    user = get_or_create_user(callback.from_user.id)
    lang = user.language_code
    
    photo_to_send = get_banner_media()
    
    await callback.message.edit_media(
        media=InputMediaPhoto(media=photo_to_send, caption=get_text("main_menu", lang))
    )
    await callback.message.edit_reply_markup(
        reply_markup=get_main_keyboard(user.role, lang)
    )
    set_message_cache(callback.from_user.id, callback.message.message_id, callback.message.chat.id, current_menu="main")
    await callback.answer()

@router.callback_query(F.data.startswith("short_menu:"))
async def short_menu_callback(callback: CallbackQuery):
    parts = callback.data.split(":")
    action = parts[1] if len(parts) > 1 else "main"
    
    user = get_or_create_user(callback.from_user.id)
    lang = user.language_code
    
    if action == "main":
        play_domain = os.getenv("PLAY_DOMAIN", "https://teamdl.my.id")
        catalog_token = generate_watch_token({
            "user_id": callback.from_user.id,
            "movie_id": "catalog_access",
            "season": 1,
            "episode": 1,
            "type": "catalog",
            "title": "Web Catalog",
            "thumbnail": "",
            "subtitle": lang,
            "quality": "AUTO"
        })
        snssb_web_url = f"{play_domain}/snssb-collections?v=1.0.4&token={catalog_token}"
        moviebox_web_url = f"{play_domain}/moviebox-collections?v=1.0.1&token={catalog_token}"
        oppadrama_web_url = f"{play_domain}/moviebox-collections?platform=oppadrama&v=1.0.1&token={catalog_token}"
        ca3d_web_url = f"{play_domain}/ca3d-collections?v=1.0.1&token={catalog_token}"
        buttons = [
            [InlineKeyboardButton(text="📱 SNSSB Short Drama", callback_data="short_menu:snssb:0")],
            [InlineKeyboardButton(text="🌐 SNSSB Web Katalog", web_app=WebAppInfo(url=snssb_web_url))],
            [InlineKeyboardButton(text="🐉 Donghua Indo Web", web_app=WebAppInfo(url=ca3d_web_url))],
            [InlineKeyboardButton(text="📦 PineDrama Short Drama", callback_data="pinedrama:main")],
            [InlineKeyboardButton(text="👑 Drachin VIP", callback_data="drachin:main")],
            [
                InlineKeyboardButton(text="🎬 MovieBox Web", web_app=WebAppInfo(url=moviebox_web_url)),
                InlineKeyboardButton(text="💗 OppaDrama Web", web_app=WebAppInfo(url=oppadrama_web_url))
            ],
            [InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="menu:main")]
        ]
        photo_to_send = get_banner_media()
        caption = "🎭 <b>Pilih Platform Short Drama</b>\n\nSilakan pilih platform short drama yang ingin Anda tonton:"
        await callback.message.edit_media(
            media=InputMediaPhoto(media=photo_to_send, caption=caption, parse_mode="HTML")
        )
        await callback.message.edit_reply_markup(
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
        )
        set_message_cache(callback.from_user.id, callback.message.message_id, callback.message.chat.id, current_menu="short_platforms")
        await callback.answer()
        return

    elif action == "snssb":
        page = int(parts[2]) if len(parts) > 2 else 0
        await callback.answer("Loading shorts...")
        from bot.services.source_router import get_popular_snssb_shorts
        shorts = await get_popular_snssb_shorts()
        
        page_size = 8
        total_pages = (len(shorts) - 1) // page_size + 1
        page = max(0, min(page, total_pages - 1))
        
        start_idx = page * page_size
        end_idx = start_idx + page_size
        page_shorts = shorts[start_idx:end_idx]
        
        play_domain = os.getenv("PLAY_DOMAIN", "https://teamdl.my.id")
        catalog_token = generate_watch_token({
            "user_id": callback.from_user.id,
            "movie_id": "catalog_access",
            "season": 1,
            "episode": 1,
            "type": "catalog",
            "title": "SNSSB Catalog",
            "thumbnail": "",
            "subtitle": lang,
            "quality": "AUTO"
        })
        web_app_url = f"{play_domain}/snssb-collections?v=1.0.4&token={catalog_token}"
        buttons = [
            [InlineKeyboardButton(text="🌐 Buka Web Katalog", web_app=WebAppInfo(url=web_app_url))]
        ]
        for item in page_shorts:
            buttons.append([InlineKeyboardButton(text=item["name"], callback_data=f"detail:snssb:{item['website_param']}")])
            
        # Navigation row
        nav_row = []
        if page > 0:
            nav_row.append(InlineKeyboardButton(text="⬅️ Sebelumnya", callback_data=f"short_menu:snssb:{page-1}"))
        if total_pages > 1:
            nav_row.append(InlineKeyboardButton(text=f"{page+1}/{total_pages}", callback_data="noop"))
        if page < total_pages - 1:
            nav_row.append(InlineKeyboardButton(text="Selanjutnya ➡️", callback_data=f"short_menu:snssb:{page+1}"))
            
        if nav_row:
            buttons.append(nav_row)
            
        buttons.append([InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="short_menu:main")])
        
        photo_to_send = get_banner_media()
        caption = get_text("short_menu_title", lang)
        
        await callback.message.edit_media(
            media=InputMediaPhoto(media=photo_to_send, caption=caption, parse_mode="HTML")
        )
        await callback.message.edit_reply_markup(
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
        )
        set_message_cache(callback.from_user.id, callback.message.message_id, callback.message.chat.id, current_menu="short_main")

@router.callback_query(F.data.startswith("pinedrama:"))
async def pinedrama_menu_callback(callback: CallbackQuery):
    parts = callback.data.split(":")
    action = parts[1] if len(parts) > 1 else "main"
    
    user = get_or_create_user(callback.from_user.id)
    lang = user.language_code
    
    if action == "main":
        play_domain = os.getenv("PLAY_DOMAIN", "https://teamdl.my.id")
        catalog_token = generate_watch_token({
            "user_id": callback.from_user.id,
            "movie_id": "catalog_access",
            "season": 1,
            "episode": 1,
            "type": "catalog",
            "title": "PineDrama Catalog",
            "thumbnail": "",
            "subtitle": lang,
            "quality": "AUTO"
        })
        web_app_url = f"{play_domain}/pinedrama-collections?v=1.0.3&token={catalog_token}"
        buttons = [
            [
                InlineKeyboardButton(text="🌐 Buka Web Katalog", web_app=WebAppInfo(url=web_app_url))
            ],
            [
                InlineKeyboardButton(text="🎬 Semua Drama", callback_data="pinedrama:home:semua:1"),
                InlineKeyboardButton(text="🔥 Trending", callback_data="pinedrama:home:trending:1")
            ],
            [
                InlineKeyboardButton(text="🗂 Kategori", callback_data="pinedrama:categories"),
                InlineKeyboardButton(text="🔍 Cari Short Drama", callback_data="pinedrama:search")
            ],
            [
                InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="short_menu:main")
            ]
        ]
        caption = "📦 <b>PineDrama Short Drama Menu</b>\n\nSilakan pilih menu di bawah untuk menjelajah drama pendek PineDrama:"
        photo_to_send = get_banner_media()
        await callback.message.edit_media(
            media=InputMediaPhoto(media=photo_to_send, caption=caption, parse_mode="HTML")
        )
        await callback.message.edit_reply_markup(
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
        )
        set_message_cache(callback.from_user.id, callback.message.message_id, callback.message.chat.id, current_menu="pinedrama_main")
        await callback.answer()
        
    elif action == "home":
        scene_type = parts[2]
        page = int(parts[3]) if len(parts) > 3 else 1
        scene = 1 if scene_type == "semua" else 2
        
        await callback.answer("Loading PineDrama...")
        from bot.scraper.pinedrama_scraper import get_pinedrama_home
        
        res = await get_pinedrama_home(scene=scene, page=page, lang=lang)
        collections = res.get("collections", [])
        
        buttons = []
        for col in collections:
            col_id = col.get("collection_id")
            title = col.get("title", "")
            ep_count = col.get("total_episodes")
            display_title = f"📦 {title}"
            if ep_count:
                display_title += f" ({ep_count} Ep)"
            if col_id:
                buttons.append([InlineKeyboardButton(text=display_title, callback_data=f"detail:pinedrama:{col_id}")])
                
        nav_row = []
        if page > 1:
            nav_row.append(InlineKeyboardButton(text="⬅️ Sebelumnya", callback_data=f"pinedrama:home:{scene_type}:{page-1}"))
            
        nav_row.append(InlineKeyboardButton(text=f"Page {page}", callback_data="noop"))
        
        if len(collections) >= 15:
            nav_row.append(InlineKeyboardButton(text="Selanjutnya ➡️", callback_data=f"pinedrama:home:{scene_type}:{page+1}"))
            
        if len(nav_row) > 1 or (len(nav_row) == 1 and nav_row[0].text != f"Page {page}"):
            buttons.append(nav_row)
            
        buttons.append([InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="pinedrama:main")])
        
        title_str = "Semua Drama" if scene_type == "semua" else "Trending"
        caption = f"📦 <b>PineDrama - {title_str} (Halaman {page})</b>\n\nSilakan pilih drama untuk ditonton:"
        
        await callback.message.edit_caption(
            caption=caption,
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
            parse_mode="HTML"
        )
        
    elif action == "categories":
        await callback.answer("Loading categories...")
        from bot.scraper.pinedrama_scraper import get_pinedrama_categories
        res = await get_pinedrama_categories(lang=lang)
        categories = res.get("categories", [])
        
        buttons = []
        row = []
        for cat in categories:
            cat_id = cat.get("category_id")
            cat_name = cat.get("name")
            if cat_id in ["0", "1"] or cat.get("scene") != 3:
                continue
            if cat_id and cat_name:
                row.append(InlineKeyboardButton(text=cat_name, callback_data=f"pinedrama:browse:{cat_id}:1"))
                if len(row) == 2:
                    buttons.append(row)
                    row = []
        if row:
            buttons.append(row)
            
        buttons.append([InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="pinedrama:main")])
        caption = "📦 <b>PineDrama Kategori</b>\n\nSilakan pilih kategori drama pendek:"
        
        await callback.message.edit_caption(
            caption=caption,
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
            parse_mode="HTML"
        )
        
    elif action == "browse":
        cat_id = parts[2]
        page = int(parts[3]) if len(parts) > 3 else 1
        
        await callback.answer("Loading browse category...")
        from bot.scraper.pinedrama_scraper import get_pinedrama_browse_category
        res = await get_pinedrama_browse_category(category_id=cat_id, page=page, lang=lang)
        collections = res.get("collections", [])
        
        buttons = []
        for col in collections:
            col_id = col.get("collection_id")
            title = col.get("title", "")
            ep_count = col.get("total_episodes")
            display_title = f"📦 {title}"
            if ep_count:
                display_title += f" ({ep_count} Ep)"
            if col_id:
                buttons.append([InlineKeyboardButton(text=display_title, callback_data=f"detail:pinedrama:{col_id}")])
                
        nav_row = []
        if page > 1:
            nav_row.append(InlineKeyboardButton(text="⬅️ Sebelumnya", callback_data=f"pinedrama:browse:{cat_id}:{page-1}"))
            
        nav_row.append(InlineKeyboardButton(text=f"Page {page}", callback_data="noop"))
        
        if len(collections) >= 15:
            nav_row.append(InlineKeyboardButton(text="Selanjutnya ➡️", callback_data=f"pinedrama:browse:{cat_id}:{page+1}"))
            
        if len(nav_row) > 1 or (len(nav_row) == 1 and nav_row[0].text != f"Page {page}"):
            buttons.append(nav_row)
            
        buttons.append([InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="pinedrama:categories")])
        
        from bot.scraper.pinedrama_scraper import get_pinedrama_categories
        cat_res = await get_pinedrama_categories(lang=lang)
        cat_name = cat_id
        for c in cat_res.get("categories", []):
            if str(c.get("category_id")) == str(cat_id):
                cat_name = c.get("name")
                break
                
        caption = f"📦 <b>Kategori: {cat_name} (Halaman {page})</b>\n\nSilakan pilih drama untuk ditonton:"
        
        await callback.message.edit_caption(
            caption=caption,
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
            parse_mode="HTML"
        )
        
    elif action == "search":
        await callback.message.edit_caption(
            caption="🔍 <b>Cari Drama Pendek PineDrama</b>\n\nSilakan ketik nama drama yang ingin Anda cari:",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="pinedrama:main")
            ]]),
            parse_mode="HTML"
        )
        set_message_cache(callback.from_user.id, callback.message.message_id, callback.message.chat.id, current_menu="pinedrama_search")
        await callback.answer()

@router.callback_query(F.data.startswith("pinedrama_search_page:"))
async def pinedrama_search_page_callback(callback: CallbackQuery):
    parts = callback.data.split(":")
    page = int(parts[1])
    query = ":".join(parts[2:])
    
    user = get_or_create_user(callback.from_user.id)
    lang = user.language_code
    
    await callback.answer("Loading search results...")
    await render_pinedrama_search_results(
        bot=callback.bot,
        chat_id=callback.message.chat.id,
        message_id=callback.message.message_id,
        query=query,
        page=page,
        lang=lang,
        user_id=callback.from_user.id
    )

@router.callback_query(F.data.startswith("dracinema:"))
async def dracinema_menu_callback(callback: CallbackQuery):
    parts = callback.data.split(":")
    action = parts[1] if len(parts) > 1 else "main"
    
    user = get_or_create_user(callback.from_user.id)
    lang = user.language_code
    
    if action == "main":
        play_domain = os.getenv("PLAY_DOMAIN", "https://teamdl.my.id")
        catalog_token = generate_watch_token({
            "user_id": callback.from_user.id,
            "movie_id": "catalog_access",
            "season": 1,
            "episode": 1,
            "type": "catalog",
            "title": "Dracinema Catalog",
            "thumbnail": "",
            "subtitle": lang,
            "quality": "AUTO"
        })
        web_app_url = f"{play_domain}/collections?token={catalog_token}"
        buttons = [
            [
                InlineKeyboardButton(text="🌐 Buka Web Katalog", web_app=WebAppInfo(url=web_app_url))
            ],
            [
                InlineKeyboardButton(text="🎬 Semua Drama", callback_data="dracinema:home:semua:1"),
                InlineKeyboardButton(text="🔥 Trending", callback_data="dracinema:home:trending:1")
            ],
            [
                InlineKeyboardButton(text="🗂 Kategori", callback_data="dracinema:categories"),
                InlineKeyboardButton(text="🔍 Cari Short Drama", callback_data="dracinema:search")
            ],
            [
                InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="short_menu:main")
            ]
        ]
        caption = "🎭 <b>Dracinema Short Drama Menu</b>\n\nSilakan pilih menu di bawah untuk menjelajah drama pendek Dracinema:"
        photo_to_send = get_banner_media()
        await callback.message.edit_media(
            media=InputMediaPhoto(media=photo_to_send, caption=caption, parse_mode="HTML")
        )
        await callback.message.edit_reply_markup(
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
        )
        set_message_cache(callback.from_user.id, callback.message.message_id, callback.message.chat.id, current_menu="dracinema_main")
        await callback.answer()
        
    elif action == "home":
        scene_type = parts[2]
        page = int(parts[3]) if len(parts) > 3 else 1
        scene = 1 if scene_type == "semua" else 2
        
        await callback.answer("Loading Dracinema...")
        from bot.scraper.dracinema_scraper import get_dracinema_home
        
        res = await get_dracinema_home(scene=scene, page=page, lang=lang)
        collections = res.get("collections", [])
        
        buttons = []
        for col in collections:
            col_id = col.get("collection_id")
            title = col.get("title", "")
            ep_count = col.get("total_episodes")
            display_title = f"🎭 {title}"
            if ep_count:
                display_title += f" ({ep_count} Ep)"
            if col_id:
                buttons.append([InlineKeyboardButton(text=display_title, callback_data=f"detail:dracinema:{col_id}")])
                
        nav_row = []
        if page > 1:
            nav_row.append(InlineKeyboardButton(text="⬅️ Sebelumnya", callback_data=f"dracinema:home:{scene_type}:{page-1}"))
            
        nav_row.append(InlineKeyboardButton(text=f"Page {page}", callback_data="noop"))
        
        if len(collections) >= 15:
            nav_row.append(InlineKeyboardButton(text="Selanjutnya ➡️", callback_data=f"dracinema:home:{scene_type}:{page+1}"))
            
        if len(nav_row) > 1 or (len(nav_row) == 1 and nav_row[0].text != f"Page {page}"):
            buttons.append(nav_row)
            
        buttons.append([InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="dracinema:main")])
        
        title_str = "Semua Drama" if scene_type == "semua" else "Trending"
        caption = f"🎭 <b>Dracinema - {title_str} (Halaman {page})</b>\n\nSilakan pilih drama untuk ditonton:"
        
        await callback.message.edit_caption(
            caption=caption,
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
            parse_mode="HTML"
        )
        
    elif action == "categories":
        await callback.answer("Loading categories...")
        from bot.scraper.dracinema_scraper import get_dracinema_categories
        res = await get_dracinema_categories(lang=lang)
        categories = res.get("categories", [])
        
        buttons = []
        row = []
        for cat in categories:
            cat_id = cat.get("category_id")
            cat_name = cat.get("name")
            if cat_id in ["0", "1"] or cat.get("scene") != 3:
                continue
            if cat_id and cat_name:
                row.append(InlineKeyboardButton(text=cat_name, callback_data=f"dracinema:browse:{cat_id}:1"))
                if len(row) == 2:
                    buttons.append(row)
                    row = []
        if row:
            buttons.append(row)
            
        buttons.append([InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="dracinema:main")])
        caption = "🎭 <b>Dracinema Kategori</b>\n\nSilakan pilih kategori drama pendek:"
        
        await callback.message.edit_caption(
            caption=caption,
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
            parse_mode="HTML"
        )
        
    elif action == "browse":
        cat_id = parts[2]
        page = int(parts[3]) if len(parts) > 3 else 1
        
        await callback.answer("Loading browse category...")
        from bot.scraper.dracinema_scraper import get_dracinema_browse_category
        res = await get_dracinema_browse_category(category_id=cat_id, page=page, lang=lang)
        collections = res.get("collections", [])
        
        buttons = []
        for col in collections:
            col_id = col.get("collection_id")
            title = col.get("title", "")
            ep_count = col.get("total_episodes")
            display_title = f"🎭 {title}"
            if ep_count:
                display_title += f" ({ep_count} Ep)"
            if col_id:
                buttons.append([InlineKeyboardButton(text=display_title, callback_data=f"detail:dracinema:{col_id}")])
                
        nav_row = []
        if page > 1:
            nav_row.append(InlineKeyboardButton(text="⬅️ Sebelumnya", callback_data=f"dracinema:browse:{cat_id}:{page-1}"))
            
        nav_row.append(InlineKeyboardButton(text=f"Page {page}", callback_data="noop"))
        
        if len(collections) >= 15:
            nav_row.append(InlineKeyboardButton(text="Selanjutnya ➡️", callback_data=f"dracinema:browse:{cat_id}:{page+1}"))
            
        if len(nav_row) > 1 or (len(nav_row) == 1 and nav_row[0].text != f"Page {page}"):
            buttons.append(nav_row)
            
        buttons.append([InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="dracinema:categories")])
        
        from bot.scraper.dracinema_scraper import get_dracinema_categories
        cat_res = await get_dracinema_categories(lang=lang)
        cat_name = cat_id
        for c in cat_res.get("categories", []):
            if str(c.get("category_id")) == str(cat_id):
                cat_name = c.get("name")
                break
                
        caption = f"🎭 <b>Kategori: {cat_name} (Halaman {page})</b>\n\nSilakan pilih drama untuk ditonton:"
        
        await callback.message.edit_caption(
            caption=caption,
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
            parse_mode="HTML"
        )
        
    elif action == "search":
        await callback.message.edit_caption(
            caption="🔍 <b>Cari Drama Pendek Dracinema</b>\n\nSilakan ketik nama drama yang ingin Anda cari:",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="dracinema:main")
            ]]),
            parse_mode="HTML"
        )
        set_message_cache(callback.from_user.id, callback.message.message_id, callback.message.chat.id, current_menu="dracinema_search")
        await callback.answer()

@router.callback_query(F.data.startswith("dracinema_search_page:"))
async def dracinema_search_page_callback(callback: CallbackQuery):
    parts = callback.data.split(":")
    page = int(parts[1])
    query = ":".join(parts[2:])
    
    user = get_or_create_user(callback.from_user.id)
    lang = user.language_code
    
    await callback.answer("Loading search results...")
    await render_dracinema_search_results(
        bot=callback.bot,
        chat_id=callback.message.chat.id,
        message_id=callback.message.message_id,
        query=query,
        page=page,
        lang=lang,
        user_id=callback.from_user.id
    )

@router.callback_query(F.data.startswith("drachin:"))
async def drachin_menu_callback(callback: CallbackQuery):
    parts = callback.data.split(":")
    action = parts[1] if len(parts) > 1 else "main"
    
    user = get_or_create_user(callback.from_user.id)
    lang = user.language_code
    
    if action == "main":
        play_domain = os.getenv("PLAY_DOMAIN", "https://teamdl.my.id")
        catalog_token = generate_watch_token({
            "user_id": callback.from_user.id,
            "movie_id": "catalog_access",
            "season": 1,
            "episode": 1,
            "type": "catalog",
            "title": "Drachin Catalog",
            "thumbnail": "",
            "subtitle": lang,
            "quality": "AUTO"
        })
        web_app_url = f"{play_domain}/drachin-collections?token={catalog_token}"
        buttons = [
            [
                InlineKeyboardButton(text="🌐 Buka Web Katalog", web_app=WebAppInfo(url=web_app_url))
            ],
            [
                InlineKeyboardButton(text="🎬 Semua Drama", callback_data="drachin:home:semua:1"),
                InlineKeyboardButton(text="🔥 Trending", callback_data="drachin:home:trending:1")
            ],
            [
                InlineKeyboardButton(text="🗂 Kategori", callback_data="drachin:categories"),
                InlineKeyboardButton(text="🔍 Cari Short Drama", callback_data="drachin:search")
            ],
            [
                InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="short_menu:main")
            ]
        ]
        caption = "👑 <b>Drachin VIP Short Drama Menu</b>\n\nSilakan pilih menu di bawah untuk menjelajah drama pendek Drachin VIP:"
        photo_to_send = get_banner_media()
        await callback.message.edit_media(
            media=InputMediaPhoto(media=photo_to_send, caption=caption, parse_mode="HTML")
        )
        await callback.message.edit_reply_markup(
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
        )
        set_message_cache(callback.from_user.id, callback.message.message_id, callback.message.chat.id, current_menu="drachin_main")
        await callback.answer()
        
    elif action == "home":
        scene_type = parts[2]
        page = int(parts[3]) if len(parts) > 3 else 1
        
        await callback.answer("Loading Drachin...")
        from bot.scraper.drachin_scraper import get_drachin_home
        
        res = await get_drachin_home(page=page, lang=lang)
        collections = res.get("collections", [])
        
        buttons = []
        for col in collections:
            col_id = col.get("collection_id")
            title = col.get("title", "")
            ep_count = col.get("total_episodes")
            display_title = f"👑 {title}"
            if ep_count:
                display_title += f" ({ep_count} Ep)"
            if col_id:
                buttons.append([InlineKeyboardButton(text=display_title, callback_data=f"detail:drachin:{col_id}")])
                
        nav_row = []
        if page > 1:
            nav_row.append(InlineKeyboardButton(text="⬅️ Sebelumnya", callback_data=f"drachin:home:{scene_type}:{page-1}"))
            
        nav_row.append(InlineKeyboardButton(text=f"Page {page}", callback_data="noop"))
        
        if len(collections) >= 15:
            nav_row.append(InlineKeyboardButton(text="Selanjutnya ➡️", callback_data=f"drachin:home:{scene_type}:{page+1}"))
            
        if len(nav_row) > 1 or (len(nav_row) == 1 and nav_row[0].text != f"Page {page}"):
            buttons.append(nav_row)
            
        buttons.append([InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="drachin:main")])
        
        title_str = "Semua Drama" if scene_type == "semua" else "Trending"
        caption = f"👑 <b>Drachin VIP - {title_str} (Halaman {page})</b>\n\nSilakan pilih drama untuk ditonton:"
        
        await callback.message.edit_caption(
            caption=caption,
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
            parse_mode="HTML"
        )
        set_message_cache(callback.from_user.id, callback.message.message_id, callback.message.chat.id, current_menu=f"drachin_home:{scene_type}:{page}")
        
    elif action == "categories":
        await callback.answer("Loading categories...")
        from bot.scraper.drachin_scraper import scrape_drachin_categories
        categories = await scrape_drachin_categories()
        
        buttons = []
        for i in range(0, len(categories), 2):
            row = []
            for cat in categories[i:i+2]:
                row.append(InlineKeyboardButton(
                    text=cat["name"],
                    callback_data=f"drachin:browse:{cat['id']}:1"
                ))
            buttons.append(row)
            
        buttons.append([InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="drachin:main")])
        
        await callback.message.edit_caption(
            caption="👑 <b>Drachin VIP - Kategori</b>\n\nSilakan pilih genre drama pendek yang ingin Anda tonton:",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
            parse_mode="HTML"
        )
        set_message_cache(callback.from_user.id, callback.message.message_id, callback.message.chat.id, current_menu="drachin_categories")
        
    elif action == "browse":
        cat_id = parts[2]
        page = int(parts[3]) if len(parts) > 3 else 1
        
        await callback.answer("Loading drama list...")
        collections = []
        
        buttons = []
        for col in collections:
            col_id = col.get("collection_id")
            title = col.get("title", "")
            ep_count = col.get("total_episodes")
            display_title = f"👑 {title}"
            if ep_count:
                display_title += f" ({ep_count} Ep)"
            if col_id:
                buttons.append([InlineKeyboardButton(text=display_title, callback_data=f"detail:drachin:{col_id}")])
                
        nav_row = []
        if page > 1:
            nav_row.append(InlineKeyboardButton(text="⬅️ Sebelumnya", callback_data=f"drachin:browse:{cat_id}:{page-1}"))
            
        nav_row.append(InlineKeyboardButton(text=f"Page {page}", callback_data="noop"))
        
        if len(collections) >= 15:
            nav_row.append(InlineKeyboardButton(text="Selanjutnya ➡️", callback_data=f"drachin:browse:{cat_id}:{page+1}"))
            
        if len(nav_row) > 1 or (len(nav_row) == 1 and nav_row[0].text != f"Page {page}"):
            buttons.append(nav_row)
            
        buttons.append([InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="drachin:categories")])
        
        from bot.scraper.drachin_scraper import scrape_drachin_categories
        cat_res = await scrape_drachin_categories()
        cat_name = cat_id
        for c in cat_res:
            if str(c.get("id")) == str(cat_id):
                cat_name = c.get("name")
                break
                
        caption = f"👑 <b>Kategori: {cat_name} (Halaman {page})</b>\n\nSilakan pilih drama untuk ditonton:"
        
        await callback.message.edit_caption(
            caption=caption,
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
            parse_mode="HTML"
        )
        
    elif action == "search":
        await callback.message.edit_caption(
            caption="🔍 <b>Cari Drama Pendek Drachin VIP</b>\n\nSilakan ketik nama drama yang ingin Anda cari:",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="drachin:main")
            ]]),
            parse_mode="HTML"
        )
        set_message_cache(callback.from_user.id, callback.message.message_id, callback.message.chat.id, current_menu="drachin_search")
        await callback.answer()

@router.callback_query(F.data.startswith("drachin_search_page:"))
async def drachin_search_page_callback(callback: CallbackQuery):
    parts = callback.data.split(":")
    page = int(parts[1])
    query = ":".join(parts[2:])
    
    user = get_or_create_user(callback.from_user.id)
    lang = user.language_code
    
    await callback.answer("Loading search results...")
    await render_drachin_search_results(
        bot=callback.bot,
        chat_id=callback.message.chat.id,
        message_id=callback.message.message_id,
        query=query,
        page=page,
        lang=lang,
        user_id=callback.from_user.id
    )

@router.callback_query(F.data.startswith("china_menu:"))
async def china_menu_callback(callback: CallbackQuery):
    user = get_or_create_user(callback.from_user.id)
    lang = user.language_code
    data = callback.data
    
    if data == "china_menu:main":
        photo_to_send = get_banner_media()
        await callback.message.edit_media(
            media=InputMediaPhoto(media=photo_to_send, caption=get_text("china_menu_title", lang))
        )
        await callback.message.edit_reply_markup(
            reply_markup=get_china_menu_keyboard(lang)
        )
        set_message_cache(callback.from_user.id, callback.message.message_id, callback.message.chat.id, current_menu="china_main")
        await callback.answer()
        
    elif data == "china_menu:search":
        await callback.message.edit_caption(
            caption=get_text("china_search_prompt", lang),
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="china_menu:main")
            ]])
        )
        set_message_cache(callback.from_user.id, callback.message.message_id, callback.message.chat.id, current_menu="china_search")
        await callback.answer()
        
    elif data.startswith("china_menu:category:"):
        parts = data.split(":")
        category = parts[2]
        page = int(parts[3]) if len(parts) > 3 else 0
        
        results = []
        if category == "trending":
            results = get_all_china_dramas(limit=50)
        elif category == "new":
            results = get_ongoing_dramas()
            if not results:
                try:
                    from bot.scraper.china_update_checker import check_china_drama_updates
                    updates = await check_china_drama_updates()
                    for update in updates:
                        upsert_china_drama(
                            drama_id=update["id"],
                            title=update["title"],
                            episode_count=update["latest_episode"],
                            poster=update["poster"]
                        )
                    results = get_ongoing_dramas()
                except Exception as e:
                    print(f"Error scraping updates for menu: {e}")
        else:
            results = get_dramas_by_genre(category)
            
        if not results:
            results = get_all_china_dramas(limit=50)
            
        page_size = 8
        total_pages = (len(results) - 1) // page_size + 1
        page = max(0, min(page, total_pages - 1))
        
        start_idx = page * page_size
        end_idx = start_idx + page_size
        page_results = results[start_idx:end_idx]
        
        buttons = []
        for item in page_results:
            display_title = item.title if "[SUB IDN]" in item.title else f"{item.title} [SUB IDN]"
            buttons.append([InlineKeyboardButton(text=display_title, callback_data=f"detail:china:{item.drama_id}")])
            
        # Navigation row
        nav_row = []
        if page > 0:
            nav_row.append(InlineKeyboardButton(text="⬅️ Sebelumnya", callback_data=f"china_menu:category:{category}:{page-1}"))
        if total_pages > 1:
            nav_row.append(InlineKeyboardButton(text=f"{page+1}/{total_pages}", callback_data="noop"))
        if page < total_pages - 1:
            nav_row.append(InlineKeyboardButton(text="Selanjutnya ➡️", callback_data=f"china_menu:category:{category}:{page+1}"))
            
        if nav_row:
            buttons.append(nav_row)
            
        buttons.append([InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="china_menu:main")])
        
        await callback.message.edit_caption(
            caption=f"🇨🇳 <b>Kategori: {category.upper()}</b>",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
            parse_mode="HTML"
        )
        await callback.answer()

@router.callback_query(F.data == "menu:calendar")
async def show_calendar_callback(callback: CallbackQuery):
    user = get_or_create_user(callback.from_user.id)
    lang = user.language_code
    
    await callback.answer("Memuat Jadwal Rilis...")
    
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
            async with session.get(url, headers=headers, timeout=10) as resp:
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
                                title = item.get("title") or item.get("videoName")
                                online_time = item.get("onlineTime")
                                if title and online_time == "Today":
                                    coming_soon.append({
                                        "title": title,
                                        "online_time": online_time
                                    })
    except Exception as ex:
        print(f"Error fetching calendar for bot callback: {ex}")
        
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
        f"📅 <b>JADWAL RILIS HARI INI</b> 📅\n"
        f"🗓️ <i>{date_str}</i>\n\n"
    )
    
    if new_episodes:
        caption += "📺 <b>EPISODE BARU RILIS HARI INI:</b>\n"
        for item in new_episodes[:15]:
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
        
    if not new_episodes and not coming_soon:
        caption += "📭 <i>Tidak ada rilis baru yang terdaftar untuk hari ini. Silakan cek kembali nanti!</i>\n\n"
        
    caption += "🔍 Cari dan tonton drama kesukaanmu secara instan menggunakan tombol di bawah! 👇"
    
    markup = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔍 Cari Drama", callback_data="menu:search")],
        [InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="menu:main")]
    ])
    
    await callback.message.edit_caption(
        caption=caption,
        reply_markup=markup,
        parse_mode="HTML"
    )
    set_message_cache(callback.from_user.id, callback.message.message_id, callback.message.chat.id, current_menu="calendar")
    await callback.answer()

# Search Feature
@router.callback_query(F.data == "menu:search")
async def trigger_search(callback: CallbackQuery):
    user = get_or_create_user(callback.from_user.id)
    lang = user.language_code
    
    await callback.message.edit_caption(
        caption=get_text("search_prompt", lang),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="menu:main")
        ]])
    )
    set_message_cache(callback.from_user.id, callback.message.message_id, callback.message.chat.id, current_menu="search")
    await callback.answer()

# Text message handler to capture search queries and room code input
@router.message()
async def handle_text_messages(message: Message):
    user = get_or_create_user(message.from_user.id, message.from_user.username)
    lang = user.language_code
    
    # Ignore slash commands
    if message.text and message.text.startswith("/"):
        return
        
    cache = get_message_cache(message.from_user.id)
    text_val = (message.text or "").strip()
    
    # ── Pasted URL Handler: checks if user sent a direct movie/drama detail URL ──
    import re
    url_pattern = r'https?://(?:[a-zA-Z0-9\-]+\.)*(?:flixlat\.com|123filmsfree\.com|123pelicula\.com|veraflix\.com|h5\.veraflix\.com)/(?:[a-z]{2}(?:_[A-Z]{2})?/)?detail/(movie|drama)/([a-zA-Z0-9_\-]+)'
    url_match = re.search(url_pattern, text_val)
    if url_match:
        media_type = url_match.group(1)
        website_param = url_match.group(2)
        
        try:
            await message.delete()
        except Exception:
            pass
            
        # Get or create cached menu message
        if not cache:
            msg = await message.answer_photo(
                photo=get_banner_media(),
                caption="Loading detail..."
            )
            set_message_cache(message.from_user.id, msg.message_id, message.chat.id, current_menu="detail")
            cache = get_message_cache(message.from_user.id)
            
        # Create a mock CallbackQuery to reuse the elegant render_detail_page function
        class MockChat:
            def __init__(self, chat_id):
                self.id = chat_id
                
        class MockMessage:
            def __init__(self, bot, chat_id, message_id):
                self.bot = bot
                self.chat = MockChat(chat_id)
                self.message_id = message_id
                
            async def edit_media(self, media, reply_markup=None):
                return await self.bot.edit_message_media(
                    chat_id=self.chat.id,
                    message_id=self.message_id,
                    media=media,
                    reply_markup=reply_markup
                )
                
            async def edit_reply_markup(self, reply_markup):
                return await self.bot.edit_message_reply_markup(
                    chat_id=self.chat.id,
                    message_id=self.message_id,
                    reply_markup=reply_markup
                )
                
        class MockCallbackQuery:
            def __init__(self, bot, chat_id, message_id, user):
                self.bot = bot
                self.from_user = user
                self.message = MockMessage(bot, chat_id, message_id)
                
            async def answer(self, *args, **kwargs):
                pass
                
        fake_cb = MockCallbackQuery(message.bot, cache.chat_id, cache.message_id, message.from_user)
        
        # Render the detail page immediately!
        await render_detail_page(fake_cb, media_type, website_param)
        return
        
    is_nobar_code = text_val.upper().startswith("NOBAR-") and len(text_val) >= 8

    # ── Restart notice message capture: admin entered a notice message ──
    if cache and cache.current_menu == "admin_restart_notice":
        if user.role not in ['owner', 'admin']:
            return
            
        try:
            await message.delete()
        except Exception:
            pass
            
        pending_restart_notices[message.from_user.id] = text_val
        
        caption = (
            "⚠️ <b>KONFIRMASI RESTART</b>\n\n"
            "Bot akan mengirimkan pemberitahuan ke seluruh user dan active rooms sebelum dimatikan.\n\n"
            f"📝 <b>Pesan Notice Admin:</b>\n"
            f"\"<i>{html.escape(text_val)}</i>\"\n\n"
            "Apakah Anda yakin ingin melanjutkan?"
        )
        
        buttons = [
            [
                InlineKeyboardButton(text="✅ Ya, Restart", callback_data="admin:restart_confirm"),
                InlineKeyboardButton(text="❌ Batal", callback_data="menu:admin")
            ]
        ]
        
        try:
            await message.bot.edit_message_caption(
                chat_id=cache.chat_id,
                message_id=cache.message_id,
                caption=caption,
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
            )
            set_message_cache(message.from_user.id, cache.message_id, cache.chat_id, current_menu="admin_restart_confirm")
        except Exception as e:
            print(f"Error editing message for restart confirmation: {e}")
        return

    # ── Shutdown notice message capture: admin entered a shutdown notice message ──
    if cache and cache.current_menu == "admin_shutdown_notice":
        if user.role not in ['owner', 'admin']:
            return
            
        try:
            await message.delete()
        except Exception:
            pass
            
        pending_restart_notices[message.from_user.id] = text_val
        
        caption = (
            "⚠️ <b>KONFIRMASI PENONAKTIFAN SISTEM</b>\n\n"
            "Layanan bot dan web player akan dimatikan untuk seluruh pengguna biasa.\n\n"
            f"📝 <b>Pesan Notice Admin:</b>\n"
            f"\"<i>{html.escape(text_val)}</i>\"\n\n"
            "Apakah Anda yakin ingin menonaktifkan layanan?"
        )
        
        buttons = [
            [
                InlineKeyboardButton(text="🛑 Ya, Matikan", callback_data="admin:shutdown_confirm"),
                InlineKeyboardButton(text="❌ Batal", callback_data="menu:admin")
            ]
        ]
        
        try:
            await message.bot.edit_message_caption(
                chat_id=cache.chat_id,
                message_id=cache.message_id,
                caption=caption,
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
            )
            set_message_cache(message.from_user.id, cache.message_id, cache.chat_id, current_menu="admin_shutdown_confirm")
        except Exception as e:
            print(f"Error editing message for shutdown confirmation: {e}")
        return

    # ── Join Nobar: user entered a room code (or typed it directly on main screens) ──
    if (cache and cache.current_menu == "join_nobar") or is_nobar_code:
        raw_code = text_val.upper()
        try:
            await message.delete()
        except Exception:
            pass

        chat_id = message.chat.id
        message_id = cache.message_id if cache else None

        room = get_watch_room(raw_code)
        if not room:
            caption = (
                f"🚫 <b>Room Tidak Ditemukan</b>\n\n"
                f"Kode <code>{raw_code}</code> tidak terdaftar atau sudah berakhir.\n"
                "Minta host untuk membagikan kode yang benar."
            )
            markup = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="menu:main")
            ]])
            
            if message_id:
                try:
                    await message.bot.edit_message_caption(
                        chat_id=chat_id,
                        message_id=message_id,
                        caption=caption,
                        parse_mode="HTML",
                        reply_markup=markup
                    )
                    return
                except Exception:
                    pass
            msg = await message.answer_photo(
                photo=get_banner_media(),
                caption=caption,
                parse_mode="HTML",
                reply_markup=markup
            )
            set_message_cache(message.from_user.id, msg.message_id, chat_id, current_menu="join_result")
            return

        # Room found — generate a token for THIS joining user
        play_domain = os.getenv("PLAY_DOMAIN", "https://teamdl.my.id")
        
        is_china = room.movie_id.startswith("china:")
        clean_movie_id = room.movie_id.replace("china:", "") if is_china else room.movie_id
        
        token_payload = {
            "user_id": message.from_user.id,
            "movie_id": clean_movie_id,
            "season": room.season,
            "episode": room.episode,
            "type": "china" if is_china else "drama",
            "title": raw_code,
            "thumbnail": "",
            "subtitle": user.subtitle_language,
            "quality": user.preferred_quality
        }
        join_token = generate_watch_token(token_payload)
        room_url = f"{play_domain}/room/{raw_code}?token={join_token}"

        join_msg = (
            f"🎉 <b>Room Ditemukan!</b>\n\n"
            f"🔑 Kode Room: <code>{raw_code}</code>\n"
            f"🗂 Season {room.season} \u2022 Episode {room.episode}\n\n"
            f"Klik tombol di bawah untuk bergabung:"
        )
        markup = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🎉 Masuk ke Room Nobar", web_app=WebAppInfo(url=room_url))],
            [InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="menu:main")]
        ])
        
        if message_id:
            try:
                await message.bot.edit_message_caption(
                    chat_id=chat_id,
                    message_id=message_id,
                    caption=join_msg,
                    parse_mode="HTML",
                    reply_markup=markup
                )
                set_message_cache(message.from_user.id, message_id, chat_id, current_menu="join_result")
                return
            except Exception:
                pass
                
        msg = await message.answer_photo(
            photo=get_banner_media(),
            caption=join_msg,
            parse_mode="HTML",
            reply_markup=markup
        )
        set_message_cache(message.from_user.id, msg.message_id, chat_id, current_menu="join_result")
        return

    # ── Search: user entered a search query ──
    current_menu = cache.current_menu if cache else "start"
    if current_menu == "pinedrama_search":
        query = text_val
        try:
            await message.delete()
        except Exception:
            pass
            
        chat_id = message.chat.id
        message_id = cache.message_id if cache else None
        await render_pinedrama_search_results(
            bot=message.bot,
            chat_id=chat_id,
            message_id=message_id,
            query=query,
            page=1,
            lang=lang,
            user_id=message.from_user.id,
            message_to_reply=message
        )
        return

    if current_menu == "dracinema_search":
        query = text_val
        try:
            await message.delete()
        except Exception:
            pass
            
        chat_id = message.chat.id
        message_id = cache.message_id if cache else None
        await render_dracinema_search_results(
            bot=message.bot,
            chat_id=chat_id,
            message_id=message_id,
            query=query,
            page=1,
            lang=lang,
            user_id=message.from_user.id,
            message_to_reply=message
        )
        return

    if current_menu == "drachin_search":
        query = text_val
        try:
            await message.delete()
        except Exception:
            pass
            
        chat_id = message.chat.id
        message_id = cache.message_id if cache else None
        await render_drachin_search_results(
            bot=message.bot,
            chat_id=chat_id,
            message_id=message_id,
            query=query,
            page=1,
            lang=lang,
            user_id=message.from_user.id,
            message_to_reply=message
        )
        return

    if current_menu in ["search", "china_search", "start", "main", "china_main", "search_results"]:
        query = text_val
        try:
            await message.delete()
        except Exception:
            pass
            
        chat_id = message.chat.id
        message_id = cache.message_id if cache else None
        await render_search_results(
            bot=message.bot,
            chat_id=chat_id,
            message_id=message_id,
            query=query,
            page=0,
            lang=lang,
            user_id=message.from_user.id,
            message_to_reply=message
        )
        return

async def render_search_results(bot, chat_id, message_id, query: str, page: int, lang: str, user_id: int, message_to_reply=None):
    results = await perform_combined_search(query, lang)
    
    if not results:
        caption = get_text("no_results", lang, query=query)
        markup = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="menu:main")
        ]])
        if message_id:
            try:
                await bot.edit_message_caption(
                    chat_id=chat_id,
                    message_id=message_id,
                    caption=caption,
                    reply_markup=markup
                )
                set_message_cache(user_id, message_id, chat_id, current_menu="search_results")
                return
            except Exception:
                pass
        
        photo = get_banner_media()
        if message_to_reply:
            msg = await message_to_reply.answer_photo(
                photo=photo,
                caption=caption,
                reply_markup=markup
            )
        else:
            msg = await bot.send_photo(
                chat_id=chat_id,
                photo=photo,
                caption=caption,
                reply_markup=markup
            )
        set_message_cache(user_id, msg.message_id, chat_id, current_menu="search_results")
        return

    page_size = 8
    total_pages = (len(results) - 1) // page_size + 1
    page = max(0, min(page, total_pages - 1))
    
    start_idx = page * page_size
    end_idx = start_idx + page_size
    page_results = results[start_idx:end_idx]
    
    buttons = []
    user = get_or_create_user(user_id)
    for item in page_results:
        button = _search_result_button(item, user, lang)
        if button:
            buttons.append([button])
            
    # Navigation row
    nav_row = []
    short_query = get_short_param(query)
    
    if page > 0:
        nav_row.append(InlineKeyboardButton(text="⬅️ Sebelumnya", callback_data=f"search_page:{page-1}:{short_query}"))
    if total_pages > 1:
        nav_row.append(InlineKeyboardButton(text=f"{page+1}/{total_pages}", callback_data="noop"))
    if page < total_pages - 1:
        nav_row.append(InlineKeyboardButton(text="Selanjutnya ➡️", callback_data=f"search_page:{page+1}:{short_query}"))
        
    if nav_row:
        buttons.append(nav_row)
        
    buttons.append([InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="menu:main")])
    markup = InlineKeyboardMarkup(inline_keyboard=buttons)
    caption = get_text("search_results_title", lang, query=query)
    
    if message_id:
        try:
            await bot.edit_message_caption(
                chat_id=chat_id,
                message_id=message_id,
                caption=caption,
                reply_markup=markup
            )
            set_message_cache(user_id, message_id, chat_id, current_menu="search_results")
            return
        except Exception:
            pass
            
    photo = get_banner_media()
    if message_to_reply:
        msg = await message_to_reply.answer_photo(
            photo=photo,
            caption=caption,
            reply_markup=markup
        )
    else:
        msg = await bot.send_photo(
            chat_id=chat_id,
            photo=photo,
            caption=caption,
            reply_markup=markup
        )
    set_message_cache(user_id, msg.message_id, chat_id, current_menu="search_results")

@router.callback_query(F.data.startswith("search_page:"))
async def search_page_callback(callback: CallbackQuery):
    parts = callback.data.split(":")
    page = int(parts[1])
    query = get_long_param(parts[2])
    
    user = get_or_create_user(callback.from_user.id)
    lang = user.language_code
    
    await render_search_results(
        bot=callback.message.bot,
        chat_id=callback.message.chat.id,
        message_id=callback.message.message_id,
        query=query,
        page=page,
        lang=lang,
        user_id=callback.from_user.id
    )
    await callback.answer()

async def render_pinedrama_search_results(bot, chat_id, message_id, query: str, page: int, lang: str, user_id: int, message_to_reply=None):
    from bot.scraper.pinedrama_scraper import search_pinedrama
    results = await search_pinedrama(query, lang)
    
    if not results:
        caption = get_text("no_results", lang, query=query)
        markup = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="pinedrama:main")
        ]])
        if message_id:
            try:
                await bot.edit_message_caption(
                    chat_id=chat_id,
                    message_id=message_id,
                    caption=caption,
                    reply_markup=markup
                )
                set_message_cache(user_id, message_id, chat_id, current_menu="pinedrama_search_results")
                return
            except Exception:
                pass
        
        photo = get_banner_media()
        if message_to_reply:
            msg = await message_to_reply.answer_photo(
                photo=photo,
                caption=caption,
                reply_markup=markup
            )
        else:
            msg = await bot.send_photo(
                chat_id=chat_id,
                photo=photo,
                caption=caption,
                reply_markup=markup
            )
        set_message_cache(user_id, msg.message_id, chat_id, current_menu="pinedrama_search_results")
        return

    page_size = 8
    total_pages = (len(results) - 1) // page_size + 1
    page = max(1, min(page, total_pages))
    
    start_idx = (page - 1) * page_size
    end_idx = start_idx + page_size
    page_results = results[start_idx:end_idx]
    
    buttons = []
    for item in page_results:
        buttons.append([InlineKeyboardButton(text=item["name"], callback_data=f"detail:pinedrama:{item['website_param']}")])
        
    nav_row = []
    if page > 1:
        nav_row.append(InlineKeyboardButton(text="⬅️ Sebelumnya", callback_data=f"pinedrama_search_page:{page-1}:{query}"))
    if total_pages > 1:
        nav_row.append(InlineKeyboardButton(text=f"{page}/{total_pages}", callback_data="noop"))
    if page < total_pages:
        nav_row.append(InlineKeyboardButton(text="Selanjutnya ➡️", callback_data=f"pinedrama_search_page:{page+1}:{query}"))
        
    if nav_row:
        buttons.append(nav_row)
        
    buttons.append([InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="pinedrama:main")])
    
    caption = f"📦 <b>Hasil Pencarian PineDrama untuk:</b> <code>{query}</code> (Halaman {page}/{total_pages})"
    
    if message_id:
        try:
            await bot.edit_message_caption(
                chat_id=chat_id,
                message_id=message_id,
                caption=caption,
                reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
                parse_mode="HTML"
            )
            set_message_cache(user_id, message_id, chat_id, current_menu="pinedrama_search_results")
            return
        except Exception:
            pass
            
    photo = get_banner_media()
    if message_to_reply:
        msg = await message_to_reply.answer_photo(
            photo=photo,
            caption=caption,
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
            parse_mode="HTML"
        )
    else:
        msg = await bot.send_photo(
            chat_id=chat_id,
            photo=photo,
            caption=caption,
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
            parse_mode="HTML"
        )
    set_message_cache(user_id, msg.message_id, chat_id, current_menu="pinedrama_search_results")
                
async def render_dracinema_search_results(bot, chat_id, message_id, query: str, page: int, lang: str, user_id: int, message_to_reply=None):
    from bot.scraper.dracinema_scraper import search_dracinema
    results = await search_dracinema(query, lang)
    
    if not results:
        caption = get_text("no_results", lang, query=query)
        markup = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="dracinema:main")
        ]])
        if message_id:
            try:
                await bot.edit_message_caption(
                    chat_id=chat_id,
                    message_id=message_id,
                    caption=caption,
                    reply_markup=markup
                )
                set_message_cache(user_id, message_id, chat_id, current_menu="dracinema_search_results")
                return
            except Exception:
                pass
        
        photo = get_banner_media()
        if message_to_reply:
            msg = await message_to_reply.answer_photo(
                photo=photo,
                caption=caption,
                reply_markup=markup
            )
        else:
            msg = await bot.send_photo(
                chat_id=chat_id,
                photo=photo,
                caption=caption,
                reply_markup=markup
            )
        set_message_cache(user_id, msg.message_id, chat_id, current_menu="dracinema_search_results")
        return

    page_size = 8
    total_pages = (len(results) - 1) // page_size + 1
    page = max(1, min(page, total_pages))
    
    start_idx = (page - 1) * page_size
    end_idx = start_idx + page_size
    page_results = results[start_idx:end_idx]
    
    buttons = []
    for item in page_results:
        buttons.append([InlineKeyboardButton(text=item["name"], callback_data=f"detail:dracinema:{item['website_param']}")])
        
    nav_row = []
    if page > 1:
        nav_row.append(InlineKeyboardButton(text="⬅️ Sebelumnya", callback_data=f"dracinema_search_page:{page-1}:{query}"))
    if total_pages > 1:
        nav_row.append(InlineKeyboardButton(text=f"{page}/{total_pages}", callback_data="noop"))
    if page < total_pages:
        nav_row.append(InlineKeyboardButton(text="Selanjutnya ➡️", callback_data=f"dracinema_search_page:{page+1}:{query}"))
        
    if nav_row:
        buttons.append(nav_row)
        
    buttons.append([InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="dracinema:main")])
    
    caption = f"🎭 <b>Hasil Pencarian Dracinema untuk:</b> <code>{query}</code> (Halaman {page}/{total_pages})"
    
    if message_id:
        try:
            await bot.edit_message_caption(
                chat_id=chat_id,
                message_id=message_id,
                caption=caption,
                reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
                parse_mode="HTML"
            )
            set_message_cache(user_id, message_id, chat_id, current_menu="dracinema_search_results")
            return
        except Exception:
            pass
            
    photo = get_banner_media()
    if message_to_reply:
        msg = await message_to_reply.answer_photo(
            photo=photo,
            caption=caption,
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
            parse_mode="HTML"
        )
    else:
        msg = await bot.send_photo(
            chat_id=chat_id,
            photo=photo,
            caption=caption,
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
            parse_mode="HTML"
        )
    set_message_cache(user_id, msg.message_id, chat_id, current_menu="dracinema_search_results")

async def render_drachin_search_results(bot, chat_id, message_id, query: str, page: int, lang: str, user_id: int, message_to_reply=None):
    from bot.scraper.drachin_scraper import search_drachin
    results = await search_drachin(query, lang)
    
    if not results:
        caption = get_text("no_results", lang, query=query)
        markup = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="drachin:main")
        ]])
        if message_id:
            try:
                await bot.edit_message_caption(
                    chat_id=chat_id,
                    message_id=message_id,
                    caption=caption,
                    reply_markup=markup
                )
                set_message_cache(user_id, message_id, chat_id, current_menu="drachin_search_results")
                return
            except Exception:
                pass
        
        photo = get_banner_media()
        if message_to_reply:
            msg = await message_to_reply.answer_photo(
                photo=photo,
                caption=caption,
                reply_markup=markup
            )
        else:
            msg = await bot.send_photo(
                chat_id=chat_id,
                photo=photo,
                caption=caption,
                reply_markup=markup
            )
        set_message_cache(user_id, msg.message_id, chat_id, current_menu="drachin_search_results")
        return

    page_size = 8
    total_pages = (len(results) - 1) // page_size + 1
    page = max(1, min(page, total_pages))
    
    start_idx = (page - 1) * page_size
    end_idx = start_idx + page_size
    page_results = results[start_idx:end_idx]
    
    buttons = []
    for item in page_results:
        buttons.append([InlineKeyboardButton(text=item["name"], callback_data=f"detail:drachin:{item['website_param']}")])
        
    nav_row = []
    if page > 1:
        nav_row.append(InlineKeyboardButton(text="⬅️ Sebelumnya", callback_data=f"drachin_search_page:{page-1}:{query}"))
    if total_pages > 1:
        nav_row.append(InlineKeyboardButton(text=f"{page}/{total_pages}", callback_data="noop"))
    if page < total_pages:
        nav_row.append(InlineKeyboardButton(text="Selanjutnya ➡️", callback_data=f"drachin_search_page:{page+1}:{query}"))
        
    if nav_row:
        buttons.append(nav_row)
        
    buttons.append([InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="drachin:main")])
    
    caption = f"👑 <b>Hasil Pencarian Drachin VIP untuk:</b> <code>{query}</code> (Halaman {page}/{total_pages})"
    
    if message_id:
        try:
            await bot.edit_message_caption(
                chat_id=chat_id,
                message_id=message_id,
                caption=caption,
                reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
                parse_mode="HTML"
            )
            set_message_cache(user_id, message_id, chat_id, current_menu="drachin_search_results")
            return
        except Exception:
            pass
            
    photo = get_banner_media()
    if message_to_reply:
        msg = await message_to_reply.answer_photo(
            photo=photo,
            caption=caption,
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
            parse_mode="HTML"
        )
    else:
        msg = await bot.send_photo(
            chat_id=chat_id,
            photo=photo,
            caption=caption,
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
            parse_mode="HTML"
        )
    set_message_cache(user_id, msg.message_id, chat_id, current_menu="drachin_search_results")

# Detail Page handler
async def render_detail_page(callback: CallbackQuery, media_type: str, website_param: str):
    website_param = get_long_param(website_param)
    user = get_or_create_user(callback.from_user.id)
    lang = user.language_code
    
    # Fetch details via unified router
    details = await fetch_media_detail(media_type, website_param, episode_num=1, locale=lang)
        
    if not details:
        await callback.answer("Gagal mengambil detail film.", show_alert=True)
        return
        
    name_esc = html.escape(details['name'])
    if media_type == "china" and "[SUB IDN]" not in name_esc:
        name_esc = f"{name_esc} [SUB IDN]"
        
    genres_esc = html.escape(', '.join(details.get('genres', [])))
    
    # Format Subtitle Lang List (Only if subtitles present in details)
    sub_langs = [s['language'] for s in details.get('subtitles', [])]
    if sub_langs:
        if len(sub_langs) > 6:
            subs_text = ', '.join(sub_langs[:5]) + f" (+{len(sub_langs)-5})"
        else:
            subs_text = ', '.join(sub_langs)
    else:
        subs_text = 'None' if media_type != 'china' else 'Indonesian [SUB IDN] (Hardsub)'
    subs_esc = html.escape(subs_text)

    # Format Audio List
    aud_langs = [a['language'] for a in details.get('audios', [])]
    if aud_langs:
        if len(aud_langs) > 6:
            auds_text = ', '.join(aud_langs[:5]) + f" (+{len(aud_langs)-5})"
        else:
            auds_text = ', '.join(aud_langs)
    else:
        auds_text = 'Original'
    auds_esc = html.escape(auds_text)

    # Format Quality List
    qual_titles = [q['title'] for q in details.get('qualities', [])]
    if qual_titles:
        if len(qual_titles) > 6:
            quals_text = ', '.join(qual_titles[:5]) + f" (+{len(qual_titles)-5})"
        else:
            quals_text = ', '.join(qual_titles)
    else:
        quals_text = 'AUTO'
    quals_esc = html.escape(quals_text)
    
    desc = details.get('description', '')
    desc_short = desc
    show_desc_btn = False
    if desc and len(desc) > 180:
        desc_short = desc[:177] + "..."
        show_desc_btn = True
    desc_esc = html.escape(desc_short) if desc_short else "Tidak ada deskripsi."
    
    if media_type == "dracinema":
        total_ep = details.get("total_episodes") or len(details.get("episodes", []))
        year = details.get("year") or "2023"
        score = details.get("score", "N/A")
        caption = (
            f"🎬 <b>{name_esc}</b>\n"
            f"📅 {get_text('year', lang)}: {year}\n"
            f"⭐ {get_text('rating', lang)}: {score}\n"
            f"🎭 {get_text('genre', lang)}: {genres_esc}\n"
            f"📺 Total Episode: {total_ep}\n\n"
            f"📝 <b>Deskripsi</b>:\n{desc_esc}"
        )
    else:
        caption = (
            f"🎬 <b>{name_esc}</b>\n"
            f"⭐ {get_text('rating', lang)}: {details.get('score', 'N/A')}\n"
            f"🎭 {get_text('genre', lang)}: {genres_esc}\n"
            f"🎞 {get_text('subtitle', lang)}: {subs_esc}\n"
            f"🎧 {get_text('audio', lang)}: {auds_esc}\n"
            f"📺 {get_text('quality', lang)}: {quals_esc}\n\n"
            f"📝 <b>Deskripsi</b>:\n{desc_esc}"
        )
    
    # Generate Watch link (Tokenized)
    play_domain = os.getenv("PLAY_DOMAIN", "https://teamdl.my.id")
    token_payload = {
        "user_id": callback.from_user.id,
        "movie_id": website_param,
        "season": 1,
        "episode": 1,
        "type": media_type,
        "title": details['name'],
        "thumbnail": details.get('cover_vertical', ''),
        "subtitle": user.subtitle_language,
        "quality": user.preferred_quality
    }
    watch_token = generate_watch_token(token_payload)
    if media_type == "china":
        watch_url = f"{play_domain}/china/watch/{watch_token}"
    else:
        watch_url = f"{play_domain}/watch/{watch_token}"
    
    # Favorites toggle
    db_movie_id = f"china:{website_param}" if media_type == "china" else (f"snssb:{website_param}" if media_type == "snssb" else (f"pinedrama:{website_param}" if media_type == "pinedrama" else (f"dracinema:{website_param}" if media_type == "dracinema" else (f"moviebox:{website_param}" if media_type == "moviebox" else website_param))))
    is_fav = is_favorite(callback.from_user.id, db_movie_id)
    fav_text = "⭐ " + get_text("fav_remove", lang) if is_fav else "⭐ " + get_text("fav_add", lang)
    
    short_wp = get_short_param(website_param)
    short_wp = get_short_param(website_param)
    buttons = [
        [
            InlineKeyboardButton(text=get_text("watch_now", lang), web_app=WebAppInfo(url=watch_url)),
            InlineKeyboardButton(text=get_text("download", lang), callback_data=f"dl_trigger:{media_type}:{short_wp}:1:1")
        ],
        [
            InlineKeyboardButton(text="🎉 Nobar / Watch Party", callback_data=f"nobar_eps:{media_type}:{short_wp}")
        ]
    ]
    
    # Option buttons (2 column grid)
    option_buttons = []
    if details.get("subtitles"):
        option_buttons.append(InlineKeyboardButton(text="🎞 Subtitle", callback_data=f"show_subs:{media_type}:{short_wp}"))
    if details.get("audios"):
        option_buttons.append(InlineKeyboardButton(text="🎧 Audio", callback_data=f"show_audios:{media_type}:{short_wp}"))
    if details.get("qualities"):
        option_buttons.append(InlineKeyboardButton(text="📺 Quality", callback_data=f"show_quals:{media_type}:{short_wp}"))
        
    row = []
    for btn in option_buttons:
        row.append(btn)
        if len(row) == 2:
            buttons.append(row)
            row = []
    if row:
        buttons.append(row)
        
    # Add Follow / Ikuti button if C-Drama or SNSSB series is still ongoing
    is_ongoing = False
    if media_type == "china":
        db_drama = get_china_drama(website_param)
        status_val = db_drama.status if db_drama else details.get("status", "")
        if status_val and status_val.lower() == "ongoing":
            is_ongoing = True
    elif media_type == "snssb":
        status_val = details.get("status", "")
        category_val = details.get("category", 1)
        if category_val == 1 and status_val and status_val.lower() == "ongoing":
            is_ongoing = True
        
    if is_ongoing:
        is_foll = is_following(callback.from_user.id, db_movie_id)
        foll_text = "🔕 Batal Ikuti" if is_foll else "🔔 Ikuti"
        if lang != "in_ID":
            foll_text = "🔕 Unfollow" if is_foll else "🔔 Follow"
        buttons.append([
            InlineKeyboardButton(text=foll_text, callback_data=f"follow_toggle:{media_type}:{short_wp}")
        ])
        
    buttons.append([
        InlineKeyboardButton(text=fav_text, callback_data=f"fav_toggle:{media_type}:{short_wp}"),
        InlineKeyboardButton(text="🕓 " + get_text("history_btn", lang), callback_data="menu:history")
    ])
    
    cache = get_message_cache(callback.from_user.id)
    menu_type = cache.current_menu if cache else "search"
    if media_type == "china":
        back_cb = "china_menu:main"
    elif media_type == "drachin":
        back_cb = "drachin:main"
    elif media_type == "snssb" and menu_type == "short_main":
        back_cb = "short_menu:main"
    elif media_type == "pinedrama":
        back_cb = "pinedrama:main"
    elif media_type == "dracinema":
        back_cb = "dracinema:main"
    else:
        back_cb = "menu:search"
    buttons.append([InlineKeyboardButton(text=get_text("back_btn", lang), callback_data=back_cb)])
    
    # Add season buttons if available
    if len(details.get("seasons", [])) > 1:
        buttons.insert(2, [InlineKeyboardButton(text=get_text("seasons_title", lang), callback_data=f"seasons:{media_type}:{short_wp}")])
    elif details.get("episodes"):
        # Single season, show episodes
        buttons.insert(2, [InlineKeyboardButton(text=get_text("episodes", lang), callback_data=f"episodes:{media_type}:{short_wp}:1:0")])
        
    if show_desc_btn:
        buttons.insert(-1, [InlineKeyboardButton(text="📝 Sinopsis Lengkap", callback_data=f"show_desc:{media_type}:{short_wp}")])
        
    # Change poster image — with fallback if Telegram can't fetch the URL
    poster_url = details.get("cover_vertical") or ""

    async def _try_edit_media(media_input):
        await callback.message.edit_media(
            media=InputMediaPhoto(media=media_input, caption=caption, parse_mode="HTML")
        )

    sent = False
    if poster_url:
        try:
            # First try: let Telegram fetch the URL directly
            await _try_edit_media(poster_url)
            sent = True
        except Exception:
            # Second try: download ourselves and send as bytes
            try:
                import aiohttp
                async with aiohttp.ClientSession() as session:
                    async with session.get(poster_url, timeout=aiohttp.ClientTimeout(total=8)) as resp:
                        if resp.status == 200:
                            img_bytes = await resp.read()
                            from aiogram.types import BufferedInputFile
                            buf_file = BufferedInputFile(img_bytes, filename="poster.jpg")
                            await _try_edit_media(buf_file)
                            sent = True
            except Exception:
                pass

    if not sent:
        # Third try: use local banner
        try:
            await _try_edit_media(get_banner_media())
            sent = True
        except Exception:
            pass

    if not sent:
        # Extreme fallback: if we cannot edit the media photo, just edit the existing message caption/text!
        # This keeps the existing picture (e.g. main menu logo) but updates the details text and buttons.
        try:
            await callback.message.edit_caption(caption=caption, parse_mode="HTML")
        except Exception:
            try:
                await callback.message.edit_text(text=caption, parse_mode="HTML")
            except Exception:
                pass

    await callback.message.edit_reply_markup(
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
    )
    set_message_cache(
        callback.from_user.id, callback.message.message_id, callback.message.chat.id,
        current_menu="detail", current_movie=website_param
    )

# Detail Page handler
@router.callback_query(F.data.startswith("detail:"))
async def detail_page_callback(callback: CallbackQuery):
    parts = callback.data.split(":")
    media_type = parts[1]
    website_param = get_long_param(parts[2])
    await render_detail_page(callback, media_type, website_param)
    await callback.answer()

# Nobar / Watch Party ─ Step 1: Show episode selector
@router.callback_query(F.data.startswith("nobar_eps:"))
async def nobar_eps_callback(callback: CallbackQuery):
    user = get_or_create_user(callback.from_user.id)
    lang = user.language_code

    # Format: nobar_eps:{type}:{website_param}
    parts = callback.data.split(":")
    media_type = parts[1]
    website_param = get_long_param(parts[2])

    details = await fetch_media_detail(media_type, website_param, episode_num=1, locale=lang)
    if not details:
        await callback.answer("Gagal memuat episode.", show_alert=True)
        return

    # If multiple seasons, show season selection first
    if len(details.get("seasons", [])) > 1:
        buttons = []
        for s in details.get("seasons", []):
            buttons.append([InlineKeyboardButton(
                text=f"📂 {s['title']}",
                callback_data=f"nobar_season:{media_type}:{get_short_param(s['website_param'])}:0"
            )])
        buttons.append([InlineKeyboardButton(text=get_text("back_btn", lang), callback_data=f"detail:{media_type}:{get_short_param(website_param)}")])
        await callback.message.edit_caption(
            caption="🎉 <b>Nobar – Pilih Musim</b>:",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
            parse_mode="HTML"
        )
    else:
        # Single season: show episode grid directly
        await _render_nobar_episode_grid(callback, media_type, website_param, season_num=1, page=0, details=details)
    await callback.answer()

# Nobar ─ Season selector intermediate (multiple seasons)
@router.callback_query(F.data.startswith("nobar_season:"))
async def nobar_season_callback(callback: CallbackQuery):
    # Format: nobar_season:{type}:{website_param}:{page}
    parts = callback.data.split(":")
    media_type = parts[1]
    website_param = get_long_param(parts[2])
    page = int(parts[3])

    details = await fetch_media_detail(media_type, website_param, episode_num=1)
    if not details:
        await callback.answer("Gagal memuat episode.", show_alert=True)
        return

    # Use season_num = 1 by default for the token; actual episode is selected in next step
    await _render_nobar_episode_grid(callback, media_type, website_param, season_num=1, page=page, details=details)
    await callback.answer()

async def _render_nobar_episode_grid(callback, media_type, website_param, season_num, page, details):
    """Render episode selection grid for nobar room creation."""
    website_param = get_long_param(website_param)
    short_wp = get_short_param(website_param)
    user = get_or_create_user(callback.from_user.id)
    lang = user.language_code
    ep_list = details.get("episodes", [])

    page_size = 10
    start_idx = page * page_size
    end_idx = start_idx + page_size
    current_page_eps = ep_list[start_idx:end_idx]

    row = []
    grid_buttons = []

    for ep in current_page_eps:
        try:
            ep_val = int(float(ep["title"]))
        except ValueError:
            dig = re.search(r'\d+', ep["title"])
            ep_val = int(dig.group(0)) if dig else 1
        cb = f"nobar_ep:{media_type}:{short_wp}:{season_num}:{ep_val}"
        row.append(InlineKeyboardButton(text=str(ep_val), callback_data=cb))
        if len(row) == 5:
            grid_buttons.append(row)
            row = []
    if row:
        grid_buttons.append(row)

    # Pagination nav
    nav_row = []
    total_pages = max(1, (len(ep_list) - 1) // page_size + 1)
    if page > 0:
        nav_row.append(InlineKeyboardButton(text="⬅️ Prev", callback_data=f"nobar_season:{media_type}:{short_wp}:{page-1}"))
    nav_row.append(InlineKeyboardButton(text=f"{page+1}/{total_pages}", callback_data="noop"))
    if end_idx < len(ep_list):
        nav_row.append(InlineKeyboardButton(text="Next ➡️", callback_data=f"nobar_season:{media_type}:{short_wp}:{page+1}"))
    grid_buttons.append(nav_row)
    grid_buttons.append([InlineKeyboardButton(text=get_text("back_btn", lang), callback_data=f"detail:{media_type}:{short_wp}")])

    await callback.message.edit_caption(
        caption=(
            f"🎉 <b>Nobar – Pilih Episode</b>\n"
            f"Season {season_num} \u2022 {details.get('name', '')}"
        ),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=grid_buttons),
        parse_mode="HTML"
    )

# Nobar ─ Step 2: Create room for a specific episode
@router.callback_query(F.data.startswith("nobar_ep:"))
async def nobar_ep_callback(callback: CallbackQuery):
    user = get_or_create_user(callback.from_user.id)
    lang = user.language_code

    # Format: nobar_ep:{type}:{website_param}:{season}:{episode}
    parts = callback.data.split(":")
    media_type = parts[1]
    website_param = get_long_param(parts[2])
    season = int(parts[3])
    episode = int(parts[4])

    await callback.answer("🎉 Membuat room nobar...", show_alert=False)

    # ── Auto-close any previous rooms by this host before creating a new one
    try:
        delete_rooms_by_host(callback.from_user.id)
    except Exception as e:
        print(f"[Nobar] Failed to clear previous rooms for {callback.from_user.id}: {e}")

    # Create room in database
    db_movie_id = f"china:{website_param}" if media_type == "china" else (f"snssb:{website_param}" if media_type == "snssb" else (f"pinedrama:{website_param}" if media_type == "pinedrama" else (f"dracinema:{website_param}" if media_type == "dracinema" else (f"moviebox:{website_param}" if media_type == "moviebox" else website_param))))
    room = create_watch_room(
        host_user_id=callback.from_user.id,
        movie_id=db_movie_id,
        season=season,
        episode=episode
    )
    room_code = room.room_code

    # Generate watch token for the host
    play_domain = os.getenv("PLAY_DOMAIN", "https://teamdl.my.id")
    details = await fetch_media_detail(media_type, website_param, episode_num=episode, locale=lang)
    title = details['name'] if details else website_param
    thumbnail = details.get('cover_vertical', '') if details else ''

    token_payload = {
        "user_id": callback.from_user.id,
        "movie_id": website_param,
        "season": season,
        "episode": episode,
        "type": media_type,
        "title": title,
        "thumbnail": thumbnail,
        "subtitle": user.subtitle_language,
        "quality": user.preferred_quality
    }
    watch_token = generate_watch_token(token_payload)
    room_url = f"{play_domain}/room/{room_code}?token={watch_token}"

    nobar_msg = (
        f"🎉 <b>Room Nobar Berhasil Dibuat!</b>\n\n"
        f"🎥 Konten: <b>{html.escape(title)}</b>\n"
        f"🗂 Season {season} \u2022 Episode {episode}\n"
        f"🔑 Kode Room: <code>{room_code}</code>\n\n"
        f"Bagikan <b>Kode Room</b> ke teman-temanmu.\n"
        f"Atau share link List Room Nobar agar teman bisa langsung request join.\n\n"
        f"🔗 Link host (hanya untukmu):\n<a href='{room_url}'>{room_url}</a>"
    )

    await callback.message.answer(
        text=nobar_msg,
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🎉 Masuk ke Room (Host)", web_app=WebAppInfo(url=room_url))]
        ])
    )

# List Nobar Rooms ─ Main menu button handler
@router.callback_query(F.data == "menu:list_rooms")
async def list_rooms_menu(callback: CallbackQuery):
    user = get_or_create_user(callback.from_user.id)
    lang = user.language_code

    play_domain = os.getenv("PLAY_DOMAIN", "https://teamdl.my.id")

    # Generate a token for the user so the rooms page can send join requests
    token_payload = {
        "user_id": callback.from_user.id,
        "movie_id": "rooms_list",
        "season": 1,
        "episode": 1,
        "type": "drama",
        "title": "",
        "thumbnail": "",
        "subtitle": user.subtitle_language or "en",
        "quality": user.preferred_quality or "720P"
    }
    from bot.utils.crypto import generate_watch_token
    rooms_token = generate_watch_token(token_payload)
    rooms_url = f"{play_domain}/rooms?token={rooms_token}"

    await callback.message.edit_caption(
        caption=(
            "📋 <b>List Room Nobar</b>\n\n"
            "Lihat semua sesi nobar yang sedang aktif.\n"
            "Klik <b>Request Join</b> pada room yang diinginkan — "
            "host akan mendapatkan notifikasi untuk menyetujui atau menolak.\n\n"
            "💡 Kamu juga masih bisa langsung masukkan kode room:\n"
            "Format: <code>NOBAR-XXXXX</code>"
        ),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📋 Buka List Room Nobar", web_app=WebAppInfo(url=rooms_url))],
            [InlineKeyboardButton(text="📢 INFO UPDATE", url="https://t.me/+uzJBYdJ3NFwxNTFl")],
            [InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="menu:main")]
        ]),
        parse_mode="HTML"
    )
    set_message_cache(callback.from_user.id, callback.message.message_id, callback.message.chat.id, current_menu="join_nobar")
    await callback.answer()


# Legacy: join_nobar callback (kept for backward compat – redirects to list_rooms)
@router.callback_query(F.data == "menu:join_nobar")
async def join_nobar_legacy(callback: CallbackQuery):
    await list_rooms_menu(callback)

# Subtitles Selector in detail page
@router.callback_query(F.data.startswith("show_subs:"))
async def show_movie_subs_callback(callback: CallbackQuery):
    user = get_or_create_user(callback.from_user.id)
    lang = user.language_code
    parts = callback.data.split(":")
    media_type = parts[1]
    website_param = get_long_param(parts[2])
    
    details = await fetch_media_detail(media_type, website_param, episode_num=1, locale=lang)
    if not details or not details.get("subtitles"):
        await callback.answer("Tidak ada subtitle terdeteksi.", show_alert=True)
        return
        
    buttons = []
    row = []
    for sub in details["subtitles"]:
        row.append(InlineKeyboardButton(text=sub["title"], callback_data=f"change_sub:{sub['language']}"))
        if len(row) == 2:
            buttons.append(row)
            row = []
    if row:
        buttons.append(row)
        
    buttons.append([InlineKeyboardButton(text=get_text("back_btn", lang), callback_data=f"detail:{media_type}:{get_short_param(website_param)}")])
    
    await callback.message.edit_caption(
        caption="🎞 <b>Pilih Subtitle Film</b>:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        parse_mode="HTML"
    )
    await callback.answer()

# Audios Selector in detail page
@router.callback_query(F.data.startswith("show_audios:"))
async def show_movie_audios_callback(callback: CallbackQuery):
    user = get_or_create_user(callback.from_user.id)
    lang = user.language_code
    parts = callback.data.split(":")
    media_type = parts[1]
    website_param = get_long_param(parts[2])
    
    details = await fetch_media_detail(media_type, website_param, episode_num=1, locale=lang)
    if not details or not details.get("audios"):
        await callback.answer("Tidak ada pilihan audio alternatif.", show_alert=True)
        return
        
    buttons = []
    row = []
    for aud in details["audios"]:
        # When selecting audio, we must change current active movie Param ID to load the dubbing!
        row.append(InlineKeyboardButton(text=f"🎧 Audio: {aud['language']}", callback_data=f"detail:{media_type}:{get_short_param(aud['website_param'])}"))
        if len(row) == 2:
            buttons.append(row)
            row = []
    if row:
        buttons.append(row)
        
    buttons.append([InlineKeyboardButton(text=get_text("back_btn", lang), callback_data=f"detail:{media_type}:{get_short_param(website_param)}")])
    
    await callback.message.edit_caption(
        caption="🎧 <b>Pilih Track Audio / Dubbing</b>:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        parse_mode="HTML"
    )
    await callback.answer()

# Qualities Selector in detail page
@router.callback_query(F.data.startswith("show_quals:"))
async def show_movie_quals_callback(callback: CallbackQuery):
    user = get_or_create_user(callback.from_user.id)
    lang = user.language_code
    parts = callback.data.split(":")
    media_type = parts[1]
    website_param = get_long_param(parts[2])
    
    details = await fetch_media_detail(media_type, website_param, episode_num=1, locale=lang)
    if not details or not details.get("qualities"):
        await callback.answer("Tidak ada pilihan kualitas video.", show_alert=True)
        return
        
    buttons = []
    row = []
    for q in details["qualities"]:
        row.append(InlineKeyboardButton(text=q["title"], callback_data=f"change_qual:{q['title']}"))
        if len(row) == 2:
            buttons.append(row)
            row = []
    if row:
        buttons.append(row)
        
    buttons.append([InlineKeyboardButton(text=get_text("back_btn", lang), callback_data=f"detail:{media_type}:{get_short_param(website_param)}")])
    
    await callback.message.edit_caption(
        caption="📺 <b>Pilih Kualitas Video</b>:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        parse_mode="HTML"
    )
    await callback.answer()

# Show full introduction description
@router.callback_query(F.data.startswith("show_desc:"))
async def show_movie_desc_callback(callback: CallbackQuery):
    user = get_or_create_user(callback.from_user.id)
    lang = user.language_code
    parts = callback.data.split(":")
    media_type = parts[1]
    website_param = get_long_param(parts[2])
    
    details = await fetch_media_detail(media_type, website_param, episode_num=1, locale=lang)
    if not details:
        await callback.answer("Gagal mengambil deskripsi.", show_alert=True)
        return
        
    buttons = [[InlineKeyboardButton(text=get_text("back_btn", lang), callback_data=f"detail:{media_type}:{get_short_param(website_param)}")]]
    
    desc_esc = html.escape(details['description'])
    await callback.message.edit_caption(
        caption=f"📝 <b>Deskripsi Lengkap</b>:\n\n{desc_esc}",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        parse_mode="HTML"
    )
    await callback.answer()

# Trigger direct video download and upload to Telegram
@router.callback_query(F.data.startswith("dl_trigger:"))
async def download_video_callback(callback: CallbackQuery):
    user = get_or_create_user(callback.from_user.id)
    lang = user.language_code
    
    parts = callback.data.split(":")
    media_type = parts[1]
    website_param = get_long_param(parts[2])
    season = int(parts[3])
    episode = int(parts[4])
    
    # Notify callback received
    await callback.answer("Memproses pengunduhan video...", show_alert=False)
    
    # Fetch details
    details = await fetch_media_detail(media_type, website_param, episode_num=episode, locale=lang)
    if not details:
        await callback.message.answer("❌ Gagal mengunduh metadata film.")
        return
        
    m3u8_url = None
    active_quality = "AUTO"
    active_sub = "none"
    subtitle_url = None
    
    if media_type == "china":
        # Find the target episode slug
        target_ep = None
        for ep in details.get("episodes", []):
            try:
                ep_val = int(float(ep["title"]))
            except ValueError:
                dig = re.search(r'\d+', ep["title"])
                ep_val = int(dig.group(0)) if dig else 1
            if ep_val == episode:
                target_ep = ep
                break
                
        if not target_ep:
            await callback.message.answer("❌ Episode tidak ditemukan.")
            return
            
        current_ep_slug = target_ep["id"]
        servers = await fetch_china_episode_sources(current_ep_slug)
        
        for srv in servers:
            direct = await extract_direct_m3u8(srv["url"])
            if direct:
                m3u8_url = direct
                break
                
        active_quality = "AUTO"
        active_sub = "in_ID" # C-Drama are Indonesian Hardsubbed
    else:
        # Get play link matching preferred quality, or fallback
        m3u8_url = details.get("default_play_link")
        for q in details.get("qualities", []):
            if q["title"] == user.preferred_quality:
                m3u8_url = q["url"]
                active_quality = q["title"]
                break
                
        if not m3u8_url and details.get("qualities"):
            m3u8_url = details["qualities"][0]["url"]
            active_quality = details["qualities"][0]["title"]
            
        # Get subtitle URL matching subtitle language preference
        for sub in details.get("subtitles", []):
            if sub["language"] == user.subtitle_language:
                subtitle_url = sub["url"]
                active_sub = sub["language"]
                break
            
    # Resolve lazy SNSSB stream URLs on-the-fly
    if m3u8_url and m3u8_url.startswith("snssb_stream:"):
        from bot.scraper.snssb.detail_scraper import fetch_snssb_stream
        parts = m3u8_url.split(":")
        # snssb_stream:content_id:category:episode_id:definition
        c_id = parts[1]
        cat = parts[2]
        ep_id = parts[3]
        defn = parts[4]
        resolved_stream = await fetch_snssb_stream(cat, c_id, ep_id, defn)
        if resolved_stream:
            m3u8_url = resolved_stream
    elif m3u8_url and m3u8_url.startswith("pinedrama_stream:"):
        from bot.scraper.pinedrama_scraper import fetch_pinedrama_stream
        parts = m3u8_url.split(":")
        # pinedrama_stream:collection_id:episode_num
        coll_id = parts[1]
        ep_num = int(parts[2])
        resolved_stream = await fetch_pinedrama_stream(coll_id, ep_num, lang=lang)
        if resolved_stream:
            m3u8_url = resolved_stream
    elif m3u8_url and m3u8_url.startswith("dracinema_stream:"):
        from bot.scraper.dracinema_scraper import fetch_dracinema_stream
        parts = m3u8_url.split(":")
        # dracinema_stream:collection_id:episode_num
        coll_id = parts[1]
        ep_num = int(parts[2])
        resolved_stream = await fetch_dracinema_stream(coll_id, ep_num, lang=lang)
        if resolved_stream:
            m3u8_url = resolved_stream
    elif m3u8_url and m3u8_url.startswith("drachin_stream:"):
        from bot.scraper.drachin_scraper import fetch_drachin_stream
        parts = m3u8_url.split(":")
        # drachin_stream:collection_id:episode_num
        coll_id = parts[1]
        ep_num = int(parts[2])
        resolved_stream = await fetch_drachin_stream(coll_id, ep_num, lang=lang)
        if resolved_stream:
            m3u8_url = resolved_stream

    # Trigger background download & upload
    # We will await it directly to update user with the progress message!
    await process_and_upload_video(
        bot=callback.message.bot,
        chat_id=callback.message.chat.id,
        movie_id=website_param,
        season=season,
        episode=episode,
        m3u8_url=m3u8_url,
        quality=active_quality,
        subtitle_url=subtitle_url,
        audio_lang="original",
        sub_lang=active_sub
    )


# Favorite Toggle
@router.callback_query(F.data.startswith("fav_toggle:"))
async def toggle_favorite_callback(callback: CallbackQuery):
    user = get_or_create_user(callback.from_user.id)
    parts = callback.data.split(":")
    media_type = parts[1]
    movie_id = get_long_param(parts[2])
    
    db_movie_id = f"china:{movie_id}" if media_type == "china" else (f"snssb:{movie_id}" if media_type == "snssb" else (f"pinedrama:{movie_id}" if media_type == "pinedrama" else (f"moviebox:{movie_id}" if media_type == "moviebox" else movie_id)))
    is_fav = is_favorite(callback.from_user.id, db_movie_id)
    if is_fav:
        remove_favorite(callback.from_user.id, db_movie_id)
        await callback.answer("Dihapus dari Favorit.", show_alert=True)
    else:
        add_favorite(callback.from_user.id, db_movie_id)
        await callback.answer("Ditambahkan ke Favorit.", show_alert=True)
        
    # Refresh detail page safely without mutating frozen callback.data
    await render_detail_page(callback, media_type, movie_id)

@router.callback_query(F.data.startswith("follow_toggle:"))
async def follow_toggle_callback(callback: CallbackQuery):
    user = get_or_create_user(callback.from_user.id)
    lang = user.language_code
    
    parts = callback.data.split(":")
    media_type = parts[1]
    short_wp = parts[2]
    website_param = get_long_param(short_wp)
    
    db_movie_id = f"china:{website_param}" if media_type == "china" else (f"snssb:{website_param}" if media_type == "snssb" else (f"pinedrama:{website_param}" if media_type == "pinedrama" else (f"moviebox:{website_param}" if media_type == "moviebox" else website_param)))
    
    is_foll = is_following(callback.from_user.id, db_movie_id)
    if is_foll:
        remove_follow(callback.from_user.id, db_movie_id)
        alert_msg = "🔕 Anda telah berhenti mengikuti drama ini." if lang == "in_ID" else "🔕 You have unfollowed this drama."
    else:
        add_follow(callback.from_user.id, db_movie_id)
        alert_msg = "🔔 Anda sekarang mengikuti drama ini! Anda akan menerima notifikasi jika ada episode baru." if lang == "in_ID" else "🔔 You are now following this drama! You will receive notifications when new episodes release."
        
    await callback.answer(alert_msg, show_alert=True)
    await render_detail_page(callback, media_type, short_wp)

# Seasons Menu
@router.callback_query(F.data.startswith("seasons:"))
async def seasons_menu_callback(callback: CallbackQuery):
    user = get_or_create_user(callback.from_user.id)
    lang = user.language_code
    parts = callback.data.split(":")
    media_type = parts[1]
    website_param = get_long_param(parts[2])
    
    details = await fetch_media_detail(media_type, website_param, episode_num=1, locale=lang)
        
    if not details:
        await callback.answer("Gagal memuat musim.", show_alert=True)
        return
        
    buttons = []
    short_wp = get_short_param(website_param)
    for s in details.get("seasons", []):
        buttons.append([InlineKeyboardButton(
            text=f"📂 {s['title']}", 
            callback_data=f"episodes:{media_type}:{get_short_param(s['website_param'])}:{s['id']}:0"
        )])
        
    buttons.append([InlineKeyboardButton(text=get_text("back_btn", lang), callback_data=f"detail:{media_type}:{short_wp}")])
    
    await callback.message.edit_caption(
        caption=get_text("seasons_title", lang),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
    )
    await callback.answer()

# Episodes Menu (With Grid Layout & Pagination)
@router.callback_query(F.data.startswith("episodes:"))
async def episodes_menu_callback(callback: CallbackQuery):
    user = get_or_create_user(callback.from_user.id)
    lang = user.language_code
    
    # Format: episodes:{type}:{website_param}:{season_num}:{page}
    parts = callback.data.split(":")
    media_type = parts[1]
    website_param = get_long_param(parts[2])
    season_num = int(parts[3])
    page = int(parts[4])
    
    details = await fetch_media_detail(media_type, website_param, episode_num=1, locale=lang)
        
    if not details:
        await callback.answer("Gagal memuat episode.", show_alert=True)
        return
        
    ep_list = details.get("episodes", [])
    
    # 10 episodes per page pagination
    page_size = 10
    start_idx = page * page_size
    end_idx = start_idx + page_size
    current_page_eps = ep_list[start_idx:end_idx]
    
    # Build grid layout (5 columns)
    row = []
    grid_buttons = []
    play_domain = os.getenv("PLAY_DOMAIN", "https://teamdl.my.id")
    
    for ep in current_page_eps:
        try:
            ep_val = int(float(ep["title"]))
        except ValueError:
            dig = re.search(r'\d+', ep["title"])
            ep_val = int(dig.group(0)) if dig else 1
            
        # watch URL
        token_payload = {
            "user_id": callback.from_user.id,
            "movie_id": website_param,
            "season": season_num,
            "episode": ep_val,
            "type": media_type,
            "title": details['name'],
            "thumbnail": details.get('cover_vertical', ''),
            "subtitle": user.subtitle_language,
            "quality": user.preferred_quality
        }
        watch_token = generate_watch_token(token_payload)
        
        if media_type == "china":
            watch_url = f"{play_domain}/china/watch/{watch_token}"
        else:
            watch_url = f"{play_domain}/watch/{watch_token}"
        row.append(InlineKeyboardButton(text=str(ep_val), web_app=WebAppInfo(url=watch_url)))

        if len(row) == 5:
            grid_buttons.append(row)
            row = []
            
    if row:
        grid_buttons.append(row)
        
    # Navigation row
    nav_row = []
    short_wp = get_short_param(website_param)
    if page > 0:
        nav_row.append(InlineKeyboardButton(text="⬅️ Prev", callback_data=f"episodes:{media_type}:{short_wp}:{season_num}:{page - 1}"))
    
    total_pages = (len(ep_list) - 1) // page_size + 1
    nav_row.append(InlineKeyboardButton(text=f"{page + 1}/{total_pages}", callback_data="noop"))
    
    if end_idx < len(ep_list):
        nav_row.append(InlineKeyboardButton(text="Next ➡️", callback_data=f"episodes:{media_type}:{short_wp}:{season_num}:{page + 1}"))
        
    grid_buttons.append(nav_row)
    grid_buttons.append([InlineKeyboardButton(text=get_text("back_btn", lang), callback_data=f"detail:{media_type}:{short_wp}")])
    
    await callback.message.edit_caption(
        caption=get_text("episodes_title", lang, season=season_num),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=grid_buttons)
    )
    await callback.answer()

# Watch History Menu
@router.callback_query(F.data == "menu:history")
async def history_menu(callback: CallbackQuery):
    user = get_or_create_user(callback.from_user.id)
    lang = user.language_code
    
    history_items = get_watch_history(callback.from_user.id, limit=5)
    if not history_items:
        await callback.message.edit_caption(
            caption=get_text("history_empty", lang),
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="menu:main")
            ]])
        )
        await callback.answer()
        return
        
    caption = f"🕓 <b>{html.escape(get_text('history_title', lang))}</b>\n\n"
    buttons = []
    play_domain = os.getenv("PLAY_DOMAIN", "https://teamdl.my.id")
    
    for item in history_items:
        title_esc = html.escape(item.title)
        caption += f"🎬 <b>{title_esc}</b> - S{item.season} E{item.episode}\nProgress: {item.last_position}s\n\n"
        
        is_china = item.movie_id.startswith("china:")
        is_snssb = item.movie_id.startswith("snssb:")
        is_pinedrama = item.movie_id.startswith("pinedrama:")
        is_moviebox = item.movie_id.startswith("moviebox:")
        
        if is_china:
            m_type = "china"
            clean_movie_id = item.movie_id.replace("china:", "")
        elif is_snssb:
            m_type = "snssb"
            clean_movie_id = item.movie_id.replace("snssb:", "")
        elif is_pinedrama:
            m_type = "pinedrama"
            clean_movie_id = item.movie_id.replace("pinedrama:", "")
        elif is_moviebox:
            m_type = "moviebox"
            clean_movie_id = item.movie_id.replace("moviebox:", "")
        else:
            m_type = "drama"
            clean_movie_id = item.movie_id
            
        # Link token to continue watching
        token_payload = {
            "user_id": callback.from_user.id,
            "movie_id": clean_movie_id,
            "season": item.season,
            "episode": item.episode,
            "title": item.title,
            "thumbnail": item.thumbnail,
            "subtitle": user.subtitle_language,
            "quality": user.preferred_quality,
            "type": m_type
        }
        token = generate_watch_token(token_payload)
        if is_china:
            watch_url = f"{play_domain}/china/watch/{token}"
        else:
            watch_url = f"{play_domain}/watch/{token}"
        
        buttons.append([InlineKeyboardButton(text=f"▶️ Lanjut {item.title} (S{item.season} E{item.episode})", web_app=WebAppInfo(url=watch_url))])
        
    buttons.append([
        InlineKeyboardButton(text=get_text("clear_history_btn", lang), callback_data="history:clear"),
        InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="menu:main")
    ])
    
    await callback.message.edit_caption(
        caption=caption,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        parse_mode="HTML"
    )
    await callback.answer()

@router.callback_query(F.data == "history:clear")
async def clear_history_callback(callback: CallbackQuery):
    user = get_or_create_user(callback.from_user.id)
    lang = user.language_code
    delete_watch_history(callback.from_user.id)
    
    await callback.answer(get_text("history_cleared", lang), show_alert=True)
    await history_menu(callback)

# Favorites Menu
@router.callback_query(F.data == "menu:fav")
async def favorites_menu(callback: CallbackQuery):
    user = get_or_create_user(callback.from_user.id)
    lang = user.language_code
    
    favs = get_favorites(callback.from_user.id)
    if not favs:
        await callback.message.edit_caption(
            caption=get_text("fav_empty", lang),
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="menu:main")
            ]])
        )
        await callback.answer()
        return
        
    caption = get_text("fav_title", lang) + "\n\n"
    buttons = []
    
    for fav in favs:
        if fav.movie_id.startswith("china:"):
            clean_id = fav.movie_id.replace("china:", "")
            db_drama = get_china_drama(clean_id)
            title = db_drama.title if db_drama else clean_id.replace('-', ' ').title()
            if "[SUB IDN]" not in title:
                title = f"{title} [SUB IDN]"
            buttons.append([InlineKeyboardButton(
                text=f"⭐ {title}", 
                callback_data=f"detail:china:{clean_id}"
            )])
        elif fav.movie_id.startswith("snssb:"):
            clean_id = fav.movie_id.replace("snssb:", "")
            buttons.append([InlineKeyboardButton(
                text=f"⭐ {clean_id}", 
                callback_data=f"detail:snssb:{get_short_param(clean_id)}"
            )])
        elif fav.movie_id.startswith("pinedrama:"):
            clean_id = fav.movie_id.replace("pinedrama:", "")
            buttons.append([InlineKeyboardButton(
                text=f"⭐ {clean_id}", 
                callback_data=f"detail:pinedrama:{get_short_param(clean_id)}"
            )])
        elif fav.movie_id.startswith("moviebox:"):
            clean_id = fav.movie_id.replace("moviebox:", "")
            buttons.append([InlineKeyboardButton(
                text=f"⭐ {clean_id}", 
                callback_data=f"detail:moviebox:{get_short_param(clean_id)}"
            )])
        else:
            buttons.append([InlineKeyboardButton(
                text=f"⭐ {fav.movie_id}", 
                callback_data=f"detail:drama:{get_short_param(fav.movie_id)}"
            )])
        
    buttons.append([InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="menu:main")])
    
    await callback.message.edit_caption(
        caption=caption,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
    )
    await callback.answer()

# Settings Menu
@router.callback_query(F.data == "menu:settings")
async def settings_menu(callback: CallbackQuery):
    user = get_or_create_user(callback.from_user.id)
    lang = user.language_code
    
    # Notifications enabled check (with backward compatibility fallback)
    notif_enabled = getattr(user, "notifications_enabled", 1)
    if notif_enabled is None:
        notif_enabled = 1
        
    notif_status_str = "🔔 AKTIF / ON" if notif_enabled == 1 else "🔕 NONAKTIF / OFF"
    
    caption = (
        get_text("settings_title", lang) + "\n\n" +
        get_text("settings_sub", lang, sub=user.subtitle_language, quality=user.preferred_quality) + "\n" +
        f"📢 Notifikasi: {notif_status_str}"
    )
    
    notif_btn_text = "🔔 Notifikasi: ON" if notif_enabled == 1 else "🔕 Notifikasi: OFF"
    if lang != "in_ID":
        notif_btn_text = "🔔 Notifications: ON" if notif_enabled == 1 else "🔕 Notifications: OFF"
        
    buttons = [
        [
            InlineKeyboardButton(text="🎞 Subtitle", callback_data="settings:sub"),
            InlineKeyboardButton(text="📺 Quality", callback_data="settings:qual")
        ],
        [
            InlineKeyboardButton(text=notif_btn_text, callback_data="settings:toggle_notif")
        ],
        [InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="menu:main")]
    ]
    
    await callback.message.edit_caption(
        caption=caption,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
    )
    await callback.answer()

@router.callback_query(F.data == "settings:toggle_notif")
async def settings_toggle_notif(callback: CallbackQuery):
    user = get_or_create_user(callback.from_user.id)
    
    # Toggle notification setting
    current_val = getattr(user, "notifications_enabled", 1)
    if current_val is None:
        current_val = 1
        
    new_val = 0 if current_val == 1 else 1
    
    # Update in DB
    db = get_db()
    try:
        from bot.database.models import User
        db_user = db.query(User).filter(User.user_id == callback.from_user.id).first()
        if db_user:
            db_user.notifications_enabled = new_val
            db.commit()
    except Exception as e:
        print(f"Error toggling user notifications: {e}")
    finally:
        db.close()
        
    # Re-render settings menu
    await settings_menu(callback)

@router.callback_query(F.data == "settings:sub")
async def settings_sub_menu(callback: CallbackQuery):
    user = get_or_create_user(callback.from_user.id)
    lang = user.language_code
    
    buttons = [
        [InlineKeyboardButton(text="🇺🇸 English", callback_data="change_sub:en")],
        [InlineKeyboardButton(text="🇮🇩 Bahasa Indonesia", callback_data="change_sub:in_ID")],
        [InlineKeyboardButton(text="🇹🇭 Thai", callback_data="change_sub:th")],
        [InlineKeyboardButton(text="🇨🇳 Chinese", callback_data="change_sub:zh_CN")],
        [InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="menu:settings")]
    ]
    
    await callback.message.edit_caption(
        caption=get_text("select_sub", lang),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
    )
    await callback.answer()

@router.callback_query(F.data.startswith("change_sub:"))
async def change_sub_callback(callback: CallbackQuery):
    sub_lang = callback.data.split(":")[1]
    update_user_subtitle_lang(callback.from_user.id, sub_lang)
    await callback.answer(f"Subtitle diubah ke: {sub_lang}", show_alert=True)
    await settings_menu(callback)

@router.callback_query(F.data == "settings:qual")
async def settings_quality_menu(callback: CallbackQuery):
    user = get_or_create_user(callback.from_user.id)
    lang = user.language_code
    
    buttons = [
        [InlineKeyboardButton(text="1080P (FHD)", callback_data="change_qual:1080P")],
        [InlineKeyboardButton(text="720P (HD)", callback_data="change_qual:720P")],
        [InlineKeyboardButton(text="540P (LD)", callback_data="change_qual:540P")],
        [InlineKeyboardButton(text="360P (SD)", callback_data="change_qual:360P")],
        [InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="menu:settings")]
    ]
    
    await callback.message.edit_caption(
        caption=get_text("select_quality", lang),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
    )
    await callback.answer()

@router.callback_query(F.data.startswith("change_qual:"))
async def change_quality_callback(callback: CallbackQuery):
    quality = callback.data.split(":")[1]
    update_user_quality(callback.from_user.id, quality)
    await callback.answer(f"Kualitas default diubah ke: {quality}", show_alert=True)
    await settings_menu(callback)

# Account Menu
@router.callback_query(F.data == "menu:account")
async def account_menu(callback: CallbackQuery):
    user = get_or_create_user(callback.from_user.id)
    lang = user.language_code
    
    role_text = get_text("vip_status", lang) if user.role == 'vip' else get_text("user_status", lang)
    if user.role == 'owner':
        role_text = "Owner / Administrator"
        
    exp_text = user.expired_at.strftime('%Y-%m-%d %H:%M') if user.expired_at else get_text("lifetime", lang)
    
    # Format safely using HTML and escaping dynamic values
    raw_title = get_text("account_title", lang)
    # Replace backticks with HTML code tags in template
    html_template = re.sub(r'`([^`]+)`', r'<code>\1</code>', raw_title)
    
    caption = html_template.format(
        user_id=html.escape(str(user.user_id)),
        username=html.escape(user.username or "none"),
        lang=html.escape(user.language_code),
        role=html.escape(role_text),
        expired_at=html.escape(exp_text)
    )
    
    buttons = [[InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="menu:main")]]
    
    await callback.message.edit_caption(
        caption=caption,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        parse_mode="HTML"
    )
    await callback.answer()

# Admin Menu
@router.callback_query(F.data == "menu:admin")
async def admin_menu(callback: CallbackQuery):
    user = get_or_create_user(callback.from_user.id)
    if user.role not in ['owner', 'admin']:
        await callback.answer(get_text("access_denied", user.language_code), show_alert=True)
        return
        
    lang = user.language_code
    stats = get_stats()
    
    is_offline = get_param_mapping("system_offline") == "1"
    status_str = "🔴 OFFLINE (Mode Maintenance)" if is_offline else "🟢 ONLINE (Aktif)"
    
    caption = (
        "⚙️ <b>ADMIN PANEL STATISTICS</b>\n\n"
        f"📢 Status Layanan: <b>{status_str}</b>\n\n"
        f"👥 Total Users: {stats['total_users']}\n"
        f"⭐ VIP Users: {stats['vip_users']}\n"
        f"🚫 Banned Users: {stats['banned_users']}\n"
        f"🕓 History Records: {stats['history_records']}\n"
        f"📂 Video File Cache: {stats['cached_videos']}\n\n"
        f"🎭 Dracinema Searches: {stats.get('dracinema_searches', 0)}\n"
        f"🎭 Dracinema Views: {stats.get('dracinema_views', 0)}\n"
        f"🎭 Dracinema Episodes: {stats.get('dracinema_episodes', 0)}\n"
    )
    
    if is_offline:
        restart_row = [
            InlineKeyboardButton(text="🟢 Aktifkan Bot", callback_data="admin:system_online")
        ]
    else:
        restart_row = [
            InlineKeyboardButton(text="🔄 Restart Bot", callback_data="admin:action_restart"),
            InlineKeyboardButton(text="🛑 Matikan Bot", callback_data="admin:action_shutdown")
        ]
        
    play_domain = os.getenv("PLAY_DOMAIN", "https://teamdl.my.id")
    admin_token = generate_watch_token({
        "user_id": callback.from_user.id,
        "role": user.role
    })
    web_app_url = f"{play_domain}/admin-panel?token={admin_token}"
    
    buttons = [
        restart_row,
        [
            InlineKeyboardButton(text="🌐 Buka Web Admin Panel", web_app=WebAppInfo(url=web_app_url))
        ],
        [
            InlineKeyboardButton(text="Ban User", callback_data="admin:action_ban"),
            InlineKeyboardButton(text="Unban User", callback_data="admin:action_unban")
        ],
        [
            InlineKeyboardButton(text="Add VIP Time", callback_data="admin:action_addtime"),
            InlineKeyboardButton(text=get_text("back_btn", lang), callback_data="menu:main")
        ]
    ]
    
    await callback.message.edit_caption(
        caption=caption,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        parse_mode="HTML"
    )
    await callback.answer()

@router.callback_query(F.data == "admin:action_restart")
async def ask_restart_notice(callback: CallbackQuery):
    user = get_or_create_user(callback.from_user.id)
    if user.role not in ['owner', 'admin']:
        await callback.answer(get_text("access_denied", user.language_code), show_alert=True)
        return
        
    lang = user.language_code
    caption = (
        "🔄 <b>RESTART SISTEM DENGAN NOTIFIKASI</b>\n\n"
        "Silakan tuliskan pesan pemberitahuan (Notice) yang akan dikirimkan kepada seluruh pengguna dan room aktif sebelum sistem direstart.\n\n"
        "<i>Contoh: Sistem akan melakukan maintenance singkat selama 1-2 menit untuk meningkatkan stabilitas layanan.</i>"
    )
    buttons = [[
        InlineKeyboardButton(text="❌ Batal", callback_data="menu:admin")
    ]]
    
    await callback.message.edit_caption(
        caption=caption,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        parse_mode="HTML"
    )
    set_message_cache(callback.from_user.id, callback.message.message_id, callback.message.chat.id, current_menu="admin_restart_notice")
    await callback.answer()

@router.callback_query(F.data == "admin:restart_confirm")
async def confirm_restart_callback(callback: CallbackQuery):
    user = get_or_create_user(callback.from_user.id)
    if user.role not in ['owner', 'admin']:
        await callback.answer(get_text("access_denied", user.language_code), show_alert=True)
        return
        
    notice = pending_restart_notices.get(callback.from_user.id, "Sistem sedang disegarkan oleh admin.")
    admin_name = callback.from_user.full_name
    
    # Trigger safe restart sequence in background
    asyncio.create_task(
        safe_restart_sequence(
            bot=callback.bot,
            chat_id=callback.message.chat.id,
            message_id=callback.message.message_id,
            notice_text=notice,
            admin_name=admin_name
        )
    )
    await callback.answer("Memulai restart sequence...")

async def safe_restart_sequence(bot, chat_id, message_id, notice_text, admin_name):
    print(f"[RESTART] Safe restart sequence initiated by {admin_name}...")
    
    # 1. Update Admin Menu
    try:
        await bot.edit_message_caption(
            chat_id=chat_id,
            message_id=message_id,
            caption=(
                "⏳ <b>MEMPROSES RESTART SISTEM...</b>\n\n"
                "1. Mengirim notifikasi ke seluruh active Watch Rooms...\n"
            ),
            parse_mode="HTML",
            reply_markup=None
        )
    except Exception:
        pass

    # 2. Broadcast WebSocket Notice to all active rooms
    try:
        from bot.services.nobar.websocket_manager import manager
        
        active_rooms = list(manager.active_connections.keys())
        ws_notice_msg = f"{notice_text}"
        
        for room_code in active_rooms:
            try:
                await manager.broadcast_to_room(room_code, {
                    "event": "maintenance_notice",
                    "message": ws_notice_msg
                })
            except Exception:
                pass
    except Exception as e:
        print(f"[RESTART] Error broadcasting websocket notices: {e}")

    # Update Admin Menu status
    try:
        await bot.edit_message_caption(
            chat_id=chat_id,
            message_id=message_id,
            caption=(
                "⏳ <b>MEMPROSES RESTART SISTEM...</b>\n\n"
                "✅ 1. Notifikasi room terkirim.\n"
                "2. Mengirim broadcast ke seluruh user Telegram...\n"
            ),
            parse_mode="HTML",
            reply_markup=None
        )
    except Exception:
        pass

    # 3. Broadcast to all Telegram users and active room hosts
    user_ids = []
    host_ids = set()
    try:
        db = get_db()
        from bot.database.models import User, WatchRoom
        # Find users
        db_users = db.query(User).filter((User.notifications_enabled == 1) | (User.notifications_enabled == None)).all()
        user_ids = [u.user_id for u in db_users]
        # Find active room hosts
        active_rooms_db = db.query(WatchRoom).all()
        host_ids = {r.host_user_id for r in active_rooms_db if r.host_user_id}
    except Exception as e:
        print(f"[RESTART] Error querying DB: {e}")
    finally:
        db.close()

    # Compose notices
    user_notice = (
        f"🔄 <b>Sistem Sedang Direstart</b>\n\n"
        f"Admin sedang melakukan penyegaran sistem.\n\n"
        f"📝 <b>Pesan:</b>\n"
        f"\"{html.escape(notice_text)}\"\n\n"
        f"Mohon tunggu beberapa saat hingga layanan kembali normal.\n"
        f"Terima kasih."
    )
    
    room_notice = (
        f"🔔 <b>System Notice: Nobar Room</b>\n\n"
        f"Admin sedang melakukan restart sistem untuk penyegaran layanan.\n\n"
        f"📝 <b>Pesan Admin:</b>\n"
        f"\"{html.escape(notice_text)}\"\n\n"
        f"⏳ Estimasi downtime: 1-2 menit.\n\n"
        f"Pemutaran video di room Anda mungkin akan terhenti sementara dan dapat dilanjutkan setelah sistem online kembali.\n"
        f"Terima kasih atas pengertiannya."
    )

    # Notify hosts
    for hid in host_ids:
        try:
            await bot.send_message(chat_id=hid, text=room_notice, parse_mode="HTML")
            await asyncio.sleep(0.05)
        except Exception:
            pass

    # Notify all users
    for uid in user_ids:
        if uid in host_ids:
            continue # Already notified via room notice
        try:
            await bot.send_message(chat_id=uid, text=user_notice, parse_mode="HTML")
            await asyncio.sleep(0.05)
        except Exception:
            pass

    # 4. Grace Period Countdown (15s to 0s)
    for seconds in range(15, -1, -5):
        if seconds == 0:
            break
        try:
            await bot.edit_message_caption(
                chat_id=chat_id,
                message_id=message_id,
                caption=(
                    "⏳ <b>MEMPROSES RESTART SISTEM...</b>\n\n"
                    "✅ 1. Notifikasi room terkirim.\n"
                    "✅ 2. Broadcast user Telegram selesai.\n\n"
                    f"⚠️ Restart sistem akan dimulai dalam <b>{seconds} detik</b>...\n"
                ),
                parse_mode="HTML"
            )
        except Exception:
            pass
        await asyncio.sleep(5)

    # 5. Final Status Update
    try:
        await bot.edit_message_caption(
            chat_id=chat_id,
            message_id=message_id,
            caption=(
                "🔄 <b>MEMULAI RESTART SISTEM...</b>\n\n"
                "Sistem dimatikan sekarang. Sampai jumpa saat sistem kembali online! 👋"
            ),
            parse_mode="HTML"
        )
    except Exception:
        pass
        
    await asyncio.sleep(1.5) # Wait for final message to be fully sent
    
    # 6. Save DB Startup Flag for auto-recovery notifications
    try:
        from bot.database.db_helper import save_param_mapping
        save_param_mapping("system_restart_pending", notice_text)
    except Exception as e:
        print(f"[RESTART] Failed to save startup flag: {e}")
        
    # 7. Exit Python process immediately, allowing PM2/Systemd to trigger self-restart
    import os
    os._exit(0)

@router.callback_query(F.data == "admin:system_online")
async def system_online_callback(callback: CallbackQuery):
    user = get_or_create_user(callback.from_user.id)
    if user.role not in ['owner', 'admin']:
        await callback.answer(get_text("access_denied", user.language_code), show_alert=True)
        return
        
    save_param_mapping("system_offline", "0")
    
    # Query users
    db = get_db()
    user_ids = []
    try:
        from bot.database.models import User
        db_users = db.query(User).filter((User.notifications_enabled == 1) | (User.notifications_enabled == None)).all()
        user_ids = [u.user_id for u in db_users]
    except Exception as e:
        print(f"Error querying users: {e}")
    finally:
        db.close()
        
    online_msg = (
        "✅ <b>Sistem Kembali Online</b>\n\n"
        "Layanan bot dan web player telah diaktifkan kembali oleh administrator.\n"
        "Seluruh fitur sekarang dapat digunakan kembali secara normal.\n\n"
        "Selamat menikmati layanan kembali!"
    )
    
    async def notify_online():
        for uid in user_ids:
            try:
                await callback.bot.send_message(chat_id=uid, text=online_msg, parse_mode="HTML")
                await asyncio.sleep(0.05)
            except Exception:
                pass
                
    asyncio.create_task(notify_online())
    
    await callback.answer("Layanan sistem diaktifkan kembali!", show_alert=True)
    await admin_menu(callback)

@router.callback_query(F.data == "admin:action_shutdown")
async def ask_shutdown_notice(callback: CallbackQuery):
    user = get_or_create_user(callback.from_user.id)
    if user.role not in ['owner', 'admin']:
        await callback.answer(get_text("access_denied", user.language_code), show_alert=True)
        return
        
    lang = user.language_code
    caption = (
        "🛑 <b>MATIKAN LAYANAN DENGAN NOTIFIKASI</b>\n\n"
        "Silakan tuliskan alasan penonaktifan layanan (Notice) yang akan dikirimkan kepada seluruh pengguna dan room aktif.\n\n"
        "<i>Contoh: Sistem sedang dinonaktifkan sementara untuk pemeliharaan server berkala.</i>"
    )
    buttons = [[
        InlineKeyboardButton(text="❌ Batal", callback_data="menu:admin")
    ]]
    
    await callback.message.edit_caption(
        caption=caption,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        parse_mode="HTML"
    )
    set_message_cache(callback.from_user.id, callback.message.message_id, callback.message.chat.id, current_menu="admin_shutdown_notice")
    await callback.answer()

@router.callback_query(F.data == "admin:shutdown_confirm")
async def confirm_shutdown_callback(callback: CallbackQuery):
    user = get_or_create_user(callback.from_user.id)
    if user.role not in ['owner', 'admin']:
        await callback.answer(get_text("access_denied", user.language_code), show_alert=True)
        return
        
    notice = pending_restart_notices.get(callback.from_user.id, "Sistem sedang dinonaktifkan oleh admin.")
    admin_name = callback.from_user.full_name
    
    # Trigger safe shutdown sequence in background
    asyncio.create_task(
        safe_shutdown_sequence(
            bot=callback.bot,
            chat_id=callback.message.chat.id,
            message_id=callback.message.message_id,
            notice_text=notice,
            admin_name=admin_name,
            admin_id=callback.from_user.id
        )
    )
    await callback.answer("Memproses penonaktifan layanan...")

async def safe_shutdown_sequence(bot, chat_id, message_id, notice_text, admin_name, admin_id):
    print(f"[SHUTDOWN] Safe shutdown sequence initiated by {admin_name}...")
    
    # 1. Update Admin Menu Status
    try:
        await bot.edit_message_caption(
            chat_id=chat_id,
            message_id=message_id,
            caption=(
                "⏳ <b>MEMPROSES PENONAKTIFAN SISTEM...</b>\n\n"
                "1. Mengirim notifikasi ke seluruh active Watch Rooms...\n"
            ),
            parse_mode="HTML",
            reply_markup=None
        )
    except Exception:
        pass

    # 2. Set database flag to offline
    save_param_mapping("system_offline", "1")

    # 3. Broadcast WebSocket Notice to all active rooms
    try:
        from bot.services.nobar.websocket_manager import manager
        active_rooms = list(manager.active_connections.keys())
        ws_notice_msg = f"Layanan dinonaktifkan oleh administrator. Pesan: {notice_text}"
        
        for room_code in active_rooms:
            try:
                await manager.broadcast_to_room(room_code, {
                    "event": "maintenance_notice",
                    "message": ws_notice_msg
                })
            except Exception:
                pass
    except Exception as e:
        print(f"[SHUTDOWN] Error broadcasting websocket notices: {e}")

    # Update Status
    try:
        await bot.edit_message_caption(
            chat_id=chat_id,
            message_id=message_id,
            caption=(
                "⏳ <b>MEMPROSES PENONAKTIFAN SISTEM...</b>\n\n"
                "✅ 1. Notifikasi room terkirim.\n"
                "2. Mengirim broadcast ke seluruh user Telegram...\n"
            ),
            parse_mode="HTML",
            reply_markup=None
        )
    except Exception:
        pass

    # 4. Broadcast to all Telegram users and active room hosts
    user_ids = []
    host_ids = set()
    try:
        db = get_db()
        from bot.database.models import User, WatchRoom
        db_users = db.query(User).filter((User.notifications_enabled == 1) | (User.notifications_enabled == None)).all()
        user_ids = [u.user_id for u in db_users]
        active_rooms_db = db.query(WatchRoom).all()
        host_ids = {r.host_user_id for r in active_rooms_db if r.host_user_id}
    except Exception as e:
        print(f"[SHUTDOWN] Error querying DB: {e}")
    finally:
        db.close()

    user_notice = (
        f"🛑 <b>Layanan Bot Dinonaktifkan</b>\n\n"
        f"Administrator telah menonaktifkan layanan bot sementara waktu.\n\n"
        f"📝 <b>Pesan:</b>\n"
        f"\"{html.escape(notice_text)}\"\n\n"
        f"Kami akan memberi tahu Anda ketika sistem aktif kembali. Terima kasih atas pengertiannya."
    )

    # Notify hosts
    for hid in host_ids:
        try:
            await bot.send_message(chat_id=hid, text=user_notice, parse_mode="HTML")
            await asyncio.sleep(0.05)
        except Exception:
            pass

    # Notify all users
    for uid in user_ids:
        if uid in host_ids:
            continue
        try:
            await bot.send_message(chat_id=uid, text=user_notice, parse_mode="HTML")
            await asyncio.sleep(0.05)
        except Exception:
            pass

    # 5. Finished status
    try:
        user = get_or_create_user(admin_id)
        stats = get_stats()
        caption = (
            "✅ <b>LAYANAN BERHASIL DIMATIKAN</b>\n\n"
            "Sistem sekarang berada dalam Mode Maintenance (Offline).\n"
            "Seluruh pengguna biasa diblokir dari bot & web player.\n\n"
            "Anda dapat mengaktifkannya kembali kapan saja melalui Admin Panel!"
        )
        buttons = [
            [
                InlineKeyboardButton(text="🟢 Aktifkan Bot", callback_data="admin:system_online")
            ],
            [
                InlineKeyboardButton(text="Ban User", callback_data="admin:action_ban"),
                InlineKeyboardButton(text="Unban User", callback_data="admin:action_unban")
            ],
            [
                InlineKeyboardButton(text="Add VIP Time", callback_data="admin:action_addtime"),
                InlineKeyboardButton(text=get_text("back_btn", user.language_code), callback_data="menu:main")
            ]
        ]
        
        await bot.edit_message_caption(
            chat_id=chat_id,
            message_id=message_id,
            caption=caption,
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
        )
        set_message_cache(admin_id, message_id, chat_id, current_menu="admin")
    except Exception as e:
        print(f"[SHUTDOWN] Error rendering final menu: {e}")

# Callback fallback for No-op buttons
@router.callback_query(F.data == "noop")
async def noop_callback(callback: CallbackQuery):
    await callback.answer()


# =======================================================
# PERSONAL STREAMING & TV CAST PLATFORM COMMANDS & CALLBACKS
# =======================================================

@router.message(Command("pair"))
async def pair_device_cmd(message: Message, command: CommandObject):
    """
    Pairs a TV web receiver (which displays a 6-digit code) with the user's account.
    Format: /pair [KODE] [Nama TV]
    """
    args = command.args
    if not args:
        await message.answer("❌ Format salah. Gunakan: <code>/pair [KODE] [Nama TV]</code>\nContoh: <code>/pair 123456 TV Ruang Tamu</code>", parse_mode="HTML")
        return
        
    parts = args.strip().split(maxsplit=1)
    code = parts[0]
    device_name = parts[1] if len(parts) > 1 else "Smart TV"
    
    # Verify that this pair code corresponds to an active WebSocket connection
    ws = tv_registry.active_tvs.get(code)
    if not ws:
        await message.answer("❌ Kode pairing tidak valid atau TV tidak aktif.\nPastikan TV Anda menampilkan halaman <code>/receiver</code>.", parse_mode="HTML")
        return
        
    user = get_or_create_user(message.from_user.id, message.from_user.username)
    pair_device(user.user_id, code, device_name)
    
    # Store this pair code in memory as the user's active cast session target
    tv_registry.active_casts[user.user_id] = code
    
    # Notify the TV receiver immediately that pairing was successful!
    try:
        import json
        await ws.send_text(json.dumps({
            "event": "paired",
            "device_name": device_name,
            "user_id": user.user_id
        }))
    except Exception as e:
        print(f"[BOT] Error sending paired signal to TV: {e}")
        
    await message.answer(f"✅ <b>Perangkat Terhubung!</b>\n\n📺 TV <b>{device_name}</b> berhasil dipasangkan ke akun Telegram Anda.\nKini Anda bisa menggunakan fitur Cast To TV.")

@router.message(Command("devices"))
async def devices_cmd(message: Message):
    """
    Renders all user-paired TV devices with online status and active marks.
    """
    user = get_or_create_user(message.from_user.id, message.from_user.username)
    devices = get_user_devices(user.user_id)
    
    if not devices:
        await message.answer(
            "📺 <b>Belum Ada TV Terhubung</b>\n\n"
            "Untuk menghubungkan Smart TV / Browser Anda:\n"
            "1. Buka browser di TV Anda dan akses: <code>https://teamdl.web.id/receiver</code>\n"
            "2. TV akan menampilkan **6-digit KODE**\n"
            "3. Ketik perintah: <code>/pair [KODE] [Nama TV]</code>\n"
            "   Contoh: <code>/pair 123456 TV Keluarga</code>",
            parse_mode="HTML"
        )
        return
        
    msg = "📺 <b>Perangkat TV Terpasang:</b>\n\n"
    buttons = []
    active_code = tv_registry.active_casts.get(user.user_id)
    
    for dev in devices:
        status = "🟢 Online" if dev.pair_code in tv_registry.active_tvs else "🔴 Offline"
        is_current = "⭐️ " if dev.pair_code == active_code else ""
        
        msg += f"• {is_current}<b>{dev.device_name}</b> ({status})\n  Kode: <code>{dev.pair_code}</code>\n\n"
        
        buttons.append([
            InlineKeyboardButton(text=f"🎯 Aktifkan {dev.device_name}", callback_data=f"dev_select:{dev.pair_code}"),
            InlineKeyboardButton(text="❌ Hapus", callback_data=f"dev_delete:{dev.id}")
        ])
        
    await message.answer(msg, reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons), parse_mode="HTML")

@router.callback_query(F.data.startswith("dev_select:"))
async def select_device_callback(callback: CallbackQuery):
    code = callback.data.split(":")[1]
    user = get_or_create_user(callback.from_user.id)
    
    devices = get_user_devices(user.user_id)
    matched = next((d for d in devices if d.pair_code == code), None)
    
    if matched:
        tv_registry.active_casts[user.user_id] = code
        await callback.answer(f"🎯 Perangkat {matched.device_name} diaktifkan sebagai target Cast!", show_alert=True)
        await callback.message.delete()
        await devices_cmd(callback.message)
    else:
        await callback.answer("Gagal mengaktifkan perangkat.", show_alert=True)

@router.callback_query(F.data.startswith("dev_delete:"))
async def delete_device_callback(callback: CallbackQuery):
    dev_id = int(callback.data.split(":")[1])
    user = get_or_create_user(callback.from_user.id)
    
    # Find dev before removing to check active pairing
    active_code = tv_registry.active_casts.get(user.user_id)
    db = get_db()
    try:
        dev = db.query(Device).filter(Device.id == dev_id).first()
        if dev and dev.pair_code == active_code:
            if user.user_id in tv_registry.active_casts:
                del tv_registry.active_casts[user.user_id]
    except Exception:
        pass
    finally:
        db.close()

    if remove_device(user.user_id, dev_id):
        await callback.answer("✅ Perangkat berhasil dihapus!", show_alert=True)
        await callback.message.delete()
        await devices_cmd(callback.message)
    else:
        await callback.answer("Gagal menghapus perangkat.", show_alert=True)

# Cast ─ Step 1: Render episode selection grid for casting
@router.callback_query(F.data.startswith("cast_eps:"))
async def cast_eps_callback(callback: CallbackQuery):
    user = get_or_create_user(callback.from_user.id)
    lang = user.language_code
    
    parts = callback.data.split(":")
    media_type = parts[1]
    website_param = get_long_param(parts[2])
    
    details = await fetch_media_detail(media_type, website_param, episode_num=1, locale=lang)
    if not details:
        await callback.answer("Gagal mengambil episode film.", show_alert=True)
        return
        
    ep_list = details.get("episodes", [])
    if not ep_list:
        # Single movie content - skip episode grid and go straight to quality selection!
        callback.data = f"cast_ep:{media_type}:{get_short_param(website_param)}:1:1"
        await cast_ep_callback(callback)
        return
        
    row = []
    grid_buttons = []
    short_wp = get_short_param(website_param)
    
    # Display first 25 episodes grid
    for ep in ep_list[:25]:
        try:
            ep_val = int(float(ep["title"]))
        except ValueError:
            dig = re.search(r'\d+', ep["title"])
            ep_val = int(dig.group(0)) if dig else 1
            
        grid_buttons.append(InlineKeyboardButton(text=f"Ep {ep_val}", callback_data=f"cast_ep:{media_type}:{short_wp}:1:{ep_val}"))
        if len(grid_buttons) == 4:
            row.append(grid_buttons)
            grid_buttons = []
    if grid_buttons:
        row.append(grid_buttons)
        
    row.append([InlineKeyboardButton(text=get_text("back_btn", lang), callback_data=f"detail:{media_type}:{short_wp}")])
    
    await callback.message.edit_caption(
        caption="📺 <b>PILIH EPISODE CAST TO TV</b>\n\nSilakan pilih episode yang ingin Anda putar langsung di Smart TV Anda:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=row),
        parse_mode="HTML"
    )
    await callback.answer()

# Cast ─ Step 2: Quality selection screen
@router.callback_query(F.data.startswith("cast_ep:"))
async def cast_ep_callback(callback: CallbackQuery):
    user = get_or_create_user(callback.from_user.id)
    lang = user.language_code
    
    parts = callback.data.split(":")
    media_type = parts[1]
    website_param = get_long_param(parts[2])
    season = int(parts[3])
    episode = int(parts[4])
    
    # Confirm that user has at least one paired TV
    devices = get_user_devices(user.user_id)
    if not devices:
        await callback.message.reply(
            "⚠️ <b>Belum Ada TV Terhubung</b>\n\n"
            "Gunakan fitur Cast dengan menghubungkan browser TV Anda:\n"
            "1. Buka browser TV Anda ke: <code>https://teamdl.web.id/receiver</code>\n"
            "2. TV Anda akan memunculkan 6 digit kode.\n"
            "3. Jalankan perintah di bot: <code>/pair [KODE] [Nama TV]</code>",
            parse_mode="HTML"
        )
        await callback.answer()
        return
        
    await callback.answer("Mengambil sumber kualitas...", show_alert=False)
    
    details = await fetch_media_detail(media_type, website_param, episode_num=episode, locale=lang)
    if not details:
        await callback.answer("Gagal mengambil daftar kualitas.", show_alert=True)
        return
        
    short_wp = get_short_param(website_param)
    buttons = []
    
    if media_type == "china":
        buttons.append([InlineKeyboardButton(text="📺 Cast AUTO Quality (Full HD)", callback_data=f"cast_trig:{media_type}:{short_wp}:{season}:{episode}:AUTO")])
    else:
        q_list = details.get("qualities", [])
        for q in q_list:
            q_title = q["title"]
            buttons.append([InlineKeyboardButton(text=f"📺 Cast {q_title}", callback_data=f"cast_trig:{media_type}:{short_wp}:{season}:{episode}:{q_title}")])
        if not buttons and details.get("default_play_link"):
            buttons.append([InlineKeyboardButton(text="📺 Cast AUTO Quality", callback_data=f"cast_trig:{media_type}:{short_wp}:{season}:{episode}:AUTO")])
            
    if not buttons:
        await callback.answer("Tidak ada kualitas streaming casting yang tersedia.", show_alert=True)
        return
        
    buttons.append([InlineKeyboardButton(text="⬅️ Kembali", callback_data=f"cast_eps:{media_type}:{short_wp}")])
    
    await callback.message.edit_caption(
        caption=f"📺 <b>PILIH KUALITAS CAST</b>\n\n🎬 <b>{details['name']} - Episode {episode}</b>\n\nSilakan pilih kualitas video untuk ditonton langsung di TV Anda:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        parse_mode="HTML"
    )

# Cast ─ Step 3: Select target TV device
@router.callback_query(F.data.startswith("cast_trig:"))
async def cast_trig_callback(callback: CallbackQuery):
    user = get_or_create_user(callback.from_user.id)
    
    parts = callback.data.split(":")
    media_type = parts[1]
    website_param = get_long_param(parts[2])
    season = int(parts[3])
    episode = int(parts[4])
    quality = parts[5]
    
    devices = get_user_devices(user.user_id)
    if not devices:
        await callback.answer("Belum ada TV terhubung.", show_alert=True)
        return
        
    short_wp = get_short_param(website_param)
    buttons = []
    active_code = tv_registry.active_casts.get(user.user_id)
    
    for dev in devices:
        status_lbl = "🟢 Online" if dev.pair_code in tv_registry.active_tvs else "🔴 Offline"
        is_active_tv = "⭐️ " if dev.pair_code == active_code else ""
        buttons.append([InlineKeyboardButton(
            text=f"{is_active_tv}{dev.device_name} ({status_lbl})", 
            callback_data=f"cast_now:{media_type}:{short_wp}:{season}:{episode}:{quality}:{dev.pair_code}"
        )])
        
    buttons.append([InlineKeyboardButton(text="⬅️ Kembali", callback_data=f"cast_ep:{media_type}:{short_wp}:{season}:{episode}")])
    
    await callback.message.edit_caption(
        caption="📺 <b>PILIH PERANGKAT TV</b>\n\nSilakan pilih TV terpasang untuk mengirimkan siaran video:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        parse_mode="HTML"
    )
    await callback.answer()

# Cast ─ Step 4: Execute Cast and render Remote Controls
@router.callback_query(F.data.startswith("cast_now:"))
async def cast_now_callback(callback: CallbackQuery):
    user = get_or_create_user(callback.from_user.id)
    lang = user.language_code
    
    parts = callback.data.split(":")
    media_type = parts[1]
    website_param = get_long_param(parts[2])
    season = int(parts[3])
    episode = int(parts[4])
    quality = parts[5]
    pair_code = parts[6]
    
    ws = tv_registry.active_tvs.get(pair_code)
    if not ws:
        await callback.answer("❌ Perangkat TV sedang offline atau terputus.", show_alert=True)
        return
        
    await callback.answer("🚀 Memulai siaran Cast ke TV...", show_alert=False)
    
    details = await fetch_media_detail(media_type, website_param, episode_num=episode, locale=lang)
    if not details:
        await callback.answer("Gagal mengambil detail streaming.", show_alert=True)
        return
        
    # Get stream URL
    stream_url = ""
    if media_type == "china":
        episodes = details.get("episodes", [])
        current_ep_slug = ""
        for ep in episodes:
            if str(ep["title"]) == str(episode):
                current_ep_slug = ep["id"]
                break
        if not current_ep_slug and len(episodes) > 0:
            current_ep_slug = episodes[0]["id"]
            
        servers = await fetch_china_episode_sources(current_ep_slug)
        for srv in servers:
            extracted = await extract_direct_m3u8(srv["iframe_url"])
            if extracted and await is_stream_url_live(extracted):
                stream_url = extracted
                break
    else:
        q_list = details.get("qualities", [])
        for q in q_list:
            if q["title"].upper() == quality.upper():
                stream_url = q["url"]
                break
        if not stream_url and q_list:
            stream_url = q_list[0]["url"]
        if not stream_url and details.get("default_play_link"):
            stream_url = details["default_play_link"]

    # Resolve lazy SNSSB streams
    if stream_url and stream_url.startswith("snssb_stream:"):
        from bot.scraper.snssb.detail_scraper import fetch_snssb_stream
        parts = stream_url.split(":")
        resolved = await fetch_snssb_stream(parts[2], parts[1], parts[3], parts[4])
        if resolved:
            stream_url = resolved
    # Resolve lazy PineDrama streams
    elif stream_url and stream_url.startswith("pinedrama_stream:"):
        from bot.scraper.pinedrama_scraper import fetch_pinedrama_stream
        parts = stream_url.split(":")
        resolved = await fetch_pinedrama_stream(parts[1], int(parts[2]), lang=user.language_code)
        if resolved:
            stream_url = resolved
    # Resolve lazy Dracinema streams
    elif stream_url and stream_url.startswith("dracinema_stream:"):
        from bot.scraper.dracinema_scraper import fetch_dracinema_stream
        parts = stream_url.split(":")
        resolved = await fetch_dracinema_stream(parts[1], int(parts[2]), lang=user.language_code)
        if resolved:
            stream_url = resolved
    # Resolve lazy Drachin VIP streams
    elif stream_url and stream_url.startswith("drachin_stream:"):
        from bot.scraper.drachin_scraper import fetch_drachin_stream
        parts = stream_url.split(":")
        resolved = await fetch_drachin_stream(parts[1], int(parts[2]), lang=user.language_code)
        if resolved:
            stream_url = resolved

    if not stream_url:
        await callback.answer("❌ Gagal mengekstrak URL streaming.", show_alert=True)
        return
        
    # Prepare subtitle
    subtitle_url = ""
    subtitles = details.get("subtitles", [])
    if subtitles:
        matched_sub = next(
            (s for s in subtitles if normalize_sub_lang(s["language"]) == normalize_sub_lang(user.subtitle_language)),
            subtitles[0]
        )
        subtitle_url = f"/proxy/sub?url={urllib.parse.quote(matched_sub['url'])}"
    elif media_type == "china":
        ep_slug = ""
        for ep in details.get("episodes", []):
            if str(ep["title"]) == str(episode):
                ep_slug = ep["id"]
                break
        if ep_slug:
            from bot.scraper.china_subtitle_extractor import fetch_china_subtitles
            subs = await fetch_china_subtitles(ep_slug)
            if subs:
                matched_sub = next(
                    (s for s in subs if normalize_sub_lang(s["language"]) == normalize_sub_lang(user.subtitle_language)),
                    subs[0]
                )
                subtitle_url = f"/proxy/sub?url={urllib.parse.quote(matched_sub['url'])}"

    # Generate watch token for session tracking
    token_payload = {
        "user_id": user.user_id,
        "movie_id": website_param,
        "season": season,
        "episode": episode,
        "type": media_type,
        "title": details["name"],
        "thumbnail": details.get("cover_vertical", ""),
        "subtitle": user.subtitle_language,
        "quality": quality
    }
    token = generate_watch_token(token_payload)
    
    play_domain = os.getenv("PLAY_DOMAIN", "https://teamdl.my.id")
    import base64
    def encode_url(url: str) -> str:
        return base64.urlsafe_b64encode(url.encode('utf-8')).decode('utf-8')
        
    encoded_stream = encode_url(stream_url)
    
    if media_type == "china":
        proxy_stream_url = f"{play_domain}/proxy/china/m3u8?url={encoded_stream}&token={token}"
    else:
        proxy_stream_url = f"{play_domain}/proxy/m3u8?url={encoded_stream}&token={token}"

    if subtitle_url and not subtitle_url.startswith("http"):
        subtitle_url = f"{play_domain}{subtitle_url}"

    # Setup subtitle appearance styling dictionary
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

    # Save active cast pairing
    tv_registry.active_casts[user.user_id] = pair_code

    # Push play action payload to TV WebSocket
    try:
        import json
        await ws.send_text(json.dumps({
            "event": "play",
            "url": proxy_stream_url,
            "title": f"{details['name']} - Episode {episode}",
            "subtitle": subtitle_url,
            "token": token,
            "sub_settings": sub_settings
        }))
    except Exception as e:
        await callback.answer("Gagal mengirim perintah cast ke TV.", show_alert=True)
        return
        
    db_movie_id = f"china:{website_param}" if media_type == "china" else (f"snssb:{website_param}" if media_type == "snssb" else website_param)
    await render_remote_controller(callback, details["name"], season, episode, db_movie_id)

async def render_remote_controller(callback: CallbackQuery, name: str, season: int, episode: int, movie_id: str):
    """
    Renders the persistent Remote Playback Controller inline keyboard interface.
    """
    user = get_or_create_user(callback.from_user.id)
    short_wp = get_short_param(movie_id)
    
    # Rows for Remote control keyboard
    # Row 1: Play, Pause, Stop
    # Row 2: Prev Ep, Next Ep
    # Row 3: Vol Down, Vol Up
    # Row 4: Subtitle Customizer (settings shortcut) & Disconnect
    buttons = [
        [
            InlineKeyboardButton(text="▶ Play", callback_data=f"ctrl:play:{short_wp}"),
            InlineKeyboardButton(text="⏸ Pause", callback_data=f"ctrl:pause:{short_wp}"),
            InlineKeyboardButton(text="⏹ Stop", callback_data=f"ctrl:stop:{short_wp}")
        ],
        [
            InlineKeyboardButton(text="⏮ Previous", callback_data=f"ctrl:prev:{short_wp}:{season}:{episode}"),
            InlineKeyboardButton(text="⏭ Next Episode", callback_data=f"ctrl:next:{short_wp}:{season}:{episode}")
        ],
        [
            InlineKeyboardButton(text="🔉 Vol -", callback_data="ctrl:voldown"),
            InlineKeyboardButton(text="🔊 Vol +", callback_data="ctrl:volup")
        ],
        [
            InlineKeyboardButton(text="🔠 Subtitle Settings", callback_data=f"ctrl_settings:sub_main:{short_wp}:{season}:{episode}"),
            InlineKeyboardButton(text="📺 Disconnect", callback_data="ctrl:disconnect")
        ]
    ]
    
    caption = (
        f"📺 <b>REMOTE PLAYBACK CONTROLLER</b>\n\n"
        f"🎬 Video: <b>{html.escape(name)}</b>\n"
        f"🗂 Season {season} \u2022 Episode {episode}\n\n"
        f"Gunakan remote di bawah ini untuk mengontrol video langsung di TV Anda."
    )
    
    await callback.message.edit_caption(
        caption=caption,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        parse_mode="HTML"
    )

@router.callback_query(F.data.startswith("ctrl:"))
async def control_callback(callback: CallbackQuery):
    """
    Handles playback adjustments sent from the Remote Playback Controller keyboard.
    """
    user = get_or_create_user(callback.from_user.id)
    pair_code = tv_registry.active_casts.get(user.user_id)
    
    if not pair_code or pair_code not in tv_registry.active_tvs:
        await callback.answer("📺 Tidak ada perangkat TV aktif terhubung.", show_alert=True)
        return
        
    ws = tv_registry.active_tvs[pair_code]
    parts = callback.data.split(":")
    cmd = parts[1]
    
    import json
    if cmd in ["play", "pause", "stop"]:
        try:
            await ws.send_text(json.dumps({
                "event": "control",
                "command": cmd
            }))
            await callback.answer(f"Sent {cmd} to TV", show_alert=False)
            if cmd == "stop":
                movie_id = get_long_param(parts[2])
                media_type = "china" if movie_id.startswith("china:") else ("snssb" if movie_id.startswith("snssb:") else ("pinedrama" if movie_id.startswith("pinedrama:") else ("moviebox" if movie_id.startswith("moviebox:") else "drama")))
                clean_movie = movie_id.replace("china:", "").replace("snssb:", "").replace("pinedrama:", "").replace("moviebox:", "")
                await render_detail_page(callback, media_type, clean_movie)
        except Exception:
            await callback.answer("Gagal mengirim perintah.", show_alert=True)
            
    elif cmd in ["volup", "voldown"]:
        try:
            await ws.send_text(json.dumps({
                "event": "control",
                "command": "volume_up" if cmd == "volup" else "volume_down"
            }))
            await callback.answer(f"Volume {'+' if cmd == 'volup' else '-'}", show_alert=False)
        except Exception:
            pass
            
    elif cmd in ["next", "prev"]:
        movie_id = get_long_param(parts[2])
        season = int(parts[3])
        episode = int(parts[4])
        
        target_ep = episode + 1 if cmd == "next" else episode - 1
        if target_ep < 1:
            await callback.answer("Ini adalah episode pertama.", show_alert=True)
            return
            
        media_type = "china" if movie_id.startswith("china:") else ("snssb" if movie_id.startswith("snssb:") else ("pinedrama" if movie_id.startswith("pinedrama:") else ("moviebox" if movie_id.startswith("moviebox:") else "drama")))
        clean_movie = movie_id.replace("china:", "").replace("snssb:", "").replace("pinedrama:", "").replace("moviebox:", "")
        
        details = await fetch_media_detail(media_type, clean_movie, episode_num=target_ep, locale=user.language_code)
        if not details:
            await callback.answer("Gagal memuat episode berikutnya.", show_alert=True)
            return
            
        quality = user.preferred_quality or "720P"
        short_wp = get_short_param(clean_movie)
        
        callback.data = f"cast_now:{media_type}:{short_wp}:{season}:{target_ep}:{quality}:{pair_code}"
        await cast_now_callback(callback)
        
    elif cmd == "disconnect":
        try:
            await ws.send_text(json.dumps({
                "event": "control",
                "command": "stop"
            }))
        except Exception:
            pass
        if user.user_id in tv_registry.active_casts:
            del tv_registry.active_casts[user.user_id]
            
        await callback.answer("Terputus dari TV.", show_alert=True)
        await start_cmd(callback.message)

# Cast ─ Subtitle Styling Remote Customizer Menu
@router.callback_query(F.data.startswith("ctrl_settings:"))
async def ctrl_settings_callback(callback: CallbackQuery):
    """
    Renders customization menus for font, size, color, background, position, outline, and shadow.
    """
    user = get_or_create_user(callback.from_user.id)
    parts = callback.data.split(":")
    menu = parts[1]
    movie_id = get_long_param(parts[2])
    season = int(parts[3])
    episode = int(parts[4])
    
    short_wp = get_short_param(movie_id)
    
    if menu == "sub_main":
        buttons = [
            [
                InlineKeyboardButton(text=f"Font: {user.sub_font or 'Arial'}", callback_data=f"ctrl_settings:font:{short_wp}:{season}:{episode}"),
                InlineKeyboardButton(text=f"Size: {user.sub_size or '24px'}", callback_data=f"ctrl_settings:size:{short_wp}:{season}:{episode}")
            ],
            [
                InlineKeyboardButton(text=f"Color: {user.sub_color or 'White'}", callback_data=f"ctrl_settings:color:{short_wp}:{season}:{episode}"),
                InlineKeyboardButton(text=f"Bg: {user.sub_bg or 'Semi Transparent'}", callback_data=f"ctrl_settings:bg:{short_wp}:{season}:{episode}")
            ],
            [
                InlineKeyboardButton(text=f"Position: {user.sub_position or 'Bottom'}", callback_data=f"ctrl_settings:pos:{short_wp}:{season}:{episode}"),
                InlineKeyboardButton(text=f"Outline: {user.sub_outline or 'OFF'}", callback_data=f"ctrl_settings:outline:{short_wp}:{season}:{episode}")
            ],
            [
                InlineKeyboardButton(text=f"Shadow: {user.sub_shadow or 'OFF'}", callback_data=f"ctrl_settings:shadow:{short_wp}:{season}:{episode}"),
                InlineKeyboardButton(text="Auto Next: " + ("ON" if user.auto_next else "OFF"), callback_data=f"ctrl_settings:autonext:{short_wp}:{season}:{episode}")
            ],
            [
                InlineKeyboardButton(text="⬅️ Back to Remote", callback_data=f"ctrl_back:{short_wp}:{season}:{episode}")
            ]
        ]
        
        await callback.message.edit_caption(
            caption="⚙ <b>KUSTOMISASI SUBTITLE & CAST</b>\n\nSesuaikan tampilan subtitle video yang sedang diputar di TV Anda secara real-time:",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
            parse_mode="HTML"
        )
        
    elif menu == "font":
        fonts = ["Arial", "Roboto", "Open Sans", "Noto Sans", "Helvetica", "Poppins"]
        row = []
        buttons = []
        for f in fonts:
            active = "✅ " if (user.sub_font or "Arial") == f else ""
            buttons.append(InlineKeyboardButton(text=f"{active}{f}", callback_data=f"ctrl_set:sub_font:{f}:{short_wp}:{season}:{episode}"))
            if len(buttons) == 2:
                row.append(buttons)
                buttons = []
        if buttons:
            row.append(buttons)
        row.append([InlineKeyboardButton(text="⬅️ Kembali", callback_data=f"ctrl_settings:sub_main:{short_wp}:{season}:{episode}")])
        await callback.message.edit_reply_markup(reply_markup=InlineKeyboardMarkup(inline_keyboard=row))
        
    elif menu == "size":
        sizes = ["16px", "20px", "24px", "28px", "32px"]
        row = []
        buttons = []
        for s in sizes:
            active = "✅ " if (user.sub_size or "24px") == s else ""
            buttons.append(InlineKeyboardButton(text=f"{active}{s}", callback_data=f"ctrl_set:sub_size:{s}:{short_wp}:{season}:{episode}"))
            if len(buttons) == 2:
                row.append(buttons)
                buttons = []
        if buttons:
            row.append(buttons)
        row.append([InlineKeyboardButton(text="⬅️ Kembali", callback_data=f"ctrl_settings:sub_main:{short_wp}:{season}:{episode}")])
        await callback.message.edit_reply_markup(reply_markup=InlineKeyboardMarkup(inline_keyboard=row))
        
    elif menu == "color":
        colors = ["White", "Yellow", "Red", "Blue", "Green"]
        row = []
        buttons = []
        for c in colors:
            active = "✅ " if (user.sub_color or "White") == c else ""
            buttons.append(InlineKeyboardButton(text=f"{active}{c}", callback_data=f"ctrl_set:sub_color:{c}:{short_wp}:{season}:{episode}"))
            if len(buttons) == 2:
                row.append(buttons)
                buttons = []
        if buttons:
            row.append(buttons)
        row.append([InlineKeyboardButton(text="⬅️ Kembali", callback_data=f"ctrl_settings:sub_main:{short_wp}:{season}:{episode}")])
        await callback.message.edit_reply_markup(reply_markup=InlineKeyboardMarkup(inline_keyboard=row))
        
    elif menu == "bg":
        bgs = ["Black", "White", "Semi Transparent", "None"]
        row = []
        buttons = []
        for b in bgs:
            active = "✅ " if (user.sub_bg or "Semi Transparent") == b else ""
            buttons.append(InlineKeyboardButton(text=f"{active}{b}", callback_data=f"ctrl_set:sub_bg:{b}:{short_wp}:{season}:{episode}"))
            if len(buttons) == 2:
                row.append(buttons)
                buttons = []
        if buttons:
            row.append(buttons)
        row.append([InlineKeyboardButton(text="⬅️ Kembali", callback_data=f"ctrl_settings:sub_main:{short_wp}:{season}:{episode}")])
        await callback.message.edit_reply_markup(reply_markup=InlineKeyboardMarkup(inline_keyboard=row))
        
    elif menu == "pos":
        positions = ["Bottom", "Top", "Center"]
        row = []
        buttons = []
        for p in positions:
            active = "✅ " if (user.sub_position or "Bottom") == p else ""
            buttons.append(InlineKeyboardButton(text=f"{active}{p}", callback_data=f"ctrl_set:sub_position:{p}:{short_wp}:{season}:{episode}"))
            if len(buttons) == 2:
                row.append(buttons)
                buttons = []
        if buttons:
            row.append(buttons)
        row.append([InlineKeyboardButton(text="⬅️ Kembali", callback_data=f"ctrl_settings:sub_main:{short_wp}:{season}:{episode}")])
        await callback.message.edit_reply_markup(reply_markup=InlineKeyboardMarkup(inline_keyboard=row))
        
    elif menu == "outline":
        outlines = ["OFF", "Small", "Medium", "Large"]
        row = []
        buttons = []
        for o in outlines:
            active = "✅ " if (user.sub_outline or "OFF") == o else ""
            buttons.append(InlineKeyboardButton(text=f"{active}{o}", callback_data=f"ctrl_set:sub_outline:{o}:{short_wp}:{season}:{episode}"))
            if len(buttons) == 2:
                row.append(buttons)
                buttons = []
        if buttons:
            row.append(buttons)
        row.append([InlineKeyboardButton(text="⬅️ Kembali", callback_data=f"ctrl_settings:sub_main:{short_wp}:{season}:{episode}")])
        await callback.message.edit_reply_markup(reply_markup=InlineKeyboardMarkup(inline_keyboard=row))
        
    elif menu == "shadow":
        shadows = ["OFF", "Small", "Medium", "Large"]
        row = []
        buttons = []
        for s in shadows:
            active = "✅ " if (user.sub_shadow or "OFF") == s else ""
            buttons.append(InlineKeyboardButton(text=f"{active}{s}", callback_data=f"ctrl_set:sub_shadow:{s}:{short_wp}:{season}:{episode}"))
            if len(buttons) == 2:
                row.append(buttons)
                buttons = []
        if buttons:
            row.append(buttons)
        row.append([InlineKeyboardButton(text="⬅️ Kembali", callback_data=f"ctrl_settings:sub_main:{short_wp}:{season}:{episode}")])
        await callback.message.edit_reply_markup(reply_markup=InlineKeyboardMarkup(inline_keyboard=row))
        
    elif menu == "autonext":
        next_val = 0 if user.auto_next else 1
        update_user_cast_settings(user.user_id, auto_next=next_val)
        await callback.answer(f"Auto Next Episode {'diaktifkan' if next_val else 'dinonaktifkan'}!", show_alert=True)
        callback.data = f"ctrl_settings:sub_main:{short_wp}:{season}:{episode}"
        await ctrl_settings_callback(callback)

@router.callback_query(F.data.startswith("ctrl_set:"))
async def ctrl_set_callback(callback: CallbackQuery):
    """
    Updates the subtitle setting in the database and triggers real-time WebSocket sync with the TV.
    """
    user = get_or_create_user(callback.from_user.id)
    parts = callback.data.split(":")
    
    key = parts[1]
    val = parts[2]
    movie_id = get_long_param(parts[3])
    season = int(parts[4])
    episode = int(parts[5])
    
    short_wp = get_short_param(movie_id)
    
    update_user_cast_settings(user.user_id, **{key: val})
    
    pair_code = tv_registry.active_casts.get(user.user_id)
    if pair_code and pair_code in tv_registry.active_tvs:
        ws = tv_registry.active_tvs[pair_code]
        try:
            import json
            db = get_db()
            try:
                db_user = db.query(User).filter(User.user_id == user.user_id).first()
                sub_settings = {
                    "font": db_user.sub_font or "Arial",
                    "size": db_user.sub_size or "24px",
                    "color": db_user.sub_color or "White",
                    "bg": db_user.sub_bg or "Semi Transparent",
                    "opacity": "50%",
                    "position": db_user.sub_position or "Bottom",
                    "outline": db_user.sub_outline or "OFF",
                    "shadow": db_user.sub_shadow or "OFF"
                }
            finally:
                db.close()
                
            await ws.send_text(json.dumps({
                "event": "control",
                "command": "sub_settings",
                "settings": sub_settings
            }))
            await callback.answer(f"TV Subtitle synced: {key}={val}", show_alert=False)
        except Exception as e:
            print(f"Error syncing subtitle settings: {e}")
            
    menu_map = {
        "sub_font": "font",
        "sub_size": "size",
        "sub_color": "color",
        "sub_bg": "bg",
        "sub_position": "pos",
        "sub_outline": "outline",
        "sub_shadow": "shadow"
    }
    menu_type = menu_map.get(key, "sub_main")
    callback.data = f"ctrl_settings:{menu_type}:{short_wp}:{season}:{episode}"
    await ctrl_settings_callback(callback)

@router.callback_query(F.data.startswith("ctrl_back:"))
async def ctrl_back_callback(callback: CallbackQuery):
    user = get_or_create_user(callback.from_user.id)
    parts = callback.data.split(":")
    movie_id = get_long_param(parts[1])
    season = int(parts[2])
    episode = int(parts[3])
    
    media_type = "china" if movie_id.startswith("china:") else ("snssb" if movie_id.startswith("snssb:") else ("pinedrama" if movie_id.startswith("pinedrama:") else ("moviebox" if movie_id.startswith("moviebox:") else "drama")))
    clean_movie = movie_id.replace("china:", "").replace("snssb:", "").replace("pinedrama:", "").replace("moviebox:", "")
    
    details = await fetch_media_detail(media_type, clean_movie, episode_num=episode, locale=user.language_code)
    name = details["name"] if details else clean_movie
    
    await render_remote_controller(callback, name, season, episode, movie_id)
    await callback.answer()
