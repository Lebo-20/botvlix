import asyncio
import os
import sys
from dotenv import load_dotenv

# Explicitly load environment configurations
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
load_dotenv(dotenv_path=os.path.join(PROJECT_ROOT, ".env"))
sys.path.append(PROJECT_ROOT)

from bot.database.db_helper import init_db, search_china_dramas_db, get_china_drama
from bot.handlers.main_handlers import perform_combined_search
from bot.scraper.china_drama_scraper import fetch_china_drama_detail
from bot.scraper.china_episode_scraper import fetch_china_episode_sources
from bot.scraper.china_stream_extractor import extract_direct_m3u8

async def main():
    # Configure stdout to handle Chinese characters on Windows
    sys.stdout.reconfigure(encoding='utf-8')
    print("=== Testing Database Init ===")
    init_db()
    
    print("\n=== Testing Scraper Search & Unified Logic ===")
    query = "Zhan Zhao"
    results = await perform_combined_search(query, "in_ID")
    print(f"Unified Search query '{query}' returned {len(results)} items.")
    for idx, item in enumerate(results):
        print(f"[{idx+1}] {item['name']} (Type: {item['type']}, Slug/Param: {item['website_param']})")
        
    # Check if C-Drama results are correctly typed and labeled
    c_dramas = [i for i in results if i['type'] == 'china']
    print(f"\nFound {len(c_dramas)} Chinese Dramas in results.")
    for c in c_dramas:
        assert "[SUB IDN]" in c['name'], "C-Drama search results must contain '[SUB IDN]' label!"
        print(f"[OK] Verified: {c['name']} has correct labeling and type 'china'")

    # Detail verification
    if c_dramas:
        sample_slug = c_dramas[0]['website_param']
        print(f"\n=== Testing C-Drama Details for slug '{sample_slug}' ===")
        details = await fetch_china_drama_detail(sample_slug)
        print(f"Title: {details.get('name')}")
        print(f"Score: {details.get('score')}")
        print(f"Genres: {details.get('genres')}")
        print(f"Episodes count: {len(details.get('episodes', []))}")
        
        # Verify db cache
        print("\n=== Testing DB Cache integration ===")
        db_drama = get_china_drama(sample_slug)
        if db_drama:
            print(f"[OK] Cache found in DB. Title: {db_drama.title}, Genres: {db_drama.genre}")
        else:
            print("[FAIL] C-Drama details not cached in database!")

        # Episode link resolving verification
        if details.get('episodes'):
            ep_slug = details['episodes'][0]['id']
            print(f"\n=== Testing Episode source stream for episode '{ep_slug}' ===")
            sources = await fetch_china_episode_sources(ep_slug)
            print(f"Found {len(sources)} mirrors/servers.")
            for s in sources:
                print(f"- Mirror: {s['name']}, Iframe: {s['iframe_url']}")
            
            if sources:
                print("\n=== Testing Direct M3U8 Extraction ===")
                m3u8 = await extract_direct_m3u8(sources[0]['iframe_url'])
                print(f"Direct stream .m3u8 URL: {m3u8}")
                if m3u8:
                    print("[OK] Direct HLS URL successfully resolved!")
                else:
                    print("[FAIL] M3U8 extraction returned empty link.")

if __name__ == "__main__":
    asyncio.run(main())
