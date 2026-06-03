import os
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, scoped_session
from datetime import datetime, timedelta
from bot.database.models import Base, User, WatchHistory, Favorite, MessageCache, VideoFileCache, ChinaDrama, ParamMap, Device, Follow, SnssbDrama, PlatformLog

# Load environment configuration
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///c:/botvlix/database.db")

# Dynamically translate Windows SQLite path to local project root on Linux/macOS
if DATABASE_URL.startswith("sqlite:///c:/botvlix/") and os.name != 'nt':
    project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    db_filename = DATABASE_URL.split("/")[-1]
    DATABASE_URL = f"sqlite:///{os.path.join(project_root, db_filename)}"

# Create sqlite engine with some custom optimization headers
connect_args = {}
if DATABASE_URL.startswith("sqlite"):
    connect_args = {"timeout": 30}

engine = create_engine(DATABASE_URL, connect_args=connect_args)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

def init_db():
    Base.metadata.create_all(bind=engine)
    # Enable WAL mode for SQLite to improve concurrency
    if DATABASE_URL.startswith("sqlite"):
        try:
            with engine.connect() as conn:
                conn.exec_driver_sql("PRAGMA journal_mode=WAL;")
                conn.exec_driver_sql("PRAGMA synchronous=NORMAL;")
                # Migrate database columns for User Level System if they don't exist
                try:
                    conn.exec_driver_sql("ALTER TABLE users ADD COLUMN xp INTEGER DEFAULT 0;")
                except Exception:
                    pass
                try:
                    conn.exec_driver_sql("ALTER TABLE users ADD COLUMN level INTEGER DEFAULT 1;")
                except Exception:
                    pass
                try:
                    conn.exec_driver_sql("ALTER TABLE watch_history ADD COLUMN xp_awarded INTEGER DEFAULT 0;")
                except Exception:
                    pass
                try:
                    conn.exec_driver_sql("ALTER TABLE watch_history ADD COLUMN source TEXT DEFAULT 'veraflix';")
                except Exception:
                    pass
                try:
                    conn.exec_driver_sql("ALTER TABLE favorites ADD COLUMN source TEXT DEFAULT 'veraflix';")
                except Exception:
                    pass
                # Subtitle and Casting columns migration
                try:
                    conn.exec_driver_sql("ALTER TABLE users ADD COLUMN sub_font TEXT DEFAULT 'Arial';")
                except Exception: pass
                try:
                    conn.exec_driver_sql("ALTER TABLE users ADD COLUMN sub_size TEXT DEFAULT '24px';")
                except Exception: pass
                try:
                    conn.exec_driver_sql("ALTER TABLE users ADD COLUMN sub_color TEXT DEFAULT 'White';")
                except Exception: pass
                try:
                    conn.exec_driver_sql("ALTER TABLE users ADD COLUMN sub_bg TEXT DEFAULT 'Semi Transparent';")
                except Exception: pass
                try:
                    conn.exec_driver_sql("ALTER TABLE users ADD COLUMN sub_position TEXT DEFAULT 'Bottom';")
                except Exception: pass
                try:
                    conn.exec_driver_sql("ALTER TABLE users ADD COLUMN sub_outline TEXT DEFAULT 'OFF';")
                except Exception: pass
                try:
                    conn.exec_driver_sql("ALTER TABLE users ADD COLUMN sub_shadow TEXT DEFAULT 'OFF';")
                except Exception: pass
                try:
                    conn.exec_driver_sql("ALTER TABLE users ADD COLUMN auto_next INTEGER DEFAULT 1;")
                except Exception: pass
                try:
                    conn.exec_driver_sql("ALTER TABLE users ADD COLUMN notifications_enabled INTEGER DEFAULT 1;")
                except Exception: pass
        except Exception as e:
            print(f"Failed to set SQLite PRAGMAs or migrate: {e}")

# Helper CRUD functions
def get_db():
    db = SessionLocal()
    try:
        return db
    except Exception:
        db.close()
        raise

# User helpers
def get_or_create_user(user_id: int, username: str = None) -> User:
    db = get_db()
    try:
        user = db.query(User).filter(User.user_id == user_id).first()
        if not user:
            # Set first user as Owner if ID matches, or if database is empty
            owner_id = int(os.getenv("OWNER_ID", "5888747846"))
            role = 'owner' if user_id == owner_id else 'user'
            user = User(user_id=user_id, username=username, role=role)
            db.add(user)
            db.commit()
            db.refresh(user)
        elif username and user.username != username:
            user.username = username
            db.commit()
            db.refresh(user)
        return user
    finally:
        db.close()

