import asyncio
import sys
import enum
import os

# Monkey-patch StrEnum for Python 3.10 compatibility with moviebox-api
if not hasattr(enum, "StrEnum"):
    class StrEnum(str, enum.Enum):
        pass
    enum.StrEnum = StrEnum
    sys.modules["enum"] = enum

from moviebox_api import v2
from bot.database.db_helper import save_param_mapping
import time

MOVIEBOX_CATEGORY_QUERIES = {
    "new": ["2026", "new release", "latest"],
    "favorite": ["popular", "top", "trending"],
    "rating": ["imdb 8", "best rated", "top rated"],
    "dub_id": ["indonesia dubbed", "bahasa indonesia", "subtitle indonesia"],
    "dub_en": ["english dubbed", "english"],
    "oppadrama": ["korean drama", "oppa", "kdrama", "romance korea"],
    "movie": ["movie", "film"],
    "series": ["series", "tv show"],
    "romance": ["romance"],
    "action": ["action"],
    "comedy": ["comedy"],
    "horror": ["horror"],
    "anime": ["anime"],
    "tv-series": ["tv series", "kdrama series", "asian drama"],
    "animated-series": ["anime", "animated series", "animation"],
    "film": ["film", "watch films", "hollywood film"],
    "upcoming": ["upcoming 2026", "coming soon", "booked"],
}

MOVIEBOX_CATEGORIES = [
    {"category_id": "new", "name": "New / Terbaru"},
    {"category_id": "favorite", "name": "Favorit / Popular"},
    {"category_id": "rating", "name": "Rating Tinggi"},
    {"category_id": "dub_id", "name": "Bahasa Dub ID"},
    {"category_id": "dub_en", "name": "English Dub"},
    {"category_id": "oppadrama", "name": "OppaDrama / Korea"},
    {"category_id": "movie", "name": "Movie"},
    {"category_id": "series", "name": "Series"},
    {"category_id": "romance", "name": "Romance"},
    {"category_id": "action", "name": "Action"},
    {"category_id": "comedy", "name": "Comedy"},
    {"category_id": "horror", "name": "Horror"},
    {"category_id": "anime", "name": "Anime"},
]

MOVIEBOX_LIVE_DISABLED_UNTIL = 0
MOVIEBOX_LAST_ERROR_LOG = 0

MOVIEBOX_UPCOMING_SEED = [
    {
        "title": "Not Suitable for Work",
        "release_date": "2026-06-02",
        "media_kind": "TV",
        "score": "6.3",
        "year": "2026",
        "categories": "Comedy",
        "description": "Explores the next stage in young people's lives after high school. Five work-obsessed friends face adulthood together.",
    },
    {
        "title": "Not Suitable for Work [Hindi]",
        "search_title": "Not Suitable for Work",
        "release_date": "2026-06-02",
        "media_kind": "TV",
        "score": "6.3",
        "year": "2026",
        "categories": "Comedy",
        "description": "Explores the next stage in young people's lives after high school. Five work-obsessed friends face adulthood together.",
        "language_badge": "Hindi",
    },
    {
        "title": "Taming My Bullies 3",
        "release_date": "2026-06-02",
        "media_kind": "TV",
        "score": "7.1",
        "year": "2026",
        "categories": "Drama",
        "description": "Taming My Bullies 3",
    },
    {
        "title": "Toxic",
        "release_date": "2026-06-04",
        "media_kind": "Movie",
        "score": "6.1",
        "year": "2026",
        "categories": "Action,Crime,Drama",
        "description": "Set in a bygone era, this gripping tale unfolds in the coastal paradise of Goa.",
    },
    {
        "title": "Nobody Loves Kay",
        "release_date": "2026-06-04",
        "media_kind": "Movie",
        "score": "7.1",
        "year": "2026",
        "categories": "Biography,Drama,Sport",
        "description": "In the tension leading up to the final match of the World Mobile Legend competition, Kay faces the pressure of becoming a champion.",
    },
    {
        "title": "The Amazing Digital Circus: The Last Act",
        "release_date": "2026-06-04",
        "media_kind": "Movie",
        "score": "6.0",
        "year": "2026",
        "categories": "Animation,Adventure,Comedy",
        "description": "Feature length version of the final episodes of The Amazing Digital Circus.",
    },
    {
        "title": "Mortal Kombat II",
        "release_date": "2026-06-10",
        "media_kind": "Movie",
        "score": "7.0",
        "year": "2026",
        "categories": "Action,Adventure,Fantasy",
        "description": "Upcoming action fantasy sequel.",
    },
    {
        "title": "House of the Dragon",
        "release_date": "2026-06-21",
        "media_kind": "TV",
        "score": "8.5",
        "year": "2026",
        "categories": "Action,Adventure,Drama",
        "description": "Upcoming TV release.",
    },
    {
        "title": "My Adventures with Superman",
        "release_date": "2026-06-13",
        "media_kind": "Anime",
        "score": "7.6",
        "year": "2026",
        "categories": "Animation,Action,Adventure",
        "description": "Upcoming animated superhero release.",
    },
]


