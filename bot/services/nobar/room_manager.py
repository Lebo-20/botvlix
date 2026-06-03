import random
import string
from datetime import datetime
from bot.database.db_helper import get_db
from bot.database.models import WatchRoom, WatchRoomMember, RoomChat, VoicePreference

def generate_unique_room_code() -> str:
    db = get_db()
    try:
        while True:
            # Generate e.g. TDL-8A9F or NOBAR-9D82A
            code_suffix = ''.join(random.choices(string.ascii_uppercase + string.digits, k=5))
            room_code = f"NOBAR-{code_suffix}"
            
            # Check if exists
            exists = db.query(WatchRoom).filter(WatchRoom.room_code == room_code).first()
            if not exists:
                return room_code
    finally:
        db.close()

def create_watch_room(host_user_id: int, movie_id: str, season: int, episode: int, password: str = None) -> WatchRoom:
    db = get_db()
    try:
        room_code = generate_unique_room_code()
        is_private = 1 if password else 0
        
        room = WatchRoom(
            room_code=room_code,
            host_user_id=host_user_id,
            movie_id=movie_id,
            season=season,
            episode=episode,
            room_password=password,
            is_private=is_private,
            is_playing=0,
            current_time=0
        )
        db.add(room)
        db.commit()
        db.refresh(room)
        
        # Add host as a member automatically
        add_room_member(room_code, host_user_id, "Host")
        return room
    finally:
        db.close()

def get_watch_room(room_code: str) -> WatchRoom:
    db = get_db()
    try:
        return db.query(WatchRoom).filter(WatchRoom.room_code == room_code).first()
    finally:
        db.close()

def get_rooms_by_host(host_user_id: int):
    db = get_db()
    try:
        return db.query(WatchRoom).filter(WatchRoom.host_user_id == host_user_id).order_by(WatchRoom.created_at.desc()).all()
    finally:
        db.close()

def add_room_member(room_code: str, user_id: int, username: str = None) -> WatchRoomMember:
    db = get_db()
    try:
        member = db.query(WatchRoomMember).filter(
            WatchRoomMember.room_code == room_code,
            WatchRoomMember.user_id == user_id
        ).first()
        
        if not member:
            member = WatchRoomMember(
                room_code=room_code,
                user_id=user_id,
                username=username,
                is_active=1
            )
            db.add(member)
        else:
            member.is_active = 1
            if username:
                member.username = username
        
        db.commit()
        db.refresh(member)
        return member
    finally:
        db.close()

def set_member_active_status(room_code: str, user_id: int, is_active: bool):
    db = get_db()
    try:
        member = db.query(WatchRoomMember).filter(
            WatchRoomMember.room_code == room_code,
            WatchRoomMember.user_id == user_id
        ).first()
        if member:
            member.is_active = 1 if is_active else 0
            db.commit()
    finally:
        db.close()

def remove_room_member(room_code: str, user_id: int):
    db = get_db()
    try:
        db.query(WatchRoomMember).filter(
            WatchRoomMember.room_code == room_code,
            WatchRoomMember.user_id == user_id
        ).delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()

def get_room_members(room_code: str):
    db = get_db()
    try:
        return db.query(WatchRoomMember).filter(
            WatchRoomMember.room_code == room_code,
            WatchRoomMember.is_active == 1
        ).all()
    finally:
        db.close()

def count_active_members(room_code: str) -> int:
    """Return number of currently active (connected) members in a room."""
    db = get_db()
    try:
        return db.query(WatchRoomMember).filter(
            WatchRoomMember.room_code == room_code,
            WatchRoomMember.is_active == 1
        ).count()
    finally:
        db.close()

def update_room_playback(room_code: str, current_time: int, is_playing: bool, subtitle_lang: str = None, audio_lang: str = None, quality: str = None):
    db = get_db()
    try:
        room = db.query(WatchRoom).filter(WatchRoom.room_code == room_code).first()
        if room:
            room.current_time = current_time
            room.is_playing = 1 if is_playing else 0
            if subtitle_lang is not None:
                room.subtitle_language = subtitle_lang
            if audio_lang is not None:
                room.audio_language = audio_lang
            if quality is not None:
                room.quality = quality
            db.commit()
    finally:
        db.close()

def delete_watch_room(room_code: str):
    db = get_db()
    try:
        # Delete room, members, and chat history
        db.query(WatchRoom).filter(WatchRoom.room_code == room_code).delete(synchronize_session=False)
        db.query(WatchRoomMember).filter(WatchRoomMember.room_code == room_code).delete(synchronize_session=False)
        db.query(RoomChat).filter(RoomChat.room_code == room_code).delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()