def update_user_lang(user_id: int, lang: str):
    db = get_db()
    try:
        user = db.query(User).filter(User.user_id == user_id).first()
        if user:
            user.language_code = lang
            user.subtitle_language = lang
            db.commit()
    finally:
        db.close()

def update_user_subtitle_lang(user_id: int, sub_lang: str):
    db = get_db()
    try:
        user = db.query(User).filter(User.user_id == user_id).first()
        if user:
            user.subtitle_language = sub_lang
            db.commit()
    finally:
        db.close()

def update_user_quality(user_id: int, quality: str):
    db = get_db()
    try:
        user = db.query(User).filter(User.user_id == user_id).first()
        if user:
            user.preferred_quality = quality
            db.commit()
    finally:
        db.close()

# Admin helpers
def ban_user(user_id: int):
    db = get_db()
    try:
        user = db.query(User).filter(User.user_id == user_id).first()
        if user:
            user.role = 'banned'
            db.commit()
    finally:
        db.close()

def unban_user(user_id: int):
    db = get_db()
    try:
        user = db.query(User).filter(User.user_id == user_id).first()
        if user and user.role == 'banned':
            user.role = 'user'
            db.commit()
    finally:
        db.close()

def set_user_role(user_id: int, role: str):
    db = get_db()
    try:
        user = db.query(User).filter(User.user_id == user_id).first()
        if user:
            user.role = role
            db.commit()
    finally:
        db.close()

def add_user_time(user_id: int, days: int):
    db = get_db()
    try:
        user = db.query(User).filter(User.user_id == user_id).first()
        if user:
            now = datetime.utcnow()
            base_time = user.expired_at if (user.expired_at and user.expired_at > now) else now
            user.expired_at = base_time + timedelta(days=days)
            if user.role == 'user':
                user.role = 'vip'
            db.commit()
    finally:
        db.close()

def increment_param_stat(stat_name: str):
    """Increment a statistics counter stored in ParamMap."""
    db = get_db()
    try:
        mapping = db.query(ParamMap).filter(ParamMap.short_id == stat_name).first()
        if not mapping:
            mapping = ParamMap(short_id=stat_name, long_param="1")
            db.add(mapping)
        else:
            try:
                val = int(mapping.long_param) + 1
            except ValueError:
                val = 1
            mapping.long_param = str(val)
        db.commit()
    except Exception as e:
        print(f"Error incrementing stat {stat_name}: {e}")
    finally:
        db.close()

def get_stats():
    db = get_db()
    try:
        total_users = db.query(User).count()
        vip_users = db.query(User).filter(User.role == 'vip').count()
        banned_users = db.query(User).filter(User.role == 'banned').count()
        history_records = db.query(WatchHistory).count()
        fav_records = db.query(Favorite).count()
        cached_videos = db.query(VideoFileCache).count()
        
        dracinema_searches = db.query(ParamMap).filter(ParamMap.short_id == "stat_dracinema_searches").first()
        dracinema_views = db.query(ParamMap).filter(ParamMap.short_id == "stat_dracinema_views").first()
        dracinema_episodes = db.query(ParamMap).filter(ParamMap.short_id == "stat_dracinema_episodes").first()
        
        return {
            "total_users": total_users,
            "vip_users": vip_users,
            "banned_users": banned_users,
            "history_records": history_records,
            "fav_records": fav_records,
            "cached_videos": cached_videos,
            "dracinema_searches": int(dracinema_searches.long_param) if dracinema_searches else 0,
            "dracinema_views": int(dracinema_views.long_param) if dracinema_views else 0,
            "dracinema_episodes": int(dracinema_episodes.long_param) if dracinema_episodes else 0
        }
    finally:
        db.close()

# Watch History helpers
def get_watch_history(user_id: int, limit: int = 10):
    db = get_db()
    try:
        return db.query(WatchHistory).filter(WatchHistory.user_id == user_id).order_by(WatchHistory.updated_at.desc()).limit(limit).all()
    finally:
        db.close()

def get_history_item(user_id: int, movie_id: str, season: int, episode: int):
    db = get_db()
    try:
        return db.query(WatchHistory).filter(
            WatchHistory.user_id == user_id,
            WatchHistory.movie_id == movie_id,
            WatchHistory.season == season,
            WatchHistory.episode == episode
        ).first()
    finally:
        db.close()

