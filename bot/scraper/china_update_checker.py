import aiohttp
import urllib.parse
from bs4 import BeautifulSoup
import re

HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/115.0.0.0 Safari/537.36'
}

async def check_china_drama_updates() -> list:
    """
    Fetch recently updated Chinese dramas from the Oppadrama filtered list.
    """
    url_cookie_setter = "http://45.11.57.199/series/?verify_human=1"
    url_updates = "http://45.11.57.199/series/?country%5B%5D=china&type=Drama&order=update"
    
    jar = aiohttp.CookieJar(unsafe=True)
    async def fetch_with_cookies(session):
        # Step 1: Set cookie
        try:
            async with session.get(url_cookie_setter, timeout=10) as resp1:
                await resp1.text()
        except Exception as e:
            print(f"Error setting cookie: {e}")
            
        # Step 2: Fetch updates
        try:
            async with session.get(url_updates, timeout=10) as resp2:
                if resp2.status != 200:
                    return ""
                return await resp2.text()
        except Exception as e:
            print(f"Error fetching updates: {e}")
            return ""

    async with aiohttp.ClientSession(headers=HEADERS, cookie_jar=jar) as session:
        html = await fetch_with_cookies(session)
        
    if not html:
        return []
        
    soup = BeautifulSoup(html, 'html.parser')
    articles = soup.find_all('article', class_='bs')
    
    updates = []
    for item in articles:
        a_tag = item.find('a', class_='tip')
        if a_tag:
            title = a_tag.get('title', '').replace('\ufffd', '').strip()
            href = a_tag.get('href', '')
            
            # Clean title
            for suffix in ["Subtitle Indonesia", "Sub Indo", "Indo Sub"]:
                if title.endswith(suffix):
                    title = title[:-len(suffix)].strip()
            
            # Extract slug
            parsed_url = urllib.parse.urlparse(href)
            slug = parsed_url.path.strip('/')
            if not slug:
                continue
                
            epx_tag = item.find('span', class_='epx')
            epx_text = epx_tag.text.strip() if epx_tag else ""
            
            # Parse latest episode number from text
            latest_ep = 1
            ep_match = re.search(r'\d+', epx_text)
            if ep_match:
                latest_ep = int(ep_match.group(0))
                
            img_tag = item.find('img')
            poster = img_tag.get('src') if img_tag else ""
            if poster and poster.startswith("//"):
                poster = "https:" + poster
                
            updates.append({
                "id": slug,
                "title": title,
                "latest_episode": latest_ep,
                "epx_text": epx_text,
                "poster": poster,
                "link": href
            })
            
    return updates