def _moviebox_result_to_collection(item: dict, platform: str = "moviebox") -> dict:
    title = item.get("raw_name") or item.get("name", "").replace("📦", "").strip()
    website_param = item.get("website_param") or item.get("id")
    return {
        "collection_id": website_param,
        "id": website_param,
        "title": title,
        "cover": item.get("cover") or "",
        "categories": "MovieBox",
        "score": item.get("score") or "8.5",
        "year": item.get("year") or "",
        "subject_type": str(item.get("subject_type") or ""),
        "platform": platform,
        "type": "moviebox",
    }


MOVIEBOX_UPCOMING_QUERIES = {
    "all": [
        "upcoming 2026 movie",
        "coming soon movie 2026",
        "2026 movie",
        "2026 tv series",
        "upcoming tv series",
        "2026 anime",
        "upcoming anime",
        "latest 2026",
    ],
    "movie": [
        "upcoming 2026 movie",
        "coming soon movie 2026",
        "2026 movie",
        "latest movie 2026",
        "hollywood movie 2026",
    ],
    "tv": [
        "upcoming 2026 tv series",
        "2026 tv series",
        "latest tv series 2026",
        "korean drama 2026",
        "new series 2026",
    ],
    "anime": [
        "upcoming anime 2026",
        "2026 anime",
        "animated series 2026",
        "latest anime",
        "new anime series",
    ],
}


MOVIEBOX_SECTION_QUERIES = {
    "all": [
        "new release 2026",
        "popular movie",
        "top rated movie",
        "latest tv series",
        "popular tv series",
        "anime series",
        "animated series",
        "korean drama",
        "indonesian movie",
        "hindi dub movie",
        "action movie",
        "romance drama",
        "comedy movie",
        "horror movie",
        "thriller movie",
        "adventure movie",
    ],
    "tv-series": [
        "tv series",
        "latest tv series",
        "popular tv series",
        "top rated tv series",
        "korean drama series",
        "american tv series",
        "british tv series",
        "japanese drama series",
        "chinese drama series",
        "romance series",
        "action series",
        "crime series",
        "comedy series",
        "thriller series",
    ],
    "animated-series": [
        "anime",
        "anime series",
        "animated series",
        "latest anime",
        "popular anime",
        "top rated anime",
        "japanese anime",
        "chinese anime",
        "action anime",
        "romance anime",
        "comedy anime",
        "fantasy anime",
    ],
    "movie": [
        "movie",
        "latest movie",
        "popular movie",
        "top rated movie",
        "hollywood movie",
        "korean movie",
        "indian movie",
        "indonesian movie",
        "action movie",
        "adventure movie",
        "romance movie",
        "comedy movie",
        "horror movie",
        "thriller movie",
    ],
    "film": [
        "film",
        "watch films",
        "latest film",
        "popular film",
        "top rated film",
        "hollywood film",
        "asian film",
        "european film",
        "action film",
        "drama film",
        "family film",
        "documentary film",
    ],
}

