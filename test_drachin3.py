import asyncio
import aiohttp
import re
import json

async def test():
    # Try to find API by looking at common endpoints
    base_url = 'https://drachin.vip'
    headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'}
    
    async with aiohttp.ClientSession() as s:
        # Try common API patterns
        api_endpoints = [
            f'{base_url}/api/movies',
            f'{base_url}/api/dramas',
            f'{base_url}/api/home',
            f'{base_url}/api/list',
        ]
        
        print("=== TRYING COMMON API ENDPOINTS ===")
        for endpoint in api_endpoints:
            try:
                async with s.get(endpoint, headers=headers, timeout=10, ssl=False) as r:
                    print(f"\n{endpoint}: {r.status}")
                    if r.status == 200:
                        text = await r.text()
                        print(f"Response length: {len(text)}")
                        print(f"First 200 chars: {text[:200]}")
            except Exception as e:
                print(f"{endpoint}: Error - {e}")
        
        # Check the main page HTML more carefully
        print("\n\n=== ANALYZING MAIN PAGE HTML ===")
        async with s.get(base_url, headers=headers, timeout=15, ssl=False) as r:
            html = await r.text()
            
            # Look for embedded JSON data
            print("Searching for JSON data patterns...")
            
            # Pattern 1: window.__INITIAL_STATE__
            match1 = re.search(r'window\.__INITIAL_STATE__\s*=\s*(\{.*?\});', html, re.DOTALL)
            if match1:
                print("Found __INITIAL_STATE__")
                try:
                    data = json.loads(match1.group(1))
                    print(f"Keys: {list(data.keys())[:10]}")
                except:
                    print("Could not parse JSON")
            
            # Pattern 2: Any large JSON object
            json_matches = re.findall(r'\{[^{}]*"id"[^{}]*"title"[^{}]*\}', html)
            print(f"\nFound {len(json_matches)} potential JSON objects with id/title")
            if json_matches:
                print(f"Sample: {json_matches[0][:150]}")

asyncio.run(test())
