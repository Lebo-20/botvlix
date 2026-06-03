import aiohttp
import urllib.parse
from bs4 import BeautifulSoup

HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/115.0.0.0 Safari/537.36'
}

async def search_china_drama(query: str) -> list:
    """
    Search Chinese dramas on Oppadrama.
    Bypasses human check verification and returns list of matching items.
    """
    url_cookie_setter = "http://45.11.57.199/series/?verify_human=1"
    url_search = f"http://45.11.57.199/?s={urllib.parse.quote(query)}"
    
    jar = aiohttp.CookieJar(unsafe=True)
    async def fetch_with_cookies(session):
        # Step 1: Set cookie
        try:
            async with session.get(url_cookie_setter, timeout=10) as resp1:
                await resp1.text()
        except Exception as e:
            print(f"Error setting cookie: {e}")
            
        # Step 2: Perform search
        try:
            async with session.get(url_search, timeout=10) as resp2:
                if resp2.status != 200:
                    return ""
                return await resp2.text()
        except Exception as e:
            print(f"Error performing search: {e}")
            return ""

    async with aiohttp.ClientSession(headers=HEADERS, cookie_jar=jar) as session:
        html = await fetch_with_cookies(session)
        
    if not html:
        return []
        
    soup = BeautifulSoup(html, 'html.parser')
    articles = soup.find_all('article', class_='bs')
    
    results = []
    for item in articles:
        a_tag = item.find('a', class_='tip')
        if a_tag:
            title = a_tag.get('title', '').replace('\ufffd', '').strip()
            href = a_tag.get('href', '')
            
            # Extract drama_id (slug) from link
            parsed_url = urllib.parse.urlparse(href)
            slug = parsed_url.path.strip('/')
            if not slug:
                continue
                
            typez_tag = item.find('div', class_='typez')
            media_type = typez_tag.text.strip().lower() if typez_tag else "drama"
            
            epx_tag = item.find('span', class_='epx')
            status = epx_tag.text.strip() if epx_tag else "Ongoing"
            
            img_tag = item.find('img')
            poster = img_tag.get('src') if img_tag else ""
            if poster and poster.startswith("//"):
                poster = "https:" + poster
                
            # Append [SUB IDN] to the title as required by user!
            display_title = f"{title} [SUB IDN]"
            
            results.append({
                "id": slug,
                "name": display_title,
                "raw_name": title,
                "cover": poster,
                "website_param": slug,
                "type": "china",
                "status": status,
                "detail_url": href
            })
            
    return results
