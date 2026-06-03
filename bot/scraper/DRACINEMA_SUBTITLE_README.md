# Dracinema Subtitle Extractor

## Deskripsi
Module ini menangani ekstraksi file subtitle dari video Dracinema. Subtitle akan ditampilkan di detail video dan dapat dipilih oleh pengguna.

## Fitur
- ✅ Ekstraksi subtitle dari halaman play Dracinema
- ✅ Deteksi otomatis bahasa subtitle (Indonesia, English, Chinese, Malay, Thai, Vietnamese)
- ✅ Support format VTT dan SRT
- ✅ Integrasi penuh dengan sistem bot yang ada

## Cara Kerja
1. Saat `fetch_dracinema_detail()` dipanggil, secara otomatis memanggil `fetch_dracinema_subtitles()`
2. Subtitle extractor akan mengakses halaman play video
3. Mencari pola URL subtitle (.vtt, .srt, atau kata kunci "subtitle"/"caption")
4. Mendeteksi bahasa dari URL atau nama file
5. Mengembalikan list subtitle dalam format standar:
   ```python
   {
       "title": "Bahasa Indonesia",
       "language": "id",
       "url": "https://..."
   }
   ```

## Catatan Penting
- Banyak video di Dracinema menggunakan **hardcoded subtitles** (subtitle yang sudah ditanam di video)
- Jika tidak ada subtitle eksternal yang ditemukan, ini adalah hal yang normal
- Subtitle yang diekstrak adalah subtitle **eksternal** yang dapat diaktifkan/dinonaktifkan oleh pengguna

## Format Bahasa yang Didukung
- `id` - Bahasa Indonesia
- `en` - English
- `zh` - 中文 (Chinese)
- `ms` - Bahasa Melayu (Malay)
- `th` - ภาษาไทย (Thai)
- `vi` - Tiếng Việt (Vietnamese)

## Integrasi
Sudah terintegrasi dengan:
- ✅ `dracinema_scraper.py` - Main scraper
- ✅ `source_router.py` - Routing service
- ✅ `main_handlers.py` - Telegram bot handlers (via detail fetch)
- ✅ `web_player/server.py` - Web player (via detail fetch)

## Testing
Gunakan script test yang disediakan:
```bash
python test_dracinema_search.py
```

## Contoh Penggunaan
```python
from bot.scraper.dracinema_subtitle_extractor import fetch_dracinema_subtitles

# Fetch subtitles untuk episode tertentu
subtitles = await fetch_dracinema_subtitles(
    collection_id="ft_11826",
    slug="sang-ceo-ft_11826",
    episode_num=1
)

# subtitles akan berisi list seperti:
# [
#     {
#         "title": "Bahasa Indonesia",
#         "language": "id",
#         "url": "https://example.com/subtitle.vtt"
#     }
# ]
```

## Update Log
- **2026-06-02**: Initial implementation - Subtitle extractor untuk Dracinema dibuat dengan fitur lengkap
