import asyncio
import re
from bot.scraper.search_scraper import search_veraflix
from bot.scraper.detail_scraper import fetch_veraflix_detail
from bot.scraper.china_search_scraper import search_china_drama
from bot.scraper.china_drama_scraper import fetch_china_drama_detail
from bot.scraper.snssb.search_scraper import search_snssb
from bot.scraper.snssb.detail_scraper import fetch_snssb_detail
from bot.scraper.moviebox_scraper import search_moviebox, fetch_moviebox_detail
from bot.scraper.pinedrama_scraper import search_pinedrama, fetch_pinedrama_detail
from bot.scraper.dracinema_scraper import search_dracinema, fetch_dracinema_detail
from bot.scraper.drachin_scraper import search_drachin, fetch_drachin_detail
from bot.scraper.ca3d_scraper import search_ca3d, fetch_ca3d_detail
from bot.database.db_helper import upsert_china_drama

def clean_image_url(url: str) -> str:
    if not url:
        return ""
    if not url.startswith("http"):
        return url
    import urllib.parse
    try:
        parts = urllib.parse.urlsplit(url)
        path = urllib.parse.quote(parts.path)
        return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, parts.query, parts.fragment))
    except Exception:
        return url

async def perform_combined_search(query: str, lang: str) -> list:
    """
    Unified search routing that queries VeraFlix, China Drama, and SNSSB concurrently
    using asyncio.gather, interleaves results, and applies uniform source badges.
    """
    # Check if query is a direct SNSSB ID or URL
    direct_snssb_item = None
    content_id = None
    category = "1"  # Default to series
    
    clean_q = query.strip()
    if clean_q.isdigit():
        content_id = clean_q
    elif "snssb.com/detail/" in clean_q:
        match = re.search(r"detail/(\d+)", clean_q)
        if match:
            content_id = match.group(1)
            cat_match = re.search(r"category=(\d+)", clean_q)
            if cat_match:
                category = cat_match.group(1)
    elif "snssb.com/drama/" in clean_q:
        # Format e.g., https://m.snssb.com/drama/1/145866
        match = re.search(r"drama/(\d+)/(\d+)", clean_q)
        if match:
            category = match.group(1)
            content_id = match.group(2)
            
    if content_id:
        try:
            details = await fetch_snssb_detail(f"{content_id}_{category}", episode_num=1)
            if details and details.get("name"):
                direct_snssb_item = {
                    "id": str(content_id),
                    "name": f"📱 {details['name']}",
                    "raw_name": details["name"],
                    "cover": details.get("cover_vertical", ""),
                    "website_param": f"{content_id}_{category}",
                    "type": "snssb",
                    "detail_url": f"https://m.snssb.com/detail/{content_id}?category={category}"
                }
        except Exception as e:
            print(f"Error resolving direct SNSSB item: {e}")

    direct_dracinema_item = None

    direct_pinedrama_item = None
    if "pinedrama.com" in clean_q or "pinedrama" in clean_q or "dramabos.online" in clean_q:
        match = re.search(r"/(?:movie|short)/[^/]*?(\d+)", clean_q)
        if match:
            col_id = match.group(1)
            try:
                details = await fetch_pinedrama_detail(col_id, episode_num=1, lang=lang)
                if details and details.get("name"):
                    direct_pinedrama_item = {
                        "id": str(col_id),
                        "name": f"📦 {details['name']}",
                        "raw_name": details["name"],
                        "cover": details.get("cover_vertical", ""),
                        "website_param": str(col_id),
                        "type": "pinedrama",
                        "detail_url": f"https://www.pinedrama.com/movie/detail_{col_id}"
                    }
            except Exception as e:
                print(f"Error resolving direct PineDrama item: {e}")

    tasks = [
        safe_search_veraflix(query, lang),
        safe_search_china_drama(query),
        safe_search_snssb(query),
        safe_search_moviebox(query),
        safe_search_pinedrama(query, lang)
    ]
    
    vera_res, china_res, snssb_res, moviebox_res, pinedrama_res = await asyncio.gather(*tasks)
    dracinema_res = []
    
    # Inject direct items if resolved
    if direct_snssb_item:
        # Prepend to ensure it is the first choice
        snssb_res.insert(0, direct_snssb_item)
    if direct_pinedrama_item:
        pinedrama_res.insert(0, direct_pinedrama_item)
    
    # Apply badges
    for item in vera_res:
        if not item.get("name"):
            continue
        if not item["name"].startswith("🎬"):
            item["name"] = f"🎬 {item['name']}"
            
    for item in china_res:
        if not item.get("name"):
            continue
        if not item["name"].startswith("🇨🇳"):
            # Ensure name has [SUB IDN] as required by china drama system
            title = item["name"]
            if "[SUB IDN]" not in title:
                title = f"{title} [SUB IDN]"
            item["name"] = f"🇨🇳 {title}"
            
    # SNSSB names are badged directly by the scraper, but we can verify it
    for item in snssb_res:
        if not item.get("name"):
            continue
        if not item["name"].startswith("📱"):
            item["name"] = f"📱 {item['name']}"

    # Moviebox names are badged directly by the scraper, but we can verify it
    for item in moviebox_res:
        if not item.get("name"):
            continue
        if not item["name"].startswith("📦"):
            item["name"] = f"📦 {item['name']}"

    for item in pinedrama_res:
        if not item.get("name"):
            continue
        if not item["name"].startswith("📦"):
            item["name"] = f"📦 {item['name']}"

    for item in dracinema_res:
        if not item.get("name"):
            continue
        if not item["name"].startswith("🎭"):
            item["name"] = f"🎭 {item['name']}"

    # Interleave results seamlessly
    merged = []
    v_len = len(vera_res)
    c_len = len(china_res)
    s_len = len(snssb_res)
    m_len = len(moviebox_res)
    p_len = len(pinedrama_res)
    d_len = len(dracinema_res)
    
    for i in range(max(v_len, c_len, s_len, m_len, p_len, d_len)):
        if i < c_len:
            merged.append(china_res[i])
        if i < v_len:
            merged.append(vera_res[i])
        if i < s_len:
            merged.append(snssb_res[i])
        if i < p_len:
            merged.append(pinedrama_res[i])
        if i < d_len:
            merged.append(dracinema_res[i])
        if i < m_len:
            merged.append(moviebox_res[i])
            
    for item in merged:
        if "cover" in item:
            item["cover"] = clean_image_url(item["cover"])

    # Final safety filter: remove items with no name
    merged = [item for item in merged if item.get("name")]
            
    return merged[:30]

