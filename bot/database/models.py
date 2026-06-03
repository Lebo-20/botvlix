from sqlalchemy import Column, Integer, BigInteger, String, Float, DateTime, ForeignKey, Index
from sqlalchemy.orm import declarative_base, relationship
from datetime import datetime

Base = declarative_base()

class User(Base):
    __tablename__ = 'users'
    
    user_id = Column(BigInteger, primary_key=True)
    username = Column(String, nullable=True)
    language_code = Column(String, default='en')
    subtitle_language = Column(String, default='en')
    preferred_quality = Column(String, default='720P')
    expired_at = Column(DateTime, nullable=True)
    role = Column(String, default='user') # 'owner', 'admin', 'vip', 'user'
    xp = Column(Integer, default=0)
    level = Column(Integer, default=1)
    sub_font = Column(String, default='Arial')
    sub_size = Column(String, default='24px')
    sub_color = Column(String, default='White')
    sub_bg = Column(String, default='Semi Transparent')
    sub_position = Column(String, default='Bottom')
    sub_outline = Column(String, default='OFF')
    sub_shadow = Column(String, default='OFF')
    auto_next = Column(Integer, default=1)
    notifications_enabled = Column(Integer, default=1) # 1 = Enabled, 0 = Disabled
    created_at = Column(DateTime, default=datetime.utcnow)

class WatchHistory(Base):
    __tablename__ = 'watch_history'
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(BigInteger, index=True)
    movie_id = Column(String, index=True)
    source = Column(String, default='veraflix')
    season = Column(Integer, default=1)
    episode = Column(Integer, default=1)
    title = Column(String)
    thumbnail = Column(String, nullable=True)
    watch_time = Column(Integer, default=0) # Total duration in seconds
    last_position = Column(Integer, default=0) # Stopped position in seconds
    audio_language = Column(String, nullable=True)
    subtitle_language = Column(String, nullable=True)
    quality = Column(String, nullable=True)
    xp_awarded = Column(Integer, default=0)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

class Favorite(Base):
    __tablename__ = 'favorites'
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(BigInteger, index=True)
    movie_id = Column(String, index=True)
    source = Column(String, default='veraflix')
    season = Column(Integer, default=1)
    episode = Column(Integer, default=1)
    created_at = Column(DateTime, default=datetime.utcnow)

class MessageCache(Base):
    __tablename__ = 'message_cache'
    
    user_id = Column(BigInteger, primary_key=True)
    message_id = Column(BigInteger)
    chat_id = Column(BigInteger)
    current_menu = Column(String, nullable=True)
    current_movie = Column(String, nullable=True)
    current_season = Column(Integer, nullable=True)
    current_episode = Column(Integer, nullable=True)

class VideoFileCache(Base):
    __tablename__ = 'video_file_cache'
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    unique_key = Column(String, unique=True, index=True) # e.g. "movie_id:season:episode:quality:audio:subtitle"
    file_id = Column(String)
    file_size = Column(BigInteger, default=0)
    created_at = Column(DateTime, default=datetime.utcnow)

class WatchRoom(Base):
    __tablename__ = 'watch_rooms'
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    room_code = Column(String, unique=True, index=True) # e.g. "NOBAR-29DKA"
    host_user_id = Column(BigInteger)
    movie_id = Column(String)
    season = Column(Integer, default=1)
    episode = Column(Integer, default=1)
    current_time = Column(Integer, default=0) # Timeline timestamp in seconds
    subtitle_language = Column(String, nullable=True)
    audio_language = Column(String, nullable=True)
    quality = Column(String, nullable=True)
    is_playing = Column(Integer, default=0) # 0 = Paused, 1 = Playing
    room_password = Column(String, nullable=True) # Optional password PIN
    is_private = Column(Integer, default=0) # 0 = Public, 1 = Private
    room_limit = Column(Integer, default=10) # Max members
    created_at = Column(DateTime, default=datetime.utcnow)

class WatchRoomMember(Base):
    __tablename__ = 'watch_room_members'
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    room_code = Column(String, index=True)
    user_id = Column(BigInteger, index=True)
    username = Column(String, nullable=True)
    is_active = Column(Integer, default=1) # 1 = Connected, 0 = Inactive
    joined_at = Column(DateTime, default=datetime.utcnow)

class RoomChat(Base):
    __tablename__ = 'room_chats'
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    room_code = Column(String, index=True)
    user_id = Column(BigInteger)
    username = Column(String)
    message = Column(String)
    created_at = Column(DateTime, default=datetime.utcnow)

class VoicePreference(Base):
    __tablename__ = 'voice_preferences'
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    listener_user_id = Column(BigInteger, index=True)  # The user who set this preference
    target_user_id = Column(BigInteger)                  # The user whose volume is being adjusted
    volume_level = Column(Float, default=1.0)            # 0.0 (mute) to 2.0 (200% boost)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

class ChinaDrama(Base):
    __tablename__ = 'china_dramas'
    
    drama_id = Column(String, primary_key=True) # e.g. "zhan-zhao-adventures"
    title = Column(String, nullable=False)
    china_title = Column(String, nullable=True)
    description = Column(String, nullable=True)
    genre = Column(String, nullable=True) # Comma-separated tags
    country = Column(String, default='China')
    status = Column(String, default='Ongoing') # Ongoing, Completed, Upcoming
    episode_count = Column(Integer, default=0)
    poster = Column(String, nullable=True)
    banner = Column(String, nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

class ParamMap(Base):
    __tablename__ = 'param_maps'
    
    short_id = Column(String, primary_key=True, index=True)
    long_param = Column(String, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

class Device(Base):
    __tablename__ = 'devices'
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(BigInteger, index=True)
    device_name = Column(String)
    pair_code = Column(String, unique=True, index=True)
    is_active = Column(Integer, default=1)
    created_at = Column(DateTime, default=datetime.utcnow)

class Follow(Base):
    __tablename__ = 'follows'
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(BigInteger, index=True)
    movie_id = Column(String, index=True)
    created_at = Column(DateTime, default=datetime.utcnow)

class SnssbDrama(Base):
    __tablename__ = 'snssb_dramas'
    
    drama_id = Column(String, primary_key=True) # e.g. "131543_1"
    title = Column(String, nullable=False)
    description = Column(String, nullable=True)
    genre = Column(String, nullable=True)
    status = Column(String, default='Ongoing')
    episode_count = Column(Integer, default=0)
    poster = Column(String, nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

class PlatformLog(Base):
    __tablename__ = 'platform_logs'
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    platform = Column(String, index=True) # 'snssb', 'dracinema', 'moviebox', 'drachin', etc.
    action = Column(String) # 'search', 'detail', 'play'
    detail = Column(String, nullable=True) # e.g. search query or drama/movie title
    user_id = Column(BigInteger, nullable=True, index=True)
    username = Column(String, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)





