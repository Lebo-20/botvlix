import asyncio
import aiohttp
import json

async def test():
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
        'Accept': 'application/json',
        'Origin': 'https://drachin.vip',
        'Referer': 'https://drachin.vip/'
    }
    
    async with aiohttp.ClientSession() as s:
        # Test internal API
        endpoints = [
            'https://drachin.vip/api/v1/home',
            'https://drachin.vip/api/v1/movies',
            'https://drachin.vip/api/v1/dramas',
            'https://drachin.vip/api/v1/list',
            'https://drachin.vip/api/v2/home',
            'https://drachin.vip/api/v2/movies',
            'https://drachin.vip/api/v2/dramas',
        ]
        
        print("=== TESTING INTERNAL API ===")
        for endpoint in endpoints:
            try:
                async with s.get(endpoint, headers=headers, timeout=10, ssl=False) as r:
                    print(f"\n{endpoint}")
                    print(f"Status: {r.status}")
                    if r.status == 200:
                        text = await r.text()
                        print(f"Length: {len(text)}")
                        if len(text) < 5000:
                            try:
                                data = json.loads(text)
                                print(f"JSON Keys: {list(data.keys())[:10]}")
                            except:
                                print(f"Preview: {text[:200]}")
            except Exception as e:
                print(f"\n{endpoint}: {type(e).__name__} - {e}")
        
        # Test external API
        print("\n\n=== TESTING EXTERNAL API (cutad.web.id) ===")
        external_endpoints = [
            'https://www.cutad.web.id/api/public/dramakorea',
            'https://www.cutad.web.id/api/public/dramakorea/home',
            'https://www.cutad.web.id/api/public/dramakorea/list',
        ]
        
        for endpoint in external_endpoints:
            try:
                async with s.get(endpoint, headers=headers, timeout=10, ssl=False) as r:
                    print(f"\n{endpoint}")
                    print(f"Status: {r.status}")
                    if r.status == 200:
                        text = await r.text()
                        print(f"Length: {len(text)}")
                        try:
                            data = json.loads(text)
                            print(f"JSON Keys: {list(data.keys())[:10]}")
                            if isinstance(data, dict):
                                for key, value in list(data.items())[:3]:
                                    print(f"  {key}: {type(value).__name__}")
                                    if isinstance(value, list) and len(value) > 0:
                                        print(f"    First item keys: {list(value[0].keys())[:10] if isinstance(value[0], dict) else 'N/A'}")
                        except Exception as e:
                            print(f"Parse error: {e}")
                            print(f"Preview: {text[:300]}")
            except Exception as e:
                print(f"\n{endpoint}: {type(e).__name__}")

asyncio.run(test())