def update_watch_history(user_id: int, movie_id: str, season: int, episode: int, title: str, thumbnail: str, last_position: int, watch_time: int, audio: str = None, subtitle: str = None, quality: str = None):
    db = get_db()
    try:
        # Determine source automatically from movie_id prefix
        source_val = 'veraflix'
        if movie_id.startswith('china:'):
            source_val = 'china'
        elif movie_id.startswith('snssb:'):
            source_val = 'snssb'
        elif movie_id.startswith('moviebox:'):
            source_val = 'moviebox'

        hist = db.query(WatchHistory).filter(
            WatchHistory.user_id == user_id,
            WatchHistory.movie_id == movie_id,
            WatchHistory.season == season,
            WatchHistory.episode == episode
        ).first()
        if not hist:
            hist = WatchHistory(
                user_id=user_id, movie_id=movie_id, source=source_val, season=season, episode=episode,
                title=title, thumbnail=thumbnail, last_position=last_position, watch_time=watch_time,
                audio_language=audio, subtitle_language=subtitle, quality=quality
            )
            db.add(hist)
        else:
            hist.source = source_val
            hist.last_position = last_position
            if watch_time > hist.watch_time:
                hist.watch_time = watch_time
            if audio: hist.audio_language = audio
            if subtitle: hist.subtitle_language = subtitle
            if quality: hist.quality = quality
            hist.updated_at = datetime.utcnow()
        db.commit()
    finally:
        db.close()

def delete_watch_history(user_id: int, movie_id: str = None):
    db = get_db()
    try:
        query = db.query(WatchHistory).filter(WatchHistory.user_id == user_id)
        if movie_id:
            query = query.filter(WatchHistory.movie_id == movie_id)
        query.delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()

# Favorites helpers
def get_favorites(user_id: int, limit: int = 20):
    db = get_db()
    try:
        return db.query(Favorite).filter(Favorite.user_id == user_id).order_by(Favorite.created_at.desc()).limit(limit).all()
    finally:
        db.close()

def is_favorite(user_id: int, movie_id: str) -> bool:
    db = get_db()
    try:
        fav = db.query(Favorite).filter(Favorite.user_id == user_id, Favorite.movie_id == movie_id).first()
        return fav is not None
    finally:
        db.close()

def add_favorite(user_id: int, movie_id: str, season: int = 1, episode: int = 1):
    db = get_db()
    try:
        # Determine source automatically from movie_id prefix
        source_val = 'veraflix'
        if movie_id.startswith('china:'):
            source_val = 'china'
        elif movie_id.startswith('snssb:'):
            source_val = 'snssb'
        elif movie_id.startswith('moviebox:'):
            source_val = 'moviebox'

        fav = db.query(Favorite).filter(Favorite.user_id == user_id, Favorite.movie_id == movie_id).first()
        if not fav:
            fav = Favorite(user_id=user_id, movie_id=movie_id, source=source_val, season=season, episode=episode)
            db.add(fav)
            db.commit()
    finally:
        db.close()

def remove_favorite(user_id: int, movie_id: str):
    db = get_db()
    try:
        db.query(Favorite).filter(Favorite.user_id == user_id, Favorite.movie_id == movie_id).delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()

# Message Cache helpers
def get_message_cache(user_id: int) -> MessageCache:
    db = get_db()
    try:
        return db.query(MessageCache).filter(MessageCache.user_id == user_id).first()
    finally:
        db.close()

def set_message_cache(user_id: int, message_id: int, chat_id: int, current_menu: str = None, current_movie: str = None, current_season: int = None, current_episode: int = None):
    db = get_db()
    try:
        cache = db.query(MessageCache).filter(MessageCache.user_id == user_id).first()
        if not cache:
            cache = MessageCache(
                user_id=user_id, message_id=message_id, chat_id=chat_id,
                current_menu=current_menu, current_movie=current_movie,
                current_season=current_season, current_episode=current_episode
            )
            db.add(cache)
        else:
            cache.message_id = message_id
            cache.chat_id = chat_id
            if current_menu is not None: cache.current_menu = current_menu
            if current_movie is not None: cache.current_movie = current_movie
            if current_season is not None: cache.current_season = current_season
            if current_episode is not None: cache.current_episode = current_episode
        db.commit()
    finally:
        db.close()

