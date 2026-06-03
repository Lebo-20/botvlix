import aiohttp
import urllib.parse
import os
import json
import asyncio
from bs4 import BeautifulSoup
import re
from bot.scraper.dracinema_subtitle_extractor import fetch_dracinema_subtitles

BASE_URL = "https://www.dracinema.com"
HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/115.0.0.0 Safari/537.36',
}
if os.getenv("DRACINEMA_COOKIE"):
    HEADERS['Cookie'] = os.getenv("DRACINEMA_COOKIE")

SCRAPER_DIR = os.path.dirname(os.path.abspath(__file__))
_slug_cache = {}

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

async def resolve_dracinema_slug(collection_id: str) -> str:
    """
    Dynamically populate the ID-to-slug mapping cache by crawling the home and collections page,
    and return the correct slug for a given collection ID.
    """
    if "_" in collection_id and not collection_id.startswith("http"):
        return collection_id
        
    if collection_id in _slug_cache:
        return _slug_cache[collection_id]
        
    urls = [f"{BASE_URL}/", f"{BASE_URL}/collections"]
    
    async with aiohttp.ClientSession(headers=HEADERS) as session:
        for url in urls:
            try:
                async with session.get(url, timeout=10) as resp:
                    if resp.status == 200:
                        html = await resp.text()
                        soup = BeautifulSoup(html, 'html.parser')
                        for a in soup.find_all('a', href=True):
                            href = a['href']
                            if href.startswith('/movie/'):
                                slug = href.replace('/movie/', '')
                                if "_" in slug:
                                    parts = slug.split('_')
                                    c_id = parts[-1]
                                    _slug_cache[c_id] = slug
                                    # Also cache using the part after the last hyphen (before ID)
                                    last_dash = slug.rfind('-')
                                    if last_dash != -1:
                                        c_id2 = slug[last_dash+1:]
                                        _slug_cache[c_id2] = slug
            except Exception as e:
                print(f"Error pre-populating slug cache from {url}: {e}")
                
    return _slug_cache.get(collection_id, f"movie-{collection_id}")

async def search_dracinema(query: str, lang: str = "id") -> list:
    """
    Search short dramas on Dracinema using the Next.js Server Action with fallback local crawl matching.
    """
    try:
        from bot.database.db_helper import increment_param_stat, add_platform_log
        increment_param_stat("stat_dracinema_searches")
        add_platform_log(platform="dracinema", action="search", detail=query)
    except Exception as stat_err:
        print(f"Error logging search stat: {stat_err}")

    action_id = "40e740dec1dbc325c0fb147c38b13e03bd7e52c44b"
    url = f"{BASE_URL}/"
    headers = {
        **HEADERS,
        'Next-Action': action_id,
        'Content-Type': 'application/json',
    }
    
    results = []
    data_text = None
    try:
        async with aiohttp.ClientSession(headers=headers) as session:
            async with session.post(url, json=[query], timeout=10) as resp:
                if resp.status == 200:
                    data_text = await resp.text()
    except Exception as e:
        print(f"Dracinema server action search failed: {e}")
        
    if data_text:
        # Match JSON objects containing originalBookId
        pattern = r'(\{[^{}]*?"originalBookId"[^{}]*?\})'
        matches = re.findall(pattern, data_text)
        for m in matches:
            try:
                item = json.loads(m)
                book_id = item.get("originalBookId")
                title = item.get("bookName")
                if book_id and title:
                    cover = item.get("cover") or ""
                    clean_title = re.sub(r'[^a-zA-Z0-9\s-]', '', title).lower()
                    clean_title = re.sub(r'[\s-]+', '-', clean_title).strip('-')
                    slug = f"{clean_title}-{book_id}"
                    _slug_cache[book_id] = slug
                    
                    results.append({
                        "id": str(book_id),
                        "name": f"🎭 {title}",
                        "raw_name": title,
                        "cover": cover,
                        "website_param": str(book_id),
                        "type": "dracinema",
                        "detail_url": f"{BASE_URL}/movie/{slug}"
                    })
            except Exception:
                pass
                
    # Fallback to local crawls if search Action failed or returned nothing
    if not results:
        print("Server Action search returned empty or failed. Performing fallback crawls...")
        await resolve_dracinema_slug("trigger_crawl")
        q_lower = query.lower()
        
        for c_id, slug in list(_slug_cache.items()):
            title_part = slug.split('_')[0] if '_' in slug else slug
            title_clean = title_part.replace('-', ' ')
            if q_lower in title_clean or q_lower in c_id.lower():
                details = await fetch_dracinema_detail(c_id, episode_num=1, lang=lang)
                if details:
                    results.append({
                        "id": str(c_id),
                        "name": f"🎭 {details['name']}",
                        "raw_name": details['name'],
                        "cover": details['cover_vertical'],
                        "website_param": str(c_id),
                        "type": "dracinema",
                        "detail_url": f"{BASE_URL}/movie/{slug}"
                    })
                    
    return results

