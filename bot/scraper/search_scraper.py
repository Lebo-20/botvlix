import aiohttp
import json
import re
import urllib.parse
from bs4 import BeautifulSoup

HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/115.0.0.0 Safari/537.36',
    'Accept-Language': 'en-US,en;q=0.9,id;q=0.8'
}

async def search_veraflix(query: str, locale: str = 'en') -> list:
    """
    Search films/dramas on Veraflix for a given query and locale.
    Returns list of matching items.
    """
    safe_locale = locale if locale in ['en', 'zh_CN', 'zh_TW', 'in_ID', 'ms', 'th', 'vi', 'es', 'pt', 'fr', 'ar'] else 'en'
    encoded_query = urllib.parse.quote(query)
    url = f"https://h5.veraflix.com/{safe_locale}/search?keyword={encoded_query}"
    
    async with aiohttp.ClientSession(headers=HEADERS) as session:
        try:
            async with session.get(url, timeout=10) as response:
                if response.status != 200:
                    return []
                html = await response.text()
        except Exception as e:
            print(f"Error searching Veraflix: {e}")
            return []
            
    soup = BeautifulSoup(html, 'lxml')
    script_tag = soup.find('script', id='__NEXT_DATA__')
    if not script_tag:
        return []
        
    try:
        data = json.loads(script_tag.string)
        page_props = data.get("props", {}).get("pageProps", {})
        search_res = page_props.get("searchRes", [])
        
        results = []
        for item in search_res:
            item_id = item.get("id")
            name = item.get("name")
            if not name:
                continue
            cover = item.get("coverVerticalUrl")
            website_param = item.get("websiteParam", "")
            domain_type = item.get("domainType", 1) # 1 = drama (series), 0 = movie
            
            # Map type to drama/movie
            media_type = "drama" if domain_type == 1 else "movie"
            
            # Clean cover URL if it starts with //
            if cover and cover.startswith("//"):
                cover = "https:" + cover
                
            results.append({
                "id": item_id,
                "name": name,
                "cover": cover,
                "website_param": website_param,
                "type": media_type,
                "detail_url": f"https://h5.veraflix.com/{safe_locale}/detail/{media_type}/{website_param}"
            })
        return results
    except Exception as e:
        print(f"Error parsing search results JSON: {e}")
        return []
