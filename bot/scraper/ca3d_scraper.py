import aiohttp
import asyncio
import re
from urllib.parse import quote

BASE_URL = "https://ca3d.site"
WORKER_URL = "https://backup3d.ruslirusli123091.workers.dev"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept": "application/json,text/html,*/*",
}

DAY_ORDER = ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu", "Random"]


async def _fetch_ca3d_items() -> list:
    url = f"{WORKER_URL}/api/donghua"
    for attempt in range(2):
        try:
            async with aiohttp.ClientSession(headers=HEADERS) as session:
                async with session.get(url, timeout=20, ssl=False) as resp:
                    if resp.status == 200:
                        data = await resp.json(content_type=None)
                        return data.get("donghua") or []
        except Exception as e:
            print(f"[CA3D] Fetch attempt {attempt + 1} failed: {e}")
            if attempt == 0:
                await asyncio.sleep(0.4)
    return []


def _episode_sort_key(ep: dict) -> tuple:
    raw = str(ep.get("ep") or ep.get("title") or "")
    match = re.search(r"\d+", raw)
    return (int(match.group(0)) if match else 0, raw)


def _normalize_item(item: dict) -> dict:
    episodes = item.get("episodes") or []
    status = item.get("status") or "Ongoing"
    media_type = item.get("type") or "series"
    latest_ep = ""
    if episodes:
        latest = sorted(episodes, key=_episode_sort_key)[-1]
        latest_ep = latest.get("ep") or latest.get("title") or ""

    return {
        "collection_id": str(item.get("id") or ""),
        "id": str(item.get("id") or ""),
        "title": item.get("title") or "Donghua",
        "cover": item.get("image") or "",
        "categories": "Movie" if media_type == "movie" else "Donghua Series",
        "score": item.get("score") or "N/A",
        "platform": "ca3d",
        "type": "ca3d",
        "media_type": media_type,
        "status": status,
        "day": item.get("day") or "",
        "views": item.get("views") or 0,
        "latest_episode": latest_ep,
        "total_episodes": len(episodes),
        "description": item.get("synopsis") or "",
    }


def _filter_items(items: list, section: str = "home", status: str = "all", day: str = "all", query: str = "") -> list:
    section = (section or "home").lower()
    status = (status or "all").lower()
    day = day or "all"
    query = (query or "").strip().lower()

    filtered = []
    for item in items:
        media_type = str(item.get("type") or "series").lower()
        item_status = str(item.get("status") or "").lower()
        item_days = [d.strip() for d in str(item.get("day") or "").split(",") if d.strip()]
        title = str(item.get("title") or "").lower()
        synopsis = str(item.get("synopsis") or "").lower()

        if section in ("series", "anime") and media_type != "series":
            continue
        if section == "movie" and media_type != "movie":
            continue
        if section == "schedule" and day != "all" and day not in item_days:
            continue
        if status != "all" and item_status != status:
            continue
        if query and query not in title and query not in synopsis:
            continue
        filtered.append(item)

    if section == "schedule":
        filtered.sort(key=lambda x: (DAY_ORDER.index((str(x.get("day") or "Random").split(",")[0] or "Random")) if (str(x.get("day") or "Random").split(",")[0] or "Random") in DAY_ORDER else 99, -(x.get("lastUpdated") or 0)))
    else:
        filtered.sort(key=lambda x: (-(x.get("lastUpdated") or 0), -(x.get("views") or 0)))
    return filtered


def _paginate(items: list, page: int, count: int) -> tuple[list, bool]:
    page = max(1, int(page))
    count = max(1, int(count))
    start = (page - 1) * count
    end = start + count
    return items[start:end], len(items) > end


async def get_ca3d_home(section: str = "home", status: str = "all", day: str = "all", page: int = 1, count: int = 24, lang: str = "id") -> dict:
    items = await _fetch_ca3d_items()
    filtered = _filter_items(items, section=section, status=status, day=day)
    page_items, has_more = _paginate(filtered, page, count)
    collections = [_normalize_item(item) for item in page_items]
    return {
        "collections": collections,
        "count": len(collections),
        "has_more": has_more,
        "page": page,
        "total": len(filtered),
        "total_available": len(filtered),
        "lang": lang,
        "section": section,
        "status": status,
        "day": day,
    }


async def search_ca3d(query: str, lang: str = "id") -> list:
    items = await _fetch_ca3d_items()
    return [_normalize_item(item) for item in _filter_items(items, section="home", query=query)[:40]]


async def get_ca3d_schedule(day: str = "all", status: str = "all", page: int = 1, count: int = 24, lang: str = "id") -> dict:
    return await get_ca3d_home(section="schedule", status=status, day=day, page=page, count=count, lang=lang)


def _parse_sources(raw_url: str) -> list:
    if not raw_url:
        return []
    chunks = re.split(r"[\n\r]+", str(raw_url))
    if len(chunks) == 1 and " " in raw_url and "|" in raw_url:
        chunks = [c for c in raw_url.split(" ") if c.strip()]
    sources = []
    for idx, chunk in enumerate(chunks):
        chunk = chunk.strip()
        if not chunk:
            continue
        if "|" in chunk:
            name, url = chunk.split("|", 1)
            name = name.strip() or f"Server {idx + 1}"
            url = url.strip()
        else:
            name = "Default" if idx == 0 else f"Server {idx + 1}"
            url = chunk
        if url:
            sources.append({"name": name, "url": url})
    return sources


async def fetch_ca3d_detail(collection_id: str, episode_num=1, lang: str = "id") -> dict:
    items = await _fetch_ca3d_items()
    item = next((x for x in items if str(x.get("id")) == str(collection_id)), None)
    if not item:
        return {}

    raw_episodes = sorted(item.get("episodes") or [], key=_episode_sort_key)
    episodes = []
    active_episode = None
    episode_num_str = str(episode_num)
    for ep in raw_episodes:
        ep_id = str(ep.get("ep") or ep.get("title") or "")
        episodes.append({"id": ep_id, "title": ep_id or ep.get("title") or "Episode", "file_size": 0})
        if ep_id == episode_num_str or str(ep.get("title") or "") == episode_num_str:
            active_episode = ep
    if not active_episode and raw_episodes:
        active_episode = raw_episodes[0]

    sources = _parse_sources((active_episode or {}).get("url") or (active_episode or {}).get("video") or "")
    qualities = [
        {
            "code": source["name"],
            "title": source["name"],
            "url": source["url"],
            "is_active": idx == 0,
        }
        for idx, source in enumerate(sources)
    ]

    media_type = item.get("type") or "series"
    genres = ["Donghua Movie" if media_type == "movie" else "Donghua Series"]
    status = item.get("status") or "Ongoing"
    if status:
        genres.append(status)
    if item.get("day"):
        genres.append(item["day"])

    default_play_link = qualities[0]["url"] if qualities else ""
    return {
        "id": str(item.get("id")),
        "name": item.get("title") or "Donghua",
        "score": "N/A",
        "genres": genres,
        "cover_vertical": item.get("image") or "",
        "cover_horizontal": item.get("image") or "",
        "description": item.get("synopsis") or "Tidak ada deskripsi tersedia.",
        "category": 1,
        "status": status,
        "seasons": [{"id": 1, "title": "Season 1", "is_active": True, "website_param": str(item.get("id"))}],
        "episodes": episodes,
        "subtitles": [],
        "qualities": qualities,
        "audios": [],
        "default_play_link": default_play_link,
        "embed_sources": sources,
        "source_url": default_play_link,
        "source_url_encoded": quote(default_play_link, safe=""),
    }
