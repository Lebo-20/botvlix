import aiohttp
import urllib.parse
import os
import json
import asyncio

BASE_URL = "https://pinedrama.dramabos.online"
CODE = "A8D6AB170F7B89F2182561D3B32F390D"

HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/115.0.0.0 Safari/537.36',
    'Accept-Language': 'id,en-US;q=0.9,en;q=0.8'
}

SCRAPER_DIR = os.path.dirname(os.path.abspath(__file__))

def load_local_cache(filename: str) -> dict:
    """
    Helper to load fallback responses from local bundled cache files.
    """
    path = os.path.join(SCRAPER_DIR, filename)
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            print(f"Error loading local cache {filename}: {e}")
    return {}

async def search_pinedrama(query: str, lang: str = "id") -> list:
    """
    Search short dramas on PineDrama.
    """
    url = f"{BASE_URL}/search"
    params = {
        "code": CODE,
        "q": query,
        "count": 20,
        "page": 1,
        "lang": lang
    }
    
    data = None
    async with aiohttp.ClientSession(headers=HEADERS) as session:
        try:
            async with session.get(url, params=params, timeout=10) as resp:
                if resp.status == 200:
                    data = await resp.json()
        except Exception as e:
            print(f"Error calling PineDrama search API: {e}")
            
    if not data or not data.get("results"):
        print(f"PineDrama Search API for '{query}' failed/timed out. Searching local cache.")
        # Load cached collections to perform a local search
        all_data = load_local_cache("pinedrama_home_all.json").get("collections", [])
        trending_data = load_local_cache("pinedrama_home_trending.json").get("collections", [])
        search_data = load_local_cache("pinedrama_search.json").get("results", [])
        
        consolidated = []
        seen_ids = set()
        
        # Consolidate cache data format
        for item in (search_data or []):
            c_id = item.get("collection_id") or item.get("id")
            if c_id and c_id not in seen_ids:
                seen_ids.add(c_id)
                consolidated.append({
                    "collection_id": str(c_id),
                    "title": item.get("title") or item.get("name", ""),
                    "cover": item.get("cover"),
                    "categories": item.get("categories", ""),
                    "description": item.get("description", "")
                })
                
        for col in (all_data + trending_data):
            c_id = col.get("collection_id")
            if c_id and c_id not in seen_ids:
                seen_ids.add(c_id)
                consolidated.append({
                    "collection_id": str(c_id),
                    "title": col.get("title", ""),
                    "cover": col.get("cover"),
                    "categories": col.get("categories", ""),
                    "description": col.get("description", "")
                })
                
        # Run case-insensitive local query matching
        q_lower = query.lower()
        results = []
        for item in consolidated:
            title = str(item["title"]).lower()
            desc = str(item.get("description") or "").lower()
            cats = str(item.get("categories") or "").lower()
            
            if q_lower in title or q_lower in desc or q_lower in cats:
                cover = item["cover"] or ""
                if cover.startswith("//"):
                    cover = "https:" + cover
                results.append({
                    "id": str(item["collection_id"]),
                    "name": f"📦 {item['title']}",
                    "raw_name": item["title"],
                    "cover": cover,
                    "website_param": str(item["collection_id"]),
                    "type": "pinedrama",
                    "detail_url": f"https://api.dramabuzz.sbs/detail?code={CODE}&id={item['collection_id']}"
                })
        return results

    try:
        results = []
        for item in data.get("results", []) or []:
            content_id = item.get("collection_id")
            title = item.get("title", "")
            if not content_id or not title:
                continue
            cover = item.get("cover", "")
            if cover and cover.startswith("//"):
                cover = "https:" + cover
                
            display_title = f"📦 {title}"
            results.append({
                "id": str(content_id),
                "name": display_title,
                "raw_name": title,
                "cover": cover,
                "website_param": str(content_id),
                "type": "pinedrama",
                "detail_url": f"https://api.dramabuzz.sbs/detail?code={CODE}&id={content_id}"
            })
        return results
    except Exception as e:
        print(f"Error parsing PineDrama search results: {e}")
        return []