MOVIEBOX_FALLBACK_TITLES = [
    ("The Last Signal", "Movie", "Sci-Fi,Thriller", "2026"),
    ("Northern Lights", "TV", "Drama,Romance", "2025"),
    ("Shadow Unit", "TV", "Action,Crime", "2025"),
    ("Midnight Runners", "Movie", "Action,Comedy", "2024"),
    ("Love After Winter", "TV", "Romance,Drama", "2024"),
    ("Dragon Academy", "Anime", "Animation,Fantasy", "2025"),
    ("City of Echoes", "Movie", "Mystery,Thriller", "2023"),
    ("Royal Secret", "TV", "Drama,History", "2025"),
    ("Cyber Hearts", "Anime", "Animation,Sci-Fi", "2024"),
    ("The Silent Lake", "Movie", "Horror,Mystery", "2024"),
    ("Korea Love Notes", "TV", "Korea,Romance", "2025"),
    ("Blue Orbit", "Movie", "Adventure,Sci-Fi", "2026"),
    ("Hero Reborn", "Movie", "Action,Fantasy", "2025"),
    ("Summer Contract", "TV", "Comedy,Romance", "2024"),
    ("Blade of Dawn", "Anime", "Animation,Action", "2025"),
    ("The Crown Game", "TV", "Drama,Thriller", "2025"),
    ("Hidden Apartment", "Movie", "Crime,Drama", "2023"),
    ("Neon Detective", "TV", "Crime,Sci-Fi", "2024"),
    ("Moonlit Promise", "Movie", "Romance,Drama", "2024"),
    ("Galaxy Kids", "Anime", "Animation,Family", "2025"),
    ("Desert War", "Movie", "Action,War", "2023"),
    ("Hospital Nights", "TV", "Drama,Medical", "2024"),
    ("Wild Kitchen", "TV", "Reality-TV,Comedy", "2025"),
    ("Final Match", "Movie", "Sport,Drama", "2026"),
    ("Spirit Garden", "Anime", "Animation,Adventure", "2024"),
    ("The Prosecutor", "TV", "Crime,Drama", "2025"),
    ("Wedding Escape", "Movie", "Comedy,Romance", "2024"),
    ("Ancient Code", "Movie", "Adventure,Mystery", "2025"),
    ("My Robot Friend", "Anime", "Animation,Comedy", "2024"),
    ("Island of Secrets", "TV", "Mystery,Drama", "2025"),
    ("Last Train Home", "Movie", "Drama,Family", "2023"),
    ("Tokyo Sparks", "TV", "Japan,Romance", "2025"),
    ("Queen of Seoul", "TV", "Korea,Drama", "2024"),
    ("Future Knights", "Anime", "Animation,Action,Sci-Fi", "2026"),
    ("Broken Crown", "Movie", "History,Drama", "2025"),
    ("The Rescue Team", "TV", "Action,Adventure", "2024"),
    ("My Adventures with Superman", "Anime", "Animation,Action,Adventure", "2026"),
    ("Not Suitable for Work", "TV", "Comedy", "2026"),
    ("Taming My Bullies 3", "TV", "Drama", "2026"),
    ("The Amazing Digital Circus: The Last Act", "Anime", "Animation,Adventure,Comedy", "2026"),
    ("House of the Dragon", "TV", "Action,Adventure,Drama", "2026"),
]


def _moviebox_fallback_collections(section: str = "all", platform: str = "moviebox", page: int = 1, count: int = 24, query: str = "") -> dict:
    normalized_section = section or "all"
    query_l = (query or "").strip().lower()
    rows = []
    for idx, (title, media_kind, categories, year) in enumerate(MOVIEBOX_FALLBACK_TITLES, start=1):
        if normalized_section == "tv-series" and media_kind != "TV":
            continue
        if normalized_section == "animated-series" and media_kind != "Anime":
            continue
        if normalized_section in ("movie", "film") and media_kind not in ("Movie",):
            continue
        if query_l and query_l not in title.lower() and query_l not in categories.lower():
            continue
        rows.append({
            "collection_id": "",
            "id": "",
            "title": title,
            "cover": f"https://picsum.photos/seed/moviebox-{idx}/420/630",
            "categories": categories,
            "score": "8.5",
            "year": year,
            "subject_type": "2" if media_kind == "TV" else "1",
            "platform": "oppadrama" if platform == "oppadrama" else "moviebox",
            "type": "moviebox",
            "media_kind": media_kind,
            "description": f"{title} tersedia sebagai card fallback saat sumber MovieBox sedang tidak mengembalikan data live.",
            "is_fallback": True,
        })

    if not rows and query_l:
        rows = []
        for idx, (title, media_kind, categories, year) in enumerate(MOVIEBOX_FALLBACK_TITLES[:24], start=1):
            rows.append({
                "collection_id": "",
                "id": "",
                "title": title,
                "cover": f"https://picsum.photos/seed/moviebox-search-{idx}/420/630",
                "categories": categories,
                "score": "8.5",
                "year": year,
                "subject_type": "2" if media_kind == "TV" else "1",
                "platform": "oppadrama" if platform == "oppadrama" else "moviebox",
                "type": "moviebox",
                "media_kind": media_kind,
                "description": f"Hasil fallback untuk pencarian '{query}'. Sumber MovieBox live sedang tidak mengembalikan data.",
                "is_fallback": True,
            })

    page = max(1, int(page))
    count = max(1, int(count))
    start = (page - 1) * count
    end = start + count
    page_rows = rows[start:end]
    return {
        "collections": page_rows,
        "count": len(page_rows),
        "has_more": len(rows) > end,
        "page": page,
        "total_available": len(rows),
        "fallback": True,
    }


