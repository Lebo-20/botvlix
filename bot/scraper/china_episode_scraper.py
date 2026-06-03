import aiohttp
import base64
from bs4 import BeautifulSoup
import re

HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/115.0.0.0 Safari/537.36'
}

async def fetch_china_episode_sources(episode_id: str) -> list:
    """
    Fetch and decode player iframe servers for a C-Drama episode.
    """
    url_cookie_setter = "http://45.11.57.199/series/?verify_human=1"
    url_episode = f"http://45.11.57.199/{episode_id}/"
    
    max_retries = 3
    html = ""
    for attempt in range(max_retries):
        jar = aiohttp.CookieJar(unsafe=True)
        timeout_sec = 10 + (attempt * 5)
        try:
            async with aiohttp.ClientSession(headers=HEADERS, cookie_jar=jar) as session:
                # Step 1: Set cookie
                try:
                    async with session.get(url_cookie_setter, timeout=timeout_sec) as resp1:
                        await resp1.text()
                except Exception as e:
                    print(f"[Attempt {attempt+1}] Error setting cookie: {e}")
                    
                # Step 2: Fetch episode HTML
                async with session.get(url_episode, timeout=timeout_sec) as resp2:
                    if resp2.status == 200:
                        html = await resp2.text()
                        if html:
                            break
                    else:
                        print(f"[Attempt {attempt+1}] Non-200 status: {resp2.status}")
        except Exception as e:
            print(f"[Attempt {attempt+1}/{max_retries}] Error fetching episode details: {e}")
            if attempt < max_retries - 1:
                import asyncio
                await asyncio.sleep(1 + attempt)
        
    if not html:
        return []
        
    soup = BeautifulSoup(html, 'html.parser')
    select_mirror = soup.find('select', class_='mirror')
    
    sources = []
    if select_mirror:
        options = select_mirror.find_all('option')
        for opt in options:
            val = opt.get('value', '')
            name = opt.text.strip()
            if val and name and "pilih" not in name.lower():
                try:
                    # Base64 decode
                    decoded = base64.b64decode(val.encode('utf-8')).decode('utf-8', errors='ignore')
                    # Extract iframe src
                    iframe_match = re.search(r'src="([^"]+)"', decoded, re.IGNORECASE)
                    if not iframe_match:
                        iframe_match = re.search(r"src='([^']+)'", decoded, re.IGNORECASE)
                    if iframe_match:
                        sources.append({
                            "name": name,
                            "iframe_url": iframe_match.group(1)
                        })
                except Exception as e:
                    print(f"Error decoding mirror value: {e}")
                    
    # Fallback: check if there is an iframe already on the page
    if not sources:
        iframe_tags = soup.find_all('iframe')
        for idx, iframe in enumerate(iframe_tags):
            src = iframe.get('src')
            if src and not src.startswith("about:") and "google" not in src:
                sources.append({
                    "name": f"Server {idx+1}",
                    "iframe_url": src
                })
                
    return sources
