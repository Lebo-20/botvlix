import asyncio
import aiohttp
import re
from bs4 import BeautifulSoup

async def test():
    url = 'https://drachin.vip/'
    headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'}
    
    async with aiohttp.ClientSession() as s:
        async with s.get(url, headers=headers, timeout=15, ssl=False) as r:
            html = await r.text()
            
            print("=== ANALYZING DRACHIN.VIP ===")
            print(f"Status: {r.status}")
            print(f"HTML length: {len(html)} chars")
            
            soup = BeautifulSoup(html, 'html.parser')
            
            # Look for drama items
            print("\n=== SEARCHING FOR DRAMA ITEMS ===")
            articles = soup.find_all('article')
            print(f"Found {len(articles)} article tags")
            
            if articles:
                for i, art in enumerate(articles[:3]):
                    a_tag = art.find('a', href=True)
                    if a_tag:
                        print(f"\n[{i+1}] Link: {a_tag['href']}")
                        img = art.find('img')
                        if img:
                            print(f"    Image: {img.get('src', 'N/A')[:100]}")
                        p_tag = art.find('p')
                        if p_tag:
                            print(f"    Title: {p_tag.get_text(strip=True)}")
            
            # Check for Next.js data
            print("\n=== CHECKING FOR __NEXT_DATA__ ===")
            script_tag = soup.find('script', id='__NEXT_DATA__')
            print(f"Has __NEXT_DATA__: {script_tag is not None}")
            
            # Check URL patterns
            print("\n=== URL PATTERNS ===")
            all_links = soup.find_all('a', href=True)
            movie_links = [a['href'] for a in all_links if '/movie/' in a['href']]
            print(f"Found {len(movie_links)} movie links")
            if movie_links:
                print(f"Sample: {movie_links[0]}")

asyncio.run(test())
