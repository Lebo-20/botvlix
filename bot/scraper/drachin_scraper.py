import aiohttp
import urllib.parse
import os
import json
import asyncio
import re

BASE_URL = "https://drachin.vip"
HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/115.0.0.0 Safari/537.36',
    'Accept': 'application/json',
}

SCRAPER_DIR = os.path.dirname(os.path.abspath(__file__))

DRACHIN_AGGREGATE_PLATFORMS = [
    "pinedrama",
    "dramabox",
    "goodshort",
    "shortmax",
    "dramawave",
    "flextv",
    "flickshort",
    "netshort",
    "vigloo",
    "bilitv",
    "idrama",
    "cubetv",
    "shotshort",
    "dramabite",
    "dramarush",
    "dramapops",
    "happyshort",
    "hishort",
    "sodareels",
    "radreels",
    "snackshort",
    "shorten",
    "shortsky",
    "shortbox",
]

async def call_drachin_proxy(platform: str, endpoint: str, params: dict = None) -> dict:
    url = f"{BASE_URL}/system2/api/platform-proxy"
    actual_params = {
        "platform": platform,
        "endpoint": endpoint
    }
    if params:
        actual_params.update(params)
    
    # Clean None values
    actual_params = {k: v for k, v in actual_params.items() if v is not None}
    
    print(f"[DRACHIN PROXY] Calling: {platform} / {endpoint} with {actual_params}")
    for attempt in range(2):
        try:
            async with aiohttp.ClientSession(headers=HEADERS) as session:
                async with session.get(url, params=actual_params, timeout=12, ssl=False) as resp:
                    if resp.status == 200:
                        return await resp.json()
                    else:
                        print(f"[DRACHIN PROXY] Response status: {resp.status} for {platform}/{endpoint}")
        except Exception as e:
            print(f"[DRACHIN PROXY] Attempt {attempt+1} error: {e}")
            if attempt < 1:
                await asyncio.sleep(0.5)
    return {}

def _extract_drachin_records(res: dict) -> tuple[list, bool]:
    records = []
    has_more = False

    if res and isinstance(res, dict):
        data = res.get("data")
        if isinstance(data, dict):
            records = data.get("records") or data.get("collections") or data.get("list") or data.get("items") or data.get("contentInfos") or []
            p_info = data.get("page_info") or res.get("page_info")
            if isinstance(p_info, dict):
                has_more = p_info.get("has_more") or p_info.get("hasMore") or False
            else:
                has_more = data.get("has_more") or data.get("hasMore") or res.get("isMore") or False
        else:
            records = res.get("records") or res.get("collections") or res.get("list") or res.get("items") or res.get("contentInfos") or []
            p_info = res.get("page_info")
            if isinstance(p_info, dict):
                has_more = p_info.get("has_more") or p_info.get("hasMore") or False
            else:
                has_more = res.get("has_more") or res.get("hasMore") or res.get("isMore") or False

    return records or [], bool(has_more)

def _normalize_drachin_records(records: list, platform: str) -> list:
    collections = []
    for rec in records:
        c_id = rec.get("id") or rec.get("bookId") or rec.get("dramaId") or rec.get("collection_id")
        title = rec.get("title") or rec.get("name") or rec.get("bookName") or rec.get("shortPlayName")
        if not c_id or not title:
            continue
        if str(title).strip().lower() in ("all", "semua", "trending"):
            continue

        cover = rec.get("cover") or rec.get("thumbnail") or rec.get("poster")
        if cover and cover.startswith("//"):
            cover = "https:" + cover

        cats = rec.get("categories") or "Short Drama"
        if isinstance(cats, list):
            cats = ", ".join(cats)

        collections.append({
            "collection_id": f"{platform}~{c_id}",
            "title": title,
            "cover": cover,
            "categories": cats,
            "score": "N/A",
            "platform": platform,
            "total_episodes": rec.get("total_episodes") or rec.get("totalEpisodes") or rec.get("chapterCount") or 0
        })
    return collections