async def fetch_dracinema_detail(collection_id: str, episode_num: int = 1, lang: str = "id") -> dict:
    """
    Fetch details for a Dracinema item directly from the movie page.
    """
    try:
        from bot.database.db_helper import increment_param_stat
        increment_param_stat("stat_dracinema_views")
    except Exception as stat_err:
        print(f"Error logging view stat: {stat_err}")

    slug = await resolve_dracinema_slug(collection_id)
    url = f"{BASE_URL}/movie/{slug}"
    
    html = None
    try:
        async with aiohttp.ClientSession(headers=HEADERS) as session:
            async with session.get(url, timeout=12) as resp:
                if resp.status == 200:
                    html = await resp.text()
    except Exception as e:
        print(f"Error fetching Dracinema detail page for id={collection_id}: {e}")
        
    if not html:
        print("Failed to fetch detail html. Generating fallback details from local cache.")
        all_data = load_local_cache("dracinema_home_all.json").get("collections", [])
        trending_data = load_local_cache("dracinema_home_trending.json").get("collections", [])
        
        matched_item = None
        for col in (all_data + trending_data):
            if str(col.get("collection_id")) == str(collection_id):
                matched_item = col
                break
                
        title = "Unknown Title"
        description = "No description available."
        cover = ""
        ep_count = 80
        
        if matched_item:
            title = matched_item.get("title") or title
            description = matched_item.get("description") or description
            cover = matched_item.get("cover") or cover
            ep_count = matched_item.get("total_episodes") or ep_count
            
        episodes = [{"id": str(i), "title": str(i), "file_size": 0} for i in range(1, int(ep_count) + 1)]
        qualities = [{"code": "AUTO", "title": "Auto", "url": f"dracinema_stream:{collection_id}:{episode_num}", "is_active": True}]
        
        # Fetch subtitles
        subtitles = []
        try:
            subtitles = await fetch_dracinema_subtitles(collection_id, slug, episode_num)
        except Exception as e:
            print(f"Error fetching subtitles for fallback detail: {e}")
        
        return {
            "id": str(collection_id),
            "name": title,
            "score": "N/A",
            "genres": ["Short Drama"],
            "cover_vertical": cover,
            "cover_horizontal": cover,
            "description": description,
            "category": 1,
            "status": "Completed",
            "seasons": [{"id": 1, "title": "Season 1", "is_active": True, "website_param": str(collection_id)}],
            "episodes": episodes,
            "subtitles": subtitles,
            "qualities": qualities,
            "audios": [],
            "default_play_link": f"dracinema_stream:{collection_id}:{episode_num}"
        }
        
    try:
        soup = BeautifulSoup(html, 'html.parser')
        
        # Title parsing
        title_tag = soup.find('title')
        title = "Unknown Title"
        if title_tag:
            raw_title = title_tag.get_text()
            for separator in ["PINEDRAMA", "DRACINEMA", "NETSHORT", "FLEXTV", "DRAMABOX", "- Nonton", "|"]:
                if separator in raw_title:
                    raw_title = raw_title.split(separator)[0]
            title = raw_title.strip()
            
        # Cover image parsing
        og_image = soup.find('meta', property='og:image')
        cover = og_image.get('content') if og_image else ""
        if not cover:
            img = soup.find('img', alt=lambda a: a and title in a)
            if img:
                cover = img.get('src') or img.get('data-src') or ""
                
        # Description parsing
        og_desc = soup.find('meta', property='og:description')
        description = og_desc.get('content') if og_desc else "No description available."
        
        # Episode lists parsing from Next.js payloads
        unescaped_html = html.replace('\\u0026', '&').replace('\\/', '/').replace('\\"', '"')
        pattern = r'/play/[a-zA-Z0-9_-]+?/(\d+)'
        play_links = re.findall(pattern, unescaped_html)
        eps = sorted(list(set([int(ep) for ep in play_links])))
        
        if len(eps) <= 1:
            all_data = load_local_cache("dracinema_home_all.json").get("collections", [])
            trending_data = load_local_cache("dracinema_home_trending.json").get("collections", [])
            cached_total_eps = None
            for col in (all_data + trending_data):
                if str(col.get("collection_id")) == str(collection_id):
                    cached_total_eps = col.get("total_episodes")
                    break
            
            ep_match = re.search(r'(\d+)\s*episodes?', description, re.IGNORECASE)
            total_eps = int(ep_match.group(1)) if ep_match else (cached_total_eps or 50)
            eps = list(range(1, total_eps + 1))
            
        episodes = [{"id": str(ep_val), "title": str(ep_val), "file_size": 0} for ep_val in eps]
        qualities = [{"code": "AUTO", "title": "Auto", "url": f"dracinema_stream:{collection_id}:{episode_num}", "is_active": True}]
        
        # Fetch subtitles
        subtitles = []
        try:
            subtitles = await fetch_dracinema_subtitles(collection_id, slug, episode_num)
        except Exception as e:
            print(f"Error fetching subtitles: {e}")
        
        try:
            from bot.database.db_helper import add_platform_log
            add_platform_log(platform="dracinema", action="detail", detail=title)
        except Exception:
            pass

        return {
            "id": str(collection_id),
            "name": title,
            "score": "N/A",
            "genres": ["Short Drama"],
            "cover_vertical": cover,
            "cover_horizontal": cover,
            "description": description,
            "category": 1,
            "status": "Completed",
            "seasons": [{"id": 1, "title": "Season 1", "is_active": True, "website_param": str(collection_id)}],
            "episodes": episodes,
            "subtitles": subtitles,
            "qualities": qualities,
            "audios": [],
            "default_play_link": f"dracinema_stream:{collection_id}:{episode_num}"
        }
    except Exception as e:
        print(f"Error parsing Dracinema detail html: {e}")
        return {}

