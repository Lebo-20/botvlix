import aiohttp
import json

HEADERS = {
    'User-Agent': 'okhttp/3.12.1',
    'clientType': 'android_tem3',
    'versionCode': '33',
    'lang': 'en',
    'deviceid': 'fe80::1'
}

async def search_snssb(query: str) -> list:
    """
    Search film/drama/shorts/anime on SNSSB.
    Returns list of matching items in the unified format.
    """
    try:
        from bot.database.db_helper import add_platform_log
        add_platform_log(platform="snssb", action="search", detail=query)
    except Exception:
        pass

    url = "https://h5-api.snssb.com/cms/app/search/v2/searchWithKeyWord"
    payload = {
        "searchKeyWord": query,
        "size": 30
    }
    
    async with aiohttp.ClientSession() as session:
        try:
            async with session.post(url, headers=HEADERS, json=payload, timeout=10) as resp:
                if resp.status != 200:
                    return []
                data = await resp.json()
        except Exception as e:
            print(f"Error calling SNSSB search API: {e}")
            return []

    try:
        data_field = data.get("data") or {}
        album_results = data_field.get("albumResults", [])
        results = []
        for album in album_results:
            contents = album.get("contents", [])
            for item in contents:
                content_id = item.get("id")
                name = item.get("name", "")
                if not name:
                    continue
                cover = item.get("coverVerticalUrl") or item.get("coverHorizontalUrl", "")
                domain_type = item.get("domainType", 1)  # 1 = series/anime/drama, 0 = movie
                
                # Clean cover vertical URL
                if cover and cover.startswith("//"):
                    cover = "https:" + cover
                    
                release_time = item.get("releaseTime")
                if release_time:
                    display_title = f"📱 {name} ({release_time})"
                else:
                    display_title = f"📱 {name}"
                
                results.append({
                    "id": str(content_id),
                    "name": display_title,
                    "raw_name": name,
                    "cover": cover,
                    "website_param": f"{content_id}_{domain_type}",
                    "type": "snssb",
                    "detail_url": f"https://m.snssb.com/detail/{content_id}?category={domain_type}"
                })
        return results
    except Exception as e:
        print(f"Error parsing SNSSB search results: {e}")
        return []
