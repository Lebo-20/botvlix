import asyncio
from bot.scraper.snssb.search_scraper import search_snssb
from bot.scraper.snssb.detail_scraper import fetch_snssb_detail, fetch_snssb_stream
from bot.services.source_router import get_popular_snssb_shorts

# Static Category List for SNSSB
STATIC_CATEGORIES = [
    {"category_id": "semua", "name": "All Dramas"},
    {"category_id": "trending", "name": "Trending"},
    {"category_id": "romance", "name": "Romance"},
    {"category_id": "revenge", "name": "Revenge"},
    {"category_id": "ceo", "name": "CEO"},
    {"category_id": "costume", "name": "Costume"},
    {"category_id": "action", "name": "Action"},
    {"category_id": "urban", "name": "Urban"},
    {"category_id": "family", "name": "Family"},
    {"category_id": "comedy", "name": "Comedy"},
    {"category_id": "billionaire", "name": "Billionaire"}
]

async def get_snssb_home(scene: int = 1, page: int = 1, count: int = 16, lang: str = "id") -> dict:
    """
    Fetch SNSSB homepage items with pagination.
    """
    # Reuse get_popular_snssb_shorts which already aggregates homepage and curated static library
    all_items = await get_popular_snssb_shorts()
    
    # Simple split for Trending scene
    if scene == 2:
        # Just pick a subset or reverse/shuffle for trending representation
        items_to_paginate = [x for i, x in enumerate(all_items) if i % 2 == 1]
    else:
        items_to_paginate = all_items

    # Paginate
    start = (page - 1) * count
    end = start + count
    paginated_items = items_to_paginate[start:end]
    has_more = len(items_to_paginate) > end

    collections = []
    for item in paginated_items:
        collections.append({
            "collection_id": item.get("website_param") or f"{item['id']}_1",
            "title": item.get("raw_name") or item.get("name", "").replace("📱 ", ""),
            "cover": item.get("cover"),
            "categories": "Short Drama",
            "score": "8.5",
            "platform": "snssb"
        })

    return {
        "collections": collections,
        "has_more": has_more,
        "page": page,
        "total": len(items_to_paginate)
    }

async def scrape_snssb_categories() -> list:
    """
    Return static category mapping for SNSSB
    """
    return STATIC_CATEGORIES

async def get_snssb_browse_category(category_id: str, page: int = 1, count: int = 16, lang: str = "id") -> dict:
    """
    Browse a specific category.
    Uses keyword searches as fallback/representation for category tags.
    """
    if category_id == "semua":
        return await get_snssb_home(scene=1, page=page, count=count, lang=lang)
    elif category_id == "trending":
        return await get_snssb_home(scene=2, page=page, count=count, lang=lang)

    # Otherwise, search with category keyword
    search_results = await search_snssb(category_id)
    
    # Paginate
    start = (page - 1) * count
    end = start + count
    paginated_items = search_results[start:end]
    has_more = len(search_results) > end

    collections = []
    for item in paginated_items:
        collections.append({
            "collection_id": item.get("website_param") or f"{item['id']}_1",
            "title": item.get("raw_name") or item.get("name", "").replace("📱 ", ""),
            "cover": item.get("cover"),
            "categories": "Short Drama",
            "score": "8.5",
            "platform": "snssb"
        })

    return {
        "collections": collections,
        "has_more": has_more,
        "page": page,
        "total": len(search_results)
    }
