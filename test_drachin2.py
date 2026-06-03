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
            
            print("=== SEARCHING FOR DRAMA CARDS ===")
            soup = BeautifulSoup(html, 'html.parser')
            
            # Look for common drama listing patterns
            divs_with_links = soup.find_all('div', class_=re.compile('card|item|movie|drama', re.I))
            print(f"Found {len(divs_with_links)} divs with card/item/movie/drama classes")
            
            # Look for all images
            images = soup.find_all('img')
            print(f"\nFound {len(images)} images")
            if images:
                for i, img in enumerate(images[:5]):
                    print(f"[{i+1}] src: {img.get('src', 'N/A')[:80]}")
                    print(f"    alt: {img.get('alt', 'N/A')[:50]}")
            
            # Look for all links
            all_links = soup.find_all('a', href=True)
            print(f"\nFound {len(all_links)} links total")
            
            # Filter links that might be drama links
            potential_drama_links = []
            for link in all_links:
                href = link['href']
                if any(pattern in href for pattern in ['/drama/', '/movie/', '/play/', '/detail/', '/watch/']):
                    potential_drama_links.append(href)
            
            print(f"Potential drama links: {len(potential_drama_links)}")
            for i, link in enumerate(potential_drama_links[:5]):
                print(f"  [{i+1}] {link}")
            
            # Check if it's using React/Vue
            print("\n=== CHECKING JAVASCRIPT FRAMEWORKS ===")
            print(f"Has React: {'react' in html.lower()}")
            print(f"Has Vue: {'vue' in html.lower()}")
            print(f"Has Next: {'_next' in html.lower()}")
            
            # Look for API endpoints in scripts
            print("\n=== SEARCHING FOR API ENDPOINTS ===")
            api_matches = re.findall(r'(https?://[a-z0-9.-]+/api/[^\s"\'<>]+)', html, re.I)
            print(f"Found {len(api_matches)} API endpoints")
            for i, api in enumerate(list(set(api_matches))[:5]):
                print(f"  [{i+1}] {api}")

asyncio.run(test())