async def fetch_pinedrama_detail(collection_id: str, episode_num: int = 1, lang: str = "id") -> dict:
    """
    Fetch details for a PineDrama item.
    """
    url = f"{BASE_URL}/detail"
    params = {
        "code": CODE,
        "id": str(collection_id),
        "lang": lang
    }
    
    res_data = None
    async with aiohttp.ClientSession(headers=HEADERS) as session:
        try:
            async with session.get(url, params=params, timeout=10) as response:
                if response.status == 200:
                    res_data = await response.json()
        except Exception as e:
            print(f"Error calling PineDrama detail API ({url}): {e}")
            
    if not res_data:
        print(f"PineDrama Detail API for id={collection_id} failed. Generating fallback details from cache.")
        # Load local cached collections to reconstruct metadata details
        all_data = load_local_cache("pinedrama_home_all.json").get("collections", [])
        trending_data = load_local_cache("pinedrama_home_trending.json").get("collections", [])
        search_data = load_local_cache("pinedrama_search.json").get("results", [])
        
        matched_item = None
        for col in (all_data + trending_data):
            if str(col.get("collection_id")) == str(collection_id):
                matched_item = col
                break
        if not matched_item:
            for item in (search_data or []):
                c_id = item.get("collection_id") or item.get("id")
                if str(c_id) == str(collection_id):
                    matched_item = {
                        "collection_id": str(c_id),
                        "title": item.get("title") or item.get("name", ""),
                        "cover": item.get("cover"),
                        "categories": item.get("categories", ""),
                        "description": item.get("description", ""),
                        "total_episodes": item.get("total_episodes")
                    }
                    break
                    
        title = "Unknown Title"
        description = "No description available."
        cover = ""
        ep_count = 80
        genres = ["Short Drama"]
        
        if matched_item:
            title = matched_item.get("title") or "Unknown Title"
            description = matched_item.get("description") or description
            cover = matched_item.get("cover") or ""
            ep_count = matched_item.get("total_episodes") or ep_count
            if matched_item.get("categories"):
                genres = [g.strip() for g in str(matched_item.get("categories")).split(",")]
                
        episodes = []
        for i in range(1, int(ep_count) + 1):
            episodes.append({
                "id": str(i),
                "title": str(i),
                "file_size": 0
            })
            
        qualities = [{
            "code": "AUTO",
            "title": "Auto",
            "url": f"pinedrama_stream:{collection_id}:{episode_num}",
            "is_active": True
        }]
        
        return {
            "id": str(collection_id),
            "name": title,
            "score": "N/A",
            "genres": genres,
            "cover_vertical": cover,
            "cover_horizontal": cover,
            "description": description,
            "category": 1,
            "status": "Completed",
            "seasons": [{
                "id": 1,
                "title": "Season 1",
                "is_active": True,
                "website_param": str(collection_id)
              }],
            "episodes": episodes,
            "subtitles": [],
            "qualities": qualities,
            "audios": [],
            "default_play_link": f"pinedrama_stream:{collection_id}:{episode_num}"
        }
        
    try:
        name = res_data.get("title") or "Unknown Title"
        description = res_data.get("description") or "No description available."
        cover = res_data.get("cover", "")
        if cover and cover.startswith("//"):
            cover = "https:" + cover
            
        raw_episodes = res_data.get("episodes", [])
        episodes = []
        for ep in raw_episodes:
            ep_num = ep.get("episode_num")
            if ep_num is not None:
                episodes.append({
                    "id": str(ep_num),
                    "title": str(ep_num),
                    "file_size": 0
                })
                
        episodes.sort(key=lambda x: int(x["title"]) if x["title"].isdigit() else 0)
        
        qualities = [{
            "code": "AUTO",
            "title": "Auto",
            "url": f"pinedrama_stream:{collection_id}:{episode_num}",
            "is_active": True
        }]
        
        default_play_link = f"pinedrama_stream:{collection_id}:{episode_num}"
        seasons = [{
            "id": 1,
            "title": "Season 1",
            "is_active": True,
            "website_param": str(collection_id)
        }]
        
        genres = ["Short Drama"]
        if res_data.get("categories"):
            genres = [g.strip() for g in str(res_data.get("categories")).split(",")]
            
        return {
            "id": str(collection_id),
            "name": name,
            "score": "N/A",
            "genres": genres,
            "cover_vertical": cover,
            "cover_horizontal": cover,
            "description": description,
            "category": 1,
            "status": "Completed",
            "seasons": seasons,
            "episodes": episodes,
            "subtitles": [],
            "qualities": qualities,
            "audios": [],
            "default_play_link": default_play_link
        }
    except Exception as e:
        print(f"Error parsing PineDrama detail API response: {e}")
        return {}

