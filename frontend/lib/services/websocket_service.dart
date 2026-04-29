import 'dart:async';
import 'dart:convert';
import 'package:web_socket_channel/web_socket_channel.dart';
import 'package:flutter/foundation.dart';
import 'package:shared_preferences/shared_preferences.dart';
import '../core/app_config.dart';

/// Connection lifecycle used by UI banners/toasts.
enum WsConnectionState {
  idle,           // never connected or fully torn down
  connecting,     // initial connect in progress
  connected,      // socket open, room_state received
  reconnecting,   // dropped, auto-retrying with backoff
  failed,         // retry budget exhausted / unrecoverable
}

/// Keys for persisting the client's identity across refreshes and new tabs.
/// Having a stable player_id lets the server short-circuit name matching and
/// attach to the exact same in-memory player slot on reconnect.
class _PrefsKeys {
  static const roomCode = 'heist_room_code';
  static const playerName = 'heist_player_name';
  static String playerId(String roomCode) => 'heist_player_id_$roomCode';
}

/// WebSocket service for real-time multiplayer communication.
///
/// Two capabilities were added for resilience:
///   1. Persisted identity via SharedPreferences so a refresh rejoins silently.
///   2. Exponential-backoff auto-reconnect with a public `connectionState`
///      stream that UI components observe to show banners.
class WebSocketService {
  WebSocketChannel? _channel;
  final String baseUrl;
  String? _roomCode;
  String? _playerId;
  String? _playerName;

  // Reconnect bookkeeping --------------------------------------------------
  static const List<Duration> _backoffSchedule = [
    Duration(milliseconds: 500),
    Duration(seconds: 1),
    Duration(seconds: 2),
    Duration(seconds: 4),
    Duration(seconds: 8),
    Duration(seconds: 15),
  ];
  int _reconnectAttempt = 0;
  Timer? _reconnectTimer;
  bool _wantsConnection = false; // true between connect() and disconnect()
  bool _disposed = false;

  // Message handlers -------------------------------------------------------
  final _messageController = StreamController<Map<String, dynamic>>.broadcast();
  Stream<Map<String, dynamic>> get messages => _messageController.stream;

  final _connectionStateController =
      StreamController<WsConnectionState>.broadcast();
  Stream<WsConnectionState> get connectionState =>
      _connectionStateController.stream;
  WsConnectionState _currentState = WsConnectionState.idle;
  WsConnectionState get currentConnectionState => _currentState;

  bool _isConnected = false;
  bool get isConnected => _isConnected;

  // Specific message-type streams -----------------------------------------
  final _roomStateController = StreamController<Map<String, dynamic>>.broadcast();
  final _playerJoinedController = StreamController<Map<String, dynamic>>.broadcast();
  final _playerDisconnectedController = StreamController<Map<String, dynamic>>.broadcast();
  final _playerReconnectedController = StreamController<Map<String, dynamic>>.broadcast();
  final _roleSelectedController = StreamController<Map<String, dynamic>>.broadcast();
  final _gameStartedController = StreamController<Map<String, dynamic>>.broadcast();
  final _taskCompletedController = StreamController<Map<String, dynamic>>.broadcast();
  final _taskUnlockedController = StreamController<Map<String, dynamic>>.broadcast();
  final _searchResultsController = StreamController<Map<String, dynamic>>.broadcast();
  final _itemPickedUpController = StreamController<Map<String, dynamic>>.broadcast();
  final _itemTransferredController = StreamController<Map<String, dynamic>>.broadcast();
  final _infoController = StreamController<Map<String, dynamic>>.broadcast();
  final _errorController = StreamController<Map<String, dynamic>>.broadcast();
  final _scenarioGeneratingController = StreamController<Map<String, dynamic>>.broadcast();
  final _scenarioSelectedController = StreamController<Map<String, dynamic>>.broadcast();
  final _lobbyAdvancedController = StreamController<Map<String, dynamic>>.broadcast();
  final _lobbyRetreatedController = StreamController<Map<String, dynamic>>.broadcast();
  final _narrativeBeatController = StreamController<Map<String, dynamic>>.broadcast();

