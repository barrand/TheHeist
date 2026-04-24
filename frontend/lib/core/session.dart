import '../services/websocket_service.dart';

/// Single source of truth for the active game session (the live WebSocket and
/// the player's display name). Routes and screens read from here instead of
/// passing WebSocketService instances through constructor props, which makes
/// URL-based deep links and refresh-to-rejoin work without extra plumbing.
///
/// Lifecycle:
///   - LandingPage / RoomBootstrap create the WebSocketService and assign it.
///   - Screens read AppSession.ws and subscribe to its streams.
///   - Leaving the room (back button / disconnect) clears this and the
///     persisted session.
class AppSession {
  static WebSocketService? ws;
  static String? playerName;

  static bool get hasActive => ws != null && ws!.isConnected;

  static Future<void> clear() async {
    final ws = AppSession.ws;
    AppSession.ws = null;
    AppSession.playerName = null;
    if (ws != null) {
      await ws.disconnect();
      ws.dispose();
    }
  }
}