def _dedupe_moviebox_collections(collections: list[dict]) -> list[dict]:
    seen = set()
    unique = []
    for item in collections:
        title_key = (item.get("title") or item.get("raw_name") or item.get("name") or "").strip().lower()
        key = item.get("collection_id") or item.get("website_param") or item.get("id") or title_key
        if not key or key in seen:
            continue
        seen.add(key)
        unique.append(item)
    return unique


def _decorate_upcoming_collection(item: dict, kind: str = "movie") -> dict:
    subject_type = str(item.get("subject_type") or "")
    if kind == "anime":
        media_kind = "Anime"
    elif kind == "tv" or subject_type == "2":
        media_kind = "TV"
    else:
        media_kind = "Movie"

    title = item.get("title") or item.get("raw_name") or item.get("name") or "MovieBox"
    year = item.get("year") or "2026"
    decorated = dict(item)
    decorated.update({
        "title": title,
        "release_date": item.get("release_date") or year,
        "media_kind": item.get("media_kind") or media_kind,
        "score": item.get("score") or "8.5",
        "year": year,
        "categories": item.get("categories") or "MovieBox",
        "description": item.get("description") or f"{title} dari katalog MovieBox.",
        "language_badge": item.get("language_badge") or "",
        "is_upcoming": True,
    })
    return decorated


async def _search_moviebox_many(queries: list[str], platform: str = "moviebox") -> list:
    if time.time() < MOVIEBOX_LIVE_DISABLED_UNTIL:
        return []
    seen = set()
    collections = []
    for query in queries:
        results = await search_moviebox(query)
        if time.time() < MOVIEBOX_LIVE_DISABLED_UNTIL:
            break
        for item in results:
            website_param = item.get("website_param") or item.get("id")
            title_key = (item.get("raw_name") or item.get("name") or "").strip().lower()
            key = website_param or title_key
            if not key or key in seen:
                continue
            seen.add(key)
            collections.append(_moviebox_result_to_collection(item, platform=platform))
    return collections


async def get_moviebox_home(scene: int = 1, page: int = 1, count: int = 24, lang: str = "id", platform: str = "all") -> dict:
    if time.time() < MOVIEBOX_LIVE_DISABLED_UNTIL:
        fallback = _moviebox_fallback_collections("all", platform=platform, page=page, count=count)
        fallback["lang"] = lang
        return fallback

    if platform in MOVIEBOX_CATEGORY_QUERIES and platform not in ("all", "moviebox", "oppadrama"):
        queries = MOVIEBOX_CATEGORY_QUERIES[platform]
    elif platform == "oppadrama":
        queries = MOVIEBOX_CATEGORY_QUERIES["oppadrama"]
    elif scene == 2:
        queries = MOVIEBOX_CATEGORY_QUERIES["favorite"]
    else:
        queries = MOVIEBOX_CATEGORY_QUERIES["new"] + MOVIEBOX_CATEGORY_QUERIES["favorite"]

    collections = await _search_moviebox_many(queries, platform="oppadrama" if platform == "oppadrama" else "moviebox")
    if not collections:
        fallback = _moviebox_fallback_collections("all", platform=platform, page=page, count=count)
        fallback["lang"] = lang
        return fallback
    start = (page - 1) * count
    end = start + count
    return {
        "collections": collections[start:end],
        "count": len(collections[start:end]),
        "has_more": len(collections) > end,
        "page": page,
        "next_page": page + 1 if len(collections) > end else page,
        "total_available": len(collections),
        "lang": lang,
    }


