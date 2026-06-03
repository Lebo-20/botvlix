import aiohttp
import urllib.parse
from bs4 import BeautifulSoup
import re

HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/115.0.0.0 Safari/537.36'
}

async def fetch_china_drama_detail(drama_id: str) -> dict:
    """
    Fetch and parse details for a Chinese drama.
    Bypasses human check and extracts title, poster, specs, and episodes.
    """
    url_cookie_setter = "http://45.11.57.199/series/?verify_human=1"
    url_detail = f"http://45.11.57.199/{drama_id}/"
    
    max_retries = 3
    html = ""
    for attempt in range(max_retries):
        jar = aiohttp.CookieJar(unsafe=True)
        timeout_sec = 10 + (attempt * 5)  # 10s, 15s, 20s
        try:
            async with aiohttp.ClientSession(headers=HEADERS, cookie_jar=jar) as session:
                # Step 1: Set cookie
                try:
                    async with session.get(url_cookie_setter, timeout=timeout_sec) as resp1:
                        await resp1.text()
                except Exception as e:
                    print(f"[Attempt {attempt+1}] Error setting cookie: {e}")
                    
                # Step 2: Fetch detail
                async with session.get(url_detail, timeout=timeout_sec) as resp2:
                    if resp2.status == 200:
                        html = await resp2.text()
                        if html:
                            break
                    else:
                        print(f"[Attempt {attempt+1}] Non-200 status: {resp2.status}")
        except Exception as e:
            print(f"[Attempt {attempt+1}/{max_retries}] Error fetching drama detail: {e}")
            if attempt < max_retries - 1:
                import asyncio
                await asyncio.sleep(1 + attempt)  # Brief backoff
        
    if not html:
        return {}
        
    soup = BeautifulSoup(html, 'html.parser')
    
    # 1. Title
    title_tag = soup.find('h1', class_='entry-title')
    title = title_tag.text.strip().replace('\ufffd', '') if title_tag else drama_id.replace('-', ' ').title()
    
    # Clean title from common suffix
    for suffix in ["Subtitle Indonesia", "Sub Indo", "Indo Sub"]:
        if title.endswith(suffix):
            title = title[:-len(suffix)].strip()
            
    # 2. Poster
    poster = ""
    thumb_div = soup.find('div', class_='thumb')
    if thumb_div:
        img = thumb_div.find('img')
        if img:
            poster = img.get('src') or img.get('data-lazy-src') or ""
    if poster and poster.startswith("//"):
        poster = "https:" + poster
        
    # 3. Synopsis / Description
    synopsis = ""
    desc_div = soup.find('div', class_='entry-content') or soup.find(class_='synopsis')
    if desc_div:
        p_tags = desc_div.find_all('p')
        if p_tags:
            synopsis = "\n\n".join([p.text.strip() for p in p_tags if p.text.strip() and not p.find('span') and not p.find('a')])
        if not synopsis:
            synopsis = desc_div.text.strip()
            
    # Clean synopsis from promotional texts
    if "Tonton streaming" in synopsis:
        parts = synopsis.split("Tonton streaming")
        synopsis = parts[0].strip()
        
    # 4. Specifications/Info content
    status = "Ongoing"
    country = "China"
    genres = []
    cast = ""
    studio = ""
    score = "N/A"
    year = "N/A"
    
    info_div = soup.find(class_='info-content') or soup.find(class_='spe')
    if info_div:
        info_text = info_div.text.strip()
        
        status_match = re.search(r'Status:\s*([^\n\r]+)', info_text, re.IGNORECASE)
        if status_match:
            status = status_match.group(1).split()[0].strip()
            
        country_match = re.search(r'Negara:\s*([^\n\r]+)', info_text, re.IGNORECASE)
        if country_match:
            country = country_match.group(1).split()[0].strip()
            
        score_match = re.search(r'Rating:\s*([^\n\r]+)', info_text, re.IGNORECASE)
        if score_match:
            score = score_match.group(1).split()[0].strip()
            
        year_match = re.search(r'Dirilis:\s*([A-Za-z]+ \d+, \d{4}|\d{4})', info_text, re.IGNORECASE)
        if year_match:
            year_digits = re.search(r'\d{4}', year_match.group(1))
            if year_digits:
                year = year_digits.group(0)
                
        cast_match = re.search(r'Artis:\s*([^\n\r]+)', info_text, re.IGNORECASE)
        if cast_match:
            cast = cast_match.group(1).strip()
            
        network_match = re.search(r'Network:\s*([^\n\r]+)', info_text, re.IGNORECASE)
        if network_match:
            studio = network_match.group(1).split()[0].strip()
            
    # Parse Genres
    genre_links = soup.find_all('a', href=re.compile(r'/genres/'))
    for gl in genre_links:
        g_name = gl.text.strip()
        if g_name and g_name not in genres:
            genres.append(g_name)
            
    if not genres and info_div:
        genre_match = re.search(r'Genre:\s*([^\n\r]+)', info_div.text, re.IGNORECASE)
        if genre_match:
            genres = [g.strip() for g in genre_match.group(1).split(',')]

    # 5. Chinese Title
    china_title = ""
    china_match = re.search(r'\b[\u4e00-\u9fff]+\b', title)
    if china_match:
        china_title = china_match.group(0)
    else:
        china_match_syn = re.search(r'([\u4e00-\u9fff]{2,10})', synopsis)
        if china_match_syn:
            china_title = china_match_syn.group(1)

    # 6. Parse Episodes List
    episodes = []
    eplister = soup.find(class_='eplister')
    if eplister:
        li_items = eplister.find_all('li')
        for li in li_items:
            a_tag = li.find('a')
            if a_tag:
                href = a_tag.get('href', '')
                parsed_ep_url = urllib.parse.urlparse(href)
                ep_slug = parsed_ep_url.path.strip('/')
                if not ep_slug:
                    continue
                
                epl_num = li.find(class_='epl-num')
                ep_num_str = epl_num.text.strip() if epl_num else "1"
                
                episodes.append({
                    "id": ep_slug,
                    "title": ep_num_str,
                    "url": href
                })
                
    # Sort episodes ascendingly
    def get_sort_key(ep):
        # Handle decimal episodes like 1.5 or previews
        title_val = ep["title"]
        try:
            return (0, float(title_val))
        except ValueError:
            # Check if it starts with digit
            dig = re.match(r'^\d+', title_val)
            if dig:
                return (0, float(dig.group(0)))
            return (1, title_val)
            
    episodes.sort(key=get_sort_key)
    
    # Season is 1 by default
    seasons = [{
        "id": 1,
        "title": "Season 1",
        "is_active": True,
        "website_param": drama_id
    }]

    return {
        "id": drama_id,
        "name": title,
        "china_title": china_title or title,
        "score": score,
        "genres": genres,
        "cover_vertical": poster,
        "cover_horizontal": poster,
        "description": synopsis,
        "category": 1,
        "status": status,
        "country": country,
        "cast": cast,
        "studio": studio,
        "year": year,
        "seasons": seasons,
        "episodes": episodes
    }
