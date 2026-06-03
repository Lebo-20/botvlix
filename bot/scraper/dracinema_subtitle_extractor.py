import aiohttp
import re
import json
import asyncio
from bs4 import BeautifulSoup

BASE_URL = "https://www.dracinema.com"
HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/115.0.0.0 Safari/537.36',
}

async def fetch_dracinema_subtitles(collection_id: str, slug: str, episode_num: int) -> list:
    """
    Fetch subtitle files from Dracinema play page.
    Returns list of subtitle dictionaries with title, language, and url.
    """
    url = f"{BASE_URL}/play/{slug}/{episode_num}"
    subtitles = []
    
    try:
        async with aiohttp.ClientSession(headers=HEADERS) as session:
            async with session.get(url, timeout=12) as resp:
                if resp.status == 200:
                    html = await resp.text()
                    
                    # Unescape HTML / JSON entities for easier parsing
                    unescaped_html = html.replace('\\u0026', '&').replace('\\/', '/').replace('\\"', '"').replace('\\\\', '\\')
                    
                    # Method 1: Check for JSON subtitle arrays in the unescaped html
                    # e.g., "subtitle": [ ... ]
                    found_sub_items = []
                    
                    # Pattern for "subtitle": [...] or "subtitles": [...]
                    array_matches = re.findall(r'"subtitle[s]?":\s*(\[[^\]]*?\])', unescaped_html, re.IGNORECASE)
                    for array_str in array_matches:
                        try:
                            # Try to parse it as JSON list
                            items = json.loads(array_str)
                            if isinstance(items, list):
                                for item in items:
                                    if isinstance(item, dict):
                                        sub_url = item.get("url") or item.get("src")
                                        if sub_url and sub_url.startswith("http"):
                                            found_sub_items.append(item)
                        except Exception:
                            # If JSON parsing fails, use regex to extract dicts inside the list
                            dict_matches = re.findall(r'(\{[^{}]*?\})', array_str)
                            for d_str in dict_matches:
                                try:
                                    item = json.loads(d_str)
                                    sub_url = item.get("url") or item.get("src")
                                    if sub_url and sub_url.startswith("http"):
                                        found_sub_items.append(item)
                                except Exception:
                                    pass

                    # Process found JSON subtitle items
                    for item in found_sub_items:
                        sub_url = item.get("url") or item.get("src")
                        title = item.get("name") or item.get("label") or item.get("title") or ""
                        lang = item.get("lang") or item.get("language") or item.get("srclang") or ""
                        
                        # Normalize title and language
                        url_lower = sub_url.lower()
                        language = "id"
                        if lang:
                            language = lang.lower().replace("_", "-").split("-")[0]
                        else:
                            if any(x in url_lower for x in ['_id', '-id', '/id/', 'indonesia', 'indo']):
                                language = "id"
                            elif any(x in url_lower for x in ['_en', '-en', '/en/', 'english']):
                                language = "en"
                            elif any(x in url_lower for x in ['_zh', '-zh', '/zh/', 'chinese', 'mandarin']):
                                language = "zh"
                            elif any(x in url_lower for x in ['_ms', '-ms', '/ms/', 'malay']):
                                language = "ms"
                            elif any(x in url_lower for x in ['_th', '-th', '/th/', 'thai']):
                                language = "th"
                            elif any(x in url_lower for x in ['_vi', '-vi', '/vi/', 'vietnam']):
                                language = "vi"
                                
                        if not title:
                            lang_titles = {
                                "id": "Bahasa Indonesia",
                                "en": "English",
                                "zh": "中文",
                                "ms": "Bahasa Melayu",
                                "th": "ภาษาไทย",
                                "vi": "Tiếng Việt"
                            }
                            title = lang_titles.get(language, "Unknown Subtitle")
                            
                        subtitles.append({
                            "title": title,
                            "language": language,
                            "url": sub_url
                        })

                    # Method 2: Check for single string subtitle URL pattern
                    # e.g., "subtitle": "https://..."
                    string_matches = re.findall(r'"subtitle[s]?":\s*"([^"]+?)"', unescaped_html, re.IGNORECASE)
                    for sub_url in string_matches:
                        if sub_url.startswith("http") and not any(sub["url"] == sub_url for sub in subtitles):
                            # Language detection
                            url_lower = sub_url.lower()
                            language = "id"
                            title = "Bahasa Indonesia"
                            if any(x in url_lower for x in ['_en', '-en', '/en/', 'english']):
                                language = "en"
                                title = "English"
                            elif any(x in url_lower for x in ['_zh', '-zh', '/zh/', 'chinese', 'mandarin']):
                                language = "zh"
                                title = "中文"
                            elif any(x in url_lower for x in ['_ms', '-ms', '/ms/', 'malay']):
                                language = "ms"
                                title = "Bahasa Melayu"
                            elif any(x in url_lower for x in ['_th', '-th', '/th/', 'thai']):
                                language = "th"
                                title = "ภาษาไทย"
                            elif any(x in url_lower for x in ['_vi', '-vi', '/vi/', 'vietnam']):
                                language = "vi"
                                title = "Tiếng Việt"
                                
                            subtitles.append({
                                "title": title,
                                "language": language,
                                "url": sub_url
                            })

                    # Method 3: Fallback regex patterns scanning the entire HTML for .vtt / .srt URLs
                    # only if no subtitles were found yet
                    if not subtitles:
                        subtitle_patterns = [
                            r'(https?://[a-zA-Z0-9.-]+?/[^\s"\'\\<>]*?\.vtt)',
                            r'(https?://[a-zA-Z0-9.-]+?/[^\s"\'\\<>]*?\.srt)',
                            r'(https?://[a-zA-Z0-9.-]+?/[^\s"\'\\<>]*?subtitle[^\s"\'\\<>]*)',
                            r'(https?://[a-zA-Z0-9.-]+?/[^\s"\'\\<>]*?caption[^\s"\'\\<>]*)',
                        ]
                        
                        found_urls = set()
                        for pattern in subtitle_patterns:
                            matches = re.findall(pattern, unescaped_html, re.IGNORECASE)
                            found_urls.update(matches)
                            
                        for sub_url in found_urls:
                            language = "id"
                            title = "Bahasa Indonesia"
                            url_lower = sub_url.lower()
                            if any(x in url_lower for x in ['_en', '-en', '/en/', 'english']):
                                language = "en"
                                title = "English"
                            elif any(x in url_lower for x in ['_zh', '-zh', '/zh/', 'chinese', 'mandarin']):
                                language = "zh"
                                title = "中文"
                            elif any(x in url_lower for x in ['_ms', '-ms', '/ms/', 'malay']):
                                language = "ms"
                                title = "Bahasa Melayu"
                            elif any(x in url_lower for x in ['_th', '-th', '/th/', 'thai']):
                                language = "th"
                                title = "ภาษาไทย"
                            elif any(x in url_lower for x in ['_vi', '-vi', '/vi/', 'vietnam']):
                                language = "vi"
                                title = "Tiếng Việt"
                                
                            subtitles.append({
                                "title": title,
                                "language": language,
                                "url": sub_url
                            })

                    # Remove duplicates based on language
                    seen_languages = set()
                    unique_subtitles = []
                    for sub in subtitles:
                        if sub["language"] not in seen_languages:
                            seen_languages.add(sub["language"])
                            unique_subtitles.append(sub)
                    subtitles = unique_subtitles
                    
    except Exception as e:
        print(f"Error fetching Dracinema subtitles for {collection_id} ep {episode_num}: {e}")
        
    return subtitles