def delete_rooms_by_host(host_user_id: int) -> list:
    """
    Delete ALL rooms hosted by a given user.
    Returns list of deleted room_codes so callers can broadcast close events.
    """
    db = get_db()
    try:
        rooms = db.query(WatchRoom).filter(WatchRoom.host_user_id == host_user_id).all()
        deleted_codes = [r.room_code for r in rooms]
        for r in rooms:
            code = r.room_code
            db.query(WatchRoomMember).filter(WatchRoomMember.room_code == code).delete(synchronize_session=False)
            db.query(RoomChat).filter(RoomChat.room_code == code).delete(synchronize_session=False)
        db.query(WatchRoom).filter(WatchRoom.host_user_id == host_user_id).delete(synchronize_session=False)
        db.commit()
        return deleted_codes
    finally:
        db.close()


def save_chat_message(room_code: str, user_id: int, username: str, message: str) -> RoomChat:
    db = get_db()
    try:
        chat = RoomChat(
            room_code=room_code,
            user_id=user_id,
            username=username,
            message=message
        )
        db.add(chat)
        db.commit()
        db.refresh(chat)
        
        # Prune chat history > 200 messages for optimization
        total_chats = db.query(RoomChat).filter(RoomChat.room_code == room_code).count()
        if total_chats > 200:
            # Find the oldest entries
            oldest_chats = db.query(RoomChat).filter(
                RoomChat.room_code == room_code
            ).order_by(RoomChat.created_at.asc()).limit(total_chats - 200).all()
            
            for oc in oldest_chats:
                db.delete(oc)
            db.commit()
            
        return chat
    finally:
        db.close()

def update_room_episode(room_code: str, episode: int):
    """Update the episode number of a watch room and reset playback state."""
    db = get_db()
    try:
        room = db.query(WatchRoom).filter(WatchRoom.room_code == room_code).first()
        if room:
            room.episode = episode
            room.current_time = 0
            room.is_playing = 0
            db.commit()
    finally:
        db.close()

def get_room_chat_history(room_code: str, limit: int = 50):
    db = get_db()
    try:
        return db.query(RoomChat).filter(
            RoomChat.room_code == room_code
        ).order_by(RoomChat.created_at.asc()).limit(limit).all()
    finally:
        db.close()

def get_voice_preferences(listener_user_id: int):
    """Get all voice volume preferences for a listener."""
    db = get_db()
    try:
        prefs = db.query(VoicePreference).filter(
            VoicePreference.listener_user_id == listener_user_id
        ).all()
        return {p.target_user_id: p.volume_level for p in prefs}
    finally:
        db.close()

def set_voice_preference(listener_user_id: int, target_user_id: int, volume_level: float):
    """Set or update voice volume preference."""
    db = get_db()
    try:
        pref = db.query(VoicePreference).filter(
            VoicePreference.listener_user_id == listener_user_id,
            VoicePreference.target_user_id == target_user_id
        ).first()
        if pref:
            pref.volume_level = volume_level
        else:
            pref = VoicePreference(
                listener_user_id=listener_user_id,
                target_user_id=target_user_id,
                volume_level=volume_level
            )
            db.add(pref)
        db.commit()
    finally:
        db.close()


def get_public_rooms(limit: int = 10):
    """
    Return up to `limit` public watch rooms with host info.
    Returns a list of dicts with: room_code, host_user_id, movie_id,
    season, episode, member_count.
    """
    from bot.database.models import WatchRoomMember
    db = get_db()
    try:
        rooms = (
            db.query(WatchRoom)
            .order_by(WatchRoom.created_at.desc())
            .limit(limit * 5)  # over-fetch so we can filter empty rooms
            .all()
        )
        result = []
        ghost_codes = []  # rooms with 0 active members to auto-delete
        for room in rooms:
            active_members = db.query(WatchRoomMember).filter(
                WatchRoomMember.room_code == room.room_code,
                WatchRoomMember.is_active == 1
            ).count()

            # Skip and queue for deletion rooms that have no active members
            if active_members == 0:
                ghost_codes.append(room.room_code)
                continue

            result.append({
                "room_code": room.room_code,
                "host_user_id": room.host_user_id,
                "movie_id": room.movie_id,
                "season": room.season,
                "episode": room.episode,
                "member_count": active_members,
                "is_playing": bool(room.is_playing),
                "room_limit": room.room_limit or 10,
            })
            if len(result) >= limit:
                break

        # Auto-delete ghost rooms from DB
        if ghost_codes:
            db.query(WatchRoomMember).filter(
                WatchRoomMember.room_code.in_(ghost_codes)
            ).delete(synchronize_session=False)
            db.query(RoomChat).filter(
                RoomChat.room_code.in_(ghost_codes)
            ).delete(synchronize_session=False)
            db.query(WatchRoom).filter(
                WatchRoom.room_code.in_(ghost_codes)
            ).delete(synchronize_session=False)
            db.commit()

        return result
    finally:
        db.close()

