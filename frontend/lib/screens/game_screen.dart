import 'dart:async';
import 'package:flutter/material.dart';
import 'package:the_heist/core/app_config.dart';
import 'package:the_heist/core/theme/app_colors.dart';
import 'package:the_heist/core/theme/app_dimensions.dart';
import 'package:the_heist/services/websocket_service.dart';
import 'package:the_heist/widgets/common/connection_status_banner.dart';
import 'package:the_heist/widgets/common/heist_primary_button.dart';
import 'package:the_heist/widgets/common/top_toast.dart';
import 'package:the_heist/models/item.dart';
import 'package:the_heist/models/minigame.dart';
import 'package:the_heist/models/npc.dart';
import 'package:the_heist/screens/npc_conversation_screen.dart';
import 'package:the_heist/screens/game_end_screen.dart';
import 'package:the_heist/screens/minigames/minigame_screen.dart';
import 'package:the_heist/widgets/minigames/minigame_registry.dart';

/// Game screen where players complete their tasks
class GameScreen extends StatefulWidget {
  final WebSocketService wsService;
  final String scenario;
  final String experienceId;
  final String objective;
  final List<dynamic> yourTasks;
  final String? playerRole;
  final List<Map<String, dynamic>>? allPlayers;
  final String? myPlayerId;
  final String? roomCode;
  final List<Map<String, dynamic>>? locations;
  final List<Map<String, dynamic>>? npcs;
  final String? startingLocation;
  /// Scenario-specific role labels (`role_id` → display string); logic still uses canonical ids.
  final Map<String, String> roleDisplayNames;

  const GameScreen({
    super.key,
    required this.wsService,
    required this.scenario,
    required this.experienceId,
    required this.objective,
    required this.yourTasks,
    this.playerRole,
    this.allPlayers,
    this.myPlayerId,
    this.roomCode,
    this.locations,
    this.npcs,
    this.startingLocation,
    this.roleDisplayNames = const {},
  });
  
  @override
  State<GameScreen> createState() => _GameScreenState();
}

class _GameScreenState extends State<GameScreen> {
  List<Map<String, dynamic>> _myTasks = [];
  final List<String> _completedTaskIds = [];
  final Set<String> _achievedOutcomes = {};
  bool _gameEnded = false;
  String? _gameResult;
  String? _gameSummary;
  bool _allTasksComplete = false;
  String _currentLocation = ''; // Set from startingLocation + locations on game start
  bool _showCompletedTasks = false;
  
  // Track all players, NPCs, and locations
  List<Map<String, dynamic>> _allPlayers = [];
  List<Map<String, dynamic>> _npcs = [];
  List<Map<String, dynamic>> _allLocations = [];
  String? _myPlayerId;
  Map<String, String> _roleDisplayNames = {};

  // Narrative overlay state
  String? _narrativeBeatText;
  bool _narrativeBeatVisible = false;
  Timer? _narrativeBeatTimer;

  // Earpiece messages (completion flavor from other players)
  final List<String> _earpieceMessages = [];
  Timer? _earpieceFadeTimer;

  /// Returns the ID of the current location, falling back to a slugified name.
  String get _currentLocationId {
    final loc = _allLocations.firstWhere(
      (l) => l['name'] == _currentLocation,
      orElse: () => <String, dynamic>{},
    );
    final id = loc['id'] as String?;
    return id ?? _currentLocation.toLowerCase().replaceAll(' ', '_');
  }

  /// Resolve a location id to its display name (e.g. "gala_atrium" → "The Celestial Sphere Atrium").
  String _locationName(String idOrName) {
    final loc = _allLocations.firstWhere(
      (l) => l['id'] == idOrName,
      orElse: () => <String, dynamic>{},
    );
    return (loc['name'] as String?) ?? idOrName;
  }

  /// Resolve a location display name to its id (reverse of _locationName).
  String _locationId(String nameOrId) {
    final loc = _allLocations.firstWhere(
      (l) => l['name'] == nameOrId,
      orElse: () => <String, dynamic>{},
    );
    return (loc['id'] as String?) ?? nameOrId.toLowerCase().replaceAll(' ', '_');
  }

  /// True when this player has an [npc_llm] task for [npcId] that is ready to
  /// complete (unlocked / in progress). Used to badge NPC chat vs flavor-only.
  bool _npcChatAdvancesObjective(String npcId) {
    if (npcId.isEmpty) return false;
    for (final task in _myTasks) {
      if (task['type'] != 'npc_llm') continue;
      if (task['npc_id'] != npcId) continue;
      final status = task['status'] as String? ?? 'locked';
      if (status == 'completed') continue;
      if (status == 'available' || status == 'in_progress') return true;
    }
    return false;
  }

  /// Whether [task] should supply outcomes / mission brief to NPC chat.
  bool _taskSuppliesNpcChatContext(Map<String, dynamic> task) {
    final status = task['status'] as String? ?? 'locked';
    if (status == 'completed' || status == 'locked') return false;
    return status == 'available' || status == 'in_progress';
  }
  
  // Inventory tracking
  final List<Item> _myInventory = [];
  
  @override
  void initState() {
    super.initState();
    _myTasks = widget.yourTasks.map((t) => Map<String, dynamic>.from(t)).toList();
    _roleDisplayNames = Map<String, String>.from(widget.roleDisplayNames);

    // Initialize with passed-in data
    if (widget.allPlayers != null) {
      _allPlayers = widget.allPlayers!.map((p) => Map<String, dynamic>.from(p)).toList();
    }
    if (widget.myPlayerId != null) {
      _myPlayerId = widget.myPlayerId;
    }
    if (widget.startingLocation != null && widget.startingLocation!.isNotEmpty) {
      // startingLocation is an id; resolve to display name
      final startLoc = _allLocations.firstWhere(
        (l) => l['id'] == widget.startingLocation,
        orElse: () => <String, dynamic>{},
      );
      _currentLocation = (startLoc['name'] as String?) ?? widget.startingLocation!;
    } else if (widget.locations != null && widget.locations!.isNotEmpty) {
      _currentLocation =
          widget.locations!.first['name'] as String? ?? '';
    }
    if (widget.locations != null) {
      _allLocations = widget.locations!.map((l) => Map<String, dynamic>.from(l)).toList();
    }
    if (widget.npcs != null) {
      _npcs = widget.npcs!.map((n) => Map<String, dynamic>.from(n)).toList();
    }
    
    _setupWebSocketListeners();
  }
  