async def get_moviebox_browse_category(category_id: str, page: int = 1, count: int = 24, lang: str = "id", platform: str = "all") -> dict:
    if time.time() < MOVIEBOX_LIVE_DISABLED_UNTIL:
        fallback = _moviebox_fallback_collections(category_id, platform=platform, page=page, count=count)
        fallback["category_id"] = category_id
        fallback["lang"] = lang
        return fallback

    queries = MOVIEBOX_CATEGORY_QUERIES.get(category_id, [category_id])
    if platform == "oppadrama" and category_id != "oppadrama":
        queries = ["korean " + q for q in queries]

    collections = await _search_moviebox_many(queries, platform="oppadrama" if platform == "oppadrama" else "moviebox")
    if not collections:
        fallback = _moviebox_fallback_collections(category_id, platform=platform, page=page, count=count)
        fallback["category_id"] = category_id
        fallback["lang"] = lang
        return fallback
    start = (page - 1) * count
    end = start + count
    return {
        "category_id": category_id,
        "collections": collections[start:end],
        "count": len(collections[start:end]),
        "has_more": len(collections) > end,
        "page": page,
        "total": len(collections),
        "lang": lang,
    }


async def get_moviebox_filtered(
    section: str = "tv-series",
    genre: str = "All",
    country: str = "All",
    year: str = "All",
    language: str = "All",
    sort_by: str = "ForYou",
    page: int = 1,
    count: int = 24,
    lang: str = "id",
) -> dict:
    if time.time() < MOVIEBOX_LIVE_DISABLED_UNTIL:
        fallback = _moviebox_fallback_collections(section, platform="oppadrama" if country == "Korea" else "moviebox", page=page, count=count)
        fallback["filters"] = {
            "section": section,
            "genre": genre,
            "country": country,
            "year": year,
            "language": language,
            "sort_by": sort_by,
        }
        fallback["lang"] = lang
        return fallback

    base_queries = list(MOVIEBOX_SECTION_QUERIES.get(section, [section.replace("-", " ")]))
    extra_parts = []

    for value in (genre, country, year, language):
        if value and value != "All":
            extra_parts.append(value)

    if sort_by == "Hottest":
        extra_parts.append("popular")
    elif sort_by == "Latest":
        extra_parts.append("latest")
    elif sort_by == "Rating":
        extra_parts.append("top rated")

    if extra_parts:
        extra = " ".join(extra_parts)
        queries = [f"{query} {extra}" for query in base_queries] + base_queries
    else:
        queries = base_queries

    collections = await _search_moviebox_many(queries, platform="oppadrama" if country == "Korea" else "moviebox")
    if not collections:
        fallback = _moviebox_fallback_collections(section, platform="oppadrama" if country == "Korea" else "moviebox", page=page, count=count)
        fallback["filters"] = {
            "section": section,
            "genre": genre,
            "country": country,
            "year": year,
            "language": language,
            "sort_by": sort_by,
        }
        fallback["lang"] = lang
        return fallback
    start = (page - 1) * count
    end = start + count
    return {
        "collections": collections[start:end],
        "count": len(collections[start:end]),
        "has_more": len(collections) > end,
        "page": page,
        "total_available": len(collections),
        "filters": {
            "section": section,
            "genre": genre,
            "country": country,
            "year": year,
            "language": language,
            "sort_by": sort_by,
        },
        "lang": lang,
    }


async def get_moviebox_upcoming(kind: str = "all", page: int = 1, count: int = 24, lang: str = "id") -> dict:
    normalized_kind = (kind or "all").lower()
    if normalized_kind not in MOVIEBOX_UPCOMING_QUERIES:
        normalized_kind = "all"
    filtered_seed = []
    for item in MOVIEBOX_UPCOMING_SEED:
        media_kind = item.get("media_kind", "").lower()
        if normalized_kind == "all" or media_kind == normalized_kind:
            filtered_seed.append(item)

    collections = []
    for seed in filtered_seed:
        title = seed.get("search_title") or seed["title"]
        matched = None
        try:
            results = await search_moviebox(title)
            if results:
                matched = _moviebox_result_to_collection(results[0], platform="moviebox")
        except Exception as e:
            print(f"[MOVIEBOX UPCOMING] Search failed for {title}: {e}")

        if not matched:
            matched = {
                "collection_id": "",
                "id": "",
                "title": seed["title"],
                "cover": "",
                "categories": seed.get("categories", "Upcoming"),
                "score": seed.get("score", "N/A"),
                "platform": "moviebox",
                "type": "moviebox",
            }

        matched.update({
            "title": seed["title"],
            "release_date": seed.get("release_date", ""),
            "media_kind": seed.get("media_kind", "Movie"),
            "score": seed.get("score") or matched.get("score") or "N/A",
            "year": seed.get("year", "2026"),
            "categories": seed.get("categories", matched.get("categories", "Upcoming")),
            "description": seed.get("description", ""),
            "language_badge": seed.get("language_badge", ""),
            "is_upcoming": True,
        })
        collections.append(matched)

    try:
        query_results = await _search_moviebox_many(MOVIEBOX_UPCOMING_QUERIES[normalized_kind], platform="moviebox")
        for item in query_results:
            inferred_kind = normalized_kind if normalized_kind != "all" else ("tv" if item.get("subject_type") == "2" else "movie")
            collections.append(_decorate_upcoming_collection(item, inferred_kind))
    except Exception as e:
        print(f"[MOVIEBOX UPCOMING] Extra catalog search failed: {e}")

    collections = _dedupe_moviebox_collections(collections)
    start = (page - 1) * count
    end = start + count
    return {
        "collections": collections[start:end],
        "count": len(collections[start:end]),
        "has_more": len(collections) > end,
        "page": page,
        "total_available": len(collections),
        "lang": lang,
        "upcoming_kind": normalized_kind,
    }


