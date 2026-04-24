import 'package:flutter/material.dart';
import 'package:go_router/go_router.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../services/room_service.dart';
import '../services/websocket_service.dart';
import '../screens/landing_page.dart';
import '../screens/room_lobby_screen.dart';
import 'app_config.dart';
import 'session.dart';
import 'theme/app_colors.dart';
import 'theme/app_dimensions.dart';
import '../widgets/common/heist_primary_button.dart';
import '../widgets/common/heist_text_field.dart';

/// Top-level GoRouter. Two routes are enough:
///   /              → landing page
///   /room/:code    → RoomBootstrap (reuses or rebuilds the WS session)
///
/// All subsequent transitions (lobby → scenario details → game) stay inside
/// the /room/:code tree via Navigator.push/pushReplacement. Keeping the URL
/// on the room code is what makes refresh-to-rejoin work.
final GoRouter appRouter = GoRouter(
  initialLocation: '/',
  debugLogDiagnostics: true,
  routes: [
    GoRoute(
      path: '/',
      builder: (context, state) => const LandingPage(),
    ),
    GoRoute(
      path: '/room/:code',
      builder: (context, state) {
        final code = state.pathParameters['code']!.toUpperCase();
        return _RoomBootstrap(roomCode: code);
      },
    ),
  ],
  errorBuilder: (context, state) => Scaffold(
    backgroundColor: AppColors.bgPrimary,
    body: Center(
      child: Text(
        'Page not found',
        style: TextStyle(color: AppColors.textSecondary),
      ),
    ),
  ),
);

/// Bootstraps /room/:code from scratch. Four possible entry paths:
///
///   1. `AppSession.ws` already set (came from LandingPage create/join flow) —
///      mount the lobby immediately.
///   2. Saved identity in SharedPreferences for this room — auto-reconnect
///      silently using persisted player_id, then mount the lobby.
///   3. Room exists and is rejoinable but no saved identity — prompt for name
///      and join (server will issue a fresh player_id or match by name).
///   4. Room not found / not rejoinable — redirect to landing with a toast.
class _RoomBootstrap extends StatefulWidget {
  final String roomCode;
  const _RoomBootstrap({required this.roomCode});

  @override
  State<_RoomBootstrap> createState() => _RoomBootstrapState();
}

enum _BootstrapStage { loading, needsName, ready, failed }

class _RoomBootstrapState extends State<_RoomBootstrap> {
  _BootstrapStage _stage = _BootstrapStage.loading;
  String? _errorMessage;

  @override
  void initState() {
    super.initState();
    _bootstrap();
  }

  Future<void> _bootstrap() async {
    // Case 1: we already have a live session for this room
    final ws = AppSession.ws;
    if (ws != null && ws.roomCode == widget.roomCode) {
      if (!mounted) return;
      setState(() => _stage = _BootstrapStage.ready);
      return;
    }

    // Verify the room actually exists and is rejoinable
    final roomService = RoomService();
    try {
      final info = await roomService.getRoomInfo(widget.roomCode);
      final rejoinable = info['is_rejoinable'] == true;
      final joinable = info['is_joinable'] == true;
      if (!rejoinable && !joinable) {
        if (!mounted) return;
        setState(() {
          _errorMessage = 'This room has ended or is no longer available.';
          _stage = _BootstrapStage.failed;
        });
        return;
      }
    } catch (_) {
      if (!mounted) return;
      setState(() {
        _errorMessage = 'Room ${widget.roomCode} not found.';
        _stage = _BootstrapStage.failed;
      });
      return;
    }

    // Case 2: saved identity — try silent rejoin
    final prefs = await SharedPreferences.getInstance();
    final savedName = prefs.getString('heist_player_name');
    final savedPid = await WebSocketService.loadPlayerIdForRoom(widget.roomCode);

    if (savedName != null && savedPid != null) {
      await _connectAndMount(savedName, initialPid: savedPid);
      return;
    }

    // Case 3: need to prompt
    if (!mounted) return;
    setState(() => _stage = _BootstrapStage.needsName);
  }

  Future<void> _connectAndMount(String name, {String? initialPid}) async {
    final ws = WebSocketService();
    AppSession.ws = ws;
    AppSession.playerName = name;

    try {
      await ws.connect(widget.roomCode, name, initialPlayerId: initialPid);
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _errorMessage = 'Could not connect: $e';
        _stage = _BootstrapStage.failed;
      });
      return;
    }

    // Wait for room_state OR an error (name_taken / room_not_joinable)
    final roomStateFuture = ws.roomState.first.timeout(
      const Duration(seconds: 5),
      onTimeout: () => <String, dynamic>{},
    );
    final errorFuture = ws.errors.first.timeout(
      const Duration(seconds: 5),
      onTimeout: () => <String, dynamic>{},
    );
    final winner = await Future.any<Map<String, dynamic>>(
      [roomStateFuture, errorFuture],
    );

    if (winner['type'] == 'error') {
      // Fall back to prompt (name taken or similar)
      await AppSession.clear();
      if (!mounted) return;
      setState(() {
        _errorMessage = winner['message'] as String?;
        _stage = _BootstrapStage.needsName;
      });
      return;
    }

    if (!mounted) return;
    setState(() => _stage = _BootstrapStage.ready);
  }

  void _leave() {
    AppSession.clear();
    if (mounted) {
      context.go('/');
    }
  }

  @override
  Widget build(BuildContext context) {
    switch (_stage) {
      case _BootstrapStage.loading:
        return _LoadingScaffold(message: 'Connecting to room ${widget.roomCode}…');
      case _BootstrapStage.failed:
        return _FailedScaffold(
          message: _errorMessage ?? 'Could not join room.',
          onHome: _leave,
        );
      case _BootstrapStage.needsName:
        return _NamePromptScaffold(
          roomCode: widget.roomCode,
          errorMessage: _errorMessage,
          onSubmit: (name) => _connectAndMount(name),
          onCancel: _leave,
        );
      case _BootstrapStage.ready:
        final ws = AppSession.ws!;
        return RoomLobbyScreen(
          roomCode: widget.roomCode,
          playerName: AppSession.playerName ?? ws.playerName ?? '',
          wsService: ws,
        );
    }
  }
}