async def fetch_dracinema_stream(collection_id: str, episode_num: int, lang: str = "id") -> str:
    """
    Fetch the direct streaming URL (supporting MP4 and HLS/M3U8 formats) from the play page.
    """
    try:
        from bot.database.db_helper import increment_param_stat, add_platform_log
        increment_param_stat("stat_dracinema_episodes")
        add_platform_log(platform="dracinema", action="play", detail=f"{collection_id} Ep {episode_num}")
    except Exception as stat_err:
        print(f"Error logging episode open stat: {stat_err}")

    slug = await resolve_dracinema_slug(collection_id)
    url = f"{BASE_URL}/play/{slug}/{episode_num}"
    
    print(f"[DRACINEMA_STREAM] Fetching episode {episode_num} for collection {collection_id}")
    print(f"[DRACINEMA_STREAM] Resolved slug: {slug}")
    print(f"[DRACINEMA_STREAM] Play page URL: {url}")
    
    for attempt in range(3):
        try:
            async with aiohttp.ClientSession(headers=HEADERS) as session:
                async with session.get(url, timeout=12) as resp:
                    print(f"[DRACINEMA_STREAM] Attempt {attempt+1} - Response status: {resp.status}")
                    if resp.status == 200:
                        html = await resp.text()
                        unescaped_html = html.replace('\\u0026', '&').replace('\\/', '/').replace('\\"', '"')
                        
                        # Method 1: Look for Next.js data in __NEXT_DATA__ script tag
                        next_data_match = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.DOTALL)
                        if next_data_match:
                            try:
                                next_data = json.loads(next_data_match.group(1))
                                print(f"[DRACINEMA_STREAM] Found __NEXT_DATA__, searching for video URL...")
                                
                                # Search recursively through the JSON for video URLs
                                def find_video_url(obj, depth=0):
                                    if depth > 10:  # Prevent infinite recursion
                                        return None
                                    if isinstance(obj, dict):
                                        for key, value in obj.items():
                                            if key in ['videoUrl', 'video_url', 'playUrl', 'play_url', 'streamUrl', 'stream_url', 'url', 'src', 'source']:
                                                if isinstance(value, str) and ('.m3u8' in value or '.mp4' in value):
                                                    return value
                                            result = find_video_url(value, depth + 1)
                                            if result:
                                                return result
                                    elif isinstance(obj, list):
                                        for item in obj:
                                            result = find_video_url(item, depth + 1)
                                            if result:
                                                return result
                                    return None
                                
                                video_url = find_video_url(next_data)
                                if video_url:
                                    print(f"[DRACINEMA_STREAM] Found video URL in __NEXT_DATA__: {video_url[:150]}...")
                                    return video_url
                            except Exception as e:
                                print(f"[DRACINEMA_STREAM] Error parsing __NEXT_DATA__: {e}")
                        
                        # Method 2: Look for videoUrls JSON pattern (RapidTV/Dracinema specific)
                        video_urls_pattern = r'"videoUrls"\s*:\s*\[(.*?)\]'
                        video_urls_match = re.search(video_urls_pattern, unescaped_html, re.DOTALL)
                        if video_urls_match:
                            try:
                                # Extract the array content
                                array_content = video_urls_match.group(1)
                                # Find all URL values in the array
                                url_matches = re.findall(r'"url"\s*:\s*"([^"]+)"', array_content)
                                if url_matches:
                                    print(f"[DRACINEMA_STREAM] Found {len(url_matches)} video URLs in videoUrls array")
                                    for i, vurl in enumerate(url_matches[:3]):
                                        print(f"  [{i+1}] {vurl[:150]}...")
                                    return url_matches[0]  # Return first (usually highest quality)
                            except Exception as e:
                                print(f"[DRACINEMA_STREAM] Error parsing videoUrls: {e}")
                        
                        # Method 3: Look for video URLs in unescaped HTML
                        unescaped_html = html.replace('\\u0026', '&').replace('\\/', '/').replace('\\"', '"')
                        
                        # Try specific API patterns first
                        api_patterns = [
                            r'(https://api\.meloshot\.com/v1/play/[a-zA-Z0-9_-]+/v\.m3u8[^\s"\'<>]*)',
                            r'(https://[a-z0-9-]+\.meloshot\.com/video/[^\s"\'<>]+\.m3u8[^\s"\'<>]*)',
                            r'(https://v\.shortswave\.com/video/[^\s"\'<>]+\.m3u8[^\s"\'<>]*)',
                            r'(https://rapidtv\.timeappmarketing\.com/[^\s"\'<>]+\.m3u8[^\s"\'<>]*)',
                            r'(https://[a-zA-Z0-9.-]+/[^\s"\'<>]+\.m3u8[^\s"\'<>]*)',
                        ]
                        
                        for pattern in api_patterns:
                            matches = re.findall(pattern, unescaped_html, re.IGNORECASE)
                            if matches:
                                # Filter out image URLs
                                valid_matches = [m for m in matches if '/images?' not in m and 'logo' not in m.lower() and 'cover' not in m.lower()]
                                if valid_matches:
                                    print(f"[DRACINEMA_STREAM] Found {len(valid_matches)} video URLs via pattern matching")
                                    print(f"[DRACINEMA_STREAM] Selected URL: {valid_matches[0][:150]}...")
                                    return valid_matches[0]
                        
                        # Method 3: Generic URL search as fallback
                        all_urls = re.findall(r'(https?://[a-zA-Z0-9.-]+/[^\s"\'\\<>]+)', unescaped_html)
                        video_urls = [
                            u for u in all_urls 
                            if ('.m3u8' in u or '.mp4' in u)
                            and '/images?' not in u
                            and 'logo' not in u.lower()
                            and 'thumbnail' not in u.lower()
                            and 'cover' not in u.lower()
                            and 'poster' not in u.lower()
                            and 'github' not in u.lower()
                        ]
                        
                        if video_urls:
                            print(f"[DRACINEMA_STREAM] Found {len(video_urls)} video URLs via generic search")
                            print(f"[DRACINEMA_STREAM] First 3 URLs:")
                            for i, vurl in enumerate(video_urls[:3]):
                                print(f"  [{i+1}] {vurl[:150]}...")
                            return video_urls[0]
                        
                        print(f"[DRACINEMA_STREAM] No video URLs found - this drama may not be playable")
                    else:
                        print(f"[DRACINEMA_STREAM] Failed to fetch page - Status: {resp.status}")
        except Exception as e:
            print(f"[DRACINEMA_STREAM] Attempt {attempt+1} - Exception: {e}")
        if attempt < 2:
            await asyncio.sleep(0.5)
    
    print(f"[DRACINEMA_STREAM] All attempts failed - returning empty string")
    return ""

