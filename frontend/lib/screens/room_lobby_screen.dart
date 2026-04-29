import 'dart:async';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:the_heist/core/app_config.dart';
import 'package:the_heist/core/theme/app_colors.dart';
import 'package:the_heist/core/theme/app_dimensions.dart';
import 'package:the_heist/core/theme/app_theme.dart';
import 'package:the_heist/models/role.dart';
import 'package:the_heist/models/scenario.dart';
import 'package:the_heist/services/roles_service.dart';
import 'package:the_heist/services/scenarios_service.dart';
import 'package:the_heist/services/websocket_service.dart';
import 'package:the_heist/widgets/common/connection_status_banner.dart';
import 'package:the_heist/widgets/common/heist_primary_button.dart';
import 'package:the_heist/widgets/common/top_toast.dart';
import 'package:the_heist/widgets/modals/scenario_selection_modal.dart';
import 'package:the_heist/screens/scenario_details_screen.dart';

/// Simplified lobby: room code, player list, scenario picker, Continue button.
/// Role selection now lives on ScenarioDetailsScreen.
class RoomLobbyScreen extends StatefulWidget {
  final String roomCode;
  final String playerName;
  final WebSocketService wsService;

  const RoomLobbyScreen({
    super.key,
    required this.roomCode,
    required this.playerName,
    required this.wsService,
  });

  @override
  State<RoomLobbyScreen> createState() => _RoomLobbyScreenState();
}

class _RoomLobbyScreenState extends State<RoomLobbyScreen> {
  List<Map<String, dynamic>> _players = [];
  String? _myPlayerId;
  bool _isHost = false;
  String _selectedScenarioId = 'museum_gala_vault';

  List<Role> _availableRoles = [];
  List<Scenario> _availableScenarios = [];
  bool _scenariosLoading = true;

  final List<StreamSubscription> _subs = [];
  bool _navigatedToDetails = false;

  @override
  void initState() {
    super.initState();
    _loadData();
    _setupWebSocketListeners();
  }

  @override
  void dispose() {
    for (final sub in _subs) {
      sub.cancel();
    }
    super.dispose();
  }

  Future<void> _loadData() async {
    final roles = await RolesService.loadRoles();
    final scenarios = await ScenariosService.loadScenarios();
    if (!mounted) return;
    setState(() {
      _availableRoles = roles;
      _availableScenarios = scenarios;
      _scenariosLoading = false;
    });
    // Send the default scenario selection to the backend so it's set
    // even if the host never opens the scenario picker
    if (_isHost) {
      widget.wsService.selectScenario(_selectedScenarioId);
    }
  }

  void _setupWebSocketListeners() {
    final latestState = widget.wsService.latestRoomState;
    if (latestState != null) {
      _processRoomState(latestState);
    }

    _subs.add(widget.wsService.roomState.listen((msg) {
      _processRoomState(msg);
    }));

    // Dedup player_joined by id — room_state and player_joined can race on
    // rejoin, and duplicate slots inflate the "X of 12 players" counter.
    _subs.add(widget.wsService.playerJoined.listen((msg) {
      final player = msg['player'] as Map<String, dynamic>?;
      if (player == null) return;
      setState(() {
        _players.removeWhere((p) => p['id'] == player['id']);
        _players.add(player);
      });
      _showToast('${player['name']} joined');
    }));

    _subs.add(widget.wsService.playerDisconnected.listen((msg) {
      final pid = msg['player_id'];
      setState(() {
        final idx = _players.indexWhere((p) => p['id'] == pid);
        if (idx != -1) _players[idx]['connected'] = false;
      });
      _showToast('${msg['player_name']} dropped', isError: true);
    }));

    _subs.add(widget.wsService.playerReconnected.listen((msg) {
      final pid = msg['player_id'];
      setState(() {
        final idx = _players.indexWhere((p) => p['id'] == pid);
        if (idx != -1) _players[idx]['connected'] = true;
      });
      _showToast('${msg['player_name']} reconnected');
    }));

    _subs.add(widget.wsService.scenarioSelected.listen((msg) {
      setState(() {
        _selectedScenarioId = msg['scenario_id'] as String;
      });
    }));

    _subs.add(widget.wsService.lobbyAdvanced.listen((msg) {
      _navigateToScenarioDetails();
    }));

    // If we joined a room that's already in SETUP (e.g. deep-link refresh),
    // the bootstrap will have seeded latestRoomState with status='setup'.
    // `_processRoomState` handles that; nothing else needed here.

    _subs.add(widget.wsService.errors.listen((msg) {
      _showToast(msg['message'] ?? 'An error occurred', isError: true);
    }));
  }