class _LoadingScaffold extends StatelessWidget {
  final String message;
  const _LoadingScaffold({required this.message});

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: AppColors.bgPrimary,
      body: Center(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            CircularProgressIndicator(color: AppColors.accentPrimary),
            SizedBox(height: AppDimensions.spaceMD),
            Text(message, style: TextStyle(color: AppColors.textSecondary)),
          ],
        ),
      ),
    );
  }
}

class _FailedScaffold extends StatelessWidget {
  final String message;
  final VoidCallback onHome;
  const _FailedScaffold({required this.message, required this.onHome});

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: AppColors.bgPrimary,
      body: Center(
        child: Padding(
          padding: EdgeInsets.all(AppDimensions.space2XL),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Icon(Icons.error_outline, color: AppColors.danger, size: 48),
              SizedBox(height: AppDimensions.spaceMD),
              Text(
                message,
                textAlign: TextAlign.center,
                style: TextStyle(color: AppColors.textPrimary, fontSize: 16),
              ),
              SizedBox(height: AppDimensions.space2XL),
              HeistPrimaryButton(
                text: 'BACK TO HOME',
                icon: Icons.home,
                onPressed: onHome,
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _NamePromptScaffold extends StatefulWidget {
  final String roomCode;
  final String? errorMessage;
  final Future<void> Function(String name) onSubmit;
  final VoidCallback onCancel;

  const _NamePromptScaffold({
    required this.roomCode,
    required this.errorMessage,
    required this.onSubmit,
    required this.onCancel,
  });

  @override
  State<_NamePromptScaffold> createState() => _NamePromptScaffoldState();
}

class _NamePromptScaffoldState extends State<_NamePromptScaffold> {
  final _controller = TextEditingController();
  bool _submitting = false;

  @override
  void initState() {
    super.initState();
    if (AppConfig.debugMode) {
      _controller.text = AppConfig.debugSafeCrackerName;
    }
  }

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    final name = _controller.text.trim();
    if (name.isEmpty || _submitting) return;
    setState(() => _submitting = true);
    await widget.onSubmit(name);
    if (mounted) setState(() => _submitting = false);
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: AppColors.bgPrimary,
      body: SafeArea(
        child: Center(
          child: Container(
            constraints: BoxConstraints(maxWidth: AppDimensions.maxWidthMobile),
            padding: EdgeInsets.all(AppDimensions.space2XL),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                Text(
                  'Joining Room ${widget.roomCode}',
                  style: TextStyle(
                    color: AppColors.accentPrimary,
                    fontSize: 22,
                    fontWeight: FontWeight.bold,
                    letterSpacing: 2,
                  ),
                ),
                SizedBox(height: AppDimensions.spaceMD),
                if (widget.errorMessage != null) ...[
                  Container(
                    padding: EdgeInsets.all(AppDimensions.spaceMD),
                    decoration: BoxDecoration(
                      color: AppColors.danger.withValues(alpha: 0.15),
                      borderRadius: BorderRadius.circular(AppDimensions.radiusMD),
                      border: Border.all(color: AppColors.danger),
                    ),
                    child: Text(
                      widget.errorMessage!,
                      style: TextStyle(color: AppColors.textPrimary),
                    ),
                  ),
                  SizedBox(height: AppDimensions.spaceMD),
                ],
                Text(
                  'Enter your name to join:',
                  style: TextStyle(color: AppColors.textSecondary),
                ),
                SizedBox(height: AppDimensions.spaceMD),
                HeistTextField(
                  controller: _controller,
                  hintText: 'Your Name',
                  maxLines: 1,
                  textInputAction: TextInputAction.go,
                  onSubmitted: (_) => _submit(),
                ),
                SizedBox(height: AppDimensions.spaceLG),
                HeistPrimaryButton(
                  text: _submitting ? 'JOINING…' : 'JOIN',
                  icon: Icons.login,
                  onPressed: _submitting ? () {} : () => _submit(),
                ),
                SizedBox(height: AppDimensions.spaceMD),
                TextButton(
                  onPressed: widget.onCancel,
                  child: Text(
                    'Cancel',
                    style: TextStyle(color: AppColors.textSecondary),
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}
