import 'dart:math';
import 'package:flutter/material.dart';
import 'package:go_router/go_router.dart';
import '../core/app_config.dart';
import '../core/session.dart';
import '../core/theme/app_colors.dart';
import '../core/theme/app_dimensions.dart';
import '../core/theme/app_theme.dart';
import '../widgets/common/heist_primary_button.dart';
import '../widgets/common/heist_secondary_button.dart';
import '../widgets/common/heist_text_field.dart';
import '../services/room_service.dart';
import '../services/websocket_service.dart';
import '../widgets/common/top_toast.dart';
import 'minigames/minigame_hub_screen.dart';
import 'npc_test_screen.dart';

/// Landing Page - First screen of the app
/// Users can create a new room or join an existing one
class LandingPage extends StatefulWidget {
  const LandingPage({Key? key}) : super(key: key);

  @override
  State<LandingPage> createState() => _LandingPageState();
}

class _LandingPageState extends State<LandingPage> {
  final RoomService _roomService = RoomService();
  bool _isLoading = false;

  /// Curated rotation of cinematic backdrops — different feel each visit.
  static const List<String> _heroBackdrops = [
    'assets/static/museum_gala_vault.png',
    'assets/static/casino_vault_night.png',
    'assets/static/senso_ji_temple_heist.png',
    'assets/static/mansion_panic_room.png',
    'assets/static/art_gallery_swap.png',
  ];

  late final String _heroImage;

  @override
  void initState() {
    super.initState();
    _heroImage = _heroBackdrops[Random().nextInt(_heroBackdrops.length)];
    // Clear any stale session when returning to landing so a duplicate-name
    // test on the same laptop starts fresh. Router-driven deep links are
    // unaffected because the router reads prefs directly on /room/:code.
    AppSession.clear();
  }

  Future<void> _onCreateRoom(BuildContext context) async {
    final name = await _showNameDialog(context, 'Create Room');
    if (name == null || name.isEmpty) return;

    setState(() => _isLoading = true);

    try {
      final roomData = await _roomService.createRoom(name);
      final roomCode = roomData['room_code'] as String;
      final playerId = roomData['player_id'] as String;

      // Set up the shared session BEFORE navigating so the router's
      // RoomBootstrap uses our existing WebSocket and skips the name prompt.
      final wsService = WebSocketService();
      AppSession.ws = wsService;
      AppSession.playerName = name;

      // Pass the server-issued player_id so the WS join is authoritative from
      // the first frame (no name-matching race possible).
      await wsService.connect(roomCode, name, initialPlayerId: playerId);

      debugPrint('⏳ Waiting for room_state message...');
      await firstOrEmpty(wsService.roomState);
      debugPrint('✅ Received room_state, navigating to lobby');

      if (context.mounted) {
        context.go('/room/$roomCode');
      }
    } catch (e) {
      if (context.mounted) {
        _showError(context, 'Failed to create room: $e');
      }
    } finally {
      if (mounted) setState(() => _isLoading = false);
    }
  }

  Future<void> _onJoinRoom(BuildContext context) async {
    final result = await _showJoinDialog(context);
    if (result == null) return;

    final roomCode = result['roomCode'] as String;
    final name = result['name'] as String;

    setState(() => _isLoading = true);

    try {
      // Ask backend: is this room accepting joins (or, if it already started,
      // is it at least rejoinable)?
      final roomInfo = await _roomService.getRoomInfo(roomCode);
      final canEnter =
          roomInfo['is_joinable'] == true || roomInfo['is_rejoinable'] == true;
      if (!canEnter) {
        throw Exception('This room has ended or is no longer available.');
      }

      final wsService = WebSocketService();
      AppSession.ws = wsService;
      AppSession.playerName = name;

      await wsService.connect(roomCode, name);

      // Race room_state vs error — the server will send `name_taken` quickly
      // if the name clashes with a currently-connected player.
      final winner = await Future.any<Map<String, dynamic>>([
        firstOrEmpty(wsService.roomState),
        firstOrEmpty(wsService.errors),
      ]);

      if (winner['type'] == 'error') {
        await AppSession.clear();
        if (context.mounted) {
          _showError(
            context,
            winner['message'] as String? ?? 'Could not join room.',
          );
        }
        return;
      }

      if (context.mounted) {
        context.go('/room/$roomCode');
      }
    } catch (e) {
      if (context.mounted) {
        _showError(context, 'Failed to join room: $e');
      }
    } finally {
      if (mounted) setState(() => _isLoading = false);
    }
  }