  void _setupWebSocketListeners() {
    // Task completed (by anyone)
    widget.wsService.taskCompleted.listen((message) {
      final taskId = message['task_id'];
      final playerName = message['by_player_name'];
      final playerId = message['by_player_id'];
      final completionFlavor = message['completion_flavor'] as String? ?? '';
      
      setState(() {
        _completedTaskIds.add(taskId);
        
        // Track achieved outcomes (sent by backend for NPC_LLM tasks)
        final outcomes = message['achieved_outcomes'] as List<dynamic>? ?? [];
        _achievedOutcomes.addAll(outcomes.cast<String>());
        
        // Update task status if it's mine
        final taskIndex = _myTasks.indexWhere((t) => t['id'] == taskId);
        if (taskIndex != -1) {
          _myTasks[taskIndex]['status'] = 'completed';
        }
      });
      
      // Show earpiece flavor text for OTHER players' completions
      if (completionFlavor.isNotEmpty && playerId != _myPlayerId) {
        _showEarpieceMessage(completionFlavor);
      } else {
        _showSnackBar('$playerName completed a task!');
      }
    });

    // Narrative beats
    widget.wsService.narrativeBeat.listen((message) {
      final text = message['text'] as String? ?? '';
      if (text.isNotEmpty) {
        _showNarrativeBeat(text);
      }
    });
    
    // Task unlocked (new task available for me)
    widget.wsService.taskUnlocked.listen((message) {
      final task = message['task'];
      setState(() {
        _myTasks.add(Map<String, dynamic>.from(task));
      });
      _showSnackBar('New task available!', color: AppColors.success);
    });
    
    // Search results received
    widget.wsService.searchResults.listen((message) {
      final items = (message['items'] as List)
          .map((item) => Item.fromJson(item))
          .toList();
      _showSearchResults(items);
    });
    
    // Item picked up (by anyone)
    widget.wsService.itemPickedUp.listen((message) {
      final playerId = message['player_id'];
      final playerName = message['player_name'];
      final item = Item.fromJson(message['item']);
      
      // If I picked it up, add to my inventory
      if (playerId == _myPlayerId) {
        setState(() {
          _myInventory.add(item);
        });
        _showSnackBar('Picked up: ${item.name}', color: AppColors.success);
      } else {
        _showSnackBar('$playerName picked up: ${item.name}');
      }
    });
    
    // Item transferred (by anyone)
    widget.wsService.itemTransferred.listen((message) {
      final fromPlayerId = message['from_player_id'];
      final fromPlayerName = message['from_player_name'];
      final toPlayerId = message['to_player_id'];
      final toPlayerName = message['to_player_name'];
      final item = Item.fromJson(message['item']);
      
      // If I received it, add to my inventory
      if (toPlayerId == _myPlayerId) {
        setState(() {
          _myInventory.add(item);
        });
        _showSnackBar('$fromPlayerName gave you: ${item.name}', color: AppColors.success);
      }
      // If I gave it away, remove from my inventory
      else if (fromPlayerId == _myPlayerId) {
        setState(() {
          _myInventory.removeWhere((i) => i.id == item.id);
        });
        _showSnackBar('Gave ${item.name} to $toPlayerName');
      }
      // Otherwise just notify
      else {
        _showSnackBar('$fromPlayerName gave ${item.name} to $toPlayerName');
      }
    });
    
    // Info messages (e.g., item use feedback)
    widget.wsService.info.listen((message) {
      final infoMessage = message['message'] as String?;
      if (infoMessage != null) {
        _showSnackBar(infoMessage, color: AppColors.info);
      }
    });
    
    // Listen for all messages
    widget.wsService.messages.listen((message) {
      // All tasks complete — unlock Escape Now button
      if (message['type'] == 'all_tasks_complete') {
        setState(() {
          _allTasksComplete = true;
        });
      }

      // Game ended
      if (message['type'] == 'game_ended') {
        setState(() {
          _gameEnded = true;
          _gameResult = message['result'];
          _gameSummary = message['summary'];
        });
      }
      
      // Player moved location
      if (message['type'] == 'player_moved') {
        final playerId = message['player_id'];
        final newLocation = message['location'];
        
        setState(() {
          final playerIndex = _allPlayers.indexWhere((p) => p['id'] == playerId);
          if (playerIndex != -1) {
            _allPlayers[playerIndex]['location'] = newLocation;
          }
        });
      }
      
      // Room state (includes all players and game state)
      if (message['type'] == 'room_state') {
        setState(() {
          _myPlayerId = message['your_player_id'];
          _allPlayers = List<Map<String, dynamic>>.from(message['players'] ?? []);
        });
      }
      
      // Game started (includes NPCs and locations)
      if (message['type'] == 'game_started') {
        setState(() {
          if (message.containsKey('npcs')) {
            _npcs = List<Map<String, dynamic>>.from(message['npcs'] ?? []);
            debugPrint('🎮 Received ${_npcs.length} NPCs from game_started message');
            for (var npc in _npcs) {
              debugPrint('   NPC: ${npc['name']} at ${npc['location']}');
            }
          }
          if (message.containsKey('locations')) {
            _allLocations = List<Map<String, dynamic>>.from(message['locations'] ?? []);
            debugPrint('🗺️ Received ${_allLocations.length} locations from game_started message');
            for (var loc in _allLocations) {
              debugPrint('   Location: ${loc['name']}');
            }
          }
          final rdn = message['role_display_names'];
          if (rdn is Map) {
            _roleDisplayNames = {
              for (final e in rdn.entries)
                if (e.key != null && e.value != null)
                  e.key.toString(): e.value.toString(),
            };
          }
        });
      }
    });
  }
  
  void _showSnackBar(String message, {Color? color}) {
    showTopToast(context, message, color: color);
  }
  
  void _startNpcConversation(Map<String, dynamic> npcData) {
    // Build cover options from NPC data
    final coverOptionsRaw = npcData['cover_options'] as List<dynamic>? ?? [];
    final coverOptions = coverOptionsRaw.map((c) => CoverOption.fromJson(Map<String, dynamic>.from(c))).toList();
    
    final npc = NPC(
      id: npcData['id'] ?? '',
      name: npcData['name'] ?? 'Unknown',
      role: npcData['role'] ?? '',
      personality: npcData['personality'] ?? '',
      location: npcData['location'] ?? '',
      coverOptions: coverOptions,
    );
    
    // Collect target outcomes and task description for tasks targeting this NPC
    final npcId = npcData['id'] ?? '';
    final targetOutcomes = <String>[];
    String missionBrief = '';
    String? conversationType;
    for (final task in _myTasks) {
      if (!_taskSuppliesNpcChatContext(task)) continue;
      final taskNpcId = task['npc_id'] as String?;
      if (taskNpcId == npcId) {
        final outcomes = task['target_outcomes'] as List<dynamic>? ?? [];
        targetOutcomes.addAll(outcomes.cast<String>());
        // Use the first matching task's description + type as the mission context
        if (missionBrief.isEmpty) {
          missionBrief = task['description'] as String? ?? '';
          conversationType = task['conversation_type'] as String?;
        }
      }
    }
    
    // Build objectives from player's relevant incomplete tasks (legacy, passed but not displayed)
    final relevantTypes = {'npc_llm', 'search', 'explore'};
    final npcObjectives = _myTasks
        .where((task) => 
            relevantTypes.contains(task['type']) && 
            task['status'] != 'completed')
        .map((task) => Objective(
              id: task['id'] ?? '',
              description: task['description'] ?? '',
              confidence: ConfidenceLevel.medium,
            ))
        .toList();
    
    // Get player's difficulty setting
    final myPlayer = _allPlayers.firstWhere(
      (p) => p['id'] == _myPlayerId,
      orElse: () => {},
    );
    final difficulty = (myPlayer['difficulty'] as String?) ?? 'medium';
    
    Navigator.push(
      context,
      MaterialPageRoute(
        builder: (context) => NPCConversationScreen(
          npc: npc,
          objectives: npcObjectives,
          apiKey: '',
          difficulty: difficulty,
          scenarioId: widget.experienceId,
          roomCode: widget.roomCode,
          playerId: _myPlayerId,
          targetOutcomes: targetOutcomes,
          missionBrief: missionBrief,
          conversationType: conversationType,
        ),
      ),
    );
  }
  
  void _manualCompleteTask(String taskId) {
    // For manual-complete types only (INFO_SHARE, MINIGAME placeholder)
    widget.wsService.completeTask(taskId);
    
    setState(() {
      final taskIndex = _myTasks.indexWhere((t) => t['id'] == taskId);
      if (taskIndex != -1) {
        _myTasks[taskIndex]['status'] = 'completed';
      }
    });
  }
  
  void _openNpcConversationForTask(Map<String, dynamic> task) {
    final npcId = task['npc_id'] as String?;
    if (npcId == null) return;
    
    // Find the NPC data
    final npcData = _npcs.firstWhere(
      (n) => n['id'] == npcId,
      orElse: () => <String, dynamic>{},
    );
    if (npcData.isEmpty) {
      _showSnackBar('NPC not found', color: AppColors.danger);
      return;
    }
    
    _startNpcConversation(npcData);
  }
  
  
  static const _actNames = {1: 'INFILTRATION', 2: 'EXECUTION', 3: 'EXTRACTION'};

