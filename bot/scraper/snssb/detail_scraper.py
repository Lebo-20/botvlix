import aiohttp
import json
from bs4 import BeautifulSoup

HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/115.0.0.0 Safari/537.36',
    'Accept-Language': 'en-US,en;q=0.9,id;q=0.8'
}

def resolve_nuxt_val(data, index, visited=None):
    """
    Recursively unpack Nuxt 3 reactive state index structures.
    Prevents cycles by tracking visited index nodes.
    """
    if visited is None:
        visited = set()
    
    if index in visited:
        return None
    
    if index is None or index == -1:
        return None
        
    if not (0 <= index < len(data)):
        return None
        
    val = data[index]
    if isinstance(val, dict):
        visited.add(index)
        res = {k: resolve_nuxt_val(data, v, visited.copy()) for k, v in val.items()}
        return res
    elif isinstance(val, list):
        visited.add(index)
        res = [resolve_nuxt_val(data, x, visited.copy()) for x in val]
        return res
    else:
        return val

async def fetch_snssb_detail(website_param: str, episode_num: int = 1) -> dict:
    """
    Fetch details for an SNSSB item (series/movie/anime/shorts).
    Returns detail data matching the unified TeamDL schema.
    """
    # website_param format: "content_id:category"
    try:
        if "_" in website_param:
            parts = website_param.split("_")
        else:
            parts = website_param.split(":")
        content_id = parts[0]
        category = parts[1] if len(parts) > 1 else "1"
    except Exception:
        content_id = website_param
        category = "1"
        
    url = "https://h5-api.snssb.com/cms/app/movieDrama/get"
    params = {
        "id": str(content_id),
        "category": str(category)
    }
    
    api_headers = {
        'User-Agent': 'okhttp/3.12.1',
        'clientType': 'android_tem3',
        'versionCode': '33',
        'lang': 'en',
        'deviceid': 'fe80::1'
    }
    
    async with aiohttp.ClientSession() as session:
        try:
            async with session.get(url, headers=api_headers, params=params, timeout=10) as response:
                if response.status != 200:
                    return {}
                res_data = await response.json()
        except Exception as e:
            print(f"Error calling SNSSB detail API ({url}): {e}")
            return {}
            
    if not res_data or res_data.get("code") != "00000":
        print(f"SNSSB detail API returned error or invalid code: {res_data.get('code') if res_data else None}")
        return {}
        
    resolved = res_data.get("data")
    if not resolved:
        return {}
        
    try:
        name = resolved.get("name") or resolved.get("enName") or "Unknown Title"
        score = str(resolved.get("score") or "8.5")
        description = resolved.get("introduction", "No description available.")
        
        # Clean vertical/horizontal covers
        cover_vertical = resolved.get("coverVerticalUrl", "")
        if cover_vertical and cover_vertical.startswith("//"):
            cover_vertical = "https:" + cover_vertical
            
        cover_horizontal = resolved.get("coverHorizontalUrl", "")
        if cover_horizontal and cover_horizontal.startswith("//"):
            cover_horizontal = "https:" + cover_horizontal
            
        # Get genres from tagNameList or fallback to tagList / categoryTag
        genres = resolved.get("tagNameList")
        if not genres:
            genres = [tag.get("name") for tag in resolved.get("categoryTag", []) if tag.get("name")]
        if not genres:
            genres = [tag.get("name") for tag in resolved.get("tagList", []) if tag.get("name")]
        if not genres:
            genres = []
        
        # Build unified episodes list
        raw_episodes = resolved.get("episodeVo", [])
        episodes = []
        for ep in raw_episodes:
            ep_id = ep.get("id")
            series_no = ep.get("seriesNo")
            if ep_id and series_no is not None:
                episodes.append({
                    "id": str(ep_id),
                    "title": str(series_no),
                    "file_size": 0
                })
                
        # Sort episodes ascending
        episodes.sort(key=lambda x: int(x["title"]) if x["title"].isdigit() else 0)
        
        # Find active episode
        active_ep = None
        for ep in raw_episodes:
            if ep.get("seriesNo") == episode_num:
                active_ep = ep
                break
        if not active_ep and raw_episodes:
            active_ep = raw_episodes[0]
            
        # Parse subtitles for active episode
        subtitles = []
        if active_ep:
            for sub in active_ep.get("subtitlingList", []):
                sub_url = sub.get("subtitlingUrl")
                if sub_url:
                    subtitles.append({
                        "title": sub.get("language", "Unknown Subtitle"),
                        "language": sub.get("languageAbbr", "en"),
                        "url": sub_url
                    })
                    
        # Parse qualities for active episode (Lazy resolution URLs)
        qualities = []
        default_play_link = ""
        if active_ep:
            ep_id = active_ep.get("id")
            def_list = active_ep.get("definitionList", [])
            if not def_list:
                def_list = [
                    {"code": "GROOT_HD", "description": "1080P"},
                    {"code": "GROOT_SD", "description": "720P"},
                    {"code": "GROOT_LD", "description": "540P"},
                    {"code": "GROOT_FD", "description": "360P"}
                ]
            for q in def_list:
                code = q.get("code")
                title = q.get("description", code.replace("GROOT_", ""))
                lazy_url = f"snssb_stream:{content_id}:{category}:{ep_id}:{code}"
                qualities.append({
                    "code": code,
                    "title": title,
                    "url": lazy_url,
                    "is_active": (code == "GROOT_SD")
                })
            
            # Select default play link
            default_play_link = f"snssb_stream:{content_id}:{category}:{ep_id}:GROOT_SD"
            
        # Single season placeholder to align with Veraflix UI rendering
        seasons = [{
            "id": 1,
            "title": "Season 1",
            "is_active": True,
            "website_param": f"{content_id}_{category}"
        }]
        
        # Map resourceStatus to status string
        resource_status = resolved.get("resourceStatus")
        status_str = "Ongoing" if resource_status == 1 else "Completed"
        
        try:
            from bot.database.db_helper import add_platform_log
            add_platform_log(platform="snssb", action="detail", detail=name)
        except Exception:
            pass

        return {
            "id": f"{content_id}_{category}",
            "name": name,
            "score": score,
            "genres": genres,
            "cover_vertical": cover_vertical,
            "cover_horizontal": cover_horizontal,
            "description": description,
            "category": int(category),
            "status": status_str,
            "seasons": seasons,
            "episodes": episodes,
            "subtitles": subtitles,
            "qualities": qualities,
            "audios": [],
            "default_play_link": default_play_link
        }
    except Exception as e:
        print(f"Error parsing SNSSB detail API response: {e}")
        return {}

async def fetch_snssb_stream(category: str, content_id: str, episode_id: str, definition: str = "GROOT_SD") -> str:
    """
    Fetch direct streaming .m3u8 link from SNSSB API using verified android headers.
    """
    try:
        from bot.database.db_helper import add_platform_log
        add_platform_log(platform="snssb", action="play", detail=f"{content_id} Ep {episode_id}")
    except Exception:
        pass

    url = "https://h5-api.snssb.com/cms/app/media/previewInfo"
    params = {
        "category": str(category),
        "contentId": str(content_id),
        "episodeId": str(episode_id),
        "definition": definition
    }
    
    headers = {
        'User-Agent': 'okhttp/3.12.1',
        'clientType': 'android_tem3',
        'versionCode': '33',
        'lang': 'en',
        'deviceid': 'fe80::1'
    }
    
    async with aiohttp.ClientSession() as session:
        try:
            async with session.get(url, headers=headers, params=params, timeout=10) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    if data.get("code") == "00000":
                        return data.get("data", {}).get("mediaUrl", "")
        except Exception as e:
            print(f"Error resolving SNSSB stream: {e}")
    return ""