async def scrape_all_dracinema_collections() -> list:
    """
    Scrape ALL collections from Dracinema by extracting from Next.js data and crawling multiple pages.
    This aggressively extracts ALL available drama data from the website.
    """
    all_collections = []
    seen_ids = set()
    
    try:
        async with aiohttp.ClientSession(headers=HEADERS) as session:
            # 1. Scrape main collections page
            urls_to_scrape = [
                f"{BASE_URL}/collections",
                f"{BASE_URL}/",
            ]
            
            for url in urls_to_scrape:
                try:
                    async with session.get(url, timeout=15) as resp:
                        if resp.status == 200:
                            html = await resp.text()
                            
                            # Parse visible articles
                            soup = BeautifulSoup(html, 'html.parser')
                            articles = soup.find_all('article')
                            
                            for art in articles:
                                a_tag = art.find('a', href=True)
                                if not a_tag:
                                    continue
                                href = a_tag['href']
                                if not href.startswith('/movie/'):
                                    continue
                                
                                slug = href.replace('/movie/', '')
                                col_id = slug.split('_')[-1] if '_' in slug else slug.split('/')[-1]
                                last_dash = col_id.rfind('-')
                                if last_dash != -1:
                                    col_id = col_id[last_dash+1:]
                                
                                if col_id in seen_ids:
                                    continue
                                seen_ids.add(col_id)
                                
                                _slug_cache[col_id] = slug
                                
                                img_tag = art.find('img')
                                cover = ""
                                if img_tag:
                                    cover = img_tag.get('src') or img_tag.get('data-src') or ""
                                    
                                p_tag = art.find('p')
                                title = p_tag.get_text(strip=True) if p_tag else ""
                                if not title and img_tag:
                                    title = img_tag.get('alt', '').replace(' Full Episode Subtitle Indonesia - Dracinema', '')
                                
                                if title:
                                    all_collections.append({
                                        "categories": "Short Drama",
                                        "collection_id": str(col_id),
                                        "cover": cover,
                                        "description": f"Nonton drama pendek {title} gratis dengan subtitle Indonesia.",
                                        "is_limited_free": True,
                                        "label_hot": True,
                                        "label_new": False,
                                        "tags": ["Short Drama"],
                                        "title": title,
                                        "total_episodes": 60,
                                        "views": 100000
                                    })
                            
                            # Extract from __NEXT_DATA__ script tag
                            script_tag = soup.find('script', id='__NEXT_DATA__')
                            if script_tag and script_tag.string:
                                try:
                                    next_data = json.loads(script_tag.string)
                                    # Navigate through Next.js data structure
                                    page_props = next_data.get('props', {}).get('pageProps', {})
                                    
                                    # Look for drama lists in various possible keys
                                    possible_keys = ['dramas', 'collections', 'books', 'items', 'data', 'list']
                                    for key in possible_keys:
                                        if key in page_props and isinstance(page_props[key], list):
                                            for item in page_props[key]:
                                                book_id = item.get('originalBookId') or item.get('bookId') or item.get('id')
                                                book_name = item.get('bookName') or item.get('name') or item.get('title')
                                                cover = item.get('cover') or item.get('coverUrl') or ""
                                                
                                                if book_id and book_name and str(book_id) not in seen_ids:
                                                    seen_ids.add(str(book_id))
                                                    clean_title = re.sub(r'[^a-zA-Z0-9\s-]', '', book_name).lower()
                                                    clean_title = re.sub(r'[\s-]+', '-', clean_title).strip('-')
                                                    slug = f"{clean_title}-{book_id}"
                                                    _slug_cache[str(book_id)] = slug
                                                    
                                                    all_collections.append({
                                                        "categories": "Short Drama",
                                                        "collection_id": str(book_id),
                                                        "cover": cover,
                                                        "description": f"Nonton drama pendek {book_name} gratis dengan subtitle Indonesia.",
                                                        "is_limited_free": True,
                                                        "label_hot": False,
                                                        "label_new": True,
                                                        "tags": ["Short Drama"],
                                                        "title": book_name,
                                                        "total_episodes": 60,
                                                        "views": 100000
                                                    })
                                except Exception as e:
                                    print(f"Error parsing __NEXT_DATA__: {e}")
                            
                            # Extract from inline JSON in HTML
                            unescaped_html = html.replace('\\u0026', '&').replace('\\/', '/').replace('\\"', '"')
                            
                            # More aggressive JSON extraction patterns
                            json_patterns = [
                                r'"originalBookId"\s*:\s*"([^"]+)"[^}]*"bookName"\s*:\s*"([^"]+)"',
                                r'"bookId"\s*:\s*"([^"]+)"[^}]*"name"\s*:\s*"([^"]+)"',
                                r'"id"\s*:\s*"([^"]+)"[^}]*"title"\s*:\s*"([^"]+)"',
                            ]
                            
                            for pattern in json_patterns:
                                matches = re.findall(pattern, unescaped_html)
                                for book_id, book_name in matches:
                                    if book_id and book_name and book_id not in seen_ids:
                                        seen_ids.add(book_id)
                                        clean_title = re.sub(r'[^a-zA-Z0-9\s-]', '', book_name).lower()
                                        clean_title = re.sub(r'[\s-]+', '-', clean_title).strip('-')
                                        slug = f"{clean_title}-{book_id}"
                                        _slug_cache[book_id] = slug
                                        
                                        all_collections.append({
                                            "categories": "Short Drama",
                                            "collection_id": str(book_id),
                                            "cover": "",
                                            "description": f"Nonton drama pendek {book_name} gratis dengan subtitle Indonesia.",
                                            "is_limited_free": True,
                                            "label_hot": False,
                                            "label_new": True,
                                            "tags": ["Short Drama"],
                                            "title": book_name,
                                            "total_episodes": 60,
                                            "views": 100000
                                        })
                            
                except Exception as e:
                    print(f"Error scraping {url}: {e}")
            
            # 2. Try to scrape from all genre pages to get maximum coverage
            # Extended list of genres to maximize drama discovery
            common_genres = [
                "romansa", "balas-dendam", "ceo-bos", "modern", "perempuan",
                "kontemporer", "romantis", "identitas-tersembunyi", "keluarga",
                "pernikahan", "cinta", "selingkuh", "kaya", "miskin",
                "billionaire", "mafia", "dokter", "kampus", "sekolah",
                "cinta-sejati", "drama", "komedi", "aksi", "fantasi",
                "werewolf", "vampir", "reinkarnasi", "time-travel", "anak",
                "ibu", "ayah", "saudara", "sahabat", "ex", "mantan",
                "pertunangan", "divorced", "janda", "duda", "perjodohan",
                "arranged-marriage", "fake-relationship", "contract-marriage",
                "pregnancy", "hamil", "bayi", "anak-kembar", "twins",
                "amnesia", "accident", "misunderstanding", "betrayal",
                "loyalty", "trust", "lie", "secret", "hidden", "disguise",
                "revenge", "payback", "justice", "court", "lawyer",
                "business", "company", "office", "secretary", "assistant",
                "bodyguard", "driver", "maid", "chef", "hotel", "restaurant"
            ]
            
            for genre in common_genres:
                try:
                    genre_url = f"{BASE_URL}/genre/{genre}"
                    async with session.get(genre_url, timeout=10) as resp:
                        if resp.status == 200:
                            html = await resp.text()
                            soup = BeautifulSoup(html, 'html.parser')
                            articles = soup.find_all('article')
                            
                            for art in articles:
                                a_tag = art.find('a', href=True)
                                if not a_tag:
                                    continue
                                href = a_tag['href']
                                if not href.startswith('/movie/'):
                                    continue
                                
                                slug = href.replace('/movie/', '')
                                col_id = slug.split('_')[-1] if '_' in slug else slug.split('/')[-1]
                                last_dash = col_id.rfind('-')
                                if last_dash != -1:
                                    col_id = col_id[last_dash+1:]
                                
                                if col_id in seen_ids:
                                    continue
                                seen_ids.add(col_id)
                                
                                _slug_cache[col_id] = slug
                                
                                img_tag = art.find('img')
                                cover = img_tag.get('src') or img_tag.get('data-src') or "" if img_tag else ""
                                
                                p_tag = art.find('p')
                                title = p_tag.get_text(strip=True) if p_tag else ""
                                if not title and img_tag:
                                    title = img_tag.get('alt', '').replace(' Full Episode Subtitle Indonesia - Dracinema', '')
                                
                                if title:
                                    all_collections.append({
                                        "categories": genre.replace('-', ' ').title(),
                                        "collection_id": str(col_id),
                                        "cover": cover,
                                        "description": f"Nonton drama pendek {title} gratis dengan subtitle Indonesia.",
                                        "is_limited_free": True,
                                        "label_hot": True,
                                        "label_new": False,
                                        "tags": [genre],
                                        "title": title,
                                        "total_episodes": 60,
                                        "views": 100000
                                    })
                except Exception as e:
                    # Silent fail to avoid flooding logs with expected 404s
                    pass
            
            print(f"Scraped {len(all_collections)} total unique collections from Dracinema")
                    
    except Exception as e:
        print(f"Error scraping all Dracinema collections: {e}")
    
    return all_collections