  /// Build act header widget only when transitioning to a new act
  Widget _buildActHeader(int act) {
    return Padding(
      padding: EdgeInsets.only(top: AppDimensions.spaceSM, bottom: AppDimensions.spaceXS),
      child: Row(
        children: [
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
            decoration: BoxDecoration(
              color: AppColors.accentPrimary.withAlpha(30),
              borderRadius: BorderRadius.circular(4),
              border: Border.all(color: AppColors.accentPrimary.withAlpha(60)),
            ),
            child: Text(
              'ACT ${act} — ${_actNames[act] ?? ''}',
              style: TextStyle(
                color: AppColors.accentPrimary,
                fontSize: 10,
                fontWeight: FontWeight.bold,
                letterSpacing: 1.2,
              ),
            ),
          ),
          SizedBox(width: 8),
          Expanded(child: Divider(color: AppColors.accentPrimary.withAlpha(40))),
        ],
      ),
    );
  }

  /// Interleave act headers into a task list
  List<Widget> _buildTasksWithActHeaders(List<Map<String, dynamic>> tasks, {required bool isAtCurrentLocation}) {
    final widgets = <Widget>[];
    int? lastAct;
    for (final task in tasks) {
      final act = task['act'] as int? ?? 1;
      if (act != lastAct) {
        widgets.add(_buildActHeader(act));
        lastAct = act;
      }
      widgets.add(_buildTaskCard(task, isAtCurrentLocation: isAtCurrentLocation));
    }
    return widgets;
  }

  String _formatRoleName(String role) {
    final custom = _roleDisplayNames[role];
    if (custom != null && custom.isNotEmpty) return custom;
    if (role.isEmpty) return role;
    return role.split('_').map((word) {
      return word[0].toUpperCase() + word.substring(1);
    }).join(' ');
  }
  
  void _showNarrativeBeat(String text) {
    _narrativeBeatTimer?.cancel();
    setState(() {
      _narrativeBeatText = text;
      _narrativeBeatVisible = true;
    });
    _narrativeBeatTimer = Timer(const Duration(seconds: 5), () {
      if (mounted) {
        setState(() {
          _narrativeBeatVisible = false;
        });
      }
    });
  }

  void _showEarpieceMessage(String text) {
    setState(() {
      _earpieceMessages.add(text);
    });
    _earpieceFadeTimer?.cancel();
    _earpieceFadeTimer = Timer(const Duration(seconds: 6), () {
      if (mounted && _earpieceMessages.isNotEmpty) {
        setState(() {
          _earpieceMessages.removeAt(0);
        });
      }
    });
  }

  @override
  void dispose() {
    _narrativeBeatTimer?.cancel();
    _earpieceFadeTimer?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    if (_gameEnded) {
      return GameEndScreen(
        success: _gameResult == 'success',
        summary: _gameSummary,
        scenario: widget.scenario,
        objective: widget.objective,
        players: _allPlayers,
        onReturnToMenu: () {
          widget.wsService.disconnect();
          Navigator.of(context).popUntil((route) => route.isFirst);
        },
        onPlayAgain: null, // TODO: Add play again functionality
      );
    }
    
    // Group tasks by location
    // Tasks at current location OR tasks that can be done anywhere (info_share)
    final tasksHere = _myTasks.where((t) {
      if (t['status'] == 'completed') return false;
      
      final location = t['location'] as String?;
      final type = t['type'] as String?;
      
      // Info_share tasks can be done from anywhere
      if (type == 'info_share') return true;
      
      // Other tasks must be at specific location
      return location == _currentLocationId;
    }).toList();
    
    final tasksElsewhere = _myTasks.where((t) {
      if (t['status'] == 'completed') return false;
      
      final location = t['location'] as String?;
      final type = t['type'] as String?;
      
      // Info_share is never "elsewhere"
      if (type == 'info_share') return false;
      
      return location != _currentLocationId;
    }).toList();
    
    final completedTasks = _myTasks.where((t) => t['status'] == 'completed').toList();
    
    final totalTasks = _myTasks.length;
    final completedCount = completedTasks.length;
    
    return Scaffold(
      backgroundColor: AppColors.bgPrimary,
      body: SafeArea(
        child: Stack(
          children: [
            Column(
              children: [
                ConnectionStatusBanner(wsService: widget.wsService),
                // Top bar - Location & Progress
                _buildTopBar(completedCount, totalTasks),
                
                // Scrollable content
                Expanded(
                  child: SingleChildScrollView(
                    child: Padding(
                      padding: EdgeInsets.all(AppDimensions.containerPadding),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        children: [
                          // Team Objective
                          _buildTeamObjective(),
                          
                          SizedBox(height: AppDimensions.spaceLG),
                          
                          // Who's here section
                          _buildWhosHere(),
                          
                          SizedBox(height: AppDimensions.spaceLG),
                          
                          // Your Tasks header
                          if (widget.playerRole != null) ...[
                            Text(
                              'YOUR TASKS (${_formatRoleName(widget.playerRole!)})',
                              style: TextStyle(
                                color: AppColors.textSecondary,
                                fontSize: 13,
                                fontWeight: FontWeight.bold,
                                letterSpacing: 0.5,
                              ),
                            ),
                            SizedBox(height: AppDimensions.spaceSM),
                          ],
                          
                      // Ready to do here
                      if (tasksHere.isNotEmpty) ...[
                        Text(
                          '✅ READY TO DO HERE',
                          style: TextStyle(
                            color: AppColors.success,
                            fontSize: 12,
                            fontWeight: FontWeight.bold,
                            letterSpacing: 1,
                          ),
                        ),
                        SizedBox(height: AppDimensions.spaceSM),
                        ..._buildTasksWithActHeaders(
                          tasksHere..sort((a, b) => ((a['act'] as int?) ?? 1).compareTo((b['act'] as int?) ?? 1)),
                          isAtCurrentLocation: true,
                        ),
                      ],
                      
                      // Requires travel
                      if (tasksElsewhere.isNotEmpty) ...[
                        if (tasksHere.isNotEmpty) SizedBox(height: AppDimensions.spaceMD),
                        Text(
                          '📍 REQUIRES TRAVEL',
                          style: TextStyle(
                            color: AppColors.textSecondary,
                            fontSize: 12,
                            fontWeight: FontWeight.bold,
                            letterSpacing: 1,
                          ),
                        ),
                        SizedBox(height: AppDimensions.spaceSM),
                        ..._buildTasksWithActHeaders(
                          tasksElsewhere..sort((a, b) => ((a['act'] as int?) ?? 1).compareTo((b['act'] as int?) ?? 1)),
                          isAtCurrentLocation: false,
                        ),
                      ],
                          
                          // Completed section
                          if (completedTasks.isNotEmpty) ...[
                            SizedBox(height: AppDimensions.spaceMD),
                            Divider(color: AppColors.borderSubtle),
                            SizedBox(height: AppDimensions.spaceMD),
                            InkWell(
                              onTap: () {
                                setState(() {
                                  _showCompletedTasks = !_showCompletedTasks;
                                });
                              },
                              child: Row(
                                mainAxisAlignment: MainAxisAlignment.spaceBetween,
                                children: [
                                  Text(
                                    '✅ COMPLETED (${completedTasks.length})',
                                    style: TextStyle(
                                      color: AppColors.success,
                                      fontSize: 12,
                                      fontWeight: FontWeight.bold,
                                      letterSpacing: 1,
                                    ),
                                  ),
                                  Icon(
                                    _showCompletedTasks ? Icons.expand_less : Icons.expand_more,
                                    color: AppColors.textSecondary,
                                  ),
                                ],
                              ),
                            ),
                            if (_showCompletedTasks) ...[
                              SizedBox(height: AppDimensions.spaceSM),
                              ...completedTasks.map((task) => _buildTaskCard(task, isAtCurrentLocation: false)),
                            ],
                          ],
                          
                          SizedBox(height: 80), // Space for bottom nav
                        ],
                      ),
                    ),
                  ),
                ),
                
                // Bottom navigation
                _buildBottomNav(),
              ],
            ),

            // Earpiece messages (bottom-left, above bottom nav)
            if (_earpieceMessages.isNotEmpty)
              Positioned(
                left: AppDimensions.containerPadding,
                right: AppDimensions.containerPadding,
                bottom: 70,
                child: _buildEarpieceOverlay(),
              ),

            // Narrative beat overlay (dramatic full-screen)
            if (_narrativeBeatVisible && _narrativeBeatText != null)
              _buildNarrativeBeatOverlay(),
          ],
        ),
      ),
    );
  }
  
  Widget _buildTopBar(int completedCount, int totalTasks) {
    return Container(
      decoration: BoxDecoration(
        color: AppColors.bgSecondary,
        border: Border(
          bottom: BorderSide(color: AppColors.borderSubtle, width: 1),
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          // Location image (16:9 aspect ratio, responsive height)
          AspectRatio(
            aspectRatio: 16 / 7,
            child: Container(
            width: double.infinity,
            color: AppColors.bgPrimary,
            child: Image.network(
              '${AppConfig.backendUrl}/api/images/${widget.experienceId}/location/$_currentLocationId',
              fit: BoxFit.cover,
              errorBuilder: (context, error, stackTrace) {
                // Fallback to gradient if image not available
                return Container(
                  decoration: BoxDecoration(
                    gradient: LinearGradient(
                      begin: Alignment.topLeft,
                      end: Alignment.bottomRight,
                      colors: [
                        AppColors.bgPrimary,
                        AppColors.bgSecondary,
                      ],
                    ),
                  ),
                  child: Center(
                    child: Icon(
                      Icons.location_on,
                      size: 48,
                      color: AppColors.accentPrimary.withOpacity(0.3),
                    ),
                  ),
                );
              },
            ),
          ),
          ),
          
          // Location name and controls row
          Padding(
            padding: EdgeInsets.symmetric(
              horizontal: AppDimensions.containerPadding,
              vertical: AppDimensions.spaceMD,
            ),
            child: Row(
              children: [
                Icon(Icons.location_on, color: AppColors.accentPrimary, size: 20),
                SizedBox(width: 6),
                Expanded(
                  child: Text(
                    _currentLocation,
                    style: TextStyle(
                      color: AppColors.textPrimary,
                      fontSize: 16,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                ),
                // Search room button
                IconButton(
                  icon: Icon(Icons.search, color: AppColors.accentPrimary, size: 22),
                  onPressed: _searchRoom,
                  padding: EdgeInsets.all(4),
                  constraints: BoxConstraints(),
                  tooltip: 'Search room',
                ),
                SizedBox(width: 4),
                // Bag button with count badge
                Stack(
                  children: [
                    IconButton(
                      icon: Icon(Icons.shopping_bag_outlined, color: AppColors.accentPrimary, size: 22),
                      onPressed: _showInventory,
                      padding: EdgeInsets.all(4),
                      constraints: BoxConstraints(),
                      tooltip: 'Inventory',
                    ),
                    if (_myInventory.isNotEmpty)
                      Positioned(
                        right: 0,
                        top: 0,
                        child: Container(
                          padding: EdgeInsets.all(3),
                          decoration: BoxDecoration(
                            color: AppColors.accentSecondary,
                            shape: BoxShape.circle,
                          ),
                          constraints: BoxConstraints(
                            minWidth: 16,
                            minHeight: 16,
                          ),
                          child: Text(
                            '${_myInventory.length}',
                            style: TextStyle(
                              color: AppColors.bgPrimary,
                              fontSize: 10,
                              fontWeight: FontWeight.bold,
                            ),
                            textAlign: TextAlign.center,
                          ),
                        ),
                      ),
                  ],
                ),
                SizedBox(width: 8),
                Text(
                  '$completedCount/$totalTasks',
                  style: TextStyle(
                    color: AppColors.textSecondary,
                    fontSize: 15,
                    fontWeight: FontWeight.w600,
                  ),
                ),
                SizedBox(width: 6),
                Icon(Icons.timer, color: AppColors.textSecondary, size: 18),
              ],
            ),
          ),
        ],
      ),
    );
  }
  
  Widget _buildTeamObjective() {
    return Container(
      padding: EdgeInsets.all(AppDimensions.containerPadding),
      decoration: BoxDecoration(
        color: AppColors.bgSecondary,
        borderRadius: BorderRadius.circular(AppDimensions.radiusMD),
        border: Border.all(color: AppColors.accentPrimary, width: 1),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            '🎯 TEAM OBJECTIVE',
            style: TextStyle(
              color: AppColors.accentPrimary,
              fontSize: 12,
              fontWeight: FontWeight.bold,
              letterSpacing: 1,
            ),
          ),
          SizedBox(height: AppDimensions.spaceSM),
          Text(
            widget.objective,
            style: TextStyle(
              color: AppColors.textPrimary,
              fontSize: 15,
              fontWeight: FontWeight.w500,
            ),
          ),
          SizedBox(height: AppDimensions.spaceXS),
          Row(
            children: [
              Icon(Icons.people, color: AppColors.textSecondary, size: 14),
              SizedBox(width: 4),
              Text(
                'Team task',
                style: TextStyle(
                  color: AppColors.textSecondary,
                  fontSize: 11,
                ),
              ),
            ],
          ),
        ],
      ),
    );
  }
  
  Widget _buildWhosHere() {
    // Get players at current location (excluding self)
    final here = _currentLocationId.toLowerCase();
    final playersHere = _allPlayers.where((player) =>
      (player['location'] as String? ?? '').toLowerCase() == here &&
      player['id'] != _myPlayerId
    ).toList();
    
    // Get NPCs at current location — NPC locations use IDs, not display names
    final npcsHere = _npcs.where((npc) => 
      npc['location'] == _currentLocationId
    ).toList();
    
    // Debug logging
    debugPrint('🏠 WHO\'S HERE Debug:');
    debugPrint('   Current location: $_currentLocation');
    debugPrint('   My player ID: $_myPlayerId');
    debugPrint('   Total players: ${_allPlayers.length}');
    debugPrint('   Players here: ${playersHere.length}');
    debugPrint('   Total NPCs: ${_npcs.length}');
    debugPrint('   NPCs here: ${npcsHere.length}');
    
    // Don't show section if no one else is here
    if (playersHere.isEmpty && npcsHere.isEmpty) {
      return SizedBox.shrink();
    }
    
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          '👥 WHO\'S HERE',
          style: TextStyle(
            color: AppColors.textSecondary,
            fontSize: 12,
            fontWeight: FontWeight.bold,
            letterSpacing: 1,
          ),
        ),
        SizedBox(height: AppDimensions.spaceSM),
        
        // Players
        ...playersHere.map((player) {
          final name = player['name'] ?? 'Unknown';
          final role = player['role'];
          final roleDisplay = role != null ? _formatRoleName(role) : '';
          
          return Container(
            margin: EdgeInsets.only(bottom: AppDimensions.spaceXS),
            padding: EdgeInsets.symmetric(
              horizontal: AppDimensions.spaceSM,
              vertical: AppDimensions.spaceXS,
            ),
            decoration: BoxDecoration(
              color: AppColors.bgSecondary,
              borderRadius: BorderRadius.circular(AppDimensions.radiusSM),
              border: Border.all(color: AppColors.borderSubtle, width: 1),
            ),
            child: Row(
              children: [
                Icon(Icons.person, color: AppColors.accentSecondary, size: 18),
                SizedBox(width: AppDimensions.spaceXS),
                Expanded(
                  child: Text(
                    '$name${roleDisplay.isNotEmpty ? " ($roleDisplay)" : ""}',
                    style: TextStyle(
                      color: AppColors.textPrimary,
                      fontSize: 14,
                      fontWeight: FontWeight.w500,
                    ),
                  ),
                ),
              ],
            ),
          );
        }),
        
        // NPCs
        ...npcsHere.map((npc) {
          final name = npc['name'] ?? 'Unknown';
          final role = npc['role'] ?? '';
          final npcId = npc['id'] ?? '';
          final advancesObjective = _npcChatAdvancesObjective(npcId);
          
          return Container(
            margin: EdgeInsets.only(bottom: AppDimensions.spaceXS),
            padding: EdgeInsets.symmetric(
              horizontal: AppDimensions.spaceSM,
              vertical: AppDimensions.spaceXS,
            ),
            decoration: BoxDecoration(
              color: AppColors.bgSecondary,
              borderRadius: BorderRadius.circular(AppDimensions.radiusSM),
              border: Border.all(
                color: advancesObjective
                    ? AppColors.accentPrimary.withValues(alpha: 0.45)
                    : AppColors.borderSubtle,
                width: advancesObjective ? 1.5 : 1,
              ),
            ),
            child: Row(
              children: [
                Text('💬', style: TextStyle(fontSize: 18)),
                SizedBox(width: AppDimensions.spaceXS),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Row(
                        children: [
                          Flexible(
                            child: Text(
                              name,
                              style: TextStyle(
                                color: AppColors.textPrimary,
                                fontSize: 14,
                                fontWeight: FontWeight.w500,
                              ),
                            ),
                          ),
                          if (advancesObjective) ...[
                            SizedBox(width: AppDimensions.spaceXS),
                            Tooltip(
                              message:
                                  'This chat advances one of your active objectives',
                              child: Icon(
                                Icons.task_alt,
                                size: 18,
                                color: AppColors.accentPrimary,
                              ),
                            ),
                          ],
                        ],
                      ),
                      if (role.isNotEmpty)
                        Text(
                          role,
                          style: TextStyle(
                            color: AppColors.textSecondary,
                            fontSize: 12,
                          ),
                        ),
                    ],
                  ),
                ),
                SizedBox(width: 8),
                ElevatedButton.icon(
                  onPressed: () => _startNpcConversation(npc),
                  icon: Icon(Icons.chat_bubble_outline, size: 16),
                  label: Text(advancesObjective ? 'Objective' : 'Chat'),
                  style: ElevatedButton.styleFrom(
                    backgroundColor: AppColors.accentPrimary,
                    foregroundColor: Colors.white,
                    padding: EdgeInsets.symmetric(horizontal: 12, vertical: 6),
                    minimumSize: Size(0, 32),
                    textStyle: TextStyle(fontSize: 13, fontWeight: FontWeight.w600),
                    shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(AppDimensions.radiusSM),
                    ),
                  ),
                ),
              ],
            ),
          );
        }),
      ],
    );
  }
  
  Widget _buildBottomNav() {
    return Container(
      padding: EdgeInsets.symmetric(
        horizontal: AppDimensions.containerPadding,
        vertical: AppDimensions.spaceSM,
      ),
      decoration: BoxDecoration(
        color: AppColors.bgSecondary,
        border: Border(
          top: BorderSide(color: AppColors.borderSubtle, width: 1),
        ),
      ),
      child: Row(
        mainAxisAlignment: MainAxisAlignment.spaceAround,
        children: [
          _buildNavButton(Icons.map, 'Map', _allLocations.isNotEmpty ? _showMapDialog : null),
          _buildNavButton(Icons.backpack, 'Bag', _showInventory),
          _buildNavButton(Icons.search, 'Search', _searchRoom),
          if (_allTasksComplete) _buildEscapeButton(),
        ],
      ),
    );
  }
  
  Widget _buildNavButton(IconData icon, String label, VoidCallback? onTap) {
    final isDisabled = onTap == null;
    return InkWell(
      onTap: onTap,
      child: Opacity(
        opacity: isDisabled ? 0.4 : 1.0,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(icon, color: AppColors.textSecondary, size: 24),
            SizedBox(height: 4),
            Text(
              label,
              style: TextStyle(
                color: AppColors.textSecondary,
                fontSize: 10,
              ),
            ),
          ],
        ),
      ),
    );
  }
  
  Widget _buildEscapeButton() {
    return InkWell(
      onTap: _triggerEscape,
      child: Container(
        padding: EdgeInsets.symmetric(horizontal: AppDimensions.spaceMD, vertical: 4),
        decoration: BoxDecoration(
          color: AppColors.success.withValues(alpha: 0.15),
          borderRadius: BorderRadius.circular(AppDimensions.radiusSM),
          border: Border.all(color: AppColors.success, width: 1),
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(Icons.exit_to_app, color: AppColors.success, size: 24),
            SizedBox(height: 4),
            Text(
              'ESCAPE',
              style: TextStyle(
                color: AppColors.success,
                fontSize: 10,
                fontWeight: FontWeight.bold,
                letterSpacing: 0.8,
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildNarrativeBeatOverlay() {
    return AnimatedOpacity(
      opacity: _narrativeBeatVisible ? 1.0 : 0.0,
      duration: const Duration(milliseconds: 600),
      child: GestureDetector(
        onTap: () {
          _narrativeBeatTimer?.cancel();
          setState(() => _narrativeBeatVisible = false);
        },
        child: Container(
          color: Colors.black.withOpacity(0.85),
          child: Center(
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: 32),
              child: Text(
                _narrativeBeatText ?? '',
                textAlign: TextAlign.center,
                style: TextStyle(
                  color: AppColors.accentPrimary,
                  fontSize: 20,
                  fontWeight: FontWeight.w500,
                  fontStyle: FontStyle.italic,
                  height: 1.6,
                  letterSpacing: 0.3,
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildEarpieceOverlay() {
    return Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.start,
      children: _earpieceMessages.map((msg) {
        return Container(
          margin: const EdgeInsets.only(bottom: 6),
          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
          decoration: BoxDecoration(
            color: Colors.black.withOpacity(0.8),
            borderRadius: BorderRadius.circular(AppDimensions.radiusSM),
            border: Border.all(color: AppColors.accentPrimary.withOpacity(0.4)),
          ),
          child: Row(
            children: [
              Icon(Icons.headphones, color: AppColors.accentPrimary, size: 16),
              const SizedBox(width: 8),
              Expanded(
                child: Text(
                  msg,
                  style: TextStyle(
                    color: AppColors.textPrimary,
                    fontSize: 13,
                    fontStyle: FontStyle.italic,
                  ),
                ),
              ),
            ],
          ),
        );
      }).toList(),
    );
  }

  void _showMapDialog() {
    // Get location names from backend (populated on game start)
    final locationNames = _allLocations
        .map((loc) => loc['name'] as String)
        .toList();
    
    final sortedLocations = locationNames..sort();
    
    showDialog(
      context: context,
      builder: (context) {
        return AlertDialog(
          backgroundColor: AppColors.bgPrimary,
          title: Row(
            children: [
              Icon(Icons.map, color: AppColors.accentPrimary, size: 24),
              SizedBox(width: 8),
              Text(
                'LOCATIONS',
                style: TextStyle(
                  color: AppColors.textPrimary,
                  fontSize: 18,
                  fontWeight: FontWeight.bold,
                ),
              ),
              Spacer(),
              IconButton(
                icon: Icon(Icons.close, color: AppColors.textSecondary),
                onPressed: () => Navigator.pop(context),
              ),
            ],
          ),
          titlePadding: EdgeInsets.all(16),
          contentPadding: EdgeInsets.fromLTRB(16, 0, 16, 16),
          content: SizedBox(
            width: double.maxFinite,
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                // Current Location Section
                Text(
                  'CURRENT',
                  style: TextStyle(
                    color: AppColors.textSecondary,
                    fontSize: 11,
                    fontWeight: FontWeight.bold,
                    letterSpacing: 1,
                  ),
                ),
                SizedBox(height: 8),
                Container(
                  padding: EdgeInsets.all(12),
                  decoration: BoxDecoration(
                    color: AppColors.accentPrimary.withAlpha(26),
                    borderRadius: BorderRadius.circular(8),
                    border: Border.all(color: AppColors.accentPrimary, width: 2),
                  ),
                  child: Row(
                    children: [
                      Icon(Icons.location_on, color: AppColors.accentPrimary, size: 24),
                      SizedBox(width: 12),
                      Text(
                        _currentLocation,
                        style: TextStyle(
                          color: AppColors.textPrimary,
                          fontSize: 15,
                          fontWeight: FontWeight.bold,
                        ),
                      ),
                      Spacer(),
                      Text(
                        '⭐',
                        style: TextStyle(fontSize: 20),
                      ),
                    ],
                  ),
                ),
                
                SizedBox(height: 20),
                
                // Other Locations Section
                Text(
                  'ACCESSIBLE',
                  style: TextStyle(
                    color: AppColors.textSecondary,
                    fontSize: 11,
                    fontWeight: FontWeight.bold,
                    letterSpacing: 1,
                  ),
                ),
                SizedBox(height: 8),
                
                // List of other locations
                ...sortedLocations
                    .where((loc) => loc != _currentLocation)
                    .map((location) {
                  final isLocked = false; // TODO: Implement lock logic
                  
                  return Container(
                    margin: EdgeInsets.only(bottom: 8),
                    child: ElevatedButton(
                      onPressed: isLocked ? null : () {
                        Navigator.pop(context);
                        setState(() {
                          _currentLocation = location;
                        });
                        widget.wsService.moveLocation(_locationId(location));
                        _showSnackBar('Traveled to $location', color: AppColors.success);
                      },
                      style: ElevatedButton.styleFrom(
                        backgroundColor: AppColors.bgSecondary,
                        foregroundColor: AppColors.textPrimary,
                        padding: EdgeInsets.all(12),
                        shape: RoundedRectangleBorder(
                          borderRadius: BorderRadius.circular(8),
                          side: BorderSide(color: AppColors.borderSubtle),
                        ),
                      ),
                      child: Row(
                        children: [
                          Icon(
                            isLocked ? Icons.lock : Icons.place,
                            color: isLocked ? AppColors.textTertiary : AppColors.textSecondary,
                            size: 24,
                          ),
                          SizedBox(width: 12),
                          Expanded(
                            child: Text(
                              location,
                              style: TextStyle(
                                fontSize: 15,
                                fontWeight: FontWeight.w500,
                              ),
                            ),
                          ),
                          if (!isLocked)
                            Icon(Icons.arrow_forward, color: AppColors.accentPrimary, size: 20),
                        ],
                      ),
                    ),
                  );
                }).toList(),
              ],
            ),
          ),
        );
      },
    );
  }
  
  Widget _buildTaskCard(Map<String, dynamic> task, {required bool isAtCurrentLocation}) {
    final String description = task['description'] ?? 'Unknown task';
    final String status = task['status'] ?? 'locked';
    final String type = task['type'] ?? 'minigame';
    final String? taskLocation = task['location'] as String?;
    final String detailDescription = task['detail_description'] as String? ?? '';
    
    final bool isAvailable = status == 'available';
    final bool isCompleted = status == 'completed';
    
    // Gray out if not at current location (except info_share which are location-agnostic)
    final bool isLocationAgnostic = type == 'info_share';
    final bool isGrayedOut = !isAtCurrentLocation && !isCompleted && !isLocationAgnostic;
    
    return Container(
        margin: EdgeInsets.only(bottom: AppDimensions.spaceSM),
        padding: EdgeInsets.all(AppDimensions.containerPadding),
        decoration: BoxDecoration(
          color: isCompleted
              ? AppColors.success.withAlpha(26)
              : isGrayedOut
                  ? AppColors.bgSecondary.withAlpha(128)
                  : AppColors.bgSecondary,
          borderRadius: BorderRadius.circular(AppDimensions.radiusMD),
          border: Border.all(
            color: isAvailable && (isAtCurrentLocation || isLocationAgnostic)
                ? AppColors.accentPrimary
                : isCompleted
                    ? AppColors.success
                    : AppColors.borderSubtle,
            width: isAvailable && (isAtCurrentLocation || isLocationAgnostic) ? 2 : 1,
          ),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                if (isCompleted)
                  Padding(
                    padding: EdgeInsets.only(right: 6),
                    child: Icon(Icons.check_circle, color: AppColors.success, size: 16),
                  ),
                Expanded(
                  child: Text(
                    description,
                    style: TextStyle(
                      color: isCompleted
                          ? AppColors.success
                          : isGrayedOut
                              ? AppColors.textSecondary
                              : AppColors.textPrimary,
                      fontSize: 14,
                      fontWeight: FontWeight.w500,
                      decoration: isCompleted ? TextDecoration.lineThrough : null,
                    ),
                  ),
                ),
              ],
            ),

            // Scene-setting detail description (when available and task is active)
            if (detailDescription.isNotEmpty && isAvailable && !isCompleted && type != 'info_share')
              Padding(
                padding: EdgeInsets.only(top: 6),
                child: Text(
                  detailDescription,
                  style: TextStyle(
                    color: AppColors.textSecondary,
                    fontSize: 12,
                    fontStyle: FontStyle.italic,
                    height: 1.4,
                  ),
                ),
              ),

            if (taskLocation != null && taskLocation.isNotEmpty)
              Padding(
                padding: EdgeInsets.only(top: 4),
                child: Row(
                  children: [
                    Icon(Icons.location_on, color: isGrayedOut ? AppColors.textSecondary.withAlpha(128) : AppColors.accentPrimary, size: 13),
                    SizedBox(width: 4),
                    Text(
                      taskLocation,
                      style: TextStyle(
                        color: isGrayedOut ? AppColors.textSecondary.withAlpha(128) : AppColors.textSecondary,
                        fontSize: 12,
                      ),
                    ),
                  ],
                ),
              ),
            
            if (!isAvailable && !isCompleted)
              _buildPrerequisites(task),
            
            // Type-specific action content (buttons -- only when useful)
            _buildTaskTypeContent(task, isAvailable: isAvailable, isAtCurrentLocation: isAtCurrentLocation, isGrayedOut: isGrayedOut),
          ],
        ),
    );
  }
  
  /// Show prerequisites for locked tasks
  Widget _buildPrerequisites(Map<String, dynamic> task) {
    final prereqs = (task['prerequisites'] as List<dynamic>?) ?? [];
    if (prereqs.isEmpty) return SizedBox.shrink();
    
    return Padding(
      padding: EdgeInsets.only(top: AppDimensions.spaceXS),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: prereqs.map<Widget>((prereq) {
          final map = prereq is Map<String, dynamic> ? prereq : <String, dynamic>{};
          final prereqId = (map['id'] as String?) ?? '';
          final prereqDesc = map['description'] as String?;
          final prereqType = (map['type'] as String?) ?? 'task';
          
          // Check if this prereq is already met
          bool isMet;
          switch (prereqType) {
            case 'outcome':
              isMet = _achievedOutcomes.contains(prereqId);
              break;
            case 'item':
              isMet = _myInventory.any((i) => i.id == prereqId);
              break;
            default: // 'task'
              isMet = _completedTaskIds.contains(prereqId);
          }
          
          // Build display text
          String label;
          if (prereqDesc != null && prereqDesc.isNotEmpty) {
            label = prereqDesc;
          } else {
            label = prereqId.replaceAll('_', ' ');
          }
          
          // Pick icon based on type
          IconData icon;
          switch (prereqType) {
            case 'item':
              icon = Icons.inventory_2;
              break;
            case 'outcome':
              icon = Icons.chat_bubble_outline;
              break;
            default:
              icon = Icons.task_alt;
          }
          
          return Padding(
            padding: EdgeInsets.only(bottom: 2),
            child: Row(
              children: [
                Icon(
                  isMet ? Icons.check_circle : icon,
                  color: isMet ? AppColors.success : AppColors.textTertiary,
                  size: 12,
                ),
                SizedBox(width: 6),
                Expanded(
                  child: Text(
                    isMet ? label : 'Requires: $label',
                    style: TextStyle(
                      color: isMet ? AppColors.success : AppColors.textTertiary,
                      fontSize: 11,
                    ),
                  ),
                ),
              ],
            ),
          );
        }).toList(),
      ),
    );
  }
  
  /// Build type-specific content for a task card
  Widget _buildTaskTypeContent(Map<String, dynamic> task, {
    required bool isAvailable,
    required bool isAtCurrentLocation,
    required bool isGrayedOut,
  }) {
    final String type = task['type'] ?? 'minigame';
    final bool isCompleted = (task['status'] ?? 'locked') == 'completed';
    final bool isLocationAgnostic = type == 'info_share';
    final bool canAct = isAvailable && (isAtCurrentLocation || isLocationAgnostic) && !isCompleted;
    
    switch (type) {
      case 'search':
        return _buildSearchTaskContent(task, canAct: canAct);
      case 'npc_llm':
        return _buildNpcTaskContent(task, canAct: canAct);
      case 'minigame':
        return _buildMinigameTaskContent(task, canAct: canAct);
      case 'info_share':
        return _buildInfoShareTaskContent(task, canAct: canAct);
      case 'handoff':
        return _buildHandoffTaskContent(task, canAct: canAct);
      default:
        return SizedBox.shrink();
    }
  }
  
  /// SEARCH task: no extra content -- description says it all, auto-completes on pickup
  Widget _buildSearchTaskContent(Map<String, dynamic> task, {required bool canAct}) {
    return SizedBox.shrink();
  }
  
  /// NPC_LLM task: talk button or travel hint
  Widget _buildNpcTaskContent(Map<String, dynamic> task, {required bool canAct}) {
    final String status = task['status'] ?? 'locked';
    final bool isCompleted = status == 'completed';
    if (isCompleted) return SizedBox.shrink();

    final npcName = task['npc_name'] as String? ?? 'NPC';
    final taskLocation = task['location'] as String?;
    final bool isAvailable = status == 'available';
    final bool needsTravel = isAvailable && !canAct && taskLocation != null;

    if (!canAct && !needsTravel) return SizedBox.shrink();
    
    return Padding(
      padding: EdgeInsets.only(top: AppDimensions.spaceSM),
      child: SizedBox(
        width: double.infinity,
        child: needsTravel
            ? OutlinedButton.icon(
                onPressed: () {
                  setState(() {
                    _currentLocation = _locationName(taskLocation!);
                  });
                  widget.wsService.moveLocation(taskLocation);
                  _showSnackBar('Traveled to ${_locationName(taskLocation!)}', color: AppColors.success);
                },
                icon: Icon(Icons.directions_walk, size: 16, color: AppColors.accentPrimary),
                label: Text(
                  'Travel to ${_locationName(taskLocation!)}',
                  style: TextStyle(
                    color: AppColors.accentPrimary,
                    fontSize: 14,
                    fontWeight: FontWeight.bold,
                  ),
                ),
                style: OutlinedButton.styleFrom(
                  side: BorderSide(color: AppColors.accentPrimary),
                  padding: const EdgeInsets.symmetric(vertical: 12),
                ),
              )
            : ElevatedButton.icon(
                onPressed: () => _openNpcConversationForTask(task),
                icon: Icon(Icons.chat_bubble_outline, size: 16),
                label: Text(
                  'Talk to $npcName',
                  style: TextStyle(
                    color: AppColors.textPrimary,
                    fontSize: 14,
                    fontWeight: FontWeight.bold,
                  ),
                ),
                style: ElevatedButton.styleFrom(
                  backgroundColor: AppColors.accentPrimary,
                  padding: EdgeInsets.symmetric(vertical: 12),
                ),
              ),
      ),
    );
  }
  
  /// MINIGAME task: launches the real minigame widget.
  Widget _buildMinigameTaskContent(Map<String, dynamic> task, {required bool canAct}) {
    final String status = task['status'] ?? 'locked';
    final bool isCompleted = status == 'completed';
    if (isCompleted) return const SizedBox.shrink();

    final taskId = task['id'] ?? '';
    final minigameId = task['minigame_id'] as String? ?? '';
    final taskLocation = task['location'] as String?;
    final bool isAvailable = status == 'available';
    final bool needsTravel = isAvailable && !canAct && taskLocation != null;

    if (!canAct && !needsTravel) return const SizedBox.shrink();

    // Resolve player difficulty for this game session
    final myPlayer = _allPlayers.firstWhere(
      (p) => p['id'] == _myPlayerId,
      orElse: () => {},
    );
    final difficultyStr = (myPlayer['difficulty'] as String?) ?? 'medium';
    final difficulty = MinigameDifficulty.values.firstWhere(
      (d) => d.name == difficultyStr,
      orElse: () => MinigameDifficulty.medium,
    );

    return Padding(
      padding: EdgeInsets.only(top: AppDimensions.spaceSM),
      child: SizedBox(
        width: double.infinity,
        child: needsTravel
            ? OutlinedButton.icon(
                onPressed: () {
                  setState(() {
                    _currentLocation = _locationName(taskLocation!);
                  });
                  widget.wsService.moveLocation(taskLocation);
                  _showSnackBar('Traveled to ${_locationName(taskLocation!)}', color: AppColors.success);
                },
                icon: Icon(Icons.directions_walk, size: 16, color: AppColors.accentPrimary),
                label: Text(
                  'Travel to ${_locationName(taskLocation!)}',
                  style: TextStyle(
                    color: AppColors.accentPrimary,
                    fontSize: 14,
                    fontWeight: FontWeight.bold,
                  ),
                ),
                style: OutlinedButton.styleFrom(
                  side: BorderSide(color: AppColors.accentPrimary),
                  padding: const EdgeInsets.symmetric(vertical: 12),
                ),
              )
            : ElevatedButton.icon(
                onPressed: () => _launchMinigame(minigameId, taskId, difficulty),
                icon: const Icon(Icons.gamepad, size: 16),
                label: Text(
                  MinigameRegistry.isImplemented(minigameId)
                      ? 'Start Minigame'
                      : 'Complete Task',
                  style: const TextStyle(
                    color: AppColors.textPrimary,
                    fontSize: 14,
                    fontWeight: FontWeight.bold,
                  ),
                ),
                style: ElevatedButton.styleFrom(
                  backgroundColor: AppColors.accentPrimary,
                  padding: const EdgeInsets.symmetric(vertical: 12),
                ),
              ),
      ),
    );
  }

  void _launchMinigame(String minigameId, String taskId, MinigameDifficulty difficulty) {
    if (!MinigameRegistry.isImplemented(minigameId)) {
      // Fallback for unimplemented minigames: complete directly
      _manualCompleteTask(taskId);
      return;
    }

    Navigator.push(
      context,
      MaterialPageRoute(
        builder: (context) => MinigameScreen(
          title: 'Minigame',
          child: MinigameRegistry.build(
            minigameId,
            difficulty,
            onSuccess: () {
              // Complete the task, then pop back to game screen
              _manualCompleteTask(taskId);
              Navigator.pop(context);
            },
          ),
        ),
      ),
    );
  }
  
  /// INFO_SHARE task: show intel details + confirm shared button
  Widget _buildInfoShareTaskContent(Map<String, dynamic> task, {required bool canAct}) {
    if (!canAct) return SizedBox.shrink();
    
    final taskId = task['id'] ?? '';
    final detailDescription = task['detail_description'] as String? ?? '';
    
    return Padding(
      padding: EdgeInsets.only(top: AppDimensions.spaceSM),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          // Show intel details so the player knows what to share
          if (detailDescription.isNotEmpty) ...[
            Container(
              width: double.infinity,
              padding: EdgeInsets.all(AppDimensions.spaceSM),
              decoration: BoxDecoration(
                color: AppColors.accentPrimary.withAlpha(20),
                borderRadius: BorderRadius.circular(AppDimensions.radiusSM),
                border: Border.all(
                  color: AppColors.accentPrimary.withAlpha(60),
                ),
              ),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Icon(Icons.info_outline, size: 16, color: AppColors.accentPrimary),
                  SizedBox(width: 8),
                  Expanded(
                    child: Text(
                      detailDescription,
                      style: TextStyle(
                        color: AppColors.textSecondary,
                        fontSize: 12,
                        fontStyle: FontStyle.italic,
                        height: 1.4,
                      ),
                    ),
                  ),
                ],
              ),
            ),
            SizedBox(height: AppDimensions.spaceSM),
          ],
          SizedBox(
            width: double.infinity,
            child: ElevatedButton.icon(
              onPressed: () => _manualCompleteTask(taskId),
              icon: Icon(Icons.check, size: 16),
              label: Text(
                'Confirm Shared',
                style: TextStyle(
                  color: AppColors.textPrimary,
                  fontSize: 14,
                  fontWeight: FontWeight.bold,
                ),
              ),
              style: ElevatedButton.styleFrom(
                backgroundColor: AppColors.success,
                padding: EdgeInsets.symmetric(vertical: 12),
              ),
            ),
          ),
        ],
      ),
    );
  }
  
  /// HANDOFF task: no extra content -- description says it all, auto-completes on transfer
  Widget _buildHandoffTaskContent(Map<String, dynamic> task, {required bool canAct}) {
    return SizedBox.shrink();
  }
  
  
  void _triggerEscape() {
    widget.wsService.send({'type': 'escape'});
  }

  // Search current room
  void _searchRoom() {
    widget.wsService.searchRoom();
    _showSnackBar('Searching $_currentLocation...', color: AppColors.info);
  }
  
  // Show search results modal
  void _showSearchResults(List<Item> items) {
    showModalBottomSheet(
      context: context,
      backgroundColor: Colors.transparent,
      isScrollControlled: true,
      builder: (context) => Container(
        height: MediaQuery.of(context).size.height * 0.75,
        decoration: BoxDecoration(
          color: AppColors.bgSecondary,
          borderRadius: BorderRadius.vertical(top: Radius.circular(AppDimensions.radiusLG)),
          border: Border.all(color: AppColors.borderSubtle),
        ),
        child: Column(
          children: [
            // Header
            Container(
              padding: EdgeInsets.all(AppDimensions.containerPadding),
              decoration: BoxDecoration(
                border: Border(bottom: BorderSide(color: AppColors.borderSubtle)),
              ),
              child: Row(
                children: [
                  Icon(Icons.search, color: AppColors.accentPrimary),
                  SizedBox(width: 8),
                  Expanded(
                    child: Text(
                      'Search Results: $_currentLocation',
                      style: TextStyle(
                        color: AppColors.textPrimary,
                        fontSize: 18,
                        fontWeight: FontWeight.bold,
                      ),
                    ),
                  ),
                  IconButton(
                    icon: Icon(Icons.close, color: AppColors.textSecondary),
                    onPressed: () => Navigator.pop(context),
                  ),
                ],
              ),
            ),
            // Items list
            Expanded(
              child: items.isEmpty
                  ? Center(
                      child: Text(
                        'No items found',
                        style: TextStyle(
                          color: AppColors.textSecondary,
                          fontSize: 16,
                        ),
                      ),
                    )
                  : ListView.builder(
                      padding: EdgeInsets.all(AppDimensions.containerPadding),
                      itemCount: items.length,
                      itemBuilder: (context, index) {
                        final item = items[index];
                        return Container(
                          margin: EdgeInsets.only(bottom: AppDimensions.spaceMD),
                          padding: EdgeInsets.all(AppDimensions.containerPadding),
                          decoration: BoxDecoration(
                            color: AppColors.bgPrimary,
                            borderRadius: BorderRadius.circular(AppDimensions.radiusMD),
                            border: Border.all(color: AppColors.borderSubtle),
                          ),
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              // Image and details row
                              Row(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  // Item image (80x80)
                                  Container(
                                    width: 80,
                                    height: 80,
                                    decoration: BoxDecoration(
                                      color: AppColors.bgSecondary,
                                      borderRadius: BorderRadius.circular(8),
                                      border: Border.all(color: AppColors.accentSecondary),
                                    ),
                                    child: ClipRRect(
                                      borderRadius: BorderRadius.circular(7),
                                      child: Image.network(
                                        '${AppConfig.backendUrl}/api/images/${widget.experienceId}/item/${item.id}',
                                        fit: BoxFit.cover,
                                        errorBuilder: (context, error, stackTrace) {
                                          // Fallback icon if image not available
                                          return Center(
                                            child: Icon(
                                              Icons.inventory_2,
                                              color: AppColors.accentSecondary,
                                              size: 40,
                                            ),
                                          );
                                        },
                                      ),
                                    ),
                                  ),
                                  SizedBox(width: 12),
                                  // Item details
                                  Expanded(
                                    child: Column(
                                      crossAxisAlignment: CrossAxisAlignment.start,
                                      children: [
                                        Text(
                                          item.name,
                                          style: TextStyle(
                                            color: AppColors.textPrimary,
                                            fontSize: 16,
                                            fontWeight: FontWeight.bold,
                                          ),
                                        ),
                                        SizedBox(height: 4),
                                        Text(
                                          item.description,
                                          style: TextStyle(
                                            color: AppColors.textSecondary,
                                            fontSize: 13,
                                          ),
                                          maxLines: 2,
                                          overflow: TextOverflow.ellipsis,
                                        ),
                                        if (item.requiredFor != null) ...[
                                          SizedBox(height: 4),
                                          Text(
                                            'Required for: ${item.requiredFor}',
                                            style: TextStyle(
                                              color: AppColors.accentPrimary,
                                              fontSize: 11,
                                              fontStyle: FontStyle.italic,
                                            ),
                                          ),
                                        ],
                                      ],
                                    ),
                                  ),
                                ],
                              ),
                              // Pick Up button below the row
                              SizedBox(height: 12),
                              SizedBox(
                                width: double.infinity,
                                child: ElevatedButton(
                                  onPressed: () {
                                    Navigator.pop(context);
                                    widget.wsService.pickupItem(item.id);
                                    _showSnackBar('Picked up: ${item.name}', color: AppColors.success);
                                  },
                                  style: ElevatedButton.styleFrom(
                                    backgroundColor: AppColors.accentPrimary,
                                    padding: EdgeInsets.symmetric(vertical: 10),
                                  ),
                                  child: Text('Pick Up'),
                                ),
                              ),
                            ],
                          ),
                        );
                      },
                    ),
                  ),
                ],
              ),
            ),
    );
  }
  
  // Show inventory screen
  void _showInventory() {
    if (_myInventory.isEmpty) {
      _showSnackBar('Your bag is empty', color: AppColors.info);
      return;
    }
    
    showModalBottomSheet(
      context: context,
      backgroundColor: Colors.transparent,
      isScrollControlled: true,
      builder: (context) => Container(
        height: MediaQuery.of(context).size.height * 0.7,
        decoration: BoxDecoration(
          color: AppColors.bgSecondary,
          borderRadius: BorderRadius.vertical(top: Radius.circular(AppDimensions.radiusLG)),
          border: Border.all(color: AppColors.borderSubtle),
        ),
        child: Column(
          children: [
            // Header
            Container(
              padding: EdgeInsets.all(AppDimensions.containerPadding),
              decoration: BoxDecoration(
                border: Border(bottom: BorderSide(color: AppColors.borderSubtle)),
              ),
              child: Row(
                children: [
                  Icon(Icons.shopping_bag, color: AppColors.accentPrimary),
                  SizedBox(width: 8),
                  Expanded(
                    child: Text(
                      'Your Inventory',
                      style: TextStyle(
                        color: AppColors.textPrimary,
                        fontSize: 18,
                        fontWeight: FontWeight.bold,
                      ),
                    ),
                  ),
                  IconButton(
                    icon: Icon(Icons.close, color: AppColors.textSecondary),
                    onPressed: () => Navigator.pop(context),
                  ),
                ],
              ),
            ),
            // Items list
            Expanded(
              child: ListView.builder(
                padding: EdgeInsets.all(AppDimensions.containerPadding),
                itemCount: _myInventory.length,
                itemBuilder: (context, index) {
                  final item = _myInventory[index];
                  return Container(
                    margin: EdgeInsets.only(bottom: AppDimensions.spaceMD),
                    padding: EdgeInsets.all(AppDimensions.containerPadding),
                    decoration: BoxDecoration(
                      color: AppColors.bgPrimary,
                      borderRadius: BorderRadius.circular(AppDimensions.radiusMD),
                      border: Border.all(color: AppColors.accentSecondary),
                    ),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        // Image and details row
                        Row(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            // Item image (80x80)
                            Container(
                              width: 80,
                              height: 80,
                              decoration: BoxDecoration(
                                color: AppColors.bgSecondary,
                                borderRadius: BorderRadius.circular(8),
                                border: Border.all(color: AppColors.accentSecondary),
                              ),
                              child: ClipRRect(
                                borderRadius: BorderRadius.circular(7),
                                child: Image.network(
                                  '${AppConfig.backendUrl}/api/images/${widget.experienceId}/item/${item.id}',
                                  fit: BoxFit.cover,
                                  errorBuilder: (context, error, stackTrace) {
                                    // Fallback icon if image not available
                                    return Center(
                                      child: Icon(
                                        Icons.inventory_2,
                                        color: AppColors.accentSecondary,
                                        size: 40,
                                      ),
                                    );
                                  },
                                ),
                              ),
                            ),
                            SizedBox(width: 12),
                            // Item details
                            Expanded(
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Text(
                                    item.name,
                                    style: TextStyle(
                                      color: AppColors.textPrimary,
                                      fontSize: 16,
                                      fontWeight: FontWeight.bold,
                                    ),
                                  ),
                                  SizedBox(height: 4),
                                  Text(
                                    item.description,
                                    style: TextStyle(
                                      color: AppColors.textSecondary,
                                      fontSize: 13,
                                    ),
                                    maxLines: 2,
                                    overflow: TextOverflow.ellipsis,
                                  ),
                                  if (item.requiredFor != null) ...[
                                    SizedBox(height: 4),
                                    Text(
                                      'Required for: ${item.requiredFor}',
                                      style: TextStyle(
                                        color: AppColors.accentPrimary,
                                        fontSize: 11,
                                        fontStyle: FontStyle.italic,
                                      ),
                                    ),
                                  ],
                                ],
                              ),
                            ),
                          ],
                        ),
                        // Action buttons below the item
                        SizedBox(height: 12),
                        Row(
                          children: [
                            Expanded(
                              child: OutlinedButton.icon(
                                onPressed: () => _showTransferDialog(item),
                                icon: Icon(Icons.send, size: 16),
                                label: Text('Transfer'),
                                style: OutlinedButton.styleFrom(
                                  foregroundColor: AppColors.accentPrimary,
                                  side: BorderSide(color: AppColors.accentPrimary),
                                  padding: EdgeInsets.symmetric(vertical: 8),
                                ),
                              ),
                            ),
                            SizedBox(width: 8),
                            Expanded(
                              child: OutlinedButton.icon(
                                onPressed: () => _useItem(item),
                                icon: Icon(Icons.touch_app, size: 16),
                                label: Text('Use'),
                                style: OutlinedButton.styleFrom(
                                  foregroundColor: AppColors.accentSecondary,
                                  side: BorderSide(color: AppColors.accentSecondary),
                                  padding: EdgeInsets.symmetric(vertical: 8),
                                ),
                              ),
                            ),
                            SizedBox(width: 8),
                            Expanded(
                              child: OutlinedButton.icon(
                                onPressed: () => _dropItem(item),
                                icon: Icon(Icons.delete_outline, size: 16),
                                label: Text('Drop'),
                                style: OutlinedButton.styleFrom(
                                  foregroundColor: AppColors.textSecondary,
                                  side: BorderSide(color: AppColors.borderSubtle),
                                  padding: EdgeInsets.symmetric(vertical: 8),
                                ),
                              ),
                            ),
                          ],
                        ),
                      ],
                    ),
                  );
                },
              ),
            ),
          ],
        ),
      ),
    );
  }
  
  // Show transfer dialog
  void _showTransferDialog(Item item) {
    // Get players in same location
    final here = _currentLocationId.toLowerCase();
    final playersHere = _allPlayers.where((p) {
      final ploc = (p['location'] as String? ?? '').toLowerCase();
      return p['id'] != _myPlayerId && ploc == here;
    }).toList();
    
    if (playersHere.isEmpty) {
      _showSnackBar('No other players in this location', color: AppColors.warning);
      return;
    }
    
    showDialog(
      context: context,
      builder: (context) => AlertDialog(
        backgroundColor: AppColors.bgSecondary,
        title: Text(
          'Transfer ${item.name}',
          style: TextStyle(color: AppColors.textPrimary),
        ),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              'Select a player in $_currentLocation:',
              style: TextStyle(color: AppColors.textSecondary),
            ),
            SizedBox(height: 16),
            ...playersHere.map((player) {
              return Container(
                margin: EdgeInsets.only(bottom: 8),
                child: HeistPrimaryButton(
                  text: player['name'],
                  onPressed: () {
                    widget.wsService.handoffItem(item.id, player['id']);
                    Navigator.pop(context); // Close transfer dialog
                    Navigator.pop(context); // Close inventory
                    _showSnackBar('Transferring ${item.name} to ${player['name']}...');
                  },
                  icon: Icons.person,
                ),
              );
            }).toList(),
          ],
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context),
            child: Text('Cancel', style: TextStyle(color: AppColors.textSecondary)),
          ),
        ],
      ),
    );
  }
  
  // Use an item
  void _useItem(Item item) {
    widget.wsService.useItem(item.id);
    Navigator.pop(context); // Close inventory
    // Backend will send info message with result
  }
  
  // Drop an item
  void _dropItem(Item item) {
    widget.wsService.dropItem(item.id);
    setState(() {
      _myInventory.removeWhere((i) => i.id == item.id);
    });
    Navigator.pop(context); // Close inventory
    _showSnackBar('Dropped ${item.name} in $_currentLocation', color: AppColors.info);
  }
}