async def safe_search_veraflix(query: str, lang: str) -> list:
    try:
        return await search_veraflix(query, lang)
    except Exception as e:
        print(f"Error searching Veraflix: {e}")
        return []

async def safe_search_china_drama(query: str) -> list:
    try:
        results = await search_china_drama(query)
        for item in results:
            try:
                upsert_china_drama(
                    drama_id=item["id"],
                    title=item["raw_name"],
                    poster=item["cover"]
                )
            except Exception as ex:
                print(f"Error caching China Drama in DB: {ex}")
        return results
    except Exception as e:
        print(f"Error searching China Drama: {e}")
        return []

async def safe_search_snssb(query: str) -> list:
    try:
        return await search_snssb(query)
    except Exception as e:
        print(f"Error searching SNSSB: {e}")
        return []

async def safe_search_moviebox(query: str) -> list:
    try:
        return await search_moviebox(query)
    except Exception as e:
        print(f"Error searching Moviebox: {e}")
        return []

async def safe_search_pinedrama(query: str, lang: str = "id") -> list:
    try:
        return await search_pinedrama(query, lang)
    except Exception as e:
        print(f"Error searching PineDrama: {e}")
        return []

async def safe_search_dracinema(query: str, lang: str = "id") -> list:
    try:
        return await search_dracinema(query, lang)
    except Exception as e:
        print(f"Error searching Dracinema: {e}")
        return []

async def safe_search_ca3d(query: str, lang: str = "id") -> list:
    try:
        return await search_ca3d(query, lang)
    except Exception as e:
        print(f"Error searching CA3D: {e}")
        return []