async def get_dracinema_home(scene: int = 1, page: int = 1, count: int = 15, lang: str = "id") -> dict:
    """
    Fetch home page dramas or collections list from Dracinema with support for multiple pages.
    Now scrapes ALL available content and paginates it.
    """
    # Get all collections (cached in memory during runtime)
    if not hasattr(get_dracinema_home, '_all_collections_cache'):
        get_dracinema_home._all_collections_cache = await scrape_all_dracinema_collections()
    
    all_collections = get_dracinema_home._all_collections_cache
    
    # If cache is empty or stale, try to refresh
    if not all_collections:
        all_collections = await scrape_all_dracinema_collections()
        get_dracinema_home._all_collections_cache = all_collections
    
    # Fallback to local cache if scraping failed
    if not all_collections:
        print("Scraping returned zero items. Falling back to local cache.")
        if scene == 1:
            return load_local_cache("dracinema_home_all.json")
        else:
            return load_local_cache("dracinema_home_trending.json")
    
    # Apply pagination
    start_idx = (page - 1) * count
    end_idx = start_idx + count
    paginated_collections = all_collections[start_idx:end_idx]
    
    return {
        "collections": paginated_collections,
        "count": len(paginated_collections),
        "has_more": len(all_collections) > end_idx,
        "lang": lang,
        "next_page": page + 1 if len(all_collections) > end_idx else page,
        "page": page,
        "total_available": len(all_collections)
    }