  Map<String, dynamic>? _latestRoomState;

  // Latest scenario_generating event — cached so a screen that mounts mid-
  // generation (e.g. non-host who races the navigation-to-Scenario-Details
  // and misses the first burst) can immediately show the progress modal.
  // Cleared on game_started, lobby_retreated, or explicit reset.
  Map<String, dynamic>? _latestScenarioGenerating;
  bool _isGenerating = false;

  Stream<Map<String, dynamic>> get roomState => _roomStateController.stream;
  Stream<Map<String, dynamic>> get playerJoined => _playerJoinedController.stream;
  Stream<Map<String, dynamic>> get playerDisconnected => _playerDisconnectedController.stream;
  Stream<Map<String, dynamic>> get playerReconnected => _playerReconnectedController.stream;
  Stream<Map<String, dynamic>> get roleSelected => _roleSelectedController.stream;
  Stream<Map<String, dynamic>> get gameStarted => _gameStartedController.stream;
  Stream<Map<String, dynamic>> get taskCompleted => _taskCompletedController.stream;
  Stream<Map<String, dynamic>> get taskUnlocked => _taskUnlockedController.stream;
  Stream<Map<String, dynamic>> get searchResults => _searchResultsController.stream;
  Stream<Map<String, dynamic>> get itemPickedUp => _itemPickedUpController.stream;
  Stream<Map<String, dynamic>> get itemTransferred => _itemTransferredController.stream;
  Stream<Map<String, dynamic>> get info => _infoController.stream;
  Stream<Map<String, dynamic>> get errors => _errorController.stream;
  Stream<Map<String, dynamic>> get scenarioGenerating => _scenarioGeneratingController.stream;
  Stream<Map<String, dynamic>> get scenarioSelected => _scenarioSelectedController.stream;
  Stream<Map<String, dynamic>> get lobbyAdvanced => _lobbyAdvancedController.stream;
  Stream<Map<String, dynamic>> get lobbyRetreated => _lobbyRetreatedController.stream;
  Stream<Map<String, dynamic>> get narrativeBeat => _narrativeBeatController.stream;

  Map<String, dynamic>? get latestRoomState => _latestRoomState;

  bool get isGenerating => _isGenerating;
  Map<String, dynamic>? get latestScenarioGenerating => _latestScenarioGenerating;

  WebSocketService({String? baseUrl}) : baseUrl = baseUrl ?? AppConfig.wsUrl;

  // ---------------------------------------------------------------------
  // Persisted identity helpers
  // ---------------------------------------------------------------------

  /// Load last-known {roomCode, playerName, playerId}. Used by the router to
  /// bootstrap a refresh-to-rejoin flow.
  static Future<Map<String, String?>> loadLastSession() async {
    final prefs = await SharedPreferences.getInstance();
    final roomCode = prefs.getString(_PrefsKeys.roomCode);
    final playerName = prefs.getString(_PrefsKeys.playerName);
    final playerId = roomCode != null
        ? prefs.getString(_PrefsKeys.playerId(roomCode))
        : null;
    return {
      'roomCode': roomCode,
      'playerName': playerName,
      'playerId': playerId,
    };
  }

  /// Look up only the persisted player_id for a specific room code. Used by
  /// the router's deep-link path.
  static Future<String?> loadPlayerIdForRoom(String roomCode) async {
    final prefs = await SharedPreferences.getInstance();
    return prefs.getString(_PrefsKeys.playerId(roomCode));
  }

  static Future<void> clearSession() async {
    final prefs = await SharedPreferences.getInstance();
    final roomCode = prefs.getString(_PrefsKeys.roomCode);
    if (roomCode != null) {
      await prefs.remove(_PrefsKeys.playerId(roomCode));
    }
    await prefs.remove(_PrefsKeys.roomCode);
    await prefs.remove(_PrefsKeys.playerName);
  }

