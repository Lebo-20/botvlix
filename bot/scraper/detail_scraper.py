import aiohttp
import json
import re
from bs4 import BeautifulSoup
from bot.utils.crypto import decrypt_encrypted_content

HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/115.0.0.0 Safari/537.36',
    'Accept-Language': 'en-US,en;q=0.9,id;q=0.8'
}

async def fetch_veraflix_detail(media_type: str, website_param: str, episode_num: int = 1, locale: str = 'en') -> dict:
    """
    Fetch and decrypt detail data for a movie or series.
    Returns parsed details, seasons, episodes, streams, subtitles, and audio choices.
    """
    safe_locale = locale if locale in ['en', 'zh_CN', 'zh_TW', 'in_ID', 'ms', 'th', 'vi', 'es', 'pt', 'fr', 'ar'] else 'en'
    
    # Veraflix URL structure
    if episode_num > 1:
        url = f"https://h5.veraflix.com/{safe_locale}/detail/{media_type}/{website_param}/{episode_num}"
    else:
        url = f"https://h5.veraflix.com/{safe_locale}/detail/{media_type}/{website_param}"
        
    async with aiohttp.ClientSession(headers=HEADERS) as session:
        try:
            async with session.get(url, timeout=10) as response:
                if response.status != 200:
                    return {}
                html = await response.text()
        except Exception as e:
            print(f"Error fetching Veraflix detail ({url}): {e}")
            return {}
            
    soup = BeautifulSoup(html, 'lxml')
    script_tag = soup.find('script', id='__NEXT_DATA__')
    if not script_tag:
        return {}
        
    try:
        data = json.loads(script_tag.string)
        page_props = data.get("props", {}).get("pageProps", {})
        
        # Base metadata
        item_id = page_props.get("id")
        name = page_props.get("name")
        score = page_props.get("score")
        genres = page_props.get("tagNameList", [])
        cover_vertical = page_props.get("coverVerticalUrl")
        cover_horizontal = page_props.get("coverHorizontalUrl")
        description = page_props.get("introduction")
        category = page_props.get("category", 1) # 1 = series/drama, 0 = movie
        
        if cover_vertical and cover_vertical.startswith("//"):
            cover_vertical = "https:" + cover_vertical
        if cover_horizontal and cover_horizontal.startswith("//"):
            cover_horizontal = "https:" + cover_horizontal
            
        # Decrypt encryptedContent
        enc = page_props.get("encryptedContent", "")
        dec_data = decrypt_encrypted_content(enc)
        
        # Get active episodes list
        episodes = []
        seasons = []
        subtitles = []
        qualities = []
        audios = []
        
        if dec_data:
            # Parse seasons
            season_list = dec_data.get("season", [])
            for s in season_list:
                s_title = s.get("title", f"Season {s.get('id', 1)}")
                s_active = s.get("isActive", False)
                s_url = s.get("url", "")
                
                # Extract websiteParam from season URL
                # e.g., https://h5.veraflix.com/in_ID/detail/drama/wghvSRWxIr0Foj3TVLElT-The-Affair-Season-2
                s_param = ""
                if "/detail/drama/" in s_url:
                    s_param = s_url.split("/detail/drama/")[-1]
                elif "/detail/movie/" in s_url:
                    s_param = s_url.split("/detail/movie/")[-1]
                    
                seasons.append({
                    "id": s.get("id"),
                    "title": s_title,
                    "is_active": s_active,
                    "website_param": s_param or website_param
                })
                
                if s_active:
                    # Parse episodes in active season
                    ep_list = s.get("episodes", [])
                    for ep in ep_list:
                        episodes.append({
                            "id": ep.get("id"),
                            "title": ep.get("title"), # usually a number
                            "url": ep.get("url"),
                            "file_size": ep.get("fileSize")
                        })
            
            # Fallback if no episodes inside seasons
            if not episodes:
                ep_vo = page_props.get("episodeVo", [])
                for ep in ep_vo:
                    episodes.append({
                        "id": ep.get("id"),
                        "title": ep.get("seriesNo"),
                        "file_size": ep.get("fileSize")
                    })
            
            # Parse subtitles
            sub_list = dec_data.get("subtitle", [])
            for sub in sub_list:
                sub_url = sub.get("url")
                if sub_url:
                    subtitles.append({
                        "title": sub.get("title"),
                        "language": sub.get("language"),
                        "url": sub_url
                    })
                    
            # Parse qualities & streams
            q_list = dec_data.get("qualityList", [])
            for q in q_list:
                q_url = q.get("url")
                if q_url:
                    qualities.append({
                        "code": q.get("qualityCode"),
                        "title": q.get("title"), # e.g. "720P"
                        "url": q_url,
                        "is_active": q.get("isActive", False)
                    })
                    
            # Parse audios / dubbing choices
            dub_list = dec_data.get("dubbing", [])
            for dub in dub_list:
                dub_url = dub.get("url", "")
                dub_param = ""
                # Extract websiteParam for different audio tracks
                if "/detail/drama/" in dub_url:
                    dub_param = dub_url.split("/detail/drama/")[-1].split("/")[0]
                elif "/detail/movie/" in dub_url:
                    dub_param = dub_url.split("/detail/movie/")[-1].split("/")[0]
                
                audios.append({
                    "language": dub.get("language"), # e.g. "pt", "original", "es"
                    "website_param": dub_param or website_param,
                    "code": dub.get("code")
                })
        
        # Fallback for qualities if decrypted JSON is lacking
        if not qualities:
            media_info = page_props.get("mediaInfoList", [])
            for m in media_info:
                qualities.append({
                    "code": m.get("currentDefinition"),
                    "title": m.get("currentDefinition", "").replace("GROOT_", ""), # fallback
                    "url": m.get("mediaUrl"),
                    "is_active": False
                })
                
        # Fill in basic details
        return {
            "id": item_id,
            "name": name,
            "score": score,
            "genres": genres,
            "cover_vertical": cover_vertical,
            "cover_horizontal": cover_horizontal,
            "description": description,
            "category": category, # 1 = drama, 0 = movie
            "seasons": seasons,
            "episodes": episodes,
            "subtitles": subtitles,
            "qualities": qualities,
            "audios": audios,
            "default_play_link": dec_data.get("playLink") if dec_data else page_props.get("mediaInfoList", [{}])[0].get("mediaUrl")
        }
    except Exception as e:
        print(f"Error parsing detail JSON: {e}")
        return {}
