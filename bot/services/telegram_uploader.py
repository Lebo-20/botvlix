import os
import shutil
import asyncio
import aiohttp
import m3u8
import subprocess
from aiogram import Bot
from aiogram.types import FSInputFile
from bot.database.db_helper import get_cached_video, cache_video

# Concurrency limits for downloading HLS segments
MAX_CONCURRENT_DOWNLOADS = 10
TEMP_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "temp"))

os.makedirs(TEMP_DIR, exist_ok=True)

async def download_segment(session: aiohttp.ClientSession, url: str, dest_path: str, sem: asyncio.Semaphore):
    async with sem:
        for attempt in range(3):
            try:
                async with session.get(url, timeout=15) as resp:
                    if resp.status == 200:
                        content = await resp.read()
                        with open(dest_path, "wb") as f:
                            f.write(content)
                        return True
            except Exception as e:
                print(f"Error downloading segment (attempt {attempt}): {e}")
                await asyncio.sleep(1)
        return False

async def process_and_upload_video(bot: Bot, chat_id: int, movie_id: str, season: int, episode: int, 
                                   m3u8_url: str, quality: str, subtitle_url: str = None, 
                                   audio_lang: str = "original", sub_lang: str = "none") -> str:
    """
    Downloads HLS playlist, merges segments, optionally burns subtitles (hardsub),
    uploads to Telegram, and caches the file_id.
    """
    unique_key = f"{movie_id}:{season}:{episode}:{quality}:{audio_lang}:{sub_lang}"
    
    # Check cache first
    cached = get_cached_video(unique_key)
    if cached:
        try:
            await bot.send_video(chat_id=chat_id, video=cached.file_id, caption=f"🎥 (Cached) Play Episode {episode}")
            return cached.file_id
        except Exception as e:
            print(f"Failed to send cached file_id, re-downloading... {e}")
            
    # Notify user
    status_msg = await bot.send_message(chat_id=chat_id, text="⚡ _Preparing download... Parsing playlist._", parse_mode="Markdown")
    
    # Create temporary folders for this task
    task_dir = os.path.join(TEMP_DIR, f"{movie_id}_{season}_{episode}_{quality}")
    os.makedirs(task_dir, exist_ok=True)
    
    merged_ts_path = os.path.join(task_dir, "merged.ts")
    raw_mp4_path = os.path.join(task_dir, "raw.mp4")
    final_video_path = raw_mp4_path
    
    try:
        # Download m3u8 playlist file
        async with aiohttp.ClientSession() as session:
            async with session.get(m3u8_url, timeout=15) as resp:
                if resp.status != 200:
                    await status_msg.edit_text("❌ Failed to retrieve stream playlist.")
                    return ""
                playlist_content = await resp.text()
                
        # Parse segments using m3u8
        playlist = m3u8.loads(playlist_content)
        segments = playlist.segments
        
        if not segments:
            await status_msg.edit_text("❌ Empty streaming playlist.")
            return ""
            
        await status_msg.edit_text(f"📥 _Downloading video segments (Total: {len(segments)})..._", parse_mode="Markdown")
        
        # Download segments concurrently
        sem = asyncio.Semaphore(MAX_CONCURRENT_DOWNLOADS)
        segment_files = []
        
        # We need to resolve relative paths
        base_url = m3u8_url.rsplit('/', 1)[0]
        
        async with aiohttp.ClientSession() as session:
            tasks = []
            for idx, seg in enumerate(segments):
                seg_url = seg.uri
                if not seg_url.startswith("http"):
                    seg_url = f"{base_url}/{seg_url}"
                seg_file = os.path.join(task_dir, f"segment_{idx:05d}.ts")
                segment_files.append(seg_file)
                tasks.append(download_segment(session, seg_url, seg_file, sem))
                
            results = await asyncio.gather(*tasks)
            
        if not all(results):
            await status_msg.edit_text("❌ Some video segments failed to download.")
            return ""
            
        # 1. Merge segments sequentially
        await status_msg.edit_text("🛠 _Merging video segments..._", parse_mode="Markdown")
        with open(merged_ts_path, "wb") as outfile:
            for seg_file in segment_files:
                if os.path.exists(seg_file):
                    with open(seg_file, "rb") as infile:
                        outfile.write(infile.read())
                        
        # 2. Convert TS to MP4 using ffmpeg copy remuxing (extremely fast)
        await status_msg.edit_text("🔄 _Packaging video to MP4 format..._", parse_mode="Markdown")
        remux_cmd = [
            "ffmpeg", "-y", "-i", merged_ts_path, "-c", "copy", raw_mp4_path
        ]
        
        # Run ffmpeg remux
        subprocess.run(remux_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
        
        # 3. Handle Hardsub if subtitle URL is provided
        if subtitle_url and sub_lang != "none":
            await status_msg.edit_text("🎞 _Burning subtitles into video (Hardsub)..._", parse_mode="Markdown")
            
            # Download subtitle file to a temporary location first
            temp_sub_path = os.path.join(task_dir, "subtitle.tmp")
            async with aiohttp.ClientSession() as session:
                async with session.get(subtitle_url, timeout=10) as resp:
                    if resp.status == 200:
                        content = await resp.read()
                        with open(temp_sub_path, "wb") as f:
                            f.write(content)
                            
            if os.path.exists(temp_sub_path):
                # Detect format from content
                try:
                    with open(temp_sub_path, "r", encoding="utf-8", errors="ignore") as f:
                        first_line = f.readline().strip()
                    is_vtt = "WEBVTT" in first_line or first_line.startswith("\ufeffWEBVTT")
                except Exception:
                    is_vtt = ".vtt" in subtitle_url.lower()
                
                ext = ".vtt" if is_vtt else ".srt"
                sub_path = os.path.join(task_dir, f"subtitle{ext}")
                os.rename(temp_sub_path, sub_path)
                
                # Convert subtitle path backslashes to forward slashes for ffmpeg subtitles filter (Windows compatibility)
                ff_sub_path = sub_path.replace("\\", "/").replace(":", "\\:")
                hardsub_mp4_path = os.path.join(task_dir, "hardsub.mp4")
                
                # Re-encode video with subtitles burned in
                burn_cmd = [
                    "ffmpeg", "-y", "-i", raw_mp4_path, 
                    "-vf", f"subtitles={ff_sub_path}", 
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "24", 
                    "-c:a", "copy", hardsub_mp4_path
                ]
                
                # Execute burn command
                proc = await asyncio.create_subprocess_exec(*burn_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                await proc.wait()
                
                if os.path.exists(hardsub_mp4_path):
                    final_video_path = hardsub_mp4_path
                
        # 4. Upload to Telegram
        await status_msg.edit_text("📤 _Uploading video to Telegram..._", parse_mode="Markdown")
        video_input = FSInputFile(final_video_path)
        
        sent_msg = await bot.send_video(
            chat_id=chat_id,
            video=video_input,
            caption=f"🎬 Movie ID: {movie_id}\n📂 Season {season} Episode {episode}\n📺 Quality: {quality}\n🌐 Audio: {audio_lang} | Subtitle: {sub_lang}"
        )
        
        # Extract file_id
        file_id = sent_msg.video.file_id
        file_size = os.path.getsize(final_video_path)
        
        # Save to database cache
        cache_video(unique_key, file_id, file_size)
        
        # Delete status message
        await status_msg.delete()
        return file_id
        
    except Exception as e:
        print(f"Error processing video upload: {e}")
        await status_msg.edit_text(f"❌ Failed to process video: {str(e)[:100]}")
        return ""
        
    finally:
        # Cleanup temporary files
        if os.path.exists(task_dir):
            try:
                shutil.rmtree(task_dir)
            except Exception:
                pass