  Future<void> _persistSession() async {
    if (_roomCode == null || _playerName == null) return;
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(_PrefsKeys.roomCode, _roomCode!);
    await prefs.setString(_PrefsKeys.playerName, _playerName!);
    if (_playerId != null) {
      await prefs.setString(_PrefsKeys.playerId(_roomCode!), _playerId!);
    }
  }

  void _emitState(WsConnectionState s) {
    _currentState = s;
    if (!_connectionStateController.isClosed) {
      _connectionStateController.add(s);
    }
  }

  // ---------------------------------------------------------------------
  // Connection lifecycle
  // ---------------------------------------------------------------------

  /// Connect to a room's WebSocket.
  ///
  /// [initialPlayerId] is optional — pass it when the caller already has an
  /// authoritative id (e.g. host HTTP create_room response, or router restoring
  /// from SharedPreferences). The server uses it to skip name-based matching
  /// and attach to the exact same slot even if the name is duplicated.
  Future<void> connect(
    String roomCode,
    String playerName, {
    String? initialPlayerId,
  }) async {
    // Reset any prior connection state
    if (_isConnected || _channel != null) {
      await _closeChannel();
    }
    _reconnectTimer?.cancel();
    _reconnectAttempt = 0;
    _wantsConnection = true;

    _roomCode = roomCode;
    _playerName = playerName;

    // Only reuse a persisted player_id if it was saved under the same player
    // name. Protects against shared localStorage (same Chrome profile across
    // tabs, browser sync, etc.) hijacking a different person's identity.
    final prefs = await SharedPreferences.getInstance();
    final savedName = prefs.getString(_PrefsKeys.playerName);
    if (initialPlayerId != null) {
      _playerId = initialPlayerId;
    } else if (savedName == playerName) {
      _playerId = await loadPlayerIdForRoom(roomCode);
    } else {
      _playerId = null;
      // Clear stale identity — we're joining as a different person from this tab.
      if (savedName != null) {
        await prefs.remove(_PrefsKeys.playerId(roomCode));
      }
    }

    await _persistSession();
    await _openSocket();
  }

  Future<void> _openSocket() async {
    if (_disposed || !_wantsConnection) return;

    final roomCode = _roomCode;
    final playerName = _playerName;
    if (roomCode == null || playerName == null) return;

    _emitState(_reconnectAttempt == 0
        ? WsConnectionState.connecting
        : WsConnectionState.reconnecting);

    try {
      final wsUrl = '$baseUrl/ws/$roomCode';
      debugPrint('🔌 Opening WebSocket: $wsUrl (attempt $_reconnectAttempt)');
      _channel = WebSocketChannel.connect(Uri.parse(wsUrl));
      _isConnected = true;

      _channel!.stream.listen(
        _handleMessage,
        onError: (error) {
          debugPrint('❌ WebSocket error: $error');
          _onDisconnected();
        },
        onDone: () {
          debugPrint('🔌 WebSocket closed (code=${_channel?.closeCode})');
          _onDisconnected();
        },
        cancelOnError: true,
      );

      // Small delay so the peer has the channel fully set up before our first send.
      await Future<void>.delayed(const Duration(milliseconds: 50));

      final payload = <String, dynamic>{
        'type': 'join_room',
        'room_code': roomCode,
        'player_name': playerName,
      };
      if (_playerId != null) payload['player_id'] = _playerId;
      send(payload);

      debugPrint('✅ WebSocket join sent');
    } catch (e) {
      debugPrint('❌ Failed to open socket: $e');
      _onDisconnected();
    }
  }

  Future<void> _closeChannel() async {
    try {
      await _channel?.sink.close();
    } catch (_) {}
    _channel = null;
    _isConnected = false;
  }