async def scrape_dracinema_categories() -> list:
    """
    Scrape all available categories/genres from Dracinema website dynamically.
    """
    categories = []
    seen_ids = set()
    
    try:
        async with aiohttp.ClientSession(headers=HEADERS) as session:
            # Try to fetch from the main page to find genre links
            urls_to_check = [f"{BASE_URL}/", f"{BASE_URL}/collections"]
            
            for url in urls_to_check:
                try:
                    async with session.get(url, timeout=12) as resp:
                        if resp.status == 200:
                            html = await resp.text()
                            soup = BeautifulSoup(html, 'html.parser')
                            
                            # Look for links that contain /genre/
                            genre_links = soup.find_all('a', href=re.compile(r'/genre/'))
                            
                            for link in genre_links:
                                href = link['href']
                                genre_match = re.search(r'/genre/([^/?]+)', href)
                                if genre_match:
                                    category_id = genre_match.group(1)
                                    if category_id not in seen_ids:
                                        seen_ids.add(category_id)
                                        
                                        # Get category name from link text or prettify the ID
                                        name = link.get_text(strip=True)
                                        if not name:
                                            name = category_id.replace('-', ' ').title()
                                        
                                        categories.append({
                                            "category_id": category_id,
                                            "name": name,
                                            "scene": 3
                                        })
                except Exception as e:
                    print(f"Error fetching categories from {url}: {e}")
    
    except Exception as e:
        print(f"Error scraping Dracinema categories: {e}")
    
    return categories