async def _fetch_drachin_platform_home(platform: str, scene: int, page: int, count: int, lang: str) -> dict:
    res = await call_drachin_proxy(
        platform=platform,
        endpoint="home",
        params={
            "scene": str(scene),
            "page_num": str(page),
            "count": str(count),
            "lang": lang
        }
    )

    records, has_more = _extract_drachin_records(res)
    collections = _normalize_drachin_records(records, platform)

    if not collections and platform == "pinedrama":
        try:
            from bot.scraper.pinedrama_scraper import get_pinedrama_home
            fallback_res = await get_pinedrama_home(scene=scene, page=page, count=count, lang=lang)
            for col in fallback_res.get("collections", []) if fallback_res else []:
                c_id = col.get("collection_id") or col.get("id")
                title = col.get("title") or col.get("name")
                if not c_id or not title:
                    continue
                cover = col.get("cover")
                if cover and cover.startswith("//"):
                    cover = "https:" + cover
                collections.append({
                    "collection_id": f"pinedrama~{c_id}",
                    "title": title,
                    "cover": cover,
                    "categories": col.get("categories") or "Short Drama",
                    "score": "N/A",
                    "platform": "pinedrama",
                    "total_episodes": col.get("total_episodes") or col.get("totalEpisodes") or 0
                })
            has_more = bool(fallback_res.get("has_more") or fallback_res.get("hasMore")) if fallback_res else has_more
        except Exception as e:
            print(f"[DRACHIN] PineDrama aggregate fallback error: {e}")

    return {"collections": collections, "has_more": has_more}

def _dedupe_collections(collections: list) -> list:
    seen = set()
    unique = []
    for item in collections:
        title_key = re.sub(r"[^a-z0-9]+", "", str(item.get("title") or "").lower())
        id_key = str(item.get("collection_id") or "")
        key = title_key or id_key
        if not key or key in seen:
            continue
        seen.add(key)
        unique.append(item)
    return unique