# Video Cache helpers
def get_cached_video(unique_key: str) -> VideoFileCache:
    db = get_db()
    try:
        return db.query(VideoFileCache).filter(VideoFileCache.unique_key == unique_key).first()
    finally:
        db.close()

def cache_video(unique_key: str, file_id: str, file_size: int = 0):
    db = get_db()
    try:
        item = VideoFileCache(unique_key=unique_key, file_id=file_id, file_size=file_size)
        db.add(item)
        db.commit()
    except Exception:
        db.rollback()
    finally:
        db.close()

def clear_all_caches():
    db = get_db()
    try:
        db.query(VideoFileCache).delete()
        db.query(MessageCache).delete()
        db.commit()
    finally:
        db.close()

# China Drama helpers
def get_china_drama(drama_id: str) -> ChinaDrama:
    db = get_db()
    try:
        return db.query(ChinaDrama).filter(ChinaDrama.drama_id == drama_id).first()
    finally:
        db.close()

def upsert_china_drama(drama_id: str, title: str, china_title: str = None, description: str = None, genre: str = None, status: str = 'Ongoing', episode_count: int = 0, poster: str = None, banner: str = None):
    db = get_db()
    try:
        drama = db.query(ChinaDrama).filter(ChinaDrama.drama_id == drama_id).first()
        if not drama:
            drama = ChinaDrama(
                drama_id=drama_id, title=title, china_title=china_title,
                description=description, genre=genre, status=status,
                episode_count=episode_count, poster=poster, banner=banner
            )
            db.add(drama)
        else:
            drama.title = title
            if china_title: drama.china_title = china_title
            if description: drama.description = description
            if genre: drama.genre = genre
            if status: drama.status = status
            if episode_count > 0: drama.episode_count = episode_count
            if poster: drama.poster = poster
            if banner: drama.banner = banner
            drama.updated_at = datetime.utcnow()
        db.commit()
        return drama
    finally:
        db.close()

def search_china_dramas_db(query: str) -> list:
    db = get_db()
    try:
        q = f"%{query}%"
        # Match title, china_title, description, or genre
        return db.query(ChinaDrama).filter(
            (ChinaDrama.title.like(q)) |
            (ChinaDrama.china_title.like(q)) |
            (ChinaDrama.description.like(q)) |
            (ChinaDrama.genre.like(q))
        ).all()
    finally:
        db.close()

def get_dramas_by_genre(genre_name: str) -> list:
    db = get_db()
    try:
        q = f"%{genre_name}%"
        return db.query(ChinaDrama).filter(ChinaDrama.genre.like(q)).order_by(ChinaDrama.updated_at.desc()).all()
    finally:
        db.close()

def get_ongoing_dramas() -> list:
    db = get_db()
    try:
        return db.query(ChinaDrama).filter(ChinaDrama.status == 'Ongoing').order_by(ChinaDrama.updated_at.desc()).all()
    finally:
        db.close()

def get_all_china_dramas(limit: int = 50) -> list:
    db = get_db()
    try:
        return db.query(ChinaDrama).order_by(ChinaDrama.updated_at.desc()).limit(limit).all()
    finally:
        db.close()

def get_param_mapping(short_id: str) -> str:
    """Get the original long parameter using the short ID."""
    db = get_db()
    try:
        mapping = db.query(ParamMap).filter(ParamMap.short_id == short_id).first()
        return mapping.long_param if mapping else None
    finally:
        db.close()

def save_param_mapping(short_id: str, long_param: str):
    """Save or update the short ID to long parameter mapping in DB."""
    db = get_db()
    try:
        mapping = db.query(ParamMap).filter(ParamMap.short_id == short_id).first()
        if not mapping:
            mapping = ParamMap(short_id=short_id, long_param=long_param)
            db.add(mapping)
        else:
            mapping.long_param = long_param
        db.commit()
    except Exception as e:
        print(f"Error saving param mapping to DB: {e}")
    finally:
        db.close()

def get_user_level(user_id: int) -> int:
    """Retrieve the current level of a user."""
    db = get_db()
    try:
        user = db.query(User).filter(User.user_id == user_id).first()
        return user.level if (user and user.level) else 1
    finally:
        db.close()

# Device & Cast settings helpers
def pair_device(user_id: int, pair_code: str, device_name: str) -> Device:
    db = get_db()
    try:
        # Check if code already registered (or paired to someone else)
        dev = db.query(Device).filter(Device.pair_code == pair_code).first()
        if not dev:
            dev = Device(user_id=user_id, pair_code=pair_code, device_name=device_name)
            db.add(dev)
        else:
            dev.user_id = user_id
            dev.device_name = device_name
            dev.is_active = 1
        db.commit()
        db.refresh(dev)
        return dev
    finally:
        db.close()