async def get_dracinema_categories(lang: str = "id") -> dict:
    """
    Fetch list of categories from Dracinema - now dynamically scraped with expanded list.
    """
    # Try to scrape categories dynamically
    dynamic_categories = await scrape_dracinema_categories()
    
    # Base categories (fallback + common ones)
    base_categories = [
        {"category_id": "romansa", "name": "Romansa", "scene": 3},
        {"category_id": "balas-dendam", "name": "Balas Dendam", "scene": 3},
        {"category_id": "ceo-bos", "name": "CEO / Bos", "scene": 3},
        {"category_id": "modern", "name": "Modern", "scene": 3},
        {"category_id": "perempuan", "name": "Perempuan", "scene": 3},
        {"category_id": "kontemporer", "name": "Kontemporer", "scene": 3},
        {"category_id": "romantis", "name": "Romantis", "scene": 3},
        {"category_id": "identitas-tersembunyi", "name": "Identitas Tersembunyi", "scene": 3},
        {"category_id": "pahlawan-wanita-kuat", "name": "Pahlawan Wanita Kuat", "scene": 3},
        {"category_id": "keluarga", "name": "Keluarga", "scene": 3},
        {"category_id": "ambisius", "name": "Ambisius", "scene": 3},
        {"category_id": "pengkhianatan", "name": "Pengkhianatan", "scene": 3},
        {"category_id": "drama-pendek", "name": "Drama Pendek", "scene": 3},
        {"category_id": "cinta", "name": "Cinta", "scene": 3},
        {"category_id": "aksi", "name": "Aksi", "scene": 3},
        {"category_id": "komedi", "name": "Komedi", "scene": 3},
        {"category_id": "fantasi", "name": "Fantasi", "scene": 3},
        {"category_id": "misteri", "name": "Misteri", "scene": 3},
        {"category_id": "thriller", "name": "Thriller", "scene": 3},
        {"category_id": "drama", "name": "Drama", "scene": 3},
        {"category_id": "slice-of-life", "name": "Slice of Life", "scene": 3},
        {"category_id": "kehidupan-kampus", "name": "Kehidupan Kampus", "scene": 3},
        {"category_id": "pernikahan", "name": "Pernikahan", "scene": 3},
        {"category_id": "kesempatan-kedua", "name": "Kesempatan Kedua", "scene": 3},
        {"category_id": "kaya-miskin", "name": "Kaya & Miskin", "scene": 3},
        {"category_id": "anak-tertukar", "name": "Anak Tertukar", "scene": 3},
        {"category_id": "perjodohan", "name": "Perjodohan", "scene": 3},
        {"category_id": "cinta-segitiga", "name": "Cinta Segitiga", "scene": 3},
        {"category_id": "beda-status", "name": "Beda Status", "scene": 3},
        {"category_id": "pewaris", "name": "Pewaris", "scene": 3},
    ]
    
    # Merge dynamic and base categories, removing duplicates
    seen_ids = set()
    merged_categories = []
    
    # Add dynamic categories first (higher priority)
    for cat in dynamic_categories:
        if cat["category_id"] not in seen_ids:
            seen_ids.add(cat["category_id"])
            merged_categories.append(cat)
    
    # Add base categories that aren't already included
    for cat in base_categories:
        if cat["category_id"] not in seen_ids:
            seen_ids.add(cat["category_id"])
            merged_categories.append(cat)
    
    return {
        "categories": merged_categories,
        "lang": lang,
        "total_categories": len(merged_categories)
    }

