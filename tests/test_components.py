import asyncio
import os
import sys
from dotenv import load_dotenv

# Add project root to path
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

load_dotenv(dotenv_path="c:/botvlix/.env")

from bot.scraper.search_scraper import search_veraflix
from bot.scraper.detail_scraper import fetch_veraflix_detail
from bot.database.db_helper import init_db

async def run_tests():
    print("Testing Scraper Components...")
    
    # 1. Test Search
    print("\n--- Test Search ---")
    query = "New Saga"
    results = await search_veraflix(query, "in_ID")
    print(f"Search results count for '{query}': {len(results)}")
    if results:
        for idx, item in enumerate(results[:3]):
            print(f"[{idx+1}] {item['name']} (ID: {item['id']}, type: {item['type']}, param: {item['website_param']})")
    else:
        print("[FAIL] No search results found!")
        
    # 2. Test Detail & Decryption
    print("\n--- Test Detail and Decryption ---")
    # Using one of the search results params if available, otherwise default
    param = results[0]["website_param"] if results else "m4gkLScCa2GsVb84pNNE9-New-Saga"
    media_type = results[0]["type"] if results else "drama"
    
    print(f"Fetching details for {media_type}: {param}")
    details = await fetch_veraflix_detail(media_type, param, episode_num=1, locale="in_ID")
    
    if details:
        print("[OK] Detail metadata successfully fetched and decrypted!")
        print(f"Title: {details.get('name')}")
        print(f"Rating: {details.get('score')}")
        print(f"Genres: {details.get('genres')}")
        print(f"Episodes count: {len(details.get('episodes', []))}")
        print(f"Subtitles count: {len(details.get('subtitles', []))}")
        if details.get("subtitles"):
            print(f"Sample subtitle: {details['subtitles'][0]['title']} ({details['subtitles'][0]['language']})")
        print(f"Qualities count: {len(details.get('qualities', []))}")
        if details.get("qualities"):
            print(f"Sample stream quality: {details['qualities'][0]['title']}")
            print(f"Sample stream URL: {details['qualities'][0]['url'][:100]}...")
    else:
        print("[FAIL] Failed to fetch detail or decrypt encryptedContent!")

if __name__ == "__main__":
    init_db()
    asyncio.run(run_tests())