  void _onDisconnected() {
    _isConnected = false;
    _channel = null;

    if (_disposed || !_wantsConnection) {
      _emitState(WsConnectionState.idle);
      return;
    }

    // Schedule exponential-backoff reconnect
    _reconnectTimer?.cancel();
    final idx = _reconnectAttempt.clamp(0, _backoffSchedule.length - 1);
    final delay = _backoffSchedule[idx];
    _reconnectAttempt++;
    _emitState(WsConnectionState.reconnecting);
    debugPrint('⏱️ Reconnecting in ${delay.inMilliseconds}ms (attempt $_reconnectAttempt)');
    _reconnectTimer = Timer(delay, _openSocket);
  }

  /// User-initiated disconnect (leave room). Stops auto-reconnect and clears
  /// persisted session so a new tab won't try to rejoin.
  Future<void> disconnect({bool clearSession = true}) async {
    _wantsConnection = false;
    _reconnectTimer?.cancel();
    await _closeChannel();
    if (clearSession) {
      await WebSocketService.clearSession();
    }
    _roomCode = null;
    _playerId = null;
    _playerName = null;
    _emitState(WsConnectionState.idle);
    debugPrint('🔌 WebSocket disconnected (user)');
  }

  /// Send a message to the server.
  void send(Map<String, dynamic> message) {
    if (!_isConnected || _channel == null) {
      debugPrint('❌ Cannot send ${message['type']} — not connected');
      return;
    }
    try {
      _channel!.sink.add(json.encode(message));
      debugPrint('📤 Sent: ${message['type']}');
    } catch (e) {
      debugPrint('❌ Error sending message: $e');
    }
  }

  // Game actions ---------------------------------------------------------

  void selectScenario(String scenarioId) {
    send({'type': 'select_scenario', 'scenario_id': scenarioId});
  }

  void lobbyAdvance() => send({'type': 'lobby_advance'});
  void lobbyRetreat() => send({'type': 'lobby_retreat'});

  /// Ask the server for a fresh [room_state] (authoritative player list + roles).
  /// Used when Scenario Details mounts so we never rely on a stale join snapshot.
  void requestRoomState() => send({'type': 'request_room_state'});

  void selectRole(String role, {String difficulty = 'easy'}) {
    debugPrint('🎭 WS: Sending select_role with role: $role, difficulty: $difficulty');
    send({'type': 'select_role', 'role': role, 'difficulty': difficulty});
  }

  void startGame(String scenario) {
    send({'type': 'start_game', 'scenario': scenario});
  }

  void completeTask(String taskId) {
    send({'type': 'complete_task', 'task_id': taskId});
  }

  void sendNPCMessage(String taskId, String npcId, String message) {
    send({
      'type': 'npc_message',
      'task_id': taskId,
      'npc_id': npcId,
      'message': message,
    });
  }

  void moveLocation(String location) {
    send({'type': 'move_location', 'location': location});
  }

  void handoffItem(String itemId, String toPlayerId) {
    send({
      'type': 'handoff_item',
      'item_id': itemId,
      'to_player_id': toPlayerId,
    });
  }

  void searchRoom() => send({'type': 'search_room'});
  void pickupItem(String itemId) => send({'type': 'pickup_item', 'item_id': itemId});
  void useItem(String itemId) => send({'type': 'use_item', 'item_id': itemId});
  void dropItem(String itemId) => send({'type': 'drop_item', 'item_id': itemId});

  // Message routing ------------------------------------------------------