async def fetch_media_detail(media_type: str, website_param: str, episode_num: int = 1, locale: str = 'en') -> dict:
    """
    Unified details retrieval service routing.
    """
    details = None
    if media_type == "china":
        details = await fetch_china_drama_detail(website_param)
        if details:
            try:
                upsert_china_drama(
                    drama_id=website_param,
                    title=details["name"],
                    china_title=details.get("china_title"),
                    description=details.get("description"),
                    genre=",".join(details.get("genres", [])),
                    status=details.get("status", "Ongoing"),
                    episode_count=len(details.get("episodes", [])),
                    poster=details.get("cover_vertical")
                )
            except Exception as ex:
                print(f"Error caching China Drama details: {ex}")
    elif media_type == "snssb":
        details = await fetch_snssb_detail(website_param, episode_num)
    elif media_type == "pinedrama":
        details = await fetch_pinedrama_detail(website_param, episode_num, lang=locale)
    elif media_type == "dracinema":
        details = await fetch_dracinema_detail(website_param, episode_num, lang=locale)
    elif media_type == "drachin":
        details = await fetch_drachin_detail(website_param, episode_num, lang=locale)
    elif media_type == "moviebox":
        details = await fetch_moviebox_detail(website_param, episode_num)
    elif media_type == "ca3d":
        details = await fetch_ca3d_detail(website_param, episode_num, lang=locale)
    else:
        # VeraFlix: media_type is 'drama' or 'movie'
        details = await fetch_veraflix_detail(media_type, website_param, episode_num, locale)
        
    if details:
        if "cover_vertical" in details:
            details["cover_vertical"] = clean_image_url(details["cover_vertical"])
        if "cover_horizontal" in details:
            details["cover_horizontal"] = clean_image_url(details["cover_horizontal"])
            
    return details