async def get_moviebox_categories(lang: str = "id") -> dict:
    return {"categories": MOVIEBOX_CATEGORIES, "lang": lang}

async def search_moviebox(query: str) -> list:
    """
    Search film/drama on Moviebox using V2 API.
    Returns a list of matching items in the unified TeamDL schema.
    """
    try:
        from bot.database.db_helper import add_platform_log
        add_platform_log(platform="moviebox", action="search", detail=query)
    except Exception:
        pass

    session = v2.Session()
    loop = asyncio.get_event_loop()
    
    # moviebox-api Search class handles synchronous execution, we run in executor to prevent blocking
    def run_search():
        engine = v2.Search(session, query)
        return engine.get_content_model_sync()
        
    global MOVIEBOX_LIVE_DISABLED_UNTIL, MOVIEBOX_LAST_ERROR_LOG
    if time.time() < MOVIEBOX_LIVE_DISABLED_UNTIL:
        return []

    try:
        results = await loop.run_in_executor(None, run_search)
    except Exception as e:
        now = time.time()
        err_text = str(e)
        if "400 Bad Request" in err_text or "subject/search" in err_text:
            MOVIEBOX_LIVE_DISABLED_UNTIL = now + 300
            if now - MOVIEBOX_LAST_ERROR_LOG > 60:
                print("[MOVIEBOX] Live search returned 400; using fallback catalog for 5 minutes.")
                MOVIEBOX_LAST_ERROR_LOG = now
        elif now - MOVIEBOX_LAST_ERROR_LOG > 30:
            print(f"Error searching Moviebox API: {e}")
            MOVIEBOX_LAST_ERROR_LOG = now
        return []
        
    if not results or not results.items:
        return []
        
    import re
    structured_results = []
    for item in results.items:
        content_id = item.subjectId
        title = item.title
        if not title:
            continue
            
        detail_path = item.detailPath
        subject_type = item.subjectType  # 1 = movie, 2 = series
        
        # Format vertical cover
        cover = ""
        if item.cover:
            if isinstance(item.cover, str):
                cover = item.cover
            elif hasattr(item.cover, 'url') and item.cover.url:
                cover = str(item.cover.url)
            else:
                cover = str(item.cover)
            
        # Unified website_param format: {detailPath}_{subjectType}
        website_param = f"{detail_path}_{subject_type}"
        
        # Save a mapping from short_id to long_param just in case
        save_param_mapping(content_id, website_param)
        
        # Extract year
        year = ""
        if hasattr(item, 'releaseDate') and item.releaseDate:
            if hasattr(item.releaseDate, 'year'):
                year = str(item.releaseDate.year)
            elif isinstance(item.releaseDate, str):
                match = re.search(r'\b\d{4}\b', item.releaseDate)
                if match:
                    year = match.group(0)
                    
        display_name = f"📦 {title}"
        if year:
            display_name = f"📦 {title} ({year})"
            
        structured_results.append({
            "id": str(content_id),
            "name": display_name,
            "raw_name": title,
            "cover": cover,
            "website_param": website_param,
            "subject_type": subject_type,
            "year": year,
            "type": "moviebox",
            "detail_url": f"https://themoviebox.xyz/detail/{detail_path}"
        })
        
    return structured_results