async def get_drachin_all_platforms_home(page: int = 1, count: int = 24, lang: str = "id", scene: int = 1) -> dict:
    """
    Build a large mixed catalog from many Drachin VIP platforms.
    Each UI page rotates platform priority so 20+ pages expose different cards.
    """
    page = max(1, int(page))
    count = max(1, int(count))
    per_platform_count = 36
    platform_count = len(DRACHIN_AGGREGATE_PLATFORMS)
    source_page = ((page - 1) // per_platform_count) + 1
    start_idx = ((page - 1) * 5) % len(DRACHIN_AGGREGATE_PLATFORMS)
    platforms = [
        DRACHIN_AGGREGATE_PLATFORMS[(start_idx + i) % len(DRACHIN_AGGREGATE_PLATFORMS)]
        for i in range(platform_count)
    ]

    tasks = [
        _fetch_drachin_platform_home(p, scene=scene, page=source_page, count=per_platform_count, lang=lang)
        for p in platforms
    ]
    results = await asyncio.gather(*tasks, return_exceptions=True)

    platform_lists = []
    upstream_has_more = False
    for platform, result in zip(platforms, results):
        if isinstance(result, Exception):
            print(f"[DRACHIN] Aggregate platform {platform} failed: {result}")
            continue
        upstream_has_more = upstream_has_more or bool(result.get("has_more"))
        items = result.get("collections") or []
        if items:
            rotate_by = (page - 1) % len(items)
            items = items[rotate_by:] + items[:rotate_by]
            platform_lists.append(items)

    mixed = []
    max_len = max((len(items) for items in platform_lists), default=0)
    for idx in range(max_len):
        for items in platform_lists:
            if idx < len(items):
                mixed.append(items[idx])

    mixed = _dedupe_collections(mixed)

    return {
        "collections": mixed[:count],
        "count": min(len(mixed), count),
        "has_more": page < 30 or upstream_has_more,
        "lang": lang,
        "next_page": page + 1,
        "page": page,
        "total_available": count * 30,
        "platforms_used": platforms
    }

async def search_drachin(query: str, lang: str = "id", platform: str = "pinedrama") -> list:
    """
    Search short dramas on Drachin VIP via proxy.
    """
    if platform in ("all_drachin", "all", ""):
        platform = "pinedrama"

    try:
        from bot.database.db_helper import increment_param_stat, add_platform_log
        increment_param_stat("stat_drachin_searches")
        add_platform_log(platform="drachin", action="search", detail=query)
    except Exception:
        pass

    print(f"[DRACHIN] Searching for: {query} on platform: {platform}")
    
    res = await call_drachin_proxy(
        platform=platform,
        endpoint="search",
        params={
            "q": query,
            "lang": lang
        }
    )
    
    records = []
    if res and res.get("success") and res.get("data"):
        data = res["data"]
        records = data.get("records") or data.get("results") or []
    elif res and isinstance(res, dict):
        records = res.get("records") or res.get("results") or []
        
    if not records and platform == "pinedrama":
        try:
            from bot.scraper.pinedrama_scraper import search_pinedrama
            fallback_res = await search_pinedrama(query, lang)
            if fallback_res:
                # Update prefix in fallback
                for item in fallback_res:
                    item["id"] = f"pinedrama~{item['id']}"
                    item["website_param"] = f"pinedrama~{item['website_param']}"
                    item["name"] = item["name"].replace("📦", "👑")
                return fallback_res
        except Exception as e:
            print(f"[DRACHIN] Search fallback error: {e}")
            
    results = []
    for rec in records:
        c_id = rec.get("id") or rec.get("bookId") or rec.get("dramaId") or rec.get("collection_id")
        title = rec.get("title") or rec.get("name") or rec.get("bookName") or rec.get("shortPlayName")
        cover = rec.get("cover") or rec.get("thumbnail") or rec.get("poster")
        if cover and cover.startswith("//"):
            cover = "https:" + cover
            
        results.append({
            "id": f"{platform}~{c_id}",
            "name": f"👑 {title}",
            "raw_name": title,
            "cover": cover,
            "website_param": f"{platform}~{c_id}",
            "type": "drachin"
        })
    return results

async def fetch_drachin_detail(collection_id: str, episode_num: int = 1, lang: str = "id") -> dict:
    """
    Fetch details for a Drachin VIP drama item.
    """
    try:
        from bot.database.db_helper import increment_param_stat
        increment_param_stat("stat_drachin_views")
    except Exception:
        pass

    if "~" in collection_id:
        platform, real_id = collection_id.split("~", 1)
    else:
        platform = "pinedrama"
        real_id = collection_id

    print(f"[DRACHIN] Fetching detail for: {real_id} on platform: {platform}")
    
    res = await call_drachin_proxy(
        platform=platform,
        endpoint="detail",
        params={
            "id": real_id,
            "lang": lang
        }
    )
    
    data = None
    if res and res.get("success") and res.get("data"):
        data = res["data"]
    elif res and isinstance(res, dict) and ("title" in res or "name" in res):
        data = res

    # If detail fails and platform is pinedrama, fallback
    if not data and platform == "pinedrama":
        try:
            from bot.scraper.pinedrama_scraper import fetch_pinedrama_detail
            fallback_res = await fetch_pinedrama_detail(real_id, episode_num, lang)
            if fallback_res:
                fallback_res["id"] = f"pinedrama~{fallback_res['id']}"
                fallback_res["default_play_link"] = f"drachin_stream:pinedrama~{real_id}:{episode_num}"
                if fallback_res.get("seasons"):
                    fallback_res["seasons"][0]["website_param"] = f"pinedrama~{real_id}"
                if fallback_res.get("qualities"):
                    for q in fallback_res["qualities"]:
                        q["url"] = f"drachin_stream:pinedrama~{real_id}:{episode_num}"
                return fallback_res
        except Exception as e:
            print(f"[DRACHIN] Detail fallback error: {e}")

    if not data:
        return {}

    title = data.get("title") or data.get("name") or data.get("bookName") or "Unknown Title"
    description = data.get("description") or data.get("synopsis") or "Drachin VIP - Drama pendek berkualitas"
    cover = data.get("cover") or data.get("thumbnail") or data.get("poster") or ""
    if cover and cover.startswith("//"):
        cover = "https:" + cover
        
    total_episodes = data.get("totalEpisodes") or data.get("total_episodes") or data.get("chapterCount") or 0
    
    # Process episodes
    episodes = []
    raw_episodes = data.get("episodes") or data.get("chapters") or []
    if raw_episodes:
        for ep in raw_episodes:
            ep_num = ep.get("episode") or ep.get("chapterIndex") or ep.get("num") or ep.get("episode_number") or ep.get("ep")
            if ep_num is not None:
                episodes.append({
                    "id": str(ep_num),
                    "title": str(ep_num),
                    "file_size": 0
                })
    
    # If parsed episodes list is 1 or empty but total_episodes is greater than 1, generate it
    if len(episodes) <= 1 and total_episodes and int(total_episodes) > 1:
        episodes = []
        for i in range(1, int(total_episodes) + 1):
            episodes.append({
                "id": str(i),
                "title": str(i),
                "file_size": 0
            })
            
    episodes.sort(key=lambda x: int(x["title"]) if x["title"].isdigit() else 0)
    
    genres = ["Short Drama"]
    cats = data.get("categories") or data.get("genres") or ""
    if isinstance(cats, list):
        genres = cats
    elif isinstance(cats, str) and cats:
        genres = [g.strip() for g in cats.split(",")]
        
    qualities = [{
        "code": "AUTO",
        "title": "Auto",
        "url": f"drachin_stream:{platform}~{real_id}:{episode_num}",
        "is_active": True
    }]
    
    try:
        from bot.database.db_helper import add_platform_log
        add_platform_log(platform="drachin", action="detail", detail=title)
    except Exception:
        pass

    return {
        "id": f"{platform}~{real_id}",
        "name": title,
        "score": "N/A",
        "genres": genres,
        "cover_vertical": cover,
        "cover_horizontal": cover,
        "description": description,
        "category": 1,
        "status": "Completed",
        "seasons": [{"id": 1, "title": "Season 1", "is_active": True, "website_param": f"{platform}~{real_id}"}],
        "episodes": episodes,
        "subtitles": [],
        "qualities": qualities,
        "audios": [],
        "default_play_link": f"drachin_stream:{platform}~{real_id}:{episode_num}"
    }

async def fetch_drachin_stream(collection_id: str, episode_num: int, lang: str = "id") -> str:
    """
    Fetch the direct streaming URL from drachin play page/proxy.
    """
    try:
        from bot.database.db_helper import increment_param_stat, add_platform_log
        increment_param_stat("stat_drachin_episodes")
        add_platform_log(platform="drachin", action="play", detail=f"{collection_id} Ep {episode_num}")
    except Exception:
        pass

    if "~" in collection_id:
        platform, real_id = collection_id.split("~", 1)
    else:
        platform = "pinedrama"
        real_id = collection_id

    print(f"[DRACHIN] Fetching stream for: {real_id} episode {episode_num} on platform: {platform}")
    
    # Try different endpoints in order: play, episode, stream
    endpoints = ["play", "episode", "stream"]
    
    # Shortswave has a specific stream endpoint structure
    if platform == "shortswave":
        endpoints = [f"stream/{real_id}/{episode_num}/v.m3u8"] + endpoints
        
    for ep_name in endpoints:
        res = await call_drachin_proxy(
            platform=platform,
            endpoint=ep_name,
            params={
                "id": real_id,
                "episode": str(episode_num),
                "ep": str(episode_num),
                "chapterId": f"{real_id}_ep_{episode_num}",
                "lang": lang
            }
        )
        
        data = None
        if res and res.get("success") and res.get("data"):
            data = res["data"]
        elif res and isinstance(res, dict):
            data = res
            
        if data:
            # Look for stream URLs in the data payload
            stream_url = (
                data.get("streamUrl") or 
                data.get("playUrl") or 
                data.get("videoUrl") or 
                data.get("url") or 
                data.get("video_url") or 
                data.get("hls_url")
            )
            if not stream_url and "data" in data and isinstance(data["data"], dict):
                sub_data = data["data"]
                stream_url = sub_data.get("streamUrl") or sub_data.get("playUrl") or sub_data.get("url")
                
            if stream_url:
                print(f"[DRACHIN] Found stream URL using endpoint={ep_name}: {stream_url[:80]}")
                return stream_url
                
    # Fallback to direct pinedrama call if live proxy resolves to nothing
    if platform == "pinedrama":
        try:
            from bot.scraper.pinedrama_scraper import fetch_pinedrama_stream
            fallback_url = await fetch_pinedrama_stream(real_id, episode_num, lang)
            if fallback_url:
                print(f"[DRACHIN] Found fallback PineDrama stream URL: {fallback_url[:80]}")
                return fallback_url
        except Exception as e:
            print(f"[DRACHIN] Direct stream fallback error: {e}")
            
    return ""

async def get_drachin_home(page: int = 1, count: int = 15, lang: str = "id", scene: int = 1, platform: str = "pinedrama") -> dict:
    """
    Fetch home page dramas from Drachin VIP via proxy.
    """
    if platform in ("all_drachin", "all", ""):
        return await get_drachin_all_platforms_home(page=page, count=count, lang=lang, scene=scene)

    print(f"[DRACHIN] Getting home page for platform={platform}, scene={scene}, page={page}")
    
    # Try calling proxy first
    res = await call_drachin_proxy(
        platform=platform,
        endpoint="home",
        params={
            "scene": str(scene),
            "page_num": str(page),
            "count": str(count),
            "lang": lang
        }
    )
    
    records, has_more = _extract_drachin_records(res)
        
    # If empty and platform is pinedrama, try direct pinedrama fallback
    if not records and platform == "pinedrama":
        try:
            from bot.scraper.pinedrama_scraper import get_pinedrama_home
            fallback_res = await get_pinedrama_home(scene=scene, page=page, count=count, lang=lang)
            if fallback_res and fallback_res.get("collections"):
                collections = []
                for col in fallback_res["collections"]:
                    c_id = col.get("collection_id") or col.get("id")
                    title = col.get("title") or col.get("name")
                    cover = col.get("cover")
                    if cover and cover.startswith("//"):
                        cover = "https:" + cover
                    cats = col.get("categories") or "Short Drama"
                    collections.append({
                        "collection_id": f"pinedrama~{c_id}",
                        "title": title,
                        "cover": cover,
                        "categories": cats,
                        "score": "N/A",
                        "platform": "pinedrama"
                    })
                return {
                    "collections": collections,
                    "count": len(collections),
                    "has_more": fallback_res.get("has_more", False),
                    "lang": lang,
                    "next_page": page + 1 if fallback_res.get("has_more") else page,
                    "page": page,
                    "total_available": fallback_res.get("count", 0)
                }
        except Exception as e:
            print(f"[DRACHIN] Fallback error: {e}")
            
    collections = _normalize_drachin_records(records, platform)
        
    return {
        "collections": collections,
        "count": len(collections),
        "has_more": has_more,
        "lang": lang,
        "next_page": page + 1 if has_more else page,
        "page": page,
        "total_available": len(collections)
    }

async def get_drachin_browse_category(category_id: str, platform: str = "pinedrama", page: int = 1, count: int = 15, lang: str = "id") -> dict:
    """
    Browse a specific category on Drachin VIP via proxy.
    """
    if platform in ("all_drachin", "all", ""):
        platform = "pinedrama"

    print(f"[DRACHIN] Browsing category id={category_id} for platform={platform}")
    
    res = await call_drachin_proxy(
        platform=platform,
        endpoint="category",
        params={
            "id": str(category_id),
            "page_num": str(page),
            "count": str(count),
            "lang": lang
        }
    )
    
    records = []
    has_more = False
    
    if res and isinstance(res, dict):
        data = res.get("data")
        if isinstance(data, dict):
            records = data.get("records") or data.get("collections") or data.get("list") or data.get("items") or data.get("contentInfos") or []
            p_info = data.get("page_info") or res.get("page_info")
            if isinstance(p_info, dict):
                has_more = p_info.get("has_more") or p_info.get("hasMore") or False
            else:
                has_more = data.get("has_more") or data.get("hasMore") or res.get("isMore") or False
        else:
            records = res.get("records") or res.get("collections") or res.get("list") or res.get("items") or res.get("contentInfos") or []
            p_info = res.get("page_info")
            if isinstance(p_info, dict):
                has_more = p_info.get("has_more") or p_info.get("hasMore") or False
            else:
                has_more = res.get("has_more") or res.get("hasMore") or res.get("isMore") or False
        
    if not records and platform == "pinedrama":
        try:
            from bot.scraper.pinedrama_scraper import get_pinedrama_browse_category
            fallback_res = await get_pinedrama_browse_category(category_id=category_id, page=page, count=count, lang=lang)
            if fallback_res and fallback_res.get("collections"):
                collections = []
                for col in fallback_res["collections"]:
                    c_id = col.get("collection_id") or col.get("id")
                    title = col.get("title") or col.get("name")
                    cover = col.get("cover")
                    if cover and cover.startswith("//"):
                        cover = "https:" + cover
                    cats = col.get("categories") or "Short Drama"
                    collections.append({
                        "collection_id": f"pinedrama~{c_id}",
                        "title": title,
                        "cover": cover,
                        "categories": cats,
                        "score": "N/A",
                        "platform": "pinedrama"
                    })
                return {
                    "collections": collections,
                    "has_more": fallback_res.get("has_more", False)
                }
        except Exception as e:
            print(f"[DRACHIN] Browse fallback error: {e}")
            
    collections = []
    for rec in records:
        c_id = rec.get("id") or rec.get("bookId") or rec.get("dramaId") or rec.get("collection_id")
        title = rec.get("title") or rec.get("name") or rec.get("bookName") or rec.get("shortPlayName")
        cover = rec.get("cover") or rec.get("thumbnail") or rec.get("poster")
        if cover and cover.startswith("//"):
            cover = "https:" + cover
        
        cats = rec.get("categories") or "Short Drama"
        if isinstance(cats, list):
            cats = ", ".join(cats)
            
        collections.append({
            "collection_id": f"{platform}~{c_id}",
            "title": title,
            "cover": cover,
            "categories": cats,
            "score": "N/A",
            "platform": platform
        })
        
    return {
        "collections": collections,
        "has_more": has_more
    }

async def scrape_drachin_categories(lang: str = "id") -> list:
    """
    Scrape categories from Drachin VIP via PineDrama categories.
    """
    try:
        from bot.scraper.pinedrama_scraper import get_pinedrama_categories
        res = await get_pinedrama_categories(lang=lang)
        categories = res.get("categories") or []
        
        formatted = []
        for cat in categories:
            cat_id = str(cat.get("category_id") or cat.get("id"))
            formatted.append({
                "id": cat_id,
                "category_id": cat_id,
                "name": cat.get("name") or "Genre",
                "slug": cat.get("slug") or cat_id
            })
        return formatted
    except Exception as e:
        print(f"[DRACHIN] Error scraping categories: {e}")
        
    return [
        {"id": "0", "category_id": "0", "name": "Semua", "slug": "all"},
        {"id": "7480116372064993286", "category_id": "7480116372064993286", "name": "Tensi romantis", "slug": "romance"},
        {"id": "7480117007485075461", "category_id": "7480117007485075461", "name": "Balas Dendam", "slug": "revenge"},
        {"id": "7480119548807315461", "category_id": "7480119548807315461", "name": "CEO", "slug": "ceo"}
    ]