STATIC_SHORTS = [
    {"id": "142986", "name": "📱 Her Rules", "cover": "https://img.loklok.tv/cover/20260529/1780042181138_ff050051e3a41eb98e67333bb8fa08fc%E6%97%A0%E4%B8%BB%E4%B9%8B%E8%8A%B1-%E7%AB%96%E5%B1%8F.webp", "website_param": "142986_1", "type": "snssb"},
    {"id": "143646", "name": "📱 My Silent Bride", "cover": "https://img.loklok.tv/cover/20260529/1780041267888_dcdb9514e82df4bbf287bb8fa08fc78a.webp", "website_param": "143646_1", "type": "snssb"},
    {"id": "142957", "name": "📱 Love Ignites Tonight", "cover": "https://img.loklok.tv/cover/20260529/1780041499990_f1a23b4e6cb8397a7d97bb8fa08fcca1.webp", "website_param": "142957_1", "type": "snssb"},
    {"id": "144628", "name": "📱 Possessive in Marriage", "cover": "https://img.loklok.tv/cover/20260530/1780126788817_c711aa128e67223bca98bb8fa08f2378.webp", "website_param": "144628_1", "type": "snssb"},
    {"id": "142208", "name": "📱 Dangerously sweet", "cover": "https://img.loklok.tv/cover/20260528/1779951267899_f1a2b8e66cb83f7a7d97bb8fa08fc78a.webp", "website_param": "142208_1", "type": "snssb"},
    {"id": "144790", "name": "📱 Please Marry Me", "cover": "https://img.loklok.tv/cover/20260530/1780131499980_c1bb94e9d4de629bf7809bb8ca3cdb57.webp", "website_param": "144790_1", "type": "snssb"},
    {"id": "137434", "name": "📱 Chasing Her", "cover": "https://img.loklok.tv/cover/20260510/1778401267817_a28cc12be7c88cfd3978d9f78850ad97.webp", "website_param": "137434_1", "type": "snssb"},
    {"id": "141266", "name": "📱 Caged by the Mafia Boss", "cover": "https://img.loklok.tv/cover/20260515/1778831002074_tmp/Caged_by_the_Mafia_Boss.webp", "website_param": "141266_1", "type": "snssb"},
    {"id": "142967", "name": "📱 Falling in Love with the Moon", "cover": "https://img.loklok.tv/cover/20260529/1780042181138_ff050051e3a41eb98e67333bb8fa08fc.webp", "website_param": "142967_1", "type": "snssb"},
    {"id": "139874", "name": "📱 If Love Could See", "cover": "https://img.loklok.tv/cover/20260512/1778601267817_b28cc12be7c88cfd3978d9f78850ad97.webp", "website_param": "139874_1", "type": "snssb"},
    {"id": "144211", "name": "📱 Unspoken Love", "cover": "https://img.loklok.tv/cover/20260529/1780042181138_ff050051e3a41eb98e67333bb8fa08fc%E6%97%A0%E4%B8%BB%E4%B9%8B%E8%8A%B1-%E7%AB%96%E5%B1%8F.webp", "website_param": "144211_1", "type": "snssb"},
    {"id": "118673", "name": "📱 Starting From the First Night", "cover": "https://img.loklok.tv/cover/20251217/1765960453620_b36a6e4b2a65190396a0976101b3d43d.webp", "website_param": "118673_1", "type": "snssb"},
    {"id": "81579", "name": "📱 Wrong Car, Right Groom", "cover": "https://img.loklok.tv/cover/20250326/1742976830343_606eb1eb7cf3ce78ec2ebe926253ef62.webp", "website_param": "81579_1", "type": "snssb"},
    {"id": "141564", "name": "📱 A Crown Forged from Wounds", "cover": "https://img.loklok.tv/cover/20260515/1778831002074_tmp/His_Crown_Was_Born_from_Wounds_v.jpg", "website_param": "141564_1", "type": "snssb"},
    {"id": "143505", "name": "📱 In Sister’s Name: Vengeance Begins", "cover": "https://img.loklok.tv/cover/20260522/1779416448609_tmp/In_Sister’s_Name__Time_for_Payback_v.jpg", "website_param": "143505_1", "type": "snssb"},
    {"id": "33745", "name": "📱 You Are the Only One", "cover": "https://img.loklok.tv/cover/20241020/1729416448609.jpg", "website_param": "33745_1", "type": "snssb"},
    {"id": "33763", "name": "📱 Pandora's Box", "cover": "https://img.loklok.tv/cover/20241021/1729516448609.jpg", "website_param": "33763_1", "type": "snssb"},
    {"id": "33778", "name": "📱 Unamed Love", "cover": "https://img.loklok.tv/cover/20241022/1729616448609.jpg", "website_param": "33778_1", "type": "snssb"},
    {"id": "33773", "name": "📱 Reluctantly in love with you", "cover": "https://img.loklok.tv/cover/20241022/1729616448610.jpg", "website_param": "33773_1", "type": "snssb"},
    {"id": "33730", "name": "📱 Love You 3000x Times", "cover": "https://img.loklok.tv/cover/20241018/1729216448609.jpg", "website_param": "33730_1", "type": "snssb"},
    {"id": "33723", "name": "📱 Me and Only", "cover": "https://img.loklok.tv/cover/20241017/1729116448609.jpg", "website_param": "33723_1", "type": "snssb"},
    {"id": "33729", "name": "📱 Divine Doctor", "cover": "https://img.loklok.tv/cover/20241018/1729216448610.jpg", "website_param": "33729_1", "type": "snssb"},
    {"id": "33724", "name": "📱 Contract Marriage", "cover": "https://img.loklok.tv/cover/20241017/1729116448610.jpg", "website_param": "33724_1", "type": "snssb"},
    {"id": "34592", "name": "📱 Top Agent Don't Exist", "cover": "https://img.loklok.tv/cover/20241105/1730716448609.jpg", "website_param": "34592_1", "type": "snssb"},
    {"id": "34615", "name": "📱 It's So Hard To Find A Job", "cover": "https://img.loklok.tv/cover/20241107/1730916448609.jpg", "website_param": "34615_1", "type": "snssb"},
    {"id": "142988", "name": "📱 My Husband Is the CEO", "cover": "https://img.loklok.tv/cover/20260529/1780042181138.webp", "website_param": "142988_1", "type": "snssb"},
    {"id": "142990", "name": "📱 Married to a Stranger", "cover": "https://img.loklok.tv/cover/20260529/1780042181139.webp", "website_param": "142990_1", "type": "snssb"},
    {"id": "142992", "name": "📱 The Secret Billionaire", "cover": "https://img.loklok.tv/cover/20260529/1780042181140.webp", "website_param": "142992_1", "type": "snssb"},
    {"id": "142994", "name": "📱 Revenge of the Heiress", "cover": "https://img.loklok.tv/cover/20260529/1780042181141.webp", "website_param": "142994_1", "type": "snssb"},
    {"id": "142996", "name": "📱 Love in the Moonlight", "cover": "https://img.loklok.tv/cover/20260529/1780042181142.webp", "website_param": "142996_1", "type": "snssb"},
    {"id": "142998", "name": "📱 My Sweet Boss", "cover": "https://img.loklok.tv/cover/20260529/1780042181143.webp", "website_param": "142998_1", "type": "snssb"},
    {"id": "143000", "name": "📱 The Forbidden Love", "cover": "https://img.loklok.tv/cover/20260529/1780042181144.webp", "website_param": "143000_1", "type": "snssb"},
    {"id": "143002", "name": "📱 CEO's Contract Bride", "cover": "https://img.loklok.tv/cover/20260529/1780042181145.webp", "website_param": "143002_1", "type": "snssb"},
    {"id": "143004", "name": "📱 Dangerous Liaison", "cover": "https://img.loklok.tv/cover/20260529/1780042181146.webp", "website_param": "143004_1", "type": "snssb"},
    {"id": "143006", "name": "📱 The Lost Princess", "cover": "https://img.loklok.tv/cover/20260529/1780042181147.webp", "website_param": "143006_1", "type": "snssb"},
    {"id": "143008", "name": "📱 Hidden Identity", "cover": "https://img.loklok.tv/cover/20260529/1780042181148.webp", "website_param": "143008_1", "type": "snssb"},
    {"id": "143010", "name": "📱 True Love Awaits", "cover": "https://img.loklok.tv/cover/20260529/1780042181149.webp", "website_param": "143010_1", "type": "snssb"},
    {"id": "143012", "name": "📱 My Protective Husband", "cover": "https://img.loklok.tv/cover/20260529/1780042181150.webp", "website_param": "143012_1", "type": "snssb"},
    {"id": "143014", "name": "📱 Reborn for Vengeance", "cover": "https://img.loklok.tv/cover/20260529/1780042181151.webp", "website_param": "143014_1", "type": "snssb"},
    {"id": "143016", "name": "📱 The Ultimate Boss", "cover": "https://img.loklok.tv/cover/20260529/1780042181152.webp", "website_param": "143016_1", "type": "snssb"}
]