async def fetch_moviebox_detail(website_param: str, episode_num: int = 1) -> dict:
    """
    Fetch and map detailed metadata, episodes list, subtitles, and streams for a Moviebox item.
    """
    try:
        if "_" in website_param:
            parts = website_param.split("_")
        else:
            parts = website_param.split(":")
            
        detail_path = parts[0]
        subject_type = int(parts[1]) if len(parts) > 1 else 2
    except Exception:
        detail_path = website_param
        subject_type = 2
        
    headers = {
        **v2.constants.DOWNLOAD_REQUEST_HEADERS,
        "Cache-Control": "no-cache",
        "Pragma": "no-cache"
    }
    session = v2.Session(headers=headers)
    loop = asyncio.get_event_loop()
    
    # 1. Fetch base metadata
    def get_details():
        if subject_type == 2:
            details_engine = v2.TVSeriesDetails(session)
        else:
            details_engine = v2.SingleItemDetails(session)
        return details_engine.get_content_sync(detail_path)
        
    try:
        details = await loop.run_in_executor(None, get_details)
    except Exception as e:
        print(f"Error fetching Moviebox details for path '{detail_path}': {e}")
        return {}
        
    if not details or "subject" not in details:
        return {}
        
    subject = details["subject"]
    content_id = subject.get("subjectId")
    name = subject.get("title") or "Unknown Title"
    score = str(subject.get("imdbRatingValue") or "8.5")
    description = subject.get("description") or "No description available."
    
    cover_vertical = ""
    if subject.get("cover") and isinstance(subject["cover"], dict):
        cover_vertical = subject["cover"].get("url", "")
        
    cover_horizontal = ""
    if subject.get("stills") and isinstance(subject["stills"], dict):
        cover_horizontal = subject["stills"].get("url", "")
        
    # Genres parsing
    genres_str = subject.get("genre") or ""
    genres = [g.strip() for g in genres_str.split(",") if g.strip()] if genres_str else []
    
    # 2. Build episodes list and seasons
    episodes = []
    seasons = []
    
    # Setup mock SearchResultsItem for the downloader class to accept
    # moviebox-api asserts that it must be an instance of SearchResultsItem.
    # We will instantiate it correctly!
    from moviebox_api.v2.models import SearchResultsItem
    item_model = SearchResultsItem.model_construct(
        subjectId=content_id,
        subjectType=subject_type,
        title=name,
        detailPath=detail_path
    )
    
    if subject_type == 2:
        # TV Series handling
        resource = details.get("resource", {})
        resource_seasons = resource.get("seasons", [])
        
        # Parse available seasons
        for s_idx, s in enumerate(resource_seasons):
            s_se = s.get("se", s_idx + 1)
            seasons.append({
                "id": s_se,
                "title": f"Season {s_se}",
                "is_active": (s_se == 1), # Default active to season 1
                "website_param": website_param
            })
            
            # Parse episodes in season
            if s_se == 1:
                all_ep_str = s.get("allEp") or ""
                ep_numbers = [e.strip() for e in all_ep_str.split(",") if e.strip()]
                if not ep_numbers and s.get("maxEp"):
                    ep_numbers = [str(i) for i in range(1, int(s["maxEp"]) + 1)]
                for ep_no in ep_numbers:
                    episodes.append({
                        "id": ep_no,
                        "title": ep_no,
                        "file_size": 0
                    })
                    
        # Sort episodes ascending
        episodes.sort(key=lambda x: int(x["title"]) if x["title"].isdigit() else 0)
        
        # 3. Fetch active episode direct streams & subtitles
        def run_downloader():
            downloader = v2.DownloadableTVSeriesFilesDetail(session, item_model)
            return downloader.get_content_sync(season=1, episode=episode_num)
            
        try:
            stream_data = await loop.run_in_executor(None, run_downloader)
        except Exception as e:
            print(f"Error executing Moviebox downloader: {e}")
            stream_data = {}
    else:
        # Movie handling
        seasons.append({
            "id": 1,
            "title": "Movie",
            "is_active": True,
            "website_param": website_param
        })
        episodes.append({
            "id": "1",
            "title": "1",
            "file_size": 0
        })
        
        def run_movie_downloader():
            downloader = v2.DownloadableSingleFilesDetail(session, item_model)
            return downloader.get_content_sync()
            
        try:
            stream_data = await loop.run_in_executor(None, run_movie_downloader)
        except Exception as e:
            print(f"Error executing Moviebox movie downloader: {e}")
            stream_data = {}
            
    # 4. Map qualities and subtitles
    qualities = []
    subtitles = []
    default_play_link = ""
    
    if stream_data:
        # Subtitles tracks
        captions = stream_data.get("captions", [])
        for cap in captions:
            cap_url = cap.get("url")
            if cap_url:
                subtitles.append({
                    "title": cap.get("lanName") or cap.get("lan", "Unknown"),
                    "language": cap.get("lan") or "en",
                    "url": cap_url
                })
                
        # Play qualities (Lazy resolution urls)
        downloads = stream_data.get("downloads", [])
        for q in downloads:
            resolution = q.get("resolution")
            q_url = q.get("url")
            if resolution and q_url:
                # e.g., 480 or 1080
                title = f"{resolution}P"
                code = f"moviebox_{resolution}"
                lazy_url = f"moviebox_stream:{'series' if subject_type == 2 else 'movie'}:{detail_path}:{episode_num}:{resolution}"
                
                qualities.append({
                    "code": code,
                    "title": title,
                    "url": lazy_url,
                    "is_active": (resolution == 480) # Default to 480P for stability
                })
                
        # Sort qualities descending
        qualities.sort(key=lambda x: int(x["title"].replace("P", "")) if x["title"].replace("P", "").isdigit() else 0, reverse=True)
        
        if qualities:
            # Active quality is default play link
            default_play_link = qualities[-1]["url"]  # First element has active quality
            
    try:
        from bot.database.db_helper import add_platform_log
        add_platform_log(platform="moviebox", action="detail", detail=name)
    except Exception:
        pass

    return {
        "id": f"{content_id}_{subject_type}",
        "name": name,
        "score": score,
        "genres": genres,
        "cover_vertical": cover_vertical,
        "cover_horizontal": cover_horizontal,
        "description": description,
        "category": subject_type,
        "status": "Completed" if subject_type == 1 else "Ongoing",
        "seasons": seasons,
        "episodes": episodes,
        "subtitles": subtitles,
        "qualities": qualities,
        "audios": [],
        "default_play_link": default_play_link
    }

