import asyncio
import aiohttp
import re
import json

async def test():
    base_url = 'https://drachin.vip'
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
        'Accept': 'application/json, text/plain, */*',
        'Origin': 'https://drachin.vip',
        'Referer': 'https://drachin.vip/'
    }
    
    async with aiohttp.ClientSession() as s:
        # Get main page to find JS bundles
        print("=== GETTING MAIN PAGE ===")
        async with s.get(base_url, headers=headers, timeout=15, ssl=False) as r:
            html = await r.text()
            
            # Find all script sources
            script_matches = re.findall(r'<script[^>]+src="([^"]+)"', html)
            print(f"Found {len(script_matches)} script files")
            
            for script_url in script_matches[:5]:
                print(f"  - {script_url}")
        
        # Try common API base patterns used by SPAs
        api_bases = [
            'https://api.drachin.vip',
            'https://drachin.vip/api/v1',
            'https://drachin.vip/api/v2',
            'https://backend.drachin.vip',
        ]
        
        print("\n=== TRYING API BASES ===")
        for api_base in api_bases:
            try:
                # Try /home endpoint
                async with s.get(f'{api_base}/home', headers=headers, timeout=10, ssl=False) as r:
                    print(f"{api_base}: {r.status}")
                    if r.status == 200:
                        text = await r.text()
                        if len(text) < 1000:  # Not HTML
                            print(f"  Response: {text[:200]}")
            except Exception as e:
                print(f"{api_base}: {type(e).__name__}")
        
        # Try to find API in main JS bundle
        print("\n=== SEARCHING JS FOR API URLS ===")
        if script_matches:
            main_js = None
            for script in script_matches:
                if 'main' in script or 'app' in script or 'index' in script:
                    main_js = script
                    break
            
            if not main_js and script_matches:
                main_js = script_matches[0]
            
            if main_js:
                if not main_js.startswith('http'):
                    main_js = base_url + main_js
                
                print(f"Fetching: {main_js}")
                try:
                    async with s.get(main_js, timeout=15, ssl=False) as r:
                        js_code = await r.text()
                        print(f"JS size: {len(js_code)} chars")
                        
                        # Search for API URLs
                        api_urls = re.findall(r'["\']((https?://[^"\']+/api[^"\']+))["\']', js_code)
                        api_urls += re.findall(r'baseURL["\s:]+["\']([^"\']+)["\']', js_code)
                        api_urls += re.findall(r'axios\.create\([^)]*baseURL["\s:]+["\']([^"\']+)["\']', js_code)
                        
                        if api_urls:
                            print(f"\nFound {len(api_urls)} API URLs in JS:")
                            for i, url in enumerate(list(set([u if isinstance(u, str) else u[0] for u in api_urls]))[:10]):
                                print(f"  [{i+1}] {url}")
                        else:
                            # Search for any https URLs that might be API
                            all_urls = re.findall(r'https://[a-z0-9.-]+\.[a-z]{2,}[^"\'\s<>]*', js_code, re.I)
                            unique_domains = list(set([re.search(r'https://([^/]+)', u).group(0) for u in all_urls]))
                            print(f"\nFound {len(unique_domains)} unique domains:")
                            for domain in unique_domains[:10]:
                                print(f"  - {domain}")
                except Exception as e:
                    print(f"Error fetching JS: {e}")

asyncio.run(test())
