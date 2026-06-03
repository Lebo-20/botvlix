import json
from typing import Dict, Set, Any
from fastapi import WebSocket

class WebSocketConnectionManager:
    def __init__(self):
        # Maps room_code -> Dict[user_id, WebSocket]
        self.active_connections: Dict[str, Dict[int, WebSocket]] = {}

    async def connect(self, room_code: str, user_id: int, websocket: WebSocket):
        await websocket.accept()
        if room_code not in self.active_connections:
            self.active_connections[room_code] = {}
        # Avoid duplicate connection by closing existing one if any
        if user_id in self.active_connections[room_code]:
            try:
                await self.active_connections[room_code][user_id].close()
            except Exception:
                pass
        self.active_connections[room_code][user_id] = websocket

    def disconnect(self, room_code: str, user_id: int):
        if room_code in self.active_connections:
            if user_id in self.active_connections[room_code]:
                del self.active_connections[room_code][user_id]
            if not self.active_connections[room_code]:
                del self.active_connections[room_code]

    async def send_personal_message(self, message: Dict[str, Any], websocket: WebSocket):
        await websocket.send_text(json.dumps(message))

    async def broadcast_to_room(self, room_code: str, message: Dict[str, Any], exclude_user_id: int = None):
        if room_code in self.active_connections:
            connections = list(self.active_connections[room_code].items())
            for user_id, websocket in connections:
                if exclude_user_id is not None and user_id == exclude_user_id:
                    continue
                try:
                    await websocket.send_text(json.dumps(message))
                except Exception:
                    # Connection might be dead, we'll let disconnect handle it or clean up on failure
                    pass

    async def send_to_user(self, room_code: str, user_id: int, message: Dict[str, Any]):
        """Send a message to a specific user in a room (used for WebRTC signaling)."""
        if room_code in self.active_connections:
            ws = self.active_connections[room_code].get(user_id)
            if ws:
                try:
                    await ws.send_text(json.dumps(message))
                except Exception:
                    pass

    def get_connected_users(self, room_code: str) -> list:
        """Get list of connected user IDs in a room."""
        if room_code in self.active_connections:
            return list(self.active_connections[room_code].keys())
        return []

# Singleton manager
manager = WebSocketConnectionManager()
