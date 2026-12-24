import asyncio
from dataclasses import dataclass
import json
import logging
from typing import Any, Dict, Iterable, List, Optional
from fastapi import APIRouter, Depends, Query, WebSocket, WebSocketDisconnect, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import decode_access_token
from app.models.user import User

logger = logging.getLogger(__name__)
router = APIRouter()


@dataclass
class AuthenticatedConnection:
    websocket: WebSocket
    user_id: int
    username: str
    role: str
    assigned_truck_id: Optional[int]


class FleetWebSocketManager:
    def __init__(self):
        self.active_connections: List[AuthenticatedConnection] = []
        self._loop: Optional[asyncio.AbstractEventLoop] = None

    def set_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    async def connect(
        self,
        websocket: WebSocket,
        user_id: int,
        username: str,
        role: str,
        assigned_truck_id: Optional[int],
    ) -> AuthenticatedConnection:
        self._loop = asyncio.get_running_loop()
        await websocket.accept()
        conn = AuthenticatedConnection(
            websocket=websocket,
            user_id=user_id,
            username=username,
            role=role,
            assigned_truck_id=assigned_truck_id,
        )
        self.active_connections.append(conn)
        return conn

    def disconnect(self, websocket: WebSocket) -> None:
        self.active_connections = [c for c in self.active_connections if c.websocket is not websocket]

    async def _send_to_matching(
        self,
        event_type: str,
        payload: Dict[str, Any],
        predicate,
    ) -> int:
        message = json.dumps({"type": event_type, "payload": payload}, default=str)
        dead: List[WebSocket] = []
        sent = 0
        for conn in list(self.active_connections):
            if not predicate(conn):
                continue
            try:
                await conn.websocket.send_text(message)
                sent += 1
            except Exception:
                dead.append(conn.websocket)
        for ws in dead:
            self.disconnect(ws)
        return sent

    async def broadcast(self, event_type: str, payload: Dict[str, Any]) -> int:
        return await self._send_to_matching(event_type, payload, lambda _: True)

    async def send_to_roles(self, roles: Iterable[str], event_type: str, payload: Dict[str, Any]) -> int:
        role_set = set(roles)
        return await self._send_to_matching(event_type, payload, lambda c: c.role in role_set)

    async def send_to_truck(self, truck_id: int, event_type: str, payload: Dict[str, Any]) -> int:
        return await self._send_to_matching(
            event_type,
            payload,
            lambda c: c.assigned_truck_id == truck_id,
        )

    def _schedule_threadsafe(self, coro) -> None:
        try:
            running_loop = asyncio.get_running_loop()
            running_loop.create_task(coro)
            return
        except RuntimeError:
            pass

        if self._loop and not self._loop.is_closed():
            try:
                asyncio.run_coroutine_threadsafe(coro, self._loop)
                return
            except Exception as exc:
                logger.warning("Failed to dispatch WebSocket message: %s", exc)
        coro.close()

    def broadcast_sync(self, event_type: str, payload: Dict[str, Any]) -> None:
        if not self.active_connections:
            return
        self._schedule_threadsafe(self.broadcast(event_type, payload))

    def send_to_roles_sync(self, roles: Iterable[str], event_type: str, payload: Dict[str, Any]) -> None:
        if not self.active_connections:
            return
        self._schedule_threadsafe(self.send_to_roles(roles, event_type, payload))

    def send_to_truck_sync(self, truck_id: int, event_type: str, payload: Dict[str, Any]) -> None:
        if not self.active_connections:
            return
        self._schedule_threadsafe(self.send_to_truck(truck_id, event_type, payload))


ws_manager = FleetWebSocketManager()


def _authenticate_ws_token(websocket: WebSocket, token: Optional[str], db: Session) -> Optional[dict]:
    auth_token = token
    if not auth_token:
        auth_header = websocket.headers.get("authorization") or websocket.headers.get("Authorization")
        if auth_header and auth_header.lower().startswith("bearer "):
            auth_token = auth_header[7:].strip()
    if not auth_token:
        return None

    try:
        payload = decode_access_token(auth_token)
    except Exception:
        return None

    username = payload.get("sub")
    if not username:
        return None

    user = db.query(User).filter(User.username == username).first()
    if not user or not user.is_active or not user.role:
        return None
    return {
        "user_id": user.id,
        "username": user.username,
        "role": user.role.name,
        "assigned_truck_id": user.assigned_truck_id,
    }


@router.websocket("/ws/fleet")
async def fleet_websocket(
    websocket: WebSocket,
    token: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
):
    user_info = _authenticate_ws_token(websocket, token, db)
    if not user_info:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Authentication required.")
        return

    await ws_manager.connect(
        websocket=websocket,
        user_id=user_info["user_id"],
        username=user_info["username"],
        role=user_info["role"],
        assigned_truck_id=user_info["assigned_truck_id"],
    )
    try:
        await websocket.send_text(
            json.dumps(
                {
                    "type": "connected",
                    "payload": {
                        "status": "ok",
                        "username": user_info["username"],
                        "role": user_info["role"],
                        "assigned_truck_id": user_info["assigned_truck_id"],
                    },
                }
            )
        )
        while True:
            data = await websocket.receive_text()
            if data == "ping":
                await websocket.send_text(json.dumps({"type": "pong"}))
    except WebSocketDisconnect:
        ws_manager.disconnect(websocket)
