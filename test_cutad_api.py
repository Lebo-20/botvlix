import asyncio
import aiohttp
import json

async def test():
    # Try cutad API with different headers
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
        'Accept': 'application/json, text/plain, */*',
        'Accept-Language': 'id,en-US;q=0.9,en;q=0.8',
        'Origin': 'https://drachin.vip',
        'Referer': 'https://drachin.vip/',
        'X-Requested-With': 'XMLHttpRequest',
    }
    
    async with aiohttp.ClientSession() as s:
        # Maybe it uses a different subdomain
        api_variations = [
            'https://api.cutad.web.id/public/dramakorea/home',
            'https://cutad.web.id/api/dramakorea/home',
            'https://cutad.web.id/dramakorea/api/home',
            'https://www.cutad.web.id/dramakorea/home',
        ]
        
        print("=== TRYING API VARIATIONS ===")
        for url in api_variations:
            try:
                async with s.get(url, headers=headers, timeout=10, ssl=False) as r:
                    print(f"\n{url}")
                    print(f"Status: {r.status}")
                    if r.status == 200:
                        ct = r.headers.get('content-type', '')
                        print(f"Content-Type: {ct}")
                        text = await r.text()
                        print(f"Length: {len(text)}")
                        
                        if 'json' in ct:
                            try:
                                data = json.loads(text)
                                print(f"✓ Valid JSON")
                                print(f"Keys: {list(data.keys())[:10]}")
                            except:
                                print("✗ Invalid JSON")
                        else:
                            print(f"Preview: {text[:150]}")
            except Exception as e:
                print(f"\n{url}: {type(e).__name__}")
        
        # Drachin might be using its own backend, check if there's a subdomain
        print("\n\n=== CHECKING DRACHIN SUBDOMAINS ===")
        subdomains = ['api', 'backend', 'data', 'cdn', 'stream', 'content']
        for sub in subdomains:
            url = f'https://{sub}.drachin.vip/api/home'
            try:
                async with s.get(url, headers=headers, timeout=5, ssl=False) as r:
                    if r.status != 404:
                        print(f"{url}: {r.status}")
            except:
                pass

asyncio.run(test())