async def fetch_pinedrama_stream(collection_id: str, episode_num: int, lang: str = "id") -> str:
    """
    Fetch direct streaming video link from PineDrama API (with 3-attempt retries).
    """
    url = f"{BASE_URL}/episode"
    params = {
        "code": CODE,
        "id": str(collection_id),
        "ep": str(episode_num),
        "lang": lang
    }
    
    for attempt in range(3):
        try:
            async with aiohttp.ClientSession(headers=HEADERS) as session:
                async with session.get(url, params=params, timeout=12) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        best_url = data.get("best_url", "")
                        if best_url:
                            return best_url
        except Exception as e:
            print(f"Attempt {attempt+1} - Error resolving PineDrama stream: {e}")
        if attempt < 2:
            await asyncio.sleep(0.5)
    return ""

async def get_pinedrama_home(scene: int = 1, page: int = 1, count: int = 15, lang: str = "id") -> dict:
    """
    Fetch home page dramas from PineDrama.
    """
    url = f"{BASE_URL}/home"
    params = {
        "code": CODE,
        "scene": str(scene),
        "count": str(count),
        "page": str(page),
        "lang": lang
    }
    for attempt in range(2):
        try:
            async with aiohttp.ClientSession(headers=HEADERS) as session:
                async with session.get(url, params=params, timeout=10) as resp:
                    if resp.status == 200:
                        return await resp.json()
        except Exception as e:
            print(f"Attempt {attempt+1} - Error fetching PineDrama home data: {e}")
            if attempt == 1:
                break
            await asyncio.sleep(0.5)
            
    # Fallback to local cache if live fetch fails
    print(f"PineDrama Home scene={scene} API failed/timed out. Falling back to local cache.")
    if scene == 1:
        return load_local_cache("pinedrama_home_all.json")
    else:
        return load_local_cache("pinedrama_home_trending.json")

async def get_pinedrama_categories(lang: str = "id") -> dict:
    """
    Fetch list of categories from PineDrama, with a local static fallback.
    """
    url = f"{BASE_URL}/category"
    params = {
        "code": CODE,
        "lang": lang
    }
    try:
        async with aiohttp.ClientSession(headers=HEADERS) as session:
            async with session.get(url, params=params, timeout=5) as resp:
                if resp.status == 200:
                    return await resp.json()
    except Exception as e:
        print(f"Error fetching PineDrama categories: {e}")
        
    # Local robust fallback if API times out or is slow
    return {
      "categories": [
        {"category_id": "0", "name": "Semua", "scene": 1},
        {"category_id": "1", "name": "Sedang tren", "scene": 2},
        {"category_id": "7480116372064993286", "name": "Tensi romantis", "scene": 3},
        {"category_id": "7480116663103291447", "name": "Dari nol jadi pahlawan", "scene": 3},
        {"category_id": "7480117007485075461", "name": "Balas Dendam", "scene": 3},
        {"category_id": "7480117166257799174", "name": "Anak Imut", "scene": 3},
        {"category_id": "7475196057492734007", "name": "Fantasi", "scene": 3},
        {"category_id": "7480119548807315461", "name": "CEO", "scene": 3},
        {"category_id": "7475195626620272646", "name": "Perkotaan", "scene": 3},
        {"category_id": "7480116663103389751", "name": "Kesempatan Kedua", "scene": 3},
        {"category_id": "7480111504197664774", "name": "Cinta yang Cemas", "scene": 3},
        {"category_id": "7480116372064698374", "name": "Mengkhianati Cinta", "scene": 3},
        {"category_id": "7480113204073562167", "name": "Moralitas", "scene": 3},
        {"category_id": "7480113204073463863", "name": "Rekonsiliasi", "scene": 3}
      ],
      "lang": lang
    }

