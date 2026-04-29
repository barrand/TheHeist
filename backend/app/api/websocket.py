"""
WebSocket API endpoints for real-time multiplayer
"""

import asyncio
import logging
import json
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from typing import Dict, Any, Tuple

from app.services.room_manager import get_room_manager
from app.services.websocket_manager import get_ws_manager
from app.services.experience_loader import ExperienceLoader
from app.services.game_state_manager import get_game_state_manager
from app.models.room import RoomStatus
from app.models.websocket import (
    JoinRoomMessage,
    SelectRoleMessage,
    StartGameMessage,
    CompleteTaskMessage,
    NPCMessageRequest,
    MoveLocationMessage,
    HandoffItemMessage,
    SearchRoomMessage,
    PickupItemMessage,
    PlayerJoinedMessage,
    PlayerDisconnectedMessage,
    PlayerReconnectedMessage,
    RoleSelectedMessage,
    GameStartedMessage,
    TaskCompletedMessage,
    TaskUnlockedMessage,
    PlayerMovedMessage,
    SearchResultsMessage,
    ItemPickedUpMessage,
    ItemTransferredMessage,
    ErrorMessage,
    RoomStateMessage,
    AllTasksCompleteMessage,
    GameEndedMessage,
    NarrativeBeatMessage,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/ws", tags=["websocket"])

# Disconnect grace period: when a WebSocket drops we wait this long before
# broadcasting player_disconnected and (in LOBBY) freeing the slot. Gives
# transient hiccups, tab throttling, and browser refreshes a chance to heal
# silently via the auto-reconnect path.
DISCONNECT_GRACE_SECONDS = 30

# Pending disconnect timers keyed by (room_code, player_id). Each entry is
# an asyncio.Task running _disconnect_after_grace. Creating a new entry cancels
# the previous one automatically via the rejoin path.
_disconnect_timers: Dict[Tuple[str, str], asyncio.Task] = {}


def _cancel_disconnect_timer(room_code: str, player_id: str) -> bool:
    """Cancel any pending disconnect grace timer for this player.
    Returns True if a timer was cancelled (meaning we were within the grace window)."""
    key = (room_code, player_id)
    task = _disconnect_timers.pop(key, None)
    if task and not task.done():
        task.cancel()
        logger.info(f"⏱️ Cancelled pending disconnect timer for {player_id} in room {room_code}")
        return True
    return False


async def _disconnect_after_grace(room_code: str, player_id: str) -> None:
    """Wait the grace window; if still disconnected, broadcast and (in LOBBY) free the slot."""
    try:
        await asyncio.sleep(DISCONNECT_GRACE_SECONDS)
    except asyncio.CancelledError:
        return

    room_manager = get_room_manager()
    ws_manager = get_ws_manager()

    room = room_manager.get_room(room_code)
    if not room or player_id not in room.players:
        _disconnect_timers.pop((room_code, player_id), None)
        return

    player = room.players[player_id]
    # If they reconnected via a different code path, bail.
    if player.connected:
        _disconnect_timers.pop((room_code, player_id), None)
        return

    logger.info(f"⏱️ Grace period expired for {player.name} ({player_id}) in room {room_code}")

    msg = PlayerDisconnectedMessage(
        type="player_disconnected",
        player_id=player_id,
        player_name=player.name,
    ).model_dump(mode='json')
    await ws_manager.broadcast_to_room(room_code, msg)

    # In LOBBY only, free the slot so someone else can take the name/seat.
    # In SETUP/IN_PROGRESS we keep the slot so they can still rejoin by URL.
    if room.status == RoomStatus.LOBBY:
        room_manager.remove_player(room_code, player_id)

    _disconnect_timers.pop((room_code, player_id), None)


@router.websocket("/{room_code}")
async def websocket_endpoint(websocket: WebSocket, room_code: str):
    """
    WebSocket endpoint for room communication
    
    Args:
        websocket: WebSocket connection
        room_code: Room code to connect to
    """
    room_manager = get_room_manager()
    ws_manager = get_ws_manager()
    player_id: str = None
    
    try:
        # Accept connection
        await websocket.accept()
        logger.info(f"🔌 WebSocket connection accepted for room {room_code}")
        
        # Wait for initial join message
        while True:
            data = await websocket.receive_json()
            message_type = data.get("type")
            
            if message_type == "join_room":
                player_name = data.get("player_name")
                provided_pid = data.get("player_id")  # optional, from client localStorage

                room = room_manager.get_room(room_code)
                if not room:
                    # Auto-create room if it doesn't exist (E2E testing support).
                    # First joiner becomes host.
                    from app.models.room import GameRoom
                    from app.models.room import RoomStatus as RoomStatusEnum
                    room = GameRoom(
                        room_code=room_code,
                        host_id="",
                        players={},
                        status=RoomStatusEnum.LOBBY
                    )
                    room_manager.rooms[room_code] = room
                    logger.info(f"✨ Auto-created room {room_code} for first joiner {player_name}")

                # --- Join resolution ---------------------------------------------------
                # Priority 1: authoritative rejoin via client-supplied player_id
                #             (ONLY if the typed name matches the slot's name —
                #             guards against leaked/shared localStorage across
                #             different people on the same device).
                # Priority 2: name matches a player currently marked disconnected
                #             (refresh-to-rejoin, or within grace window).
                # Priority 3: name matches a currently-connected player -> REJECT.
                # Priority 4: fresh join via room_manager.join_room (LOBBY only).
                is_rejoin = False

                if provided_pid and provided_pid in room.players:
                    slot = room.players[provided_pid]
                    if slot.name == player_name:
                        player_id = provided_pid
                        slot.connected = True
                        is_rejoin = True
                        logger.info(
                            f"🔁 Player {player_name} rejoined by player_id ({player_id}) in room {room_code}"
                        )
                    else:
                        # The client supplied a player_id whose slot belongs to
                        # someone else (leaked/shared localStorage). Ignore the
                        # pid entirely and fall through to name-based resolution.
                        logger.warning(
                            f"⚠️ Ignoring stale player_id {provided_pid} (slot belongs to "
                            f"'{slot.name}') for joiner '{player_name}' in room {room_code}"
                        )
                        provided_pid = None

                if not is_rejoin:
                    name_match_disconnected = None
                    name_match_connected = None
                    for pid, p in room.players.items():
                        if p.name == player_name:
                            if p.connected:
                                name_match_connected = pid
                            else:
                                name_match_disconnected = pid
                            break

                    if name_match_disconnected:
                        player_id = name_match_disconnected
                        room.players[player_id].connected = True
                        is_rejoin = True
                        logger.info(f"🔄 Player {player_name} ({player_id}) rejoined by name match in room {room_code}")
                    elif name_match_connected:
                        logger.warning(
                            f"🚫 Rejecting duplicate-name join for '{player_name}' in room {room_code} "
                            f"(existing connected player_id={name_match_connected})"
                        )
                        await websocket.send_json({
                            "type": "error",
                            "code": "name_taken",
                            "message": f"The name \"{player_name}\" is already taken in this room. Pick another.",
                        })
                        await websocket.close()
                        return
                    else:
                        result = room_manager.join_room(room_code, player_name)
                        if not result:
                            await websocket.send_json({
                                "type": "error",
                                "code": "room_not_joinable",
                                "message": "Could not join room (it may be full, in progress, or closed).",
                            })
                            await websocket.close()
                            return
                        room, player_id = result

                # Cancel any pending grace-period timer for this player
                was_in_grace = _cancel_disconnect_timer(room_code, player_id)

                # Register WebSocket connection (replaces any stale socket under same pid)
                await ws_manager.connect(room_code, player_id, websocket)
                
                # Send room state to joining player
                room_state = RoomStateMessage(
                    type="room_state",
                    room_code=room_code,
                    players=[p.model_dump(mode='json') for p in room.players.values()],
                    scenario=room.scenario,
                    status=room.status.value,
                    your_player_id=player_id,
                    is_host=room.is_host(player_id)
                )
                room_state_dict = room_state.model_dump(mode='json')
                logger.info(f"📤 Sending room_state to player {player_id}")
                await websocket.send_json(room_state_dict)
                logger.info(f"✅ room_state sent to player {player_id}")
                
                # If room is in SETUP, tell the reconnecting client to show scenario details
                if room.status == RoomStatus.SETUP:
                    logger.info(f"🔧 Room {room_code} in SETUP — sending lobby_advanced to reconnecting player {player_id}")
                    await websocket.send_json({"type": "lobby_advanced", "scenario": room.scenario})

                # If game already in progress, send game_started message to late joiner
                if room.status == RoomStatus.IN_PROGRESS and room.game_state:
                    logger.info(f"🎮 Game already in progress, sending game_started to late joiner {player_id}")
                    
                    # Get player's role
                    player_role = room.players[player_id].role
                    if player_role:
                        # Get tasks for this player's role
                        your_tasks = [
                            task for task in room.game_state.get('tasks', [])
                            if task.get('role') == player_role
                        ]
                        
                        game_started_msg = {
                            "type": "game_started",
                            "scenario": room.scenario,
                            "objective": room.game_state.get('objective', ''),
                            "your_tasks": your_tasks
                        }
                        
                        await websocket.send_json(game_started_msg)
                        logger.info(f"✅ Sent game_started to late joiner {player_id}")
                
                # Broadcast: new join gets player_joined; rejoin gets player_reconnected
                # (only if the grace timer had already expired and we'd announced a drop,
                # or just to unconditionally refresh any "(dropped)" pill in other clients).
                if is_rejoin:
                    reconnect_msg = PlayerReconnectedMessage(
                        type="player_reconnected",
                        player_id=player_id,
                        player_name=room.players[player_id].name,
                    ).model_dump(mode='json')
                    await ws_manager.broadcast_to_room(room_code, reconnect_msg, exclude_player=player_id)
                else:
                    player_joined = PlayerJoinedMessage(
                        type="player_joined",
                        player=room.players[player_id].model_dump(mode='json')
                    )
                    await ws_manager.broadcast_to_room(
                        room_code,
                        player_joined.model_dump(mode='json'),
                        exclude_player=player_id
                    )

                break  # Exit initial join loop
        
        # Main message handling loop
        while True:
            data = await websocket.receive_json()
            message_type = data.get("type")
            
            logger.info(f"📨 Received {message_type} from player {player_id} in room {room_code}")
            
            # Route message to appropriate handler
            if message_type == "select_scenario":
                await handle_select_scenario(room_code, player_id, data)

            elif message_type == "lobby_advance":
                await handle_lobby_advance(room_code, player_id)

            elif message_type == "request_room_state":
                await handle_request_room_state(room_code, player_id)

            elif message_type == "lobby_retreat":
                await handle_lobby_retreat(room_code, player_id)

            elif message_type == "select_role":
                await handle_select_role(room_code, player_id, data)
            
            elif message_type == "start_game":
                await handle_start_game(room_code, player_id, data)
            
            elif message_type == "complete_task":
                await handle_complete_task(room_code, player_id, data)
            
            elif message_type == "npc_message":
                await handle_npc_message(room_code, player_id, data)
            
            elif message_type == "move_location":
                await handle_move_location(room_code, player_id, data)
            
            elif message_type == "handoff_item":
                await handle_handoff_item(room_code, player_id, data)
            
            elif message_type == "search_room":
                await handle_search_room(room_code, player_id, data)
            
            elif message_type == "pickup_item":
                await handle_pickup_item(room_code, player_id, data)
            
            elif message_type == "use_item":
                await handle_use_item(room_code, player_id, data)
            
            elif message_type == "drop_item":
                await handle_drop_item(room_code, player_id, data)

            elif message_type == "escape":
                await handle_escape(room_code, player_id)

            else:
                logger.warning(f"Unknown message type: {message_type}")
                await websocket.send_json({
                    "type": "error",
                    "message": f"Unknown message type: {message_type}"
                })
    
    except WebSocketDisconnect:
        logger.info(f"🔌 WebSocket disconnected for player {player_id} in room {room_code}")
    
    except Exception as e:
        logger.error(f"WebSocket error: {e}", exc_info=True)
    
    finally:
        # Clean up connection. We mark the player disconnected immediately but
        # DO NOT broadcast player_disconnected right away — a grace period lets
        # refresh/hiccup/auto-reconnect flows heal silently. After the grace
        # period the timer will broadcast (and in LOBBY, free the slot).
        if player_id:
            ws_manager.disconnect(room_code, player_id)

            room = room_manager.get_room(room_code)
            if room and player_id in room.players:
                room.players[player_id].connected = False

                # Only schedule a timer if one isn't already pending for this player
                key = (room_code, player_id)
                if key not in _disconnect_timers or _disconnect_timers[key].done():
                    logger.info(
                        f"⏱️ Starting {DISCONNECT_GRACE_SECONDS}s disconnect grace for "
                        f"{room.players[player_id].name} ({player_id}) in room {room_code}"
                    )
                    _disconnect_timers[key] = asyncio.create_task(
                        _disconnect_after_grace(room_code, player_id)
                    )


async def handle_select_scenario(room_code: str, player_id: str, data: Dict[str, Any]) -> None:
    """Handle scenario selection (host only, lobby phase)"""
    room_manager = get_room_manager()
    ws_manager = get_ws_manager()

    scenario_id = data.get("scenario_id")
    if not scenario_id:
        await ws_manager.send_to_player(room_code, player_id, {
            "type": "error", "message": "No scenario_id provided"
        })
        return

    success = room_manager.set_scenario(room_code, player_id, scenario_id)
    if not success:
        await ws_manager.send_to_player(room_code, player_id, {
            "type": "error", "message": "Could not set scenario (not host or room not in lobby)"
        })
        return

    await ws_manager.broadcast_to_room(room_code, {
        "type": "scenario_selected",
        "scenario_id": scenario_id,
        "by_player_id": player_id,
    })
    logger.info(f"🎬 Scenario {scenario_id} selected by {player_id} in room {room_code}")


async def handle_lobby_advance(room_code: str, player_id: str) -> None:
    """Host advances from lobby to setup (locks room)"""
    room_manager = get_room_manager()
    ws_manager = get_ws_manager()

    success = room_manager.advance_lobby(room_code, player_id)
    if not success:
        await ws_manager.send_to_player(room_code, player_id, {
            "type": "error",
            "message": "Cannot advance (not host, not enough players, or no scenario selected)"
        })
        return

    room = room_manager.get_room(room_code)
    await ws_manager.broadcast_to_room(room_code, {
        "type": "lobby_advanced",
        "scenario": room.scenario,
    })
    logger.info(f"➡️ Room {room_code} advanced to SETUP by {player_id}")

    # Everyone still has the room_state from their original lobby join (roles
    # were all null). Push a fresh authoritative snapshot so Scenario Details and
    # any late listeners start from the same server truth before role picks.
    players_payload = [p.model_dump(mode="json") for p in room.players.values()]
    conn_ids = ws_manager.get_room_connection_ids(room_code)
    for pid in conn_ids:
        rs = RoomStateMessage(
            type="room_state",
            room_code=room_code,
            players=players_payload,
            scenario=room.scenario,
            status=room.status.value,
            your_player_id=pid,
            is_host=room.is_host(pid),
        ).model_dump(mode="json")
        await ws_manager.send_to_player(room_code, pid, rs)
    logger.info(
        f"📤 Refreshed room_state to {len(conn_ids)} socket(s) after SETUP for room {room_code}"
    )


async def handle_request_room_state(room_code: str, player_id: str) -> None:
    """Client asks for a fresh room_state (e.g. Scenario Details mounted after a missed WS event)."""
    room_manager = get_room_manager()
    ws_manager = get_ws_manager()
    room = room_manager.get_room(room_code)
    if not room or player_id not in room.players:
        return
    rs = RoomStateMessage(
        type="room_state",
        room_code=room_code,
        players=[p.model_dump(mode="json") for p in room.players.values()],
        scenario=room.scenario,
        status=room.status.value,
        your_player_id=player_id,
        is_host=room.is_host(player_id),
    ).model_dump(mode="json")
    await ws_manager.send_to_player(room_code, player_id, rs)
    logger.debug(f"📤 request_room_state → room_state for {player_id} in {room_code}")


async def handle_lobby_retreat(room_code: str, player_id: str) -> None:
    """Host retreats from setup back to lobby (re-opens room, clears roles)"""
    room_manager = get_room_manager()
    ws_manager = get_ws_manager()

    success = room_manager.retreat_lobby(room_code, player_id)
    if not success:
        await ws_manager.send_to_player(room_code, player_id, {
            "type": "error",
            "message": "Cannot go back (not host or not in setup phase)"
        })
        return

    await ws_manager.broadcast_to_room(room_code, {"type": "lobby_retreated"})
    logger.info(f"⬅️ Room {room_code} retreated to LOBBY by {player_id}")


async def handle_select_role(room_code: str, player_id: str, data: Dict[str, Any]) -> None:
    """Handle role selection (with optional difficulty)"""
    room_manager = get_room_manager()
    ws_manager = get_ws_manager()
    
    role = data.get("role")
    difficulty = data.get("difficulty", "easy")
    
    logger.info(f"🎭 Player {player_id} selecting role: {role} (difficulty: {difficulty}) in room {room_code}")
    
    success = room_manager.set_player_role(room_code, player_id, role)
    if not success:
        logger.warning(f"❌ Role selection failed for {player_id} - role {role} (already taken or game started)")
        # Also echo the authoritative current state back to this player so any
        # optimistic UI update can roll back immediately.
        room = room_manager.get_room(room_code)
        current_role = room.players[player_id].role if room and player_id in room.players else None
        await ws_manager.send_to_player(room_code, player_id, {
            "type": "error",
            "code": "role_unavailable",
            "message": f"'{role}' is already taken. Pick another role.",
            "role": role,
            "current_role": current_role,
        })
        return
    
    # Set difficulty and broadcast role selection
    room = room_manager.get_room(room_code)
    player = room.players[player_id]
    player.difficulty = difficulty
    
    logger.info(f"✅ Role {role} (difficulty: {difficulty}) assigned to {player.name} ({player_id})")
    logger.info(f"📢 Broadcasting role_selected to all players in room {room_code}")
    
    role_selected = RoleSelectedMessage(
        type="role_selected",
        player_id=player_id,
        player_name=player.name,
        role=role,
        difficulty=difficulty
    )
    
    role_dict = role_selected.model_dump(mode='json')
    # Attach an authoritative snapshot of every player's current role so any
    # client that missed earlier role_selected events (e.g. navigated mid-flow,
    # reconnected after a blip, mounted a new screen with a stale cache) can
    # fully resync its UI from this single broadcast.
    role_dict["players"] = [p.model_dump(mode='json') for p in room.players.values()]
    logger.info(f"📤 Broadcasting role_selected message with {len(role_dict['players'])} player snapshot")
    await ws_manager.broadcast_to_room(room_code, role_dict)


async def handle_start_game(room_code: str, player_id: str, data: Dict[str, Any]) -> None:
    """Handle game start (host only)"""
    room_manager = get_room_manager()
    ws_manager = get_ws_manager()
    
    scenario = data.get("scenario")
    
    # Start game
    success = room_manager.start_game(room_code, player_id, scenario)
    if not success:
        await ws_manager.send_to_player(room_code, player_id, {
            "type": "error",
            "message": "Could not start game (not host, not enough players, or roles not selected)"
        })
        return

    # Immediately notify everyone that the heist is starting so all clients
    # (not just the host) can show a generation/loading modal right away.
    await ws_manager.broadcast_to_room(room_code, {
        "type": "scenario_generating",
        "message": "🎯 Assembling your crew...",
    })

    # Load experience — generate on the fly if the file doesn't exist yet
    room = room_manager.get_room(room_code)
    selected_roles = room.get_selected_roles()
    
    try:
        loader = ExperienceLoader(experiences_dir="experiences")
        from app.services.experience_loader import scenario_cache_filename
        cache_base = scenario_cache_filename(scenario, selected_roles)

        # Try loading (checks local disk then GCS). If missing, generate on the fly.
        try:
            game_state = loader.load_experience(scenario, selected_roles)
        except FileNotFoundError:
            from app.services.scenario_generator_service import generate_scenario

            async def _broadcast(msg: str):
                await ws_manager.broadcast_to_room(room_code, {
                    "type": "scenario_generating",
                    "message": msg
                })

            ok = await generate_scenario(scenario, selected_roles, _broadcast)
            if not ok:
                await ws_manager.send_to_player(room_code, player_id, {
                    "type": "error",
                    "message": "Scenario generation failed. Please try again."
                })
                return
            game_state = loader.load_experience(scenario, selected_roles)
        
        # Store game state in game state manager
        game_state_manager = get_game_state_manager()
        game_state_manager.set_game_state(room_code, game_state)
        
        # Set all players to the starting location (first location in scenario)
        if game_state.locations:
            starting_location = game_state.locations[0].id
            logger.info(f"🏠 Setting all players to starting location: {starting_location}")
            for player in room.players.values():
                player.location = starting_location
                logger.info(f"  📍 {player.name} ({player.role}) → {starting_location}")
        
        # Skip image generation if requested (for E2E testing)
        skip_images = data.get("skip_images", False)
        
        if not skip_images:
            from app.services.image_generator import generate_all_images_for_experience

            async def _img_broadcast(msg: str):
                await ws_manager.broadcast_to_room(room_code, {
                    "type": "scenario_generating",
                    "message": msg,
                })

            await _img_broadcast("🎯 Preparing your heist...")

            experience_dict = {
                'scenario_id': game_state.scenario,
                'objective': game_state.objective,
                'locations': [loc.model_dump() for loc in game_state.locations],
                'items_by_location': {
                    loc: [item.model_dump() for item in items]
                    for loc, items in game_state.items_by_location.items()
                },
                'npcs': [npc.model_dump() for npc in game_state.npcs]
            }

            logger.info(f"🎨 Starting image generation for {cache_base}...")
            success = await generate_all_images_for_experience(
                cache_base, experience_dict,
                cache_name=cache_base,
                broadcast=_img_broadcast,
            )
            
            if success:
                logger.info(f"✅ Image generation complete for {cache_base}")
            else:
                logger.warning(f"⚠️ Image generation had errors for {cache_base}, continuing anyway")
        else:
            logger.info(f"⏭️  Skipping image generation (E2E testing mode)")
        
        players_snapshot = [
            {
                "id": p.id,
                "name": p.name,
                "role": p.role,
                "location": p.location,
            }
            for p in room.players.values()
        ]

        # Send game started to each player with their specific tasks
        for pid, player in room.players.items():
            player_tasks = game_state.get_available_tasks_for_role(player.role)
            task_ids = [t.id for t in player_tasks]
            logger.info(f"📋 Player {player.role} starting with {len(task_ids)} tasks: {task_ids}")
            
            game_started = GameStartedMessage(
                type="game_started",
                scenario=scenario,
                experience_id=cache_base,
                objective=game_state.objective,
                your_tasks=[task.model_dump(mode='json') for task in player_tasks],
                npcs=[npc.model_dump(mode='json') for npc in game_state.npcs],
                locations=[loc.model_dump(mode='json') for loc in game_state.locations],
                starting_location=player.location,
                briefing=game_state.briefing,
                players=players_snapshot,
                role_display_names=game_state.role_display_names,
            )
            logger.info(f"📍 Sending {len(game_state.locations)} locations to player {pid} (starting at {player.location})")
            await ws_manager.send_to_player(room_code, pid, game_started.model_dump(mode='json'))
        
        # Send game_start narrative beats after all players have received game_started
        await _broadcast_narrative_beats(room_code, "game_start")
        
        logger.info(f"🎮 Game started in room {room_code} - scenario: {scenario}")
    
    except Exception as e:
        logger.error(f"Error loading experience: {e}", exc_info=True)
        await ws_manager.send_to_player(room_code, player_id, {
            "type": "error",
            "message": f"Could not load experience: {str(e)}"
        })


async def handle_complete_task(room_code: str, player_id: str, data: Dict[str, Any]) -> None:
    """Handle task completion (for manual-complete types: INFO_SHARE, MINIGAME)"""
    ws_manager = get_ws_manager()
    room_manager = get_room_manager()
    game_state_manager = get_game_state_manager()
    
    task_id = data.get("task_id")
    
    room = room_manager.get_room(room_code)
    if not room or player_id not in room.players:
        return
    
    player = room.players[player_id]
    
    # Validate and complete via GameStateManager (auto-detects E2E mode)
    success, newly_available, error = game_state_manager.complete_task(
        room_code, task_id, player_id, room
    )
    
    if not success:
        await ws_manager.send_to_player(room_code, player_id, {
            "type": "error",
            "message": error or f"Cannot complete task {task_id}"
        })
        return
    
    # Broadcast task completed
    await _broadcast_task_completed(room_code, task_id, player_id, player.name, newly_available)
    
    # Also check for item-based unlocks (tasks that depend on items in inventory)
    player_item_ids = {inv_item.id for inv_item in player.inventory}
    game_state = game_state_manager.get_game_state(room_code)
    if game_state:
        item_unlocks = game_state.check_unlocks_with_items(player_item_ids)
        for new_task_id in item_unlocks:
            new_task = game_state.tasks.get(new_task_id)
            if new_task:
                for pid, p in room.players.items():
                    if p.role == new_task.assigned_role:
                        from app.models.websocket import TaskUnlockedMessage
                        unlocked_msg = TaskUnlockedMessage(
                            type="task_unlocked",
                            task=new_task.model_dump(mode='json')
                        )
                        await ws_manager.send_to_player(room_code, pid, unlocked_msg.model_dump(mode='json'))
                logger.info(f"🔓 Task {new_task_id} unlocked (ITEM prerequisite met after task {task_id} completion)")


async def _broadcast_task_completed(
    room_code: str, task_id: str, player_id: str, player_name: str, newly_available: list,
    achieved_outcomes: list = None
) -> None:
    """Broadcast task completion and send newly unlocked tasks to appropriate players"""
    ws_manager = get_ws_manager()
    room_manager = get_room_manager()
    game_state_manager = get_game_state_manager()
    
    game_state = game_state_manager.get_game_state(room_code)
    completion_flavor = ""
    if game_state:
        task_obj = game_state.tasks.get(task_id)
        if task_obj:
            completion_flavor = task_obj.completion_flavor or ""
    
    task_completed = TaskCompletedMessage(
        type="task_completed",
        task_id=task_id,
        by_player_id=player_id,
        by_player_name=player_name,
        newly_available=newly_available,
        achieved_outcomes=achieved_outcomes or [],
        completion_flavor=completion_flavor,
    )
    await ws_manager.broadcast_to_room(room_code, task_completed.model_dump(mode='json'))
    
    # Send newly unlocked tasks to the players whose roles match
    if newly_available:
        room = room_manager.get_room(room_code)
        game_state = game_state_manager.get_game_state(room_code)
        if room and game_state:
            for new_task_id in newly_available:
                new_task = game_state.tasks.get(new_task_id)
                if not new_task:
                    continue
                # Find player(s) with this role and send them the task
                for pid, p in room.players.items():
                    if p.role == new_task.assigned_role:
                        unlocked_msg = TaskUnlockedMessage(
                            type="task_unlocked",
                            task=new_task.model_dump(mode='json')
                        )
                        await ws_manager.send_to_player(room_code, pid, unlocked_msg.model_dump(mode='json'))
    
    logger.info(f"✅ Task {task_id} completed by {player_name}, unlocked {len(newly_available)} tasks")

    # Broadcast any narrative beats triggered by this task completion
    await _broadcast_narrative_beats(room_code, f"task_completed:{task_id}")

    # Detect act transitions: if this is the first task completed in a new act, broadcast
    if game_state:
        completed_task = game_state.tasks.get(task_id)
        if completed_task:
            current_act = completed_task.act
            other_completed_in_act = any(
                t.status.value == "completed" and t.id != task_id and t.act == current_act
                for t in game_state.tasks.values()
            )
            if not other_completed_in_act and current_act > 1:
                await _broadcast_narrative_beats(room_code, f"act_transition:{current_act}")

    # Check if every task is now done — if so, unlock the Escape Now button for all players
    if game_state_manager.check_all_tasks_complete(room_code):
        logger.info(f"🏁 All tasks complete in room {room_code} — broadcasting all_tasks_complete")
        await _broadcast_narrative_beats(room_code, "all_tasks_complete")
        await ws_manager.broadcast_to_room(room_code, AllTasksCompleteMessage().model_dump(mode='json'))


async def _broadcast_narrative_beats(room_code: str, trigger: str) -> None:
    """Find and broadcast any narrative beats matching the given trigger."""
    ws_manager = get_ws_manager()
    game_state_manager = get_game_state_manager()

    game_state = game_state_manager.get_game_state(room_code)
    if not game_state or not game_state.narrative_beats:
        return

    for beat in game_state.narrative_beats:
        if beat.get("trigger") != trigger:
            continue
        beat_msg = NarrativeBeatMessage(
            text=beat["text"],
            trigger=trigger,
        )
        audience = beat.get("audience", "all")
        if audience == "all":
            await ws_manager.broadcast_to_room(room_code, beat_msg.model_dump(mode='json'))
        elif audience.startswith("role:"):
            target_role = audience.split(":", 1)[1]
            room_manager = get_room_manager()
            room = room_manager.get_room(room_code)
            if room:
                for pid, p in room.players.items():
                    if p.role == target_role:
                        await ws_manager.send_to_player(room_code, pid, beat_msg.model_dump(mode='json'))
        logger.info(f"📖 Narrative beat [{trigger}] → {audience}: {beat['text'][:60]}...")


async def handle_escape(room_code: str, player_id: str) -> None:
    """Handle a player pressing the Escape Now button — ends the game for the whole room."""
    ws_manager = get_ws_manager()
    room_manager = get_room_manager()
    game_state_manager = get_game_state_manager()

    room = room_manager.get_room(room_code)
    if not room or player_id not in room.players:
        return

    if not game_state_manager.check_all_tasks_complete(room_code):
        await ws_manager.send_to_player(room_code, player_id, {
            "type": "error",
            "message": "Not all tasks are complete yet — the crew isn't ready to escape!"
        })
        return

    player_name = room.players[player_id].name
    logger.info(f"🚪 {player_name} triggered escape in room {room_code} — ending game")

    game_ended = GameEndedMessage(
        result="success",
        summary=f"{player_name} led the crew to safety. The heist is complete.",
        objective=getattr(room, "objective", None),
        scenario=getattr(room, "scenario", None),
    )
    await ws_manager.broadcast_to_room(room_code, game_ended.model_dump(mode='json'))


async def handle_npc_message(room_code: str, player_id: str, data: Dict[str, Any]) -> None:
    """Handle NPC conversation message"""
    ws_manager = get_ws_manager()
    room_manager = get_room_manager()
    game_state_manager = get_game_state_manager()
    
    task_id = data.get("task_id")
    npc_id = data.get("npc_id")
    message = data.get("message", "")
    
    logger.info(f"💬 NPC message from {player_id} to {npc_id} for task {task_id}: {message[:50]}...")
    
    room = room_manager.get_room(room_code)
    if not room or player_id not in room.players:
        return
    
    player = room.players[player_id]
    
    # For player role NPCs (ending with _player), auto-complete the task
    # In real game, this would involve actual NPC conversation logic
    if npc_id and npc_id.endswith("_player"):
        logger.info(f"📩 Player NPC task - auto-completing {task_id}")
        
        # Complete the task
        success, newly_available, error = game_state_manager.complete_task(
            room_code, task_id, player_id, room
        )
        
        if success:
            # Send acknowledgment
            await ws_manager.send_to_player(room_code, player_id, {
                "type": "npc_response",
                "task_id": task_id,
                "npc_id": npc_id,
                "text": f"Got it! Let's proceed with the plan.",
                "success": True
            })
            
            # Broadcast task completion
            await _broadcast_task_completed(room_code, task_id, player_id, player.name, newly_available)
        else:
            await ws_manager.send_to_player(room_code, player_id, {
                "type": "error",
                "message": error or f"Cannot complete NPC task {task_id}"
            })
    else:
        # For AI NPCs, would integrate with NPCConversationService
        # For now, just acknowledge
        await ws_manager.send_to_player(room_code, player_id, {
            "type": "npc_response",
            "task_id": task_id,
            "npc_id": npc_id,
            "text": "I understand.",
            "success": False
        })


async def handle_move_location(room_code: str, player_id: str, data: Dict[str, Any]) -> None:
    """Handle player location change"""
    ws_manager = get_ws_manager()
    room_manager = get_room_manager()
    
    location = data.get("location")
    
    room = room_manager.get_room(room_code)
    if room and player_id in room.players:
        # Normalize location to lowercase for consistent comparison with task locations
        norm = location.lower() if location else location
        room.players[player_id].location = norm

        player_moved = PlayerMovedMessage(
            type="player_moved",
            player_id=player_id,
            player_name=room.players[player_id].name,
            location=norm,
        )
        await ws_manager.broadcast_to_room(room_code, player_moved.model_dump(mode='json'))


async def handle_handoff_item(room_code: str, player_id: str, data: Dict[str, Any]) -> None:
    """Handle item handoff between players"""
    ws_manager = get_ws_manager()
    room_manager = get_room_manager()
    
    item_id = data.get("item_id")
    to_player_id = data.get("to_player_id")
    
    room = room_manager.get_room(room_code)
    if not room or player_id not in room.players or to_player_id not in room.players:
        await ws_manager.send_to_player(room_code, player_id, {
            "type": "error",
            "message": "Invalid transfer request"
        })
        return
    
    from_player = room.players[player_id]
    to_player = room.players[to_player_id]

    if not from_player.location or not to_player.location:
        await ws_manager.send_to_player(room_code, player_id, {
            "type": "error",
            "message": "Cannot transfer items before the heist has started",
        })
        return

    # Check if both players are in same location (case-insensitive)
    if from_player.location.lower() != to_player.location.lower():
        await ws_manager.send_to_player(room_code, player_id, {
            "type": "error",
            "message": "Players must be in same location to transfer items"
        })
        return
    
    # Find item in from_player's inventory
    item = None
    for i, inv_item in enumerate(from_player.inventory):
        if inv_item.id == item_id:
            item = from_player.inventory.pop(i)
            break
    
    if not item:
        await ws_manager.send_to_player(room_code, player_id, {
            "type": "error",
            "message": "Item not found in your inventory"
        })
        return
    
    # Add to to_player's inventory
    to_player.inventory.append(item)
    
    # Broadcast transfer
    transfer_msg = ItemTransferredMessage(
        type="item_transferred",
        from_player_id=player_id,
        from_player_name=from_player.name,
        to_player_id=to_player_id,
        to_player_name=to_player.name,
        item=item.model_dump(mode='json')
    )
    await ws_manager.broadcast_to_room(room_code, transfer_msg.model_dump(mode='json'))
    
    # Auto-complete any HANDOFF tasks for the giving player
    game_state_manager = get_game_state_manager()
    completable_tasks = game_state_manager.check_handoff_completions(
        room_code, player_id, room, item_id
    )
    for task_id in completable_tasks:
        success, newly_available, error = game_state_manager.auto_complete_task(
            room_code, task_id, player_id, room
        )
        if success:
            await _broadcast_task_completed(room_code, task_id, player_id, from_player.name, newly_available)
    
    # Re-check locked tasks: the received item may satisfy ITEM prerequisites for the recipient
    game_state = game_state_manager.get_game_state(room_code)
    if game_state:
        recipient_item_ids = {inv_item.id for inv_item in to_player.inventory}
        item_unlocks = game_state.check_unlocks_with_items(recipient_item_ids)
        for new_task_id in item_unlocks:
            new_task = game_state.tasks.get(new_task_id)
            if new_task:
                for pid, p in room.players.items():
                    if p.role == new_task.assigned_role:
                        from app.models.websocket import TaskUnlockedMessage
                        unlocked_msg = TaskUnlockedMessage(
                            type="task_unlocked",
                            task=new_task.model_dump(mode='json')
                        )
                        await ws_manager.send_to_player(room_code, pid, unlocked_msg.model_dump(mode='json'))
                logger.info(f"🔓 Task {new_task_id} unlocked (ITEM prerequisite met after handoff to {to_player.name})")


async def handle_search_room(room_code: str, player_id: str, data: Dict[str, Any]) -> None:
    """Handle player searching their current room for items"""
    ws_manager = get_ws_manager()
    room_manager = get_room_manager()
    game_state_manager = get_game_state_manager()
    
    room = room_manager.get_room(room_code)
    if not room or player_id not in room.players:
        return
    
    player = room.players[player_id]
    location = player.location
    
    # Get game state
    game_state = game_state_manager.get_game_state(room_code)
    if not game_state:
        await ws_manager.send_to_player(room_code, player_id, {
            "type": "error",
            "message": "Game not started yet"
        })
        return
    
    # Normalize location to ID (try direct match first, then by normalized name)
    location_key = location
    if location not in game_state.items_by_location:
        # Try to find by location ID directly (location might be already an ID)
        # Or find location by normalized name
        for loc in game_state.locations:
            if loc.id == location or loc.name.lower() == location.lower():
                location_key = loc.id
                break
    
    # Get items at this location, filtered by unlock prerequisites
    all_items_here = game_state.items_by_location.get(location_key, [])
    visible_items = [item for item in all_items_here if game_state.check_item_visible(item)]

    # Further filter to items relevant to this player's role.
    # Items claimed by a task (via search_items or handoff_item) are reserved for the
    # role that owns that task. Other roles cannot pick them up accidentally.
    # This prevents one player from accidentally taking items intended for another role.
    role_claimed_items: Dict[str, str] = {}  # item_id -> assigned_role that needs it
    for task in game_state.tasks.values():
        # Search tasks claim their search_items for their assigned role
        if task.type.value == "search" and task.search_items:
            for item_id in task.search_items:
                role_claimed_items[item_id] = task.assigned_role
        # Handoff tasks claim their handoff_item for the role that performs the handoff.
        # These items are not in any search_items list (by design), but must still be
        # reserved so another role cannot accidentally pick them up first.
        if task.type.value == "handoff" and task.handoff_item:
            if task.handoff_item not in role_claimed_items:
                role_claimed_items[task.handoff_item] = task.assigned_role

    player_role = room.players[player_id].role if player_id in room.players else None
    role_filtered = [
        item for item in visible_items
        if item.id not in role_claimed_items  # unclaimed — anyone can find it
        or role_claimed_items[item.id] == player_role  # claimed by this player's role
    ]

    # Send search results
    search_results = SearchResultsMessage(
        type="search_results",
        location=location,
        items=[item.model_dump(mode='json') for item in role_filtered]
    )
    await ws_manager.send_to_player(room_code, player_id, search_results.model_dump(mode='json'))

    logger.info(
        f"🔍 {player.name} ({player_role}) searched {location} - "
        f"found {len(role_filtered)}/{len(all_items_here)} items "
        f"(visible={len(visible_items)}, role-filtered={len(visible_items)-len(role_filtered)} hidden)"
    )


async def handle_pickup_item(room_code: str, player_id: str, data: Dict[str, Any]) -> None:
    """Handle player picking up an item"""
    ws_manager = get_ws_manager()
    room_manager = get_room_manager()
    game_state_manager = get_game_state_manager()
    
    item_id = data.get("item_id")
    
    room = room_manager.get_room(room_code)
    if not room or player_id not in room.players:
        return
    
    player = room.players[player_id]
    location = player.location
    
    # Get game state
    game_state = game_state_manager.get_game_state(room_code)
    if not game_state:
        await ws_manager.send_to_player(room_code, player_id, {
            "type": "error",
            "message": "Game not started yet"
        })
        return
    
    # Normalize location to ID (same logic as search)
    location_key = location
    if location not in game_state.items_by_location:
        for loc in game_state.locations:
            if loc.id == location or loc.name.lower() == location.lower():
                location_key = loc.id
                break
    
    # Find and remove item from location
    items_here = game_state.items_by_location.get(location_key, [])
    item = None
    for i, loc_item in enumerate(items_here):
        if loc_item.id == item_id:
            item = items_here.pop(i)
            break
    
    if not item:
        await ws_manager.send_to_player(room_code, player_id, {
            "type": "error",
            "message": "Item not found at this location"
        })
        return
    
    # Add to player inventory
    # Import Item from room.py for player inventory
    from app.models.room import Item as PlayerItem
    player_item = PlayerItem(
        id=item.id,
        name=item.name,
        description=item.description
    )
    player.inventory.append(player_item)
    
    # Broadcast pickup
    pickup_msg = ItemPickedUpMessage(
        type="item_picked_up",
        player_id=player_id,
        player_name=player.name,
        item=item.model_dump(mode='json')
    )
    await ws_manager.broadcast_to_room(room_code, pickup_msg.model_dump(mode='json'))
    
    logger.info(f"📦 {player.name} picked up {item.name} from {location}")
    
    # Auto-complete any SEARCH tasks that now have all their items found
    completable_tasks = game_state_manager.check_search_completions(room_code, player_id, room)
    for task_id in completable_tasks:
        success, newly_available, error = game_state_manager.auto_complete_task(
            room_code, task_id, player_id, room
        )
        if success:
            await _broadcast_task_completed(room_code, task_id, player_id, player.name, newly_available)
    
    # Re-check all locked tasks: this item may satisfy ITEM prerequisites
    player_item_ids = {inv_item.id for inv_item in player.inventory}
    item_unlocks = game_state.check_unlocks_with_items(player_item_ids)
    for new_task_id in item_unlocks:
        new_task = game_state.tasks.get(new_task_id)
        if new_task:
            for pid, p in room.players.items():
                if p.role == new_task.assigned_role:
                    from app.models.websocket import TaskUnlockedMessage
                    unlocked_msg = TaskUnlockedMessage(
                        type="task_unlocked",
                        task=new_task.model_dump(mode='json')
                    )
                    await ws_manager.send_to_player(room_code, pid, unlocked_msg.model_dump(mode='json'))
            logger.info(f"🔓 Task {new_task_id} unlocked (ITEM prerequisite met by {player.name})")


async def handle_use_item(room_code: str, player_id: str, data: Dict[str, Any]) -> None:
    """Handle player attempting to use an item"""
    ws_manager = get_ws_manager()
    room_manager = get_room_manager()
    
    item_id = data.get("item_id")
    
    room = room_manager.get_room(room_code)
    if not room or player_id not in room.players:
        return
    
    player = room.players[player_id]
    
    # Find item in player inventory
    item = None
    for inv_item in player.inventory:
        if inv_item.id == item_id:
            item = inv_item
            break
    
    if not item:
        await ws_manager.send_to_player(room_code, player_id, {
            "type": "error",
            "message": "Item not in your inventory"
        })
        return
    
    # For now, items can't be used generically
    # This would be expanded to check for specific use cases
    # (e.g., keycard on door, food given to NPC, etc.)
    await ws_manager.send_to_player(room_code, player_id, {
        "type": "info",
        "message": f"{item.name} can't be used here. Try using it during a task or giving it to someone who needs it."
    })
    
    logger.info(f"🔧 {player.name} tried to use {item.name} at {player.location}")


async def handle_drop_item(room_code: str, player_id: str, data: Dict[str, Any]) -> None:
    """Handle player dropping an item in their current location"""
    ws_manager = get_ws_manager()
    room_manager = get_room_manager()
    game_state_manager = get_game_state_manager()
    
    item_id = data.get("item_id")
    
    room = room_manager.get_room(room_code)
    if not room or player_id not in room.players:
        return
    
    player = room.players[player_id]
    location = player.location
    
    # Get game state
    game_state = game_state_manager.get_game_state(room_code)
    if not game_state:
        await ws_manager.send_to_player(room_code, player_id, {
            "type": "error",
            "message": "Game not started yet"
        })
        return
    
    # Find and remove item from player inventory
    item = None
    for i, inv_item in enumerate(player.inventory):
        if inv_item.id == item_id:
            item = player.inventory.pop(i)
            break
    
    if not item:
        await ws_manager.send_to_player(room_code, player_id, {
            "type": "error",
            "message": "Item not in your inventory"
        })
        return
    
    # Add item back to location
    from app.models.game_state import Item as GameItem
    dropped_item = GameItem(
        id=item.id,
        name=item.name,
        description=item.description,
        required_for=None,
        transferable=True
    )
    
    if location not in game_state.items_by_location:
        game_state.items_by_location[location] = []
    game_state.items_by_location[location].append(dropped_item)
    
    # Notify player
    await ws_manager.send_to_player(room_code, player_id, {
        "type": "item_dropped",
        "item_id": item.id,
        "item_name": item.name,
        "location": location
    })
    
    # Broadcast to team
    await ws_manager.broadcast_to_room(room_code, {
        "type": "info",
        "message": f"{player.name} dropped {item.name} in {location}"
    })
    
    logger.info(f"🗑️ {player.name} dropped {item.name} at {location}")
