import asyncio
import aiohttp
import re

async def test():
    url = 'https://www.dracinema.com/play/anak-hilang-pulang-tahta-rt_2046768621292212225/1'
    headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'}
    
    async with aiohttp.ClientSession() as s:
        async with s.get(url, headers=headers, timeout=10, ssl=False) as r:
            html = await r.text()
            
            print("=== SEARCHING FOR videoUrl CONTEXT ===")
            # Find all occurrences of videoUrl with surrounding context
            matches = re.finditer(r'.{0,200}videoUrl.{0,200}', html, re.IGNORECASE)
            for i, match in enumerate(matches):
                print(f"\n[{i+1}] {match.group(0)}")
                
            print("\n\n=== SEARCHING FOR ENCODED/OBFUSCATED DATA ===")
            # Look for base64 or encrypted strings
            base64_matches = re.findall(r'([A-Za-z0-9+/]{100,}={0,2})', html)
            print(f"Found {len(base64_matches)} potential base64 strings")
            if base64_matches:
                print(f"First one (100 chars): {base64_matches[0][:100]}")

asyncio.run(test())