async def scrape_all_from_category(category_id: str) -> list:
    """
    Scrape ALL collections from a specific Dracinema category/genre page.
    """
    url = f"{BASE_URL}/genre/{category_id}"
    
    all_collections = []
    seen_ids = set()
    
    try:
        async with aiohttp.ClientSession(headers=HEADERS) as session:
            async with session.get(url, timeout=15) as resp:
                if resp.status == 200:
                    html = await resp.text()
                    soup = BeautifulSoup(html, 'html.parser')
                    articles = soup.find_all('article')
                    
                    for art in articles:
                        a_tag = art.find('a', href=True)
                        if not a_tag:
                            continue
                        href = a_tag['href']
                        if not href.startswith('/movie/'):
                            continue
                        
                        slug = href.replace('/movie/', '')
                        col_id = slug.split('_')[-1] if '_' in slug else slug.split('/')[-1]
                        last_dash = col_id.rfind('-')
                        if last_dash != -1:
                            col_id = col_id[last_dash+1:]
                        
                        if col_id in seen_ids:
                            continue
                        seen_ids.add(col_id)
                        
                        _slug_cache[col_id] = slug
                        
                        img_tag = art.find('img')
                        cover = ""
                        if img_tag:
                            cover = img_tag.get('src') or img_tag.get('data-src') or ""
                            
                        p_tag = art.find('p')
                        title = p_tag.get_text(strip=True) if p_tag else ""
                        if not title and img_tag:
                            title = img_tag.get('alt', '').replace(' Full Episode Subtitle Indonesia - Dracinema', '')
                        
                        if title:
                            all_collections.append({
                                "categories": category_id.replace('-', ' ').title(),
                                "collection_id": str(col_id),
                                "cover": cover,
                                "description": f"Nonton drama pendek {title} gratis dengan subtitle Indonesia.",
                                "is_limited_free": True,
                                "label_hot": True,
                                "label_new": False,
                                "tags": [category_id],
                                "title": title,
                                "total_episodes": 60,
                                "views": 100000
                            })
                    
                    print(f"Scraped {len(all_collections)} collections from category '{category_id}'")
                    
    except Exception as e:
        print(f"Error scraping category {category_id}: {e}")
    
    return all_collections

async def get_dracinema_browse_category(category_id: str, page: int = 1, count: int = 15, lang: str = "id") -> dict:
    """
    Browse a specific category / genre page from Dracinema with pagination support.
    Now scrapes ALL available content from the category and paginates it.
    """
    # Create a cache key for this category
    cache_key = f"_category_{category_id}_cache"
    
    # Check if we have cached data for this category
    if not hasattr(get_dracinema_browse_category, cache_key):
        collections = await scrape_all_from_category(category_id)
        setattr(get_dracinema_browse_category, cache_key, collections)
    else:
        collections = getattr(get_dracinema_browse_category, cache_key)
    
    # If cache is empty, try to refresh
    if not collections:
        collections = await scrape_all_from_category(category_id)
        setattr(get_dracinema_browse_category, cache_key, collections)
    
    if not collections:
        print(f"Category browse {category_id} returned empty. Returning empty list.")
        return {
            "category_id": category_id,
            "collections": [],
            "lang": lang,
            "page": page,
            "has_more": False,
            "total_available": 0
        }
    
    # Apply pagination
    start_idx = (page - 1) * count
    end_idx = start_idx + count
    paginated_collections = collections[start_idx:end_idx]
    
    return {
        "category_id": category_id,
        "collections": paginated_collections,
        "lang": lang,
        "page": page,
        "count": len(paginated_collections),
        "has_more": len(collections) > end_idx,
        "next_page": page + 1 if len(collections) > end_idx else page,
        "total_available": len(collections)
    }
