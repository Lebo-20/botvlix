import asyncio
import aiohttp
import re

async def test():
    """
    Try to get actual drama data by simulating what the JavaScript does
    """
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
        'Accept-Language': 'id,en-US;q=0.9',
        'Referer': 'https://drachin.vip/',
    }
    
    async with aiohttp.ClientSession() as s:
        # Get main page first to see if there are any cookies or tokens needed
        print("=== GETTING MAIN PAGE ===")
        async with s.get('https://drachin.vip/', headers=headers, timeout=15, ssl=False) as r:
            html = await r.text()
            cookies = r.cookies
            
            print(f"Got {len(cookies)} cookies")
            for cookie in cookies:
                print(f"  {cookie.key}: {cookie.value[:50]}")
            
            # Look for any embedded initial state
            print("\n=== SEARCHING FOR EMBEDDED DATA ===")
            
            # Check if there's window.__APP_STATE__ or similar
            state_patterns = [
                r'window\.__INITIAL_STATE__\s*=\s*(\{.*?\});',
                r'window\.__APP_STATE__\s*=\s*(\{.*?\});',
                r'window\.APP_DATA\s*=\s*(\{.*?\});',
                r'__NUXT__\s*=\s*(\{.*?\});',
            ]
            
            for pattern in state_patterns:
                match = re.search(pattern, html, re.DOTALL)
                if match:
                    print(f"Found pattern: {pattern[:30]}")
                    data = match.group(1)
                    print(f"Data length: {len(data)}")
                    print(f"Preview: {data[:200]}")
                    break
            
            # Check for data-* attributes that might contain JSON
            print("\n=== CHECKING FOR DATA ATTRIBUTES ===")
            data_attrs = re.findall(r'data-[a-z-]+="(\{[^"]{50,})"', html)
            print(f"Found {len(data_attrs)} data attributes with JSON-like content")
            if data_attrs:
                print(f"First one: {data_attrs[0][:150]}")
        
        # Check if drachin uses IndexedDB or similar by looking at service worker
        print("\n=== CHECKING FOR SERVICE WORKER ===")
        sw_match = re.search(r'navigator\.serviceWorker\.register\(["\']([^"\']+)["\']', html)
        if sw_match:
            sw_url = sw_match.group(1)
            print(f"Service worker found: {sw_url}")
            
            if not sw_url.startswith('http'):
                sw_url = 'https://drachin.vip' + sw_url
            
            try:
                async with s.get(sw_url, headers=headers, timeout=10, ssl=False) as r:
                    sw_code = await r.text()
                    print(f"Service worker size: {len(sw_code)}")
                    
                    # Look for cache names or API endpoints
                    cache_names = re.findall(r'["\']([^"\']*cache[^"\']*)["\']', sw_code, re.I)
                    api_urls = re.findall(r'["\' ](https?://[^"\']+)["\']', sw_code)
                    
                    if cache_names:
                        print(f"Cache names: {list(set(cache_names))[:5]}")
                    if api_urls:
                        print(f"API URLs in SW: {list(set(api_urls))[:5]}")
            except Exception as e:
                print(f"Error fetching service worker: {e}")

asyncio.run(test())