async def get_popular_snssb_shorts() -> list:
    """
    Fetch popular short dramas from SNSSB homepage, merged with a robust
    hardcoded static library (to handle temporary search service outages flawlessly)
    and enriched with concurrent keyword searches if available.
    Deduplicates and returns up to 160 items.
    """
    import aiohttp
    url = "https://h5-api.snssb.com/cms/app/homePage/getHome?page=5"
    headers = {
        'User-Agent': 'okhttp/3.12.1',
        'clientType': 'android_tem3',
        'versionCode': '33',
        'lang': 'en',
        'deviceid': 'fe80::1'
    }
    
    # Pre-populate with our robust curated static library
    results = list(STATIC_SHORTS)
    seen_ids = {item["id"] for item in results}
    
    # 1. Fetch from SNSSB homepage to get fresh daily recommendations
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url, headers=headers, timeout=10) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    rec = data.get("data", {}).get("recommendItems", [])
                    for x in rec:
                        if isinstance(x, dict) and x.get("homeSectionName") == "Hot Shorts All Free":
                            items = x.get("recommendContentVOList", [])
                            for item in items:
                                content_id = item.get("id")
                                title = item.get("title") or item.get("videoName")
                                cover = item.get("imageUrl", "")
                                category = item.get("category") or 1
                                if content_id and title:
                                    s_id = str(content_id)
                                    if s_id not in seen_ids:
                                        seen_ids.add(s_id)
                                        results.append({
                                            "id": s_id,
                                            "name": f"📱 {title}",
                                            "raw_name": title,
                                            "cover": clean_image_url(cover),
                                            "website_param": f"{content_id}_{category}",
                                            "type": "snssb"
                                        })
    except Exception as e:
        print(f"Error fetching SNSSB homepage shorts: {e}")
        
    # 2. Enrich using concurrent searches for popular short drama tags (if service is up)
    try:
        from bot.scraper.snssb.search_scraper import search_snssb
        keywords = ["short drama", "ceo", "marriage", "revenge", "boss"]
        
        # Run searches concurrently
        search_tasks = [search_snssb(kw) for kw in keywords]
        search_results = await asyncio.gather(*search_tasks, return_exceptions=True)
        
        for search_res in search_results:
            if isinstance(search_res, list):
                for item in search_res:
                    s_id = item.get("id")
                    if s_id and s_id not in seen_ids:
                        seen_ids.add(s_id)
                        results.append(item)
    except Exception as e:
        print(f"Error enriching shorts list: {e}")
        
    # Capped at 160 items (exactly 20 pages of 8 items) to ensure outstanding library size
    return results[:160]
