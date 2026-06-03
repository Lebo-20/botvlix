# Dracinema Enhanced Scraper - Update Log

## 🚀 Fitur Baru (2026-06-02)

### 1. **Infinite Scroll Simulation**
Sekarang scraper dapat mengambil **SEMUA** konten dari halaman collections Dracinema, bukan hanya yang terlihat di halaman pertama.

**Fungsi Baru:**
- `scrape_all_dracinema_collections()` - Mengekstrak semua drama dari halaman collections
- Mendukung pagination dengan jumlah halaman yang tidak terbatas
- In-memory caching untuk performa optimal

**Cara Kerja:**
```python
# Mengambil semua collections dan membaginya ke dalam pages
home_data = await get_dracinema_home(scene=1, page=1, count=15)
# Returns: 15 items per page dengan info total_available

# Page 2
home_data = await get_dracinema_home(scene=1, page=2, count=15)
# Returns: 15 items berikutnya

# Dan seterusnya sampai has_more = False
```

### 2. **Kategori yang Diperluas**
Jumlah kategori meningkat dari **12** menjadi **157+** kategori!

**Fungsi Baru:**
- `scrape_dracinema_categories()` - Mengekstrak kategori secara dinamis dari website
- Menggabungkan kategori yang di-scrape dengan kategori base (fallback)

**Kategori Base yang Ditambahkan:**
- Drama Pendek, Cinta, Aksi, Komedi, Fantasi, Misteri, Thriller
- Slice of Life, Kehidupan Kampus, Pernikahan, Kesempatan Kedua
- Kaya & Miskin, Anak Tertukar, Perjodohan, Cinta Segitiga
- Beda Status, Pewaris
- Dan masih banyak lagi...

**Response Format:**
```json
{
  "categories": [...],
  "lang": "id",
  "total_categories": 157
}
```

### 3. **Enhanced Category Browse**
Browse kategori sekarang mendukung pagination penuh dengan semua konten.

**Fungsi Baru:**
- `scrape_all_from_category(category_id)` - Mengambil semua drama dari kategori tertentu
- Per-category caching untuk performa

**Response Format:**
```json
{
  "category_id": "romansa",
  "collections": [...],
  "lang": "id",
  "page": 1,
  "count": 15,
  "has_more": true,
  "next_page": 2,
  "total_available": 45
}
```

## 📊 Perbandingan: Sebelum vs Sesudah

| Fitur | Sebelum | Sesudah |
|-------|---------|---------|
| Collections per request | ~24 (1 page) | Semua (24+) dengan pagination |
| Jumlah kategori | 12 | 157+ |
| Pagination support | Terbatas | Penuh (unlimited pages) |
| Category browse | 1 page saja | Semua dengan pagination |
| Caching | Tidak ada | In-memory caching |
| Total available info | ❌ | ✅ |

## 🎯 Fitur Utama

### ✅ Infinite Scroll Simulation
- Mengambil semua konten yang biasanya dimuat via scroll
- Tidak perlu scroll manual atau JavaScript execution
- Ekstraksi dari HTML + JSON payloads

### ✅ Smart Pagination
- `page` parameter untuk navigasi
- `count` parameter untuk items per page
- `has_more` flag untuk indikasi halaman berikutnya
- `total_available` untuk total items

### ✅ Dynamic Category Discovery
- Scraping kategori langsung dari website
- Fallback ke kategori base jika scraping gagal
- Merge otomatis tanpa duplikasi

### ✅ Performance Optimization
- In-memory caching untuk collections
- Per-category caching untuk browse
- Mengurangi request ke server

### ✅ Backward Compatible
- API yang sama dengan versi sebelumnya
- Hanya menambahkan field baru di response
- Tidak breaking existing code

## 🔧 API Usage

### Get Home/Collections
```python
from bot.scraper.dracinema_scraper import get_dracinema_home

# Page 1
data = await get_dracinema_home(scene=1, page=1, count=15, lang="id")
print(f"Total available: {data['total_available']}")
print(f"Has more: {data['has_more']}")

# Page 2
if data['has_more']:
    data2 = await get_dracinema_home(scene=1, page=2, count=15, lang="id")
```

### Get Categories
```python
from bot.scraper.dracinema_scraper import get_dracinema_categories

categories = await get_dracinema_categories(lang="id")
print(f"Total categories: {categories['total_categories']}")

for cat in categories['categories']:
    print(f"{cat['name']} - {cat['category_id']}")
```

### Browse Category
```python
from bot.scraper.dracinema_scraper import get_dracinema_browse_category

# Page 1
data = await get_dracinema_browse_category("romansa", page=1, count=12)
print(f"Total in category: {data['total_available']}")

# Page 2
if data['has_more']:
    data2 = await get_dracinema_browse_category("romansa", page=2, count=12)
```

## 🧪 Testing

Test script tersedia untuk verifikasi:
```bash
python test_dracinema_enhanced.py
```

Test mencakup:
- ✅ Multi-page home/collections
- ✅ Expanded categories (157+)
- ✅ Category browse dengan pagination
- ✅ Caching functionality

## 📝 Technical Details

### Scraping Strategy
1. **HTML Parsing**: BeautifulSoup untuk ekstraksi `<article>` tags
2. **JSON Extraction**: Regex untuk mencari data dari Next.js payloads
3. **Slug Caching**: Menyimpan mapping ID → slug untuk resolusi cepat
4. **Deduplication**: Set-based tracking untuk menghindari duplikasi

### Caching Strategy
- **Function-level caching**: Menggunakan function attributes
- **Lazy loading**: Cache diisi saat pertama kali diakses
- **Per-category cache**: Setiap kategori memiliki cache sendiri
- **Runtime persistence**: Cache bertahan selama aplikasi berjalan

### Error Handling
- Graceful fallback ke local cache jika scraping gagal
- Try-except di setiap level untuk robustness
- Logging untuk debugging

## 🔄 Integration

Sudah terintegrasi dengan:
- ✅ `source_router.py` - Routing service
- ✅ `main_handlers.py` - Telegram bot handlers
- ✅ `web_player/server.py` - Web player
- ✅ Existing Dracinema functions

Tidak ada perubahan yang diperlukan di kode lain!

## 📈 Performance Impact

- **First request**: Sedikit lebih lambat (scraping semua konten)
- **Subsequent requests**: Jauh lebih cepat (dari cache)
- **Memory usage**: Minimal (hanya menyimpan metadata)
- **Network requests**: Berkurang drastis dengan caching

## 🎉 Summary

Update ini memberikan:
- 📚 **Lebih banyak konten**: Semua drama dari collections
- 🏷️ **Lebih banyak kategori**: 157+ kategori vs 12 sebelumnya
- 📄 **Pagination penuh**: Unlimited pages dengan info lengkap
- ⚡ **Performa lebih baik**: In-memory caching
- 🔄 **Backward compatible**: Tidak breaking existing code

---

**Update Date**: 2026-06-02  
**Version**: 2.0  
**Status**: ✅ Production Ready
