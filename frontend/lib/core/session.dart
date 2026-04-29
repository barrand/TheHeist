import 'dart:async';

import '../services/websocket_service.dart';

/// Await the first event on a stream, gracefully handling the cases where the
/// stream closes without emitting (`Bad state: No element`) or never emits
/// within [timeout]. In either case an empty map is returned, so callers can
/// treat "no winner" as a neutral outcome instead of crashing on StateError.
Future<Map<String, dynamic>> firstOrEmpty(
  Stream<Map<String, dynamic>> stream, {
  Duration timeout = const Duration(seconds: 5),
}) async {
  try {
    return await stream.first.timeout(
      timeout,
      onTimeout: () => <String, dynamic>{},
    );
  } catch (_) {
    return <String, dynamic>{};
  }
}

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