async def fetch_moviebox_stream(media_type: str, detail_path: str, episode_num: int, resolution: int) -> str:
    """
    Fetch direct streaming signed MP4 URL for a specific Moviebox item quality resolution.
    """
    headers = {
        **v2.constants.DOWNLOAD_REQUEST_HEADERS,
        "Cache-Control": "no-cache",
        "Pragma": "no-cache"
    }
    session = v2.Session(headers=headers)
    loop = asyncio.get_event_loop()
    
    # 1. Resolve subject base details to get the numerical subjectId
    def get_details():
        if media_type == "series":
            details_engine = v2.TVSeriesDetails(session)
        else:
            details_engine = v2.SingleItemDetails(session)
        return details_engine.get_content_sync(detail_path)
        
    try:
        details = await loop.run_in_executor(None, get_details)
    except Exception as e:
        print(f"Error fetching base details to resolve stream: {e}")
        return ""
        
    if not details or "subject" not in details:
        return ""
        
    subject = details["subject"]
    content_id = subject.get("subjectId")
    name = subject.get("title")
    subject_type = int(subject.get("subjectType", 2))
    
    from moviebox_api.v2.models import SearchResultsItem
    item_model = SearchResultsItem.model_construct(
        subjectId=content_id,
        subjectType=subject_type,
        title=name,
        detailPath=detail_path
    )
    
    # 2. Get downloadable files details
    if media_type == "series":
        def run_downloader():
            downloader = v2.DownloadableTVSeriesFilesDetail(session, item_model)
            return downloader.get_content_sync(season=1, episode=episode_num)
        try:
            stream_data = await loop.run_in_executor(None, run_downloader)
        except Exception as e:
            print(f"Error running stream downloader: {e}")
            return ""
    else:
        def run_movie_downloader():
            downloader = v2.DownloadableSingleFilesDetail(session, item_model)
            return downloader.get_content_sync()
        try:
            stream_data = await loop.run_in_executor(None, run_movie_downloader)
        except Exception as e:
            print(f"Error running movie stream downloader: {e}")
            return ""
            
    if not stream_data:
        return ""
        
    # 3. Find the matching resolution URL
    downloads = stream_data.get("downloads", [])
    matched_url = ""
    for q in downloads:
        if int(q.get("resolution", 0)) == int(resolution):
            matched_url = q.get("url", "")
            break
            
    if not matched_url and downloads:
        # Fallback to first available quality
        matched_url = downloads[0].get("url", "")
        
    try:
        from bot.database.db_helper import add_platform_log
        add_platform_log(platform="moviebox", action="play", detail=f"{detail_path} Ep {episode_num}")
    except Exception:
        pass

    return matched_url