  void _handleMessage(dynamic rawMessage) {
    try {
      final Map<String, dynamic> message = json.decode(rawMessage);
      final String type = message['type'] ?? 'unknown';

      debugPrint('📥 WS: $type');

      _messageController.add(message);

      switch (type) {
        case 'room_state':
          _playerId = message['your_player_id'];
          _latestRoomState = message;
          // Reaching room_state means we're fully joined; reset backoff and
          // flip state to connected.
          _reconnectAttempt = 0;
          _emitState(WsConnectionState.connected);
          _persistSession();
          _roomStateController.add(message);
          break;
        case 'player_joined':
          _playerJoinedController.add(message);
          break;
        case 'player_disconnected':
          _playerDisconnectedController.add(message);
          break;
        case 'player_reconnected':
          _playerReconnectedController.add(message);
          break;
        case 'role_selected':
          // Keep the cached room_state snapshot in sync so any screen that
          // mounts later (and seeds from latestRoomState) sees fresh roles
          // instead of the stale join-time snapshot.
          final snapshot = message['players'];
          if (snapshot is List && _latestRoomState != null) {
            _latestRoomState = {
              ..._latestRoomState!,
              'players': snapshot,
            };
          } else if (_latestRoomState != null) {
            final pid = message['player_id'];
            final role = message['role'];
            final difficulty = message['difficulty'];
            final players =
                List<Map<String, dynamic>>.from(_latestRoomState!['players'] ?? []);
            final idx = players.indexWhere((p) => p['id'] == pid);
            if (idx != -1) {
              players[idx] = {
                ...players[idx],
                'role': role,
                if (difficulty != null) 'difficulty': difficulty,
              };
              _latestRoomState = {
                ..._latestRoomState!,
                'players': players,
              };
            }
          }
          _roleSelectedController.add(message);
          break;
        case 'game_started':
          _isGenerating = false;
          _latestScenarioGenerating = null;
          _gameStartedController.add(message);
          break;
        case 'task_completed':
          _taskCompletedController.add(message);
          break;
        case 'task_unlocked':
          _taskUnlockedController.add(message);
          break;
        case 'search_results':
          _searchResultsController.add(message);
          break;
        case 'item_picked_up':
          _itemPickedUpController.add(message);
          break;
        case 'item_transferred':
          _itemTransferredController.add(message);
          break;
        case 'item_dropped':
          debugPrint('📦 Item dropped: ${message['item_name']} in ${message['location']}');
          break;
        case 'scenario_selected':
          _scenarioSelectedController.add(message);
          break;
        case 'lobby_advanced':
          _lobbyAdvancedController.add(message);
          break;
        case 'lobby_retreated':
          _isGenerating = false;
          _latestScenarioGenerating = null;
          _lobbyRetreatedController.add(message);
          break;
        case 'narrative_beat':
          _narrativeBeatController.add(message);
          break;
        case 'scenario_generating':
          _isGenerating = true;
          _latestScenarioGenerating = message;
          _scenarioGeneratingController.add(message);
          break;
        case 'info':
          _infoController.add(message);
          break;
        case 'error':
          _errorController.add(message);
          // Certain errors are fatal for this session (name taken,
          // room not joinable) — server will close the socket right after.
          // Stop auto-reconnect so we don't loop the error.
          final code = message['code'] as String?;
          if (code == 'name_taken' || code == 'room_not_joinable') {
            _wantsConnection = false;
            _reconnectTimer?.cancel();
            _emitState(WsConnectionState.failed);
          }
          break;
        default:
          debugPrint('⚠️ Unknown message type: $type');
      }
    } catch (e) {
      debugPrint('❌ Error handling message: $e');
    }
  }

  String? get playerId => _playerId;
  String? get roomCode => _roomCode;
  String? get playerName => _playerName;

  void dispose() {
    _disposed = true;
    _wantsConnection = false;
    _reconnectTimer?.cancel();
    _closeChannel();
    _messageController.close();
    _connectionStateController.close();
    _roomStateController.close();
    _playerJoinedController.close();
    _playerDisconnectedController.close();
    _playerReconnectedController.close();
    _roleSelectedController.close();
    _gameStartedController.close();
    _taskCompletedController.close();
    _taskUnlockedController.close();
    _searchResultsController.close();
    _itemPickedUpController.close();
    _itemTransferredController.close();
    _infoController.close();
    _errorController.close();
    _scenarioGeneratingController.close();
    _scenarioSelectedController.close();
    _lobbyAdvancedController.close();
    _lobbyRetreatedController.close();
    _narrativeBeatController.close();
  }
}
