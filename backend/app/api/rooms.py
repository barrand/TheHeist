"""
REST API endpoints for room management
"""

import json
import logging
import time
from pathlib import Path
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from typing import List, Optional

from app.services.room_manager import get_room_manager
from app.services.storage_service import storage
from app.models.room import GameRoom, RoomStatus

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/rooms", tags=["rooms"])


class CreateRoomRequest(BaseModel):
    """Request to create a new room"""
    host_name: str = Field(..., description="Host player name")


class CreateRoomResponse(BaseModel):
    """Response with new room details"""
    room_code: str = Field(..., description="Generated room code")
    player_id: str = Field(..., description="Host player ID")
    room: dict = Field(..., description="Room data")


class RoomInfoResponse(BaseModel):
    """Room information response"""
    room_code: str
    player_count: int
    status: str
    scenario: Optional[str]
    is_joinable: bool = Field(..., description="New players can still join (LOBBY only)")
    is_rejoinable: bool = Field(
        ...,
        description=(
            "Existing players can reconnect (any non-terminal status). "
            "Used by refresh-to-rejoin and URL-based deep links."
        ),
    )


@router.post("/create", response_model=CreateRoomResponse)
async def create_room(request: CreateRoomRequest):
    """
    Create a new game room
    
    The creator becomes the host and can start the game once players are ready.
    """
    room_manager = get_room_manager()
    
    try:
        room, player_id = room_manager.create_room(request.host_name)
        
        return CreateRoomResponse(
            room_code=room.room_code,
            player_id=player_id,
            room=room.model_dump()
        )
    
    except Exception as e:
        logger.error(f"Error creating room: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Could not create room")


class QuickScenarioResponse(BaseModel):
    id: str
    scenario_id: str
    player_count: int
    roles: List[str]
    ready: bool


_ready_cache: dict[str, tuple[bool, float]] = {}
_CACHE_TTL = 300  # 5 minutes


def _is_scenario_ready(cache_base: str) -> bool:
    """Check if a scenario file exists (local disk or GCS), with TTL cache."""
    now = time.time()
    cached = _ready_cache.get(cache_base)
    if cached:
        ready, ts = cached
        if now - ts < _CACHE_TTL:
            return ready
    ready = (
        storage.exists(f"experiences/{cache_base}.json")
        or storage.exists(f"experiences/{cache_base}.md")
    )
    _ready_cache[cache_base] = (ready, now)
    return ready


@router.get("/quick-scenarios")
async def get_quick_scenarios(player_count: int = Query(..., ge=2, le=12)):
    """Return quick-start scenarios available for a given player count."""
    config_path = Path(__file__).parent.parent.parent.parent / "shared_data" / "quick_scenarios.json"
    try:
        with open(config_path) as f:
            data = json.load(f)
    except Exception:
        return []

    from app.services.experience_loader import scenario_cache_filename

    results: List[QuickScenarioResponse] = []
    for entry in data.get("scenarios", []):
        if entry["player_count"] != player_count:
            continue

        cache_base = scenario_cache_filename(entry["scenario_id"], sorted(entry["roles"]))

        results.append(QuickScenarioResponse(
            id=entry["id"],
            scenario_id=entry["scenario_id"],
            player_count=entry["player_count"],
            roles=entry["roles"],
            ready=_is_scenario_ready(cache_base),
        ))

    return results


@router.get("/{room_code}", response_model=RoomInfoResponse)
async def get_room_info(room_code: str):
    """
    Get information about a room
    
    Used to check if room exists before joining
    """
    room_manager = get_room_manager()
    
    room = room_manager.get_room(room_code)
    if not room:
        raise HTTPException(status_code=404, detail=f"Room {room_code} not found")
    
    return RoomInfoResponse(
        room_code=room.room_code,
        player_count=room.get_player_count(),
        status=room.status.value,
        scenario=room.scenario,
        is_joinable=room.status == RoomStatus.LOBBY and room.get_player_count() < 12,
        is_rejoinable=room.status not in (RoomStatus.COMPLETED, RoomStatus.ABANDONED),
    )


@router.get("/", response_model=List[RoomInfoResponse])
async def list_rooms():
    """
    List all active rooms
    
    For development/debugging - will be removed in production
    """
    room_manager = get_room_manager()
    
    rooms = []
    for room_code, room in room_manager.rooms.items():
        if room.status != RoomStatus.ABANDONED:
            rooms.append(RoomInfoResponse(
                room_code=room.room_code,
                player_count=room.get_player_count(),
                status=room.status.value,
                scenario=room.scenario,
                is_joinable=room.status == RoomStatus.LOBBY and room.get_player_count() < 12,
                is_rejoinable=room.status not in (RoomStatus.COMPLETED, RoomStatus.ABANDONED),
            ))
    
    return rooms