  void _processRoomState(Map<String, dynamic> message) {
    final incoming =
        List<Map<String, dynamic>>.from(message['players'] ?? []);
    setState(() {
      // Authoritative merge: server decides who's in the room. Dedup handled
      // implicitly because incoming already has unique ids.
      _players = incoming;
      _myPlayerId = message['your_player_id'];
      final isHostValue = message['is_host'];
      _isHost = isHostValue == true || isHostValue == 'true' || isHostValue == 1;

      if (message['scenario'] != null) {
        _selectedScenarioId = message['scenario'] as String;
      }
    });

    // If the room is already in SETUP, jump straight to scenario details
    if (message['status'] == 'setup') {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        _navigateToScenarioDetails();
      });
    }
  }

  void _navigateToScenarioDetails() {
    // Guard against re-navigation: after pushReplacement the lobby's
    // subscriptions stay alive until the State is disposed, and any stray
    // room_state (e.g. Scenario Details requesting fresh state on mount)
    // would otherwise keep pushing new Scenario Details instances in a loop.
    if (_navigatedToDetails || !mounted) return;
    _navigatedToDetails = true;

    // Cancel listeners immediately so nothing can trigger a second push
    // during the route transition window.
    for (final sub in _subs) {
      sub.cancel();
    }
    _subs.clear();

    _doNavigateToScenarioDetails();
  }

  void _showToast(String message, {bool isError = false}) {
    showTopToast(context, message, color: isError ? AppColors.danger : AppColors.success);
  }

  void _copyRoomCode() {
    Clipboard.setData(ClipboardData(text: widget.roomCode));
    _showToast('Room code copied');
  }

  void _onSelectScenario(String scenarioId) {
    widget.wsService.selectScenario(scenarioId);
    setState(() => _selectedScenarioId = scenarioId);
  }

  void _onContinue() {
    if (!_isHost) return;
    if (_players.length < 2) {
      _showToast('Need at least 2 players', isError: true);
      return;
    }
    widget.wsService.lobbyAdvance();
  }

  void _doNavigateToScenarioDetails() {
    Navigator.of(context).pushReplacement(
      MaterialPageRoute(
        builder: (_) => ScenarioDetailsScreen(
          roomCode: widget.roomCode,
          playerName: widget.playerName,
          wsService: widget.wsService,
          scenarioId: _selectedScenarioId,
          players: _players,
          myPlayerId: _myPlayerId,
          isHost: _isHost,
          availableRoles: _availableRoles,
          availableScenarios: _availableScenarios,
        ),
      ),
    );
  }

  // ---------------------------------------------------------------------------
  // Build
  // ---------------------------------------------------------------------------

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: AppColors.bgPrimary,
      appBar: AppBar(
        backgroundColor: Colors.transparent,
        elevation: 0,
        scrolledUnderElevation: 0,
        title: Text(
          'LOBBY',
          style: TextStyle(
            fontSize: 13,
            fontWeight: FontWeight.w700,
            color: AppColors.textTertiary,
            letterSpacing: 3,
          ),
        ),
        centerTitle: true,
        actions: [
          IconButton(
            icon: Icon(Icons.logout_rounded, color: AppColors.textSecondary),
            onPressed: () {
              widget.wsService.disconnect();
              Navigator.of(context).pop();
            },
            tooltip: 'Leave Room',
          ),
          const SizedBox(width: 4),
        ],
      ),
      body: Column(
        children: [
          ConnectionStatusBanner(wsService: widget.wsService),
          Expanded(
            child: SafeArea(
              top: false,
              child: SingleChildScrollView(
                child: Center(
                  child: ConstrainedBox(
                    constraints: const BoxConstraints(maxWidth: 560),
                    child: Padding(
                      padding: EdgeInsets.all(AppDimensions.space2XL),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        children: [
                          _buildRoomCodeCard(),
                          SizedBox(height: AppDimensions.space2XL),
                          _buildScenarioSection(),
                          SizedBox(height: AppDimensions.space2XL),
                          _buildPlayersHeader(),
                          SizedBox(height: AppDimensions.spaceMD),
                          _buildPlayersList(),
                          SizedBox(height: AppDimensions.space2XL),
                          _buildContinueSection(),
                        ],
                      ),
                    ),
                  ),
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }

  Widget _sectionLabel(String text, {IconData? icon}) {
    return Row(
      children: [
        if (icon != null) ...[
          Icon(icon, size: 14, color: AppColors.accentPrimary),
          const SizedBox(width: 8),
        ],
        Text(
          text,
          style: TextStyle(
            color: AppColors.textTertiary,
            fontSize: 11,
            fontWeight: FontWeight.w700,
            letterSpacing: 1.8,
          ),
        ),
      ],
    );
  }

  Widget _buildPlayersHeader() {
    return Row(
      children: [
        Expanded(child: _sectionLabel('CREW', icon: Icons.groups_rounded)),
        Container(
          padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
          decoration: BoxDecoration(
            color: AppColors.bgSecondary,
            border: Border.all(color: AppColors.borderSubtle),
            borderRadius: BorderRadius.circular(AppDimensions.radiusFull),
          ),
          child: Text(
            '${_players.length} / 12',
            style: AppTheme.monoStyle(
              fontSize: 11,
              fontWeight: FontWeight.w600,
              color: AppColors.textSecondary,
              letterSpacing: 1,
            ),
          ),
        ),
      ],
    );
  }

  Widget _buildRoomCodeCard() {
    return InkWell(
      onTap: _copyRoomCode,
      borderRadius: BorderRadius.circular(AppDimensions.radiusLG),
      child: Container(
        padding: EdgeInsets.all(AppDimensions.containerPadding),
        decoration: BoxDecoration(
          gradient: LinearGradient(
            begin: Alignment.topLeft,
            end: Alignment.bottomRight,
            colors: [
              AppColors.bgSecondary,
              AppColors.bgElevated,
            ],
          ),
          borderRadius: BorderRadius.circular(AppDimensions.radiusLG),
          border: Border.all(
            color: AppColors.accentPrimary.withValues(alpha: 0.6),
            width: 1.5,
          ),
          boxShadow: [
            BoxShadow(
              color: AppColors.glowAccent,
              blurRadius: 22,
              spreadRadius: -6,
            ),
          ],
        ),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.center,
          children: [
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    'ROOM CODE',
                    style: TextStyle(
                      color: AppColors.textTertiary,
                      fontSize: 11,
                      fontWeight: FontWeight.w700,
                      letterSpacing: 2.0,
                    ),
                  ),
                  const SizedBox(height: 8),
                  Text(
                    widget.roomCode,
                    style: AppTheme.monoStyle(
                      fontSize: 34,
                      fontWeight: FontWeight.w800,
                      color: AppColors.accentLight,
                      letterSpacing: 7,
                    ),
                  ),
                  const SizedBox(height: 6),
                  Text(
                    'Tap to copy • Share with your crew',
                    style: TextStyle(
                      color: AppColors.textSecondary,
                      fontSize: 12,
                    ),
                  ),
                ],
              ),
            ),
            Container(
              width: 40,
              height: 40,
              decoration: BoxDecoration(
                color: AppColors.accentPrimary.withValues(alpha: 0.15),
                borderRadius: BorderRadius.circular(AppDimensions.radiusFull),
              ),
              child: Icon(
                Icons.copy_rounded,
                color: AppColors.accentLight,
                size: 18,
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildScenarioSection() {
    if (_scenariosLoading) {
      return Padding(
        padding: const EdgeInsets.symmetric(vertical: 32),
        child: Center(
          child: CircularProgressIndicator(color: AppColors.accentPrimary),
        ),
      );
    }
    if (_availableScenarios.isEmpty) {
      return Center(
        child: Text(
          'No scenarios available',
          style: TextStyle(color: AppColors.textSecondary),
        ),
      );
    }

    final selectedScenario = _availableScenarios.firstWhere(
      (s) => s.scenarioId == _selectedScenarioId,
      orElse: () => _availableScenarios.first,
    );

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          children: [
            Expanded(
              child: _sectionLabel('SCENARIO', icon: Icons.theaters_rounded),
            ),
            if (_isHost)
              Text(
                'TAP TO CHANGE',
                style: TextStyle(
                  color: AppColors.accentLight,
                  fontSize: 10,
                  fontWeight: FontWeight.w700,
                  letterSpacing: 1.6,
                ),
              ),
          ],
        ),
        SizedBox(height: AppDimensions.spaceMD),
        Material(
          color: Colors.transparent,
          child: InkWell(
            onTap: _isHost
                ? () {
                    showDialog(
                      context: context,
                      builder: (_) => ScenarioSelectionModal(
                        availableScenarios: _availableScenarios,
                        currentScenarioId: _selectedScenarioId,
                        availableRoles: _availableRoles,
                        onSelectScenario: _onSelectScenario,
                      ),
                    );
                  }
                : null,
            borderRadius: BorderRadius.circular(AppDimensions.radiusLG),
            child: ClipRRect(
              borderRadius: BorderRadius.circular(AppDimensions.radiusLG),
              child: Container(
                decoration: BoxDecoration(
                  border: Border.all(
                    color: _isHost
                        ? AppColors.accentPrimary.withValues(alpha: 0.45)
                        : AppColors.borderSubtle,
                    width: 1,
                  ),
                  borderRadius: BorderRadius.circular(AppDimensions.radiusLG),
                ),
                child: Stack(
                  children: [
                    AspectRatio(
                      aspectRatio: 16 / 9,
                      child: Image.asset(
                        'assets/static/${selectedScenario.scenarioId}.png',
                        fit: BoxFit.cover,
                        errorBuilder: (_, __, ___) => Container(
                          color: AppColors.bgTertiary,
                          alignment: Alignment.center,
                          child: Icon(
                            Icons.theaters_rounded,
                            color: AppColors.textTertiary,
                            size: 48,
                          ),
                        ),
                      ),
                    ),
                    Positioned.fill(
                      child: DecoratedBox(
                        decoration: BoxDecoration(
                          gradient: LinearGradient(
                            begin: Alignment.topCenter,
                            end: Alignment.bottomCenter,
                            colors: [
                              Colors.transparent,
                              AppColors.bgPrimary.withValues(alpha: 0.45),
                              AppColors.bgPrimary.withValues(alpha: 0.95),
                            ],
                            stops: const [0.35, 0.7, 1.0],
                          ),
                        ),
                      ),
                    ),
                    Positioned(
                      left: 16,
                      right: 16,
                      bottom: 14,
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            selectedScenario.name.toUpperCase(),
                            style: TextStyle(
                              color: AppColors.textPrimary,
                              fontSize: 20,
                              fontWeight: FontWeight.w700,
                              letterSpacing: 0.6,
                              shadows: [
                                Shadow(
                                  color: Colors.black.withValues(alpha: 0.6),
                                  blurRadius: 6,
                                ),
                              ],
                            ),
                          ),
                          const SizedBox(height: 4),
                          Text(
                            selectedScenario.objective,
                            maxLines: 2,
                            overflow: TextOverflow.ellipsis,
                            style: TextStyle(
                              color: AppColors.textSecondary,
                              fontSize: 13,
                              height: 1.35,
                            ),
                          ),
                        ],
                      ),
                    ),
                    if (_isHost)
                      Positioned(
                        top: 12,
                        right: 12,
                        child: Container(
                          padding: const EdgeInsets.all(8),
                          decoration: BoxDecoration(
                            color: AppColors.bgPrimary.withValues(alpha: 0.65),
                            shape: BoxShape.circle,
                          ),
                          child: Icon(
                            Icons.swap_horiz_rounded,
                            color: AppColors.accentLight,
                            size: 18,
                          ),
                        ),
                      ),
                  ],
                ),
              ),
            ),
          ),
        ),
      ],
    );
  }

  Widget _buildPlayersList() {
    if (_players.isEmpty) {
      return Container(
        padding: EdgeInsets.symmetric(
          vertical: AppDimensions.spaceXL,
          horizontal: AppDimensions.spaceLG,
        ),
        decoration: BoxDecoration(
          color: AppColors.bgSecondary,
          borderRadius: BorderRadius.circular(AppDimensions.radiusLG),
          border: Border.all(color: AppColors.borderSubtle),
        ),
        child: Row(
          children: [
            SizedBox(
              width: 16,
              height: 16,
              child: CircularProgressIndicator(
                strokeWidth: 2,
                color: AppColors.accentPrimary,
              ),
            ),
            const SizedBox(width: 14),
            Text(
              'Waiting for players to join…',
              style: TextStyle(
                color: AppColors.textSecondary,
                fontSize: 14,
              ),
            ),
          ],
        ),
      );
    }

    return Container(
      decoration: BoxDecoration(
        color: AppColors.bgSecondary,
        borderRadius: BorderRadius.circular(AppDimensions.radiusLG),
        border: Border.all(color: AppColors.borderSubtle),
      ),
      child: Column(
        children: _players.asMap().entries.map((entry) {
          final player = entry.value;
          final isMe = player['id'] == _myPlayerId;
          final isPlayerHost = entry.key == 0;
          final isConnected = player['connected'] != false;
          final name = (player['name'] as String?) ?? 'Unknown';

          return Container(
            padding: EdgeInsets.symmetric(
              horizontal: AppDimensions.spaceLG,
              vertical: AppDimensions.spaceMD,
            ),
            decoration: BoxDecoration(
              border: Border(
                bottom: entry.key < _players.length - 1
                    ? BorderSide(color: AppColors.borderSubtle, width: 1)
                    : BorderSide.none,
              ),
            ),
            child: Row(
              children: [
                _buildPlayerAvatar(name, isPlayerHost: isPlayerHost, connected: isConnected),
                SizedBox(width: AppDimensions.spaceMD),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Row(
                        children: [
                          Flexible(
                            child: Text(
                              isMe ? '$name (you)' : name,
                              overflow: TextOverflow.ellipsis,
                              style: TextStyle(
                                color: isConnected
                                    ? AppColors.textPrimary
                                    : AppColors.textTertiary,
                                fontSize: 15,
                                fontWeight: FontWeight.w600,
                              ),
                            ),
                          ),
                          if (isPlayerHost) ...[
                            const SizedBox(width: 8),
                            _buildBadge('HOST', AppColors.accentPrimary),
                          ],
                        ],
                      ),
                      if (!isConnected) ...[
                        const SizedBox(height: 2),
                        Text(
                          'Disconnected',
                          style: TextStyle(
                            color: AppColors.danger,
                            fontSize: 11,
                          ),
                        ),
                      ],
                    ],
                  ),
                ),
                Container(
                  width: 8,
                  height: 8,
                  decoration: BoxDecoration(
                    color: isConnected ? AppColors.success : AppColors.danger,
                    shape: BoxShape.circle,
                    boxShadow: isConnected
                        ? [
                            BoxShadow(
                              color: AppColors.success.withValues(alpha: 0.5),
                              blurRadius: 6,
                            ),
                          ]
                        : null,
                  ),
                ),
              ],
            ),
          );
        }).toList(),
      ),
    );
  }

  Widget _buildPlayerAvatar(
    String name, {
    required bool isPlayerHost,
    required bool connected,
  }) {
    final initial = name.isNotEmpty ? name.characters.first.toUpperCase() : '?';
    return Container(
      width: 38,
      height: 38,
      alignment: Alignment.center,
      decoration: BoxDecoration(
        gradient: LinearGradient(
          begin: Alignment.topLeft,
          end: Alignment.bottomRight,
          colors: isPlayerHost
              ? [AppColors.accentPrimary, AppColors.accentDark]
              : [AppColors.bgTertiary, AppColors.bgElevated],
        ),
        shape: BoxShape.circle,
        border: Border.all(
          color: isPlayerHost ? AppColors.accentLight : AppColors.borderMedium,
          width: 1,
        ),
      ),
      child: Text(
        initial,
        style: TextStyle(
          color: isPlayerHost ? AppColors.bgPrimary : AppColors.textPrimary,
          fontSize: 15,
          fontWeight: FontWeight.w700,
        ),
      ),
    );
  }

  Widget _buildBadge(String text, Color color) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.16),
        border: Border.all(color: color.withValues(alpha: 0.5)),
        borderRadius: BorderRadius.circular(AppDimensions.radiusSM),
      ),
      child: Text(
        text,
        style: TextStyle(
          color: color,
          fontSize: 9,
          fontWeight: FontWeight.w800,
          letterSpacing: 1.0,
        ),
      ),
    );
  }

  Widget _buildContinueSection() {
    if (!_isHost) {
      return Container(
        padding: EdgeInsets.all(AppDimensions.spaceLG),
        decoration: BoxDecoration(
          color: AppColors.bgSecondary,
          borderRadius: BorderRadius.circular(AppDimensions.radiusLG),
          border: Border.all(color: AppColors.borderSubtle),
        ),
        child: Row(
          children: [
            SizedBox(
              width: 18,
              height: 18,
              child: CircularProgressIndicator(
                strokeWidth: 2,
                color: AppColors.accentPrimary,
              ),
            ),
            const SizedBox(width: 14),
            Expanded(
              child: Text(
                'Waiting for host to start the briefing…',
                style: TextStyle(
                  color: AppColors.textSecondary,
                  fontSize: 14,
                ),
              ),
            ),
          ],
        ),
      );
    }

    final canContinue = _players.length >= 2;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        if (!canContinue)
          Container(
            padding: EdgeInsets.all(AppDimensions.spaceMD),
            margin: EdgeInsets.only(bottom: AppDimensions.spaceMD),
            decoration: BoxDecoration(
              color: AppColors.warning.withValues(alpha: 0.10),
              borderRadius: BorderRadius.circular(AppDimensions.radiusMD),
              border: Border.all(
                color: AppColors.warning.withValues(alpha: 0.45),
              ),
            ),
            child: Row(
              children: [
                Icon(Icons.info_outline_rounded,
                    color: AppColors.warning, size: 18),
                const SizedBox(width: 10),
                Expanded(
                  child: Text(
                    'Need at least ${2 - _players.length} more crew member to continue.',
                    style: TextStyle(
                      color: AppColors.warning,
                      fontSize: 13,
                      fontWeight: FontWeight.w500,
                    ),
                  ),
                ),
              ],
            ),
          ),
        if (canContinue)
          Padding(
            padding: EdgeInsets.only(bottom: AppDimensions.spaceSM),
            child: Text(
              'When the whole crew is in, continue to the briefing.',
              style: TextStyle(
                color: AppColors.textSecondary,
                fontSize: 13,
              ),
              textAlign: TextAlign.center,
            ),
          ),
        HeistPrimaryButton(
          text: 'CONTINUE',
          onPressed: canContinue ? _onContinue : null,
          icon: Icons.arrow_forward_rounded,
        ),
      ],
    );
  }
}
