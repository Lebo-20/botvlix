import asyncio
import aiohttp
import re
import json

async def test():
    url = 'https://www.dracinema.com/play/anak-hilang-pulang-tahta-rt_2046768621292212225/1'
    headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'}
    
    async with aiohttp.ClientSession() as s:
        async with s.get(url, headers=headers, timeout=10, ssl=False) as r:
            html = await r.text()
            
            print("=== HTML LENGTH ===")
            print(f"Total length: {len(html)} chars")
            
            print("\n=== SEARCHING FOR __NEXT_DATA__ ===")
            match = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.DOTALL)
            if match:
                print("Found __NEXT_DATA__: YES")
                try:
                    data = json.loads(match.group(1))
                    print(f"JSON keys: {list(data.keys())}")
                except Exception as e:
                    print(f"Error parsing JSON: {e}")
            else:
                print("Found __NEXT_DATA__: NO")
            
            print("\n=== SEARCHING FOR VIDEO PATTERNS ===")
            print(f"Contains '.m3u8': {'.m3u8' in html}")
            print(f"Contains '.mp4': {'.mp4' in html}")
            print(f"Contains 'videoUrl': {'videoUrl' in html or 'video_url' in html}")
            print(f"Contains 'playUrl': {'playUrl' in html or 'play_url' in html}")
            print(f"Contains 'streamUrl': {'streamUrl' in html or 'stream_url' in html}")
            
            print("\n=== SEARCHING FOR API ENDPOINTS ===")
            api_matches = re.findall(r'(https://api\.[a-z]+\.com/[^\s"\'<>]+)', html)
            print(f"Found {len(api_matches)} API URLs")
            for i, api in enumerate(api_matches[:5]):
                print(f"  [{i+1}] {api}")

asyncio.run(test())