  Future<String?> _showNameDialog(BuildContext context, String title) async {
    final controller = TextEditingController(
      text: AppConfig.debugMode ? AppConfig.debugMastermindName : '',
    );

    return showDialog<String>(
      context: context,
      builder: (dialogContext) {
        void submitName() {
          final name = controller.text.trim();
          if (name.isNotEmpty) {
            Navigator.pop(dialogContext, name);
          }
        }

        return AlertDialog(
          backgroundColor: AppColors.bgSecondary,
          title: Text(
            title,
            style: TextStyle(color: AppColors.textPrimary),
          ),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Text(
                'Enter your name:',
                style: TextStyle(color: AppColors.textSecondary),
              ),
              SizedBox(height: AppDimensions.spaceMD),
              HeistTextField(
                controller: controller,
                hintText: 'Your Name',
                maxLines: 1,
                textInputAction: TextInputAction.go,
                onSubmitted: (_) => submitName(),
              ),
            ],
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(dialogContext),
              child: Text('Cancel', style: TextStyle(color: AppColors.textSecondary)),
            ),
            ElevatedButton(
              onPressed: submitName,
              style: ElevatedButton.styleFrom(
                backgroundColor: AppColors.accentPrimary,
              ),
              child: Text('Continue', style: TextStyle(color: AppColors.textPrimary)),
            ),
          ],
        );
      },
    );
  }

  Future<Map<String, String>?> _showJoinDialog(BuildContext context) async {
    final roomCodeController = TextEditingController();
    final nameController = TextEditingController(
      text: AppConfig.debugMode ? AppConfig.debugSafeCrackerName : '',
    );

    return showDialog<Map<String, String>>(
      context: context,
      builder: (dialogContext) {
        void submitJoin() {
          final roomCode = roomCodeController.text.trim().toUpperCase();
          final name = nameController.text.trim();
          if (roomCode.length >= 4 && roomCode.length <= 6 && name.isNotEmpty) {
            Navigator.pop(dialogContext, {'roomCode': roomCode, 'name': name});
          }
        }

        return AlertDialog(
          backgroundColor: AppColors.bgSecondary,
          title: Text(
            'Join Room',
            style: TextStyle(color: AppColors.textPrimary),
          ),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              HeistTextField(
                controller: roomCodeController,
                hintText: 'Room Code (e.g., APPLE)',
                maxLines: 1,
                textCapitalization: TextCapitalization.characters,
                textInputAction: TextInputAction.next,
                onSubmitted: (_) => submitJoin(),
              ),
              SizedBox(height: AppDimensions.spaceMD),
              HeistTextField(
                controller: nameController,
                hintText: 'Your Name',
                maxLines: 1,
                textInputAction: TextInputAction.go,
                onSubmitted: (_) => submitJoin(),
              ),
            ],
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(dialogContext),
              child: Text('Cancel', style: TextStyle(color: AppColors.textSecondary)),
            ),
            ElevatedButton(
              onPressed: submitJoin,
              style: ElevatedButton.styleFrom(
                backgroundColor: AppColors.accentPrimary,
              ),
              child: Text('Join', style: TextStyle(color: AppColors.textPrimary)),
            ),
          ],
        );
      },
    );
  }

  void _showError(BuildContext context, String message) {
    showTopToast(context, message, color: AppColors.danger, seconds: 3);
  }

  void _onHowToPlay(BuildContext context) {
    debugPrint('How to Play tapped');
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: AppColors.bgPrimary,
      body: _isLoading ? _buildLoadingView() : _buildHero(context),
    );
  }

  Widget _buildLoadingView() {
    return Center(
      child: Column(
        mainAxisAlignment: MainAxisAlignment.center,
        children: [
          CircularProgressIndicator(color: AppColors.accentPrimary),
          SizedBox(height: AppDimensions.spaceLG),
          Text(
            'Connecting…',
            style: TextStyle(color: AppColors.textSecondary, fontSize: 14),
          ),
        ],
      ),
    );
  }

  Widget _buildHero(BuildContext context) {
    final size = MediaQuery.of(context).size;
    final isCompact = size.width < 520;
    final titleSize = isCompact ? 56.0 : 84.0;

    return Stack(
      fit: StackFit.expand,
      children: [
        // Cinematic backdrop
        Image.asset(
          _heroImage,
          fit: BoxFit.cover,
          alignment: Alignment.center,
        ),
        // Dark/violet vignette so text is always legible
        DecoratedBox(
          decoration: BoxDecoration(
            gradient: LinearGradient(
              begin: Alignment.topCenter,
              end: Alignment.bottomCenter,
              colors: [
                AppColors.bgPrimary.withValues(alpha: 0.92),
                AppColors.bgPrimary.withValues(alpha: 0.62),
                AppColors.bgPrimary.withValues(alpha: 0.95),
              ],
              stops: const [0.0, 0.45, 1.0],
            ),
          ),
        ),
        // Subtle violet wash
        DecoratedBox(
          decoration: BoxDecoration(
            gradient: RadialGradient(
              center: Alignment.center,
              radius: 1.1,
              colors: [
                AppColors.accentDark.withValues(alpha: 0.18),
                Colors.transparent,
              ],
            ),
          ),
        ),
        // Content
        SafeArea(
          child: Center(
            child: SingleChildScrollView(
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 520),
                child: Padding(
                  padding: EdgeInsets.symmetric(
                    horizontal: AppDimensions.containerPadding,
                    vertical: AppDimensions.space2XL,
                  ),
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      _buildOverlineBadge(),
                      SizedBox(height: AppDimensions.spaceLG),
                      _buildTitle(titleSize),
                      SizedBox(height: AppDimensions.spaceLG),
                      _buildTagline(),
                      SizedBox(height: AppDimensions.space3XL),
                      HeistPrimaryButton(
                        text: 'CREATE ROOM',
                        icon: Icons.add_rounded,
                        onPressed: () => _onCreateRoom(context),
                      ),
                      SizedBox(height: AppDimensions.spaceMD),
                      HeistSecondaryButton(
                        text: 'JOIN ROOM',
                        icon: Icons.login_rounded,
                        onPressed: () => _onJoinRoom(context),
                      ),
                      SizedBox(height: AppDimensions.space3XL),
                      _buildFooter(context),
                    ],
                  ),
                ),
              ),
            ),
          ),
        ),
      ],
    );
  }

  Widget _buildOverlineBadge() {
    return Center(
      child: Container(
        padding: EdgeInsets.symmetric(
          horizontal: AppDimensions.spaceMD,
          vertical: 6,
        ),
        decoration: BoxDecoration(
          color: AppColors.accentPrimary.withValues(alpha: 0.12),
          border: Border.all(
            color: AppColors.accentPrimary.withValues(alpha: 0.45),
            width: 1,
          ),
          borderRadius: BorderRadius.circular(AppDimensions.radiusFull),
        ),
        child: Text(
          'MULTIPLAYER  •  COOPERATIVE',
          style: TextStyle(
            color: AppColors.accentLight,
            fontSize: 11,
            fontWeight: FontWeight.w700,
            letterSpacing: 2.4,
          ),
        ),
      ),
    );
  }

  Widget _buildTitle(double size) {
    final base = Theme.of(context).textTheme.displayLarge ?? const TextStyle();
    final style = base.copyWith(
      fontSize: size,
      height: 0.95,
      fontWeight: FontWeight.w800,
      letterSpacing: -2,
      color: Colors.white,
      shadows: [
        Shadow(color: AppColors.glowAccent, blurRadius: 24),
      ],
    );

    return ShaderMask(
      shaderCallback: (rect) => LinearGradient(
        begin: Alignment.topLeft,
        end: Alignment.bottomRight,
        colors: [
          AppColors.textPrimary,
          AppColors.accentLight,
          AppColors.accentPrimary,
        ],
        stops: const [0.0, 0.55, 1.0],
      ).createShader(rect),
      child: Text('THE HEIST', textAlign: TextAlign.center, style: style),
    );
  }

  Widget _buildTagline() {
    return Text(
      'A real-time cooperative puzzle for 2–12 thieves.\nPick your role. Pull the job. Don\'t get caught.',
      textAlign: TextAlign.center,
      style: TextStyle(
        color: AppColors.textSecondary,
        fontSize: 15,
        height: 1.5,
        letterSpacing: 0.1,
      ),
    );
  }

  Widget _buildFooter(BuildContext context) {
    return Column(
      children: [
        Wrap(
          alignment: WrapAlignment.center,
          spacing: AppDimensions.spaceSM,
          runSpacing: 4,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            _footerLink(
              label: 'How to Play',
              icon: Icons.info_outline_rounded,
              onTap: () => _onHowToPlay(context),
            ),
            _footerDot(),
            _footerLink(
              label: 'NPC Tester',
              icon: Icons.forum_outlined,
              onTap: () => Navigator.push(
                context,
                MaterialPageRoute(builder: (_) => const NpcTestScreen()),
              ),
            ),
            if (AppConfig.debugMode) ...[
              _footerDot(),
              _footerLink(
                label: 'Minigame Hub',
                icon: Icons.sports_esports_outlined,
                onTap: () => Navigator.push(
                  context,
                  MaterialPageRoute(builder: (_) => const MinigameHubScreen()),
                ),
              ),
            ],
          ],
        ),
        SizedBox(height: AppDimensions.spaceMD),
        Text(
          'v0.2.0',
          style: AppTheme.monoStyle(
            fontSize: 10,
            color: AppColors.textTertiary,
            letterSpacing: 1.6,
            fontWeight: FontWeight.w500,
          ),
        ),
      ],
    );
  }

  Widget _footerLink({
    required String label,
    required IconData icon,
    required VoidCallback onTap,
  }) {
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(AppDimensions.radiusSM),
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 4),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(icon, size: 14, color: AppColors.textSecondary),
            const SizedBox(width: 6),
            Text(
              label,
              style: TextStyle(
                color: AppColors.textSecondary,
                fontSize: 13,
                fontWeight: FontWeight.w500,
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _footerDot() {
    return Container(
      width: 3,
      height: 3,
      decoration: BoxDecoration(
        color: AppColors.textTertiary,
        shape: BoxShape.circle,
      ),
    );
  }
}