def get_user_devices(user_id: int) -> list:
    db = get_db()
    try:
        return db.query(Device).filter(Device.user_id == user_id, Device.is_active == 1).all()
    finally:
        db.close()

def remove_device(user_id: int, device_id: int) -> bool:
    db = get_db()
    try:
        dev = db.query(Device).filter(Device.id == device_id, Device.user_id == user_id).first()
        if dev:
            db.delete(dev)
            db.commit()
            return True
        return False
    finally:
        db.close()

def update_user_cast_settings(user_id: int, **settings):
    db = get_db()
    try:
        user = db.query(User).filter(User.user_id == user_id).first()
        if user:
            for k, v in settings.items():
                if hasattr(user, k):
                    setattr(user, k, v)
            db.commit()
    finally:
        db.close()

def is_following(user_id: int, movie_id: str) -> bool:
    """Check if a user is following a drama."""
    db = get_db()
    try:
        follow = db.query(Follow).filter(Follow.user_id == user_id, Follow.movie_id == movie_id).first()
        return follow is not None
    finally:
        db.close()

def add_follow(user_id: int, movie_id: str):
    """Add a new follow relationship for a drama."""
    db = get_db()
    try:
        follow = db.query(Follow).filter(Follow.user_id == user_id, Follow.movie_id == movie_id).first()
        if not follow:
            follow = Follow(user_id=user_id, movie_id=movie_id)
            db.add(follow)
            db.commit()
    except Exception as e:
        print(f"Error adding follow: {e}")
    finally:
        db.close()

def remove_follow(user_id: int, movie_id: str):
    """Remove a follow relationship for a drama."""
    db = get_db()
    try:
        db.query(Follow).filter(Follow.user_id == user_id, Follow.movie_id == movie_id).delete(synchronize_session=False)
        db.commit()
    except Exception as e:
        print(f"Error removing follow: {e}")
    finally:
        db.close()

def get_snssb_drama(drama_id: str) -> SnssbDrama:
    """Retrieve an SNSSB drama record from the DB."""
    db = get_db()
    try:
        return db.query(SnssbDrama).filter(SnssbDrama.drama_id == drama_id).first()
    finally:
        db.close()

def upsert_snssb_drama(drama_id: str, title: str, description: str = None, genre: str = None, status: str = 'Ongoing', episode_count: int = 0, poster: str = None):
    """Upsert an SNSSB drama record in the DB."""
    db = get_db()
    try:
        drama = db.query(SnssbDrama).filter(SnssbDrama.drama_id == drama_id).first()
        if not drama:
            drama = SnssbDrama(
                drama_id=drama_id, title=title, description=description,
                genre=genre, status=status, episode_count=episode_count, poster=poster
            )
            db.add(drama)
        else:
            drama.title = title
            if description: drama.description = description
            if genre: drama.genre = genre
            if status: drama.status = status
            if episode_count > 0: drama.episode_count = episode_count
            if poster: drama.poster = poster
            drama.updated_at = datetime.utcnow()
        db.commit()
        return drama
    finally:
        db.close()

def add_platform_log(platform: str, action: str, detail: str = None, user_id: int = None, username: str = None):
    """Add an activity log for a specific platform."""
    db = get_db()
    try:
        log_entry = PlatformLog(
            platform=platform,
            action=action,
            detail=detail,
            user_id=user_id,
            username=username
        )
        db.add(log_entry)
        db.commit()
    except Exception as e:
        print(f"Error adding platform log: {e}")
    finally:
        db.close()

def get_platform_logs(limit: int = 100):
    """Retrieve platform activity logs."""
    db = get_db()
    try:
        logs = db.query(PlatformLog).order_by(PlatformLog.created_at.desc()).limit(limit).all()
        # Convert objects to dict list for serialization
        return [
            {
                "id": log.id,
                "platform": log.platform,
                "action": log.action,
                "detail": log.detail,
                "user_id": log.user_id,
                "username": log.username,
                "created_at": log.created_at.strftime("%Y-%m-%d %H:%M:%S") if log.created_at else None
            } for log in logs
        ]
    except Exception as e:
        print(f"Error getting platform logs: {e}")
        return []
    finally:
        db.close()