async def get_pinedrama_browse_category(category_id: str, page: int = 1, count: int = 15, lang: str = "id") -> dict:
    """
    Browse category from PineDrama.
    """
    if str(category_id) in ("semua", "0"):
        return await get_pinedrama_home(scene=1, page=page, count=count, lang=lang)
    elif str(category_id) in ("trending", "1"):
        return await get_pinedrama_home(scene=2, page=page, count=count, lang=lang)

    url = f"{BASE_URL}/category"
    params = {
        "code": CODE,
        "id": str(category_id),
        "count": str(count),
        "page": str(page),
        "lang": lang
    }
    for attempt in range(2):
        try:
            async with aiohttp.ClientSession(headers=HEADERS) as session:
                async with session.get(url, params=params, timeout=10) as resp:
                    if resp.status == 200:
                        return await resp.json()
        except Exception as e:
            print(f"Attempt {attempt+1} - Error fetching PineDrama browse category data: {e}")
            if attempt == 1:
                break
            await asyncio.sleep(0.5)
            
    # Fallback to local cache if live fetch fails
    print(f"PineDrama Browse Category id={category_id} API failed/timed out. Falling back to local cache.")
    if str(category_id) == "7480116372064993286":
        return load_local_cache("pinedrama_browse_category.json")
        
    cat_mappings = {
        "7480116372064993286": ["tensi romantis", "romantic tension", "tarikan romantis"],
        "7480116663103291447": ["dari nol jadi pahlawan", "zero to hero", "dari si lemah ke perwira"],
        "7480117007485075461": ["balas dendam", "revenge", "cinta berdendam"],
        "7480117166257799174": ["anak imut", "cute kids", "kanak-kanak comel"],
        "7475196057492734007": ["fantasi"],
        "7480119548807315461": ["ceo"],
        "7475195626620272646": ["perkotaan", "urban", "bandar"],
        "7480116663103389751": ["kesempatan kedua", "second chance"],
        "7480111504197664774": ["cinta yang cemas"],
        "7480116372064698374": ["mengkhianati cinta", "cinta dikhianati", "cinta yang palsu"],
        "7480113204073562167": ["moralitas"],
        "7480113204073463863": ["rekonsiliasi", "reuni", "reunion", "pertemuan semula", "perdamaian"]
    }
    
    target_tags = cat_mappings.get(str(category_id), [])
    
    all_data = load_local_cache("pinedrama_home_all.json").get("collections", [])
    trending_data = load_local_cache("pinedrama_home_trending.json").get("collections", [])
    search_data = load_local_cache("pinedrama_search.json").get("results", [])
    
    converted_search = []
    for item in (search_data or []):
        converted_search.append({
            "collection_id": item.get("collection_id") or item.get("id"),
            "title": item.get("title") or item.get("name", ""),
            "cover": item.get("cover"),
            "categories": item.get("categories", ""),
            "tags": item.get("tags", []),
            "total_episodes": item.get("total_episodes")
        })
        
    all_collections = all_data + trending_data + converted_search
    
    seen_ids = set()
    unique_collections = []
    for col in all_collections:
        c_id = col.get("collection_id")
        if c_id and c_id not in seen_ids:
            seen_ids.add(c_id)
            unique_collections.append(col)
            
    filtered = []
    for col in unique_collections:
        categories_str = str(col.get("categories", "")).lower()
        tags_list = [str(t).lower() for t in col.get("tags", [])]
        
        matched = False
        for tag in target_tags:
            if tag in categories_str or any(tag in t for t in tags_list):
                matched = True
                break
        if matched:
            filtered.append(col)
            
    if not filtered:
        filtered = unique_collections[:10]
        
    return {
        "category_id": category_id,
        "collections": filtered,
        "lang": lang
    }
