"""
Stage 3: Graph Validator & Fixer

Validates JSON scenario graph and applies deterministic fixes for common issues.
This ensures the graph is structurally valid before rendering to markdown.
"""

import re
import sys
from pathlib import Path
from collections import deque
from typing import List, Dict, Set, Tuple
from dataclasses import dataclass, field

sys.path.insert(0, str(Path(__file__).parent))
from procedural_generator import ScenarioGraph, Task, Location, Item, NPC, Prerequisite


@dataclass
class ValidationResult:
    """Result of graph validation"""
    is_valid: bool
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    fixes_applied: List[str] = field(default_factory=list)


class GraphValidator:
    """Validates and fixes scenario graphs"""
    
    def __init__(self, graph: ScenarioGraph):
        self.graph = graph
        self.errors: List[str] = []
        self.warnings: List[str] = []
        self.fixes: List[str] = []
    
    def validate_and_fix(self, max_iterations: int = 5) -> ValidationResult:
        """
        Validate graph and apply fixes iteratively
        
        Args:
            max_iterations: Maximum fix iterations
        
        Returns:
            ValidationResult
        """
        for iteration in range(max_iterations):
            self.errors = []
            self.warnings = []

            print(f"🔍 Validation iteration {iteration + 1}/{max_iterations}")

            # Structural checks run in a tight inner loop until the graph is stable.
            # Each pass can introduce new issues (e.g. orphan-wiring adds a prereq
            # that creates a new cycle), so we repeat until no new fixes are applied.
            max_structural_passes = min(len(self.graph.tasks) + 1, 30)
            for _inner in range(max_structural_passes):
                fixes_before = len(self.fixes)
                self._validate_no_cycles()
                self._validate_no_orphans()
                self._validate_no_dead_ends()
                if len(self.fixes) == fixes_before:
                    break  # Stable — no new structural fixes this pass
            else:
                print(
                    f"   ⚠️  Structural fix loop hit cap ({max_structural_passes} passes, "
                    f"{len(self.fixes)} total fixes) — possible oscillation"
                )

            self._validate_location_count()
            self._validate_task_count()
            self._validate_references()
            self._validate_npc_task_matching()
            self._validate_npc_llm_has_npc()
            self._validate_search_item_locations()
            self._validate_hidden_items()
            self._validate_handoff_items()
            self._validate_starting_tasks()
            self._validate_task_balance()
            self._validate_objective_gating()

            if not self.errors:
                print(f"✅ Validation passed on iteration {iteration + 1}!")
                return ValidationResult(
                    is_valid=True,
                    warnings=self.warnings,
                    fixes_applied=self.fixes
                )

            print(f"   Found {len(self.errors)} errors, attempting fixes...")
            fixes_made = self._apply_fixes()

            if not fixes_made:
                print(f"❌ Could not fix remaining errors")
                break
            # Always run another full validation pass after fixes —
            # fixing one error (e.g. removing a location) can introduce new ones
            # (tasks that referenced that location become invalid).

        return ValidationResult(
            is_valid=False,
            errors=self.errors,
            warnings=self.warnings,
            fixes_applied=self.fixes
        )
    
    @property
    def _player_count(self) -> int:
        """Derive player count from unique roles in tasks (supports both field names)"""
        roles = set()
        for t in self.graph.tasks:
            role = getattr(t, "assigned_role", None) or getattr(t, "role", None)
            if role:
                roles.add(role)
        return len(roles)

    # ------------------------------------------------------------------
    # Structural graph checks (auto-fix inline, never emit to self.errors)
    # ------------------------------------------------------------------

    def _validate_no_cycles(self):
        """Detect cycles in task-prerequisite graph via DFS and break back-edges."""
        task_map = {t.id: t for t in self.graph.tasks}

        def _build_prereq_map() -> Dict[str, List[str]]:
            return {
                t.id: [p.id for p in t.prerequisites if p.type == "task" and p.id in task_map]
                for t in self.graph.tasks
            }

        # Repeat until no cycles remain (each pass fixes at most one back-edge)
        for _ in range(len(task_map) + 1):
            prereqs_of = _build_prereq_map()
            color: Dict[str, int] = {tid: 0 for tid in task_map}  # 0=white,1=gray,2=black
            back_edge: Tuple[str, str] | None = None

            def _dfs(tid: str) -> bool:
                nonlocal back_edge
                color[tid] = 1
                for dep_id in prereqs_of.get(tid, []):
                    if color.get(dep_id, 0) == 1:
                        back_edge = (tid, dep_id)
                        return True
                    if color.get(dep_id, 0) == 0:
                        if _dfs(dep_id):
                            return True
                color[tid] = 2
                return False

            found = False
            for tid in list(task_map.keys()):
                if color[tid] == 0:
                    if _dfs(tid):
                        found = True
                        break

            if not found:
                break  # No cycles

            if back_edge:
                owner_id, prereq_id = back_edge
                task = task_map[owner_id]
                task.prerequisites = [p for p in task.prerequisites if not (p.type == "task" and p.id == prereq_id)]
                msg = f"[fix] Broke cycle: removed prerequisite {prereq_id} from task {owner_id}"
                print(f"   {msg}")
                self.fixes.append(msg)

    def _would_create_cycle(self, from_id: str, to_id: str) -> bool:
        """Return True if adding 'from_id' as a prerequisite of 'to_id' would create a cycle.

        If from_id can already reach to_id via the prerequisite graph, adding
        to_id -> from_id closes a cycle: from_id -> ... -> to_id -> from_id.
        """
        prereqs_of: Dict[str, List[str]] = {
            t.id: [p.id for p in t.prerequisites if p.type == "task"]
            for t in self.graph.tasks
        }
        visited: Set[str] = set()
        queue: deque = deque([from_id])
        while queue:
            cur = queue.popleft()
            if cur == to_id:
                return True
            for prereq in prereqs_of.get(cur, []):
                if prereq not in visited:
                    visited.add(prereq)
                    queue.append(prereq)
        return False

    def _validate_no_orphans(self):
        """Detect tasks unreachable from any starting task and wire them into the chain."""
        task_map = {t.id: t for t in self.graph.tasks}
        if not task_map:
            return

        # Build forward reachability map via BFS
        dependents_of: Dict[str, Set[str]] = {tid: set() for tid in task_map}
        for t in self.graph.tasks:
            for p in t.prerequisites:
                if p.type == "task" and p.id in dependents_of:
                    dependents_of[p.id].add(t.id)

        start_ids = {
            t.id for t in self.graph.tasks
            if not any(p.type == "task" for p in t.prerequisites)
        }

        reachable: Set[str] = set()
        queue: deque = deque(start_ids)
        reachable.update(start_ids)
        while queue:
            tid = queue.popleft()
            for dep_id in dependents_of.get(tid, set()):
                if dep_id not in reachable:
                    reachable.add(dep_id)
                    queue.append(dep_id)

        orphans = [t for t in self.graph.tasks if t.id not in reachable]
        if not orphans:
            return

        for task in orphans:
            role = task.assigned_role
            role_tasks = sorted(
                [t for t in self.graph.tasks if t.assigned_role == role],
                key=lambda t: t.id,
            )
            task_idx = next((i for i, t in enumerate(role_tasks) if t.id == task.id), None)

            if task_idx is not None and task_idx > 0:
                # Walk backwards through same-role tasks to find one that won't create a cycle
                wired = False
                for candidate_idx in range(task_idx - 1, -1, -1):
                    prev_task = role_tasks[candidate_idx]
                    existing = {p.id for p in task.prerequisites if p.type == "task"}
                    if prev_task.id in existing:
                        wired = True  # Already wired to this one
                        break
                    if self._would_create_cycle(prev_task.id, task.id):
                        msg = f"[fix] Orphan {task.id}: skipped wiring to {prev_task.id} (would create cycle)"
                        print(f"   {msg}")
                        continue
                    task.prerequisites.append(Prerequisite(type="task", id=prev_task.id, description=None))
                    msg = f"[fix] Wired orphan {task.id}: added prerequisite Task {prev_task.id}"
                    print(f"   {msg}")
                    self.fixes.append(msg)
                    wired = True
                    break
                if not wired:
                    # All same-role candidates would create cycles — make it a starting task
                    task.prerequisites = [p for p in task.prerequisites if p.type != "task"]
                    msg = f"[fix] Fixed orphan {task.id}: cleared task prerequisites (now a starting task — all wiring candidates caused cycles)"
                    print(f"   {msg}")
                    self.fixes.append(msg)
            else:
                # First task in role — make it a starting task
                task.prerequisites = [p for p in task.prerequisites if p.type != "task"]
                msg = f"[fix] Fixed orphan {task.id}: cleared task prerequisites (now a starting task)"
                print(f"   {msg}")
                self.fixes.append(msg)

    def _validate_no_dead_ends(self):
        """Detect mid-sequence dead-end tasks and wire them into the next task in their role chain.

        The LAST task per role is a natural terminal node (game ends via the Escape mechanism
        once all roles finish). Never force-wire role-final tasks — that creates cross-role
        cycles that oscillate with the cycle fixer.
        """
        task_map = {t.id: t for t in self.graph.tasks}
        if not task_map:
            return

        # Identify the last task per role — these are intentional terminal nodes
        role_last: Set[str] = set()
        tasks_by_role: Dict[str, List] = {}
        for t in self.graph.tasks:
            tasks_by_role.setdefault(t.assigned_role, []).append(t)
        for role_task_list in tasks_by_role.values():
            last = sorted(role_task_list, key=lambda t: t.id)[-1]
            role_last.add(last.id)

        # Build reverse dependency map
        is_prereq_for: Dict[str, Set[str]] = {tid: set() for tid in task_map}
        for t in self.graph.tasks:
            for p in t.prerequisites:
                if p.type == "task" and p.id in is_prereq_for:
                    is_prereq_for[p.id].add(t.id)

        # Only flag mid-sequence dead-ends — skip role-final tasks
        dead_ends = [
            t for t in self.graph.tasks
            if not is_prereq_for[t.id] and t.id not in role_last
        ]
        if not dead_ends:
            return

        for task in dead_ends:
            role = task.assigned_role
            role_tasks = sorted(
                [t for t in self.graph.tasks if t.assigned_role == role],
                key=lambda t: t.id,
            )
            task_idx = next((i for i, t in enumerate(role_tasks) if t.id == task.id), None)

            if task_idx is not None and task_idx < len(role_tasks) - 1:
                # Wire into the next task in the same role's sequence (cycle-safe)
                next_task = role_tasks[task_idx + 1]
                existing = {p.id for p in next_task.prerequisites if p.type == "task"}
                if task.id not in existing:
                    if self._would_create_cycle(task.id, next_task.id):
                        msg = f"[fix] Dead-end {task.id}: skipped wiring to {next_task.id} (would create cycle)"
                        print(f"   {msg}")
                    else:
                        next_task.prerequisites.append(Prerequisite(type="task", id=task.id, description=None))
                        is_prereq_for[task.id].add(next_task.id)
                        msg = f"[fix] Wired dead-end {task.id} into {next_task.id} prerequisites"
                        print(f"   {msg}")
                        self.fixes.append(msg)

    def _validate_location_count(self):
        """Check location count is in valid range"""
        count = len(self.graph.locations)
        player_count = self._player_count
        
        if 2 <= player_count <= 3:
            min_loc, max_loc = 4, 6
        elif 4 <= player_count <= 5:
            min_loc, max_loc = 6, 9
        elif 6 <= player_count <= 8:
            min_loc, max_loc = 8, 12
        else:
            min_loc, max_loc = 10, 15
        
        if not (min_loc <= count <= max_loc):
            self.errors.append(f"location_count: {count} (expected {min_loc}-{max_loc})")
    
    def _validate_task_count(self):
        """Check task count is reasonable (advisory — procedural generator controls this)"""
        count = len(self.graph.tasks)
        player_count = self._player_count
        min_tasks = max(4, player_count * 2)

        if count < min_tasks:
            self.warnings.append(f"task_count_low: {count} (expected min {min_tasks})")
    
    def _npc_outcome_ids(self, npc: NPC) -> List[str]:
        """Return all outcome IDs provided by an NPC (information + actions)."""
        info_ids = [info.info_id for info in npc.information_known if info.info_id]
        action_ids = [action.action_id for action in npc.actions_available if action.action_id]
        return info_ids + action_ids

    def _validate_references(self):
        """Validate all ID references exist"""
        location_ids = {loc.id for loc in self.graph.locations}
        item_ids = {item.id for item in self.graph.items}
        npc_ids = {npc.id for npc in self.graph.npcs}
        task_ids = {task.id for task in self.graph.tasks}
        # Only outcomes that are actually targeted by an npc_llm task are reachable.
        # An outcome in an NPC's information_known that no task targets can never be unlocked.
        outcome_ids = {
            oid
            for task in self.graph.tasks
            if task.type == "npc_llm"
            for oid in task.target_outcomes
        }

        # Check task locations
        for task in self.graph.tasks:
            if task.location not in location_ids and task.location != 'any':
                self.errors.append(f"task_{task.id}_invalid_location: {task.location}")

        # Check task NPC references
        for task in self.graph.tasks:
            if task.npc_id and task.npc_id not in npc_ids:
                self.errors.append(f"task_{task.id}_invalid_npc: {task.npc_id}")

        # Check item locations
        for item in self.graph.items:
            if item.location not in location_ids:
                self.errors.append(f"item_{item.id}_invalid_location: {item.location}")

        # Check task prerequisites (List[Prerequisite])
        for task in self.graph.tasks:
            for prereq in task.prerequisites:
                prereq_type = prereq.type
                prereq_id = prereq.id
                if prereq_type == 'task' and prereq_id not in task_ids:
                    self.errors.append(f"task_{task.id}_invalid_prereq_task: {prereq_id}")
                elif prereq_type == 'item' and prereq_id not in item_ids:
                    self.errors.append(f"task_{task.id}_invalid_prereq_item: {prereq_id}")
                elif prereq_type == 'outcome' and prereq_id not in outcome_ids:
                    self.errors.append(f"task_{task.id}_invalid_prereq_outcome: {prereq_id}")

        # Check item unlock prerequisites (List[Prerequisite])
        for item in self.graph.items:
            for prereq in item.unlock_prerequisites:
                if prereq.type == 'task' and prereq.id not in task_ids:
                    self.errors.append(f"item_{item.id}_invalid_unlock_task: {prereq.id}")
    
    def _validate_npc_task_matching(self):
        """Validate NPC tasks' target outcomes match NPC definitions"""
        # Map outcome_id → npc_id for quick lookup
        outcome_to_npc: Dict[str, str] = {}
        for npc in self.graph.npcs:
            for oid in self._npc_outcome_ids(npc):
                outcome_to_npc[oid] = npc.id

        for task in self.graph.tasks:
            if task.type == 'npc_llm':
                for outcome in task.target_outcomes:
                    if outcome not in outcome_to_npc:
                        self.errors.append(f"task_{task.id}_target_outcome_not_found: {outcome}")
                    elif task.npc_id:
                        expected_npc = outcome_to_npc[outcome]
                        if task.npc_id != expected_npc:
                            self.errors.append(
                                f"task_{task.id}_outcome_npc_mismatch: wants {outcome} from "
                                f"{task.npc_id} but outcome belongs to {expected_npc}"
                            )
    
    def _validate_npc_llm_has_npc(self):
        """Every npc_llm task must have a valid npc_id"""
        for task in self.graph.tasks:
            if task.type == "npc_llm" and not task.npc_id:
                self.errors.append(f"task_{task.id}_npc_llm_missing_npc_id")

    def _validate_search_item_locations(self):
        """Search task items must exist at the task's location"""
        item_map = {item.id: item for item in self.graph.items}
        for task in self.graph.tasks:
            if task.type == "search":
                for item_id in task.search_items:
                    item = item_map.get(item_id)
                    if item and item.location != task.location:
                        self.errors.append(
                            f"task_{task.id}_search_item_wrong_location: "
                            f"{item_id} at {item.location}, task at {task.location}"
                        )

    def _validate_hidden_items(self):
        """Validate hidden items have unlock conditions"""
        for item in self.graph.items:
            if item.hidden and not item.unlock_prerequisites:
                self.errors.append(f"item_{item.id}_hidden_no_unlock")

    def _validate_handoff_items(self):
        """Every handoff task must have an acquirable handoff_item.

        Handoffs are location-agnostic — the player already has the item in
        inventory from a preceding search task.  We only need to verify the
        item exists and can be acquired by this role (from a preceding search
        or as an unclaimed non-hidden item).
        """
        item_ids: Set[str] = {item.id for item in self.graph.items}
        item_hidden: Dict[str, bool] = {item.id: item.hidden for item in self.graph.items}

        role_task_order: Dict[str, List[str]] = {}
        for t in self.graph.tasks:
            role_task_order.setdefault(t.assigned_role, []).append(t.id)
        _NUM_SUFFIX = re.compile(r'(\d+)$')
        def _task_sort_key(tid: str) -> int:
            m = _NUM_SUFFIX.search(tid)
            return int(m.group(1)) if m else 0
        for role_key in role_task_order:
            role_task_order[role_key].sort(key=_task_sort_key)

        task_by_id = {t.id: t for t in self.graph.tasks}

        def _items_role_can_acquire(role: str, task_id: str) -> List[str]:
            """Items the role actually has: from earlier search tasks only.
            The player must have the item in inventory to hand it off."""
            result: List[str] = []
            ordered = role_task_order.get(role, [])
            try:
                cutoff = ordered.index(task_id)
            except ValueError:
                cutoff = len(ordered)
            for earlier_id in ordered[:cutoff]:
                earlier = task_by_id.get(earlier_id)
                if earlier and earlier.type == "search":
                    for sid in (earlier.search_items or []):
                        if sid not in result and not item_hidden.get(sid, True):
                            result.append(sid)
            return result

        items_already_in_handoffs: Set[str] = set()
        for task in self.graph.tasks:
            if task.type == "handoff" and getattr(task, "handoff_item", None):
                items_already_in_handoffs.add(task.handoff_item)

        for task in self.graph.tasks:
            if task.type != "handoff":
                continue

            current_item = getattr(task, "handoff_item", None)

            if current_item:
                hidden = item_hidden.get(current_item, True)
                exists = current_item in item_ids
                acquirable = _items_role_can_acquire(task.assigned_role, task.id)
                if exists and not hidden and current_item in acquirable:
                    continue  # Valid — item exists, visible, AND role can acquire it

                if not exists:
                    msg_reason = f"item {current_item} missing"
                elif hidden:
                    msg_reason = f"item {current_item} hidden"
                else:
                    msg_reason = f"item {current_item} not acquirable by {task.assigned_role}"
                candidates = [
                    iid for iid in acquirable
                    if iid not in items_already_in_handoffs
                ]
                if candidates:
                    old_item = task.handoff_item
                    items_already_in_handoffs.discard(old_item)
                    task.handoff_item = candidates[0]
                    items_already_in_handoffs.add(task.handoff_item)
                    msg = f"[fix] Reassigned {task.id} handoff_item {old_item} → {task.handoff_item} ({msg_reason})"
                    print(f"   {msg}")
                    self.fixes.append(msg)
                else:
                    items_already_in_handoffs.discard(current_item)
                    task.type = "info_share"
                    task.handoff_item = None
                    task.handoff_to_role = None
                    task.info_description = "Share team intelligence"
                    msg = f"[fix] Converted {task.id} to info_share — no acquirable item ({msg_reason})"
                    print(f"   {msg}")
                    self.fixes.append(msg)
            else:
                acquirable = _items_role_can_acquire(task.assigned_role, task.id)
                candidates = [
                    iid for iid in acquirable
                    if iid not in items_already_in_handoffs
                ]
                if candidates:
                    task.handoff_item = candidates[0]
                    items_already_in_handoffs.add(task.handoff_item)
                    msg = f"[fix] Assigned handoff_item {task.handoff_item} to task {task.id} (was missing)"
                    print(f"   {msg}")
                    self.fixes.append(msg)
                else:
                    task.type = "info_share"
                    task.info_description = "Share team intelligence"
                    msg = f"[fix] Converted itemless handoff {task.id} to info_share (no acquirable items)"
                    print(f"   {msg}")
                    self.fixes.append(msg)

    def _validate_starting_tasks(self):
        """Validate each role has at least one starting task"""
        tasks_by_role: Dict[str, List[Task]] = {}
        for task in self.graph.tasks:
            tasks_by_role.setdefault(task.assigned_role, []).append(task)

        all_roles = {t.assigned_role for t in self.graph.tasks}
        for role in all_roles:
            role_tasks = tasks_by_role.get(role, [])
            starting_tasks = [t for t in role_tasks if not t.prerequisites]
            if not starting_tasks:
                self.errors.append(f"role_{role}_no_starting_tasks")

    def _validate_task_balance(self):
        """Validate tasks are balanced across roles"""
        tasks_by_role: Dict[str, int] = {}
        for task in self.graph.tasks:
            tasks_by_role[task.assigned_role] = tasks_by_role.get(task.assigned_role, 0) + 1

        for role, count in tasks_by_role.items():
            if count < 2:
                self.errors.append(f"role_{role}_too_few_tasks: {count}")
            elif count > 8:
                self.warnings.append(f"role_{role}_too_many_tasks: {count}")
    
    def _validate_objective_gating(self):
        """Rule 41: Objective location tasks/items must have cross-role gating.

        Skipped if objective_location_id is not set.
        """
        obj_loc = getattr(self.graph, 'objective_location_id', None)
        if not obj_loc:
            return

        task_by_id = {t.id: t for t in self.graph.tasks}
        obj_tasks = [t for t in self.graph.tasks if t.location == obj_loc]

        for task in obj_tasks:
            has_cross_role_prereq = False
            for prereq in task.prerequisites:
                if prereq.type == "task":
                    pt = task_by_id.get(prereq.id)
                    if pt and pt.assigned_role != task.assigned_role:
                        has_cross_role_prereq = True
                        break
                elif prereq.type == "outcome":
                    for t2 in self.graph.tasks:
                        if t2.assigned_role != task.assigned_role and prereq.id in (t2.target_outcomes or []):
                            has_cross_role_prereq = True
                            break
                if has_cross_role_prereq:
                    break

            if not has_cross_role_prereq and task.prerequisites:
                self.warnings.append(
                    f"Rule 41: Task {task.id} at objective location '{obj_loc}' has no cross-role prerequisite"
                )
            elif not task.prerequisites:
                self.warnings.append(
                    f"Rule 41: Task {task.id} at objective location '{obj_loc}' has ZERO prerequisites (starting task at vault)"
                )

        # Check for non-hidden items at the objective location
        for item in self.graph.items:
            if item.location == obj_loc and not item.hidden:
                self.warnings.append(
                    f"Rule 41: Item '{item.name}' ({item.id}) at objective location is NOT hidden"
                )
                # Auto-fix: make it hidden
                item.hidden = True
                if not item.unlock_prerequisites:
                    latest_tasks = sorted(
                        [t for t in self.graph.tasks if t.prerequisites],
                        key=lambda t: t.act, reverse=True,
                    )
                    if latest_tasks:
                        item.unlock_prerequisites.append(
                            Prerequisite(type="task", id=latest_tasks[0].id)
                        )
                self.fixes.append(f"Rule 41 fix: Set item '{item.name}' at objective location to hidden=True")

    def _apply_fixes(self) -> bool:
        """
        Apply deterministic fixes to errors
        
        Returns:
            True if any fixes were applied
        """
        fixes_made = False
        
        for error in self.errors[:]:  # Copy list to allow modification
            if self._try_fix(error):
                self.errors.remove(error)
                fixes_made = True
        
        return fixes_made
    
    def _try_fix(self, error: str) -> bool:
        """
        Try to fix a specific error
        
        Returns:
            True if fix was applied
        """
        # Parse error format: "error_type: details"
        if ':' not in error:
            return False
        
        error_type, details = error.split(':', 1)
        details = details.strip()
        
        # Fix: Location count out of range
        if error_type == 'location_count':
            # Parse expected range from details: "9 (expected 4-6)"
            match = re.search(r'(\d+) \(expected (\d+)-(\d+)\)', details)
            if match:
                current = int(match.group(1))
                min_loc = int(match.group(2))
                max_loc = int(match.group(3))
                
                if current > max_loc:
                    # Find which locations are actually used by tasks/items/NPCs
                    used_locations = set()
                    for task in self.graph.tasks:
                        used_locations.add(task.location)
                    for item in self.graph.items:
                        used_locations.add(item.location)
                    for npc in self.graph.npcs:
                        used_locations.add(npc.location)
                    
                    # Keep used locations + extras up to max_loc
                    used_locs = [loc for loc in self.graph.locations if loc.id in used_locations]
                    unused_locs = [loc for loc in self.graph.locations if loc.id not in used_locations]
                    
                    # Keep all used, plus some unused if we have room
                    keep_count = max_loc
                    to_keep = used_locs[:keep_count]
                    if len(to_keep) < keep_count:
                        to_keep.extend(unused_locs[:keep_count - len(to_keep)])
                    
                    removed_count = len(self.graph.locations) - len(to_keep)
                    self.graph.locations = to_keep
                    self.fixes.append(f"Kept {len(to_keep)} most important locations, removed {removed_count} unused")
                    return True
                
                elif current < min_loc:
                    # Add placeholder locations
                    for i in range(min_loc - current):
                        new_loc = Location(
                            id=f"extra_location_{i + 1}",
                            name=f"Extra Location {i + 1}",
                            description="Additional location for scenario",
                            category="interior",
                        )
                        self.graph.locations.append(new_loc)
                    self.fixes.append(f"Added {min_loc - current} locations to reach minimum")
                    return True
        
        # Fix: Hidden item without unlock
        if 'hidden_no_unlock' in error_type:
            item_id = error_type.replace('item_', '').replace('_hidden_no_unlock', '')
            item = next((i for i in self.graph.items if i.id == item_id), None)
            if item:
                item.hidden = False
                self.fixes.append(f"Set {item_id}.hidden = false (was hidden with no unlock)")
                return True
        
        # Fix: Invalid NPC reference - remove the task or clear NPC
        if 'invalid_npc' in error_type:
            parts = error_type.split('_')
            task_id = parts[1]
            invalid_npc = details
            
            task = next((t for t in self.graph.tasks if t.id == task_id), None)
            if task:
                # Remove the task entirely (it references non-existent NPC)
                self.graph.tasks.remove(task)
                self.fixes.append(f"Removed task {task_id} (referenced non-existent NPC: {invalid_npc})")
                return True
        
        # Fix: Invalid location reference
        if 'invalid_location' in error_type:
            # Try to map to closest location
            invalid_loc = details
            if self.graph.locations:
                # Use first location as fallback
                first_loc = self.graph.locations[0].id
                
                if 'task_' in error_type:
                    task_id = error_type.split('_')[1]
                    task = next((t for t in self.graph.tasks if t.id == task_id), None)
                    if task:
                        task.location = first_loc
                        self.fixes.append(f"Fixed {task_id} location: {invalid_loc} → {first_loc}")
                        return True
                
                elif 'item_' in error_type:
                    # Extract item_id properly (handle multi-underscore IDs like jewel_case)
                    parts = error_type.split('_')
                    # Find where "invalid" starts
                    try:
                        invalid_idx = parts.index('invalid')
                        item_id = '_'.join(parts[1:invalid_idx])
                    except ValueError:
                        item_id = parts[1]
                    
                    item = next((i for i in self.graph.items if i.id == item_id), None)
                    if item:
                        item.location = first_loc
                        self.fixes.append(f"Fixed {item_id} location: {invalid_loc} → {first_loc}")
                        return True
        
        # Fix: Missing starting task for role
        if 'no_starting_tasks' in error_type:
            role = error_type.replace('role_', '').replace('_no_starting_tasks', '')
            for task in self.graph.tasks:
                if task.assigned_role == role:
                    task.prerequisites = []
                    self.fixes.append(f"Made {task.id} a starting task for {role}")
                    return True
        
        # Fix: Invalid prerequisite - remove it
        if 'invalid_prereq' in error_type:
            parts = error_type.split('_')
            if len(parts) >= 4:
                task_id = parts[1]
                prereq_type = parts[3]  # task, item, or outcome
                invalid_id = details

                task = next((t for t in self.graph.tasks if t.id == task_id), None)
                if task:
                    task.prerequisites = [p for p in task.prerequisites if p.id != invalid_id]
                    self.fixes.append(f"Removed invalid {prereq_type} prerequisite from {task_id}: {invalid_id}")
                    return True
        
        # Fix: NPC-outcome mismatch — point task at the NPC's first outcome
        if 'outcome_npc_mismatch' in error_type:
            task_id = error_type.split('_')[1]
            task = next((t for t in self.graph.tasks if t.id == task_id), None)
            if task and task.npc_id:
                npc = next((n for n in self.graph.npcs if n.id == task.npc_id), None)
                if npc:
                    npc_outcomes = self._npc_outcome_ids(npc)
                    if npc_outcomes:
                        task.target_outcomes = [npc_outcomes[0]]
                        self.fixes.append(f"Fixed {task_id} target outcomes to match NPC {task.npc_id}: {npc_outcomes[0]}")
                        return True

        # Fix: Target outcome not found — use NPC's first outcome, or remove task
        if 'target_outcome_not_found' in error_type:
            task_id = error_type.split('_')[1]
            task = next((t for t in self.graph.tasks if t.id == task_id), None)
            if task:
                if task.npc_id:
                    npc = next((n for n in self.graph.npcs if n.id == task.npc_id), None)
                    if npc:
                        npc_outcomes = self._npc_outcome_ids(npc)
                        if npc_outcomes:
                            task.target_outcomes = [npc_outcomes[0]]
                            self.fixes.append(f"Set {task_id} target outcomes to {npc_outcomes[0]}")
                            return True

                self.graph.tasks.remove(task)
                self.fixes.append(f"Removed task {task_id} (target outcome not found: {details})")
                return True

        # Fix: Invalid unlock task reference for item
        if 'invalid_unlock_task' in error_type:
            parts = error_type.split('_')
            item_id = parts[1]
            invalid_task = details

            item = next((i for i in self.graph.items if i.id == item_id), None)
            if item:
                item.unlock_prerequisites = [p for p in item.unlock_prerequisites if p.id != invalid_task]
                self.fixes.append(f"Removed invalid unlock prerequisite from {item_id}: {invalid_task}")
                return True

        # Fix: npc_llm task missing npc_id — assign an NPC or convert to info_share
        if 'npc_llm_missing_npc_id' in error_type:
            task_id = error_type.split('_')[1]
            task = next((t for t in self.graph.tasks if t.id == task_id), None)
            if task:
                if self.graph.npcs:
                    import random as _rng
                    npc = _rng.choice(self.graph.npcs)
                    task.npc_id = npc.id
                    task.npc_name = npc.name
                    task.npc_personality = npc.personality
                    npc_outcomes = self._npc_outcome_ids(npc)
                    task.target_outcomes = [npc_outcomes[0]] if npc_outcomes else []
                    task.location = npc.location
                    self.fixes.append(f"Assigned NPC {npc.id} to npc_llm task {task_id}")
                else:
                    task.type = "info_share"
                    task.description = "Share intelligence with the team"
                    self.fixes.append(f"Converted {task_id} to info_share — no NPCs available")
                return True

        # Fix: search item at wrong location — move item to task's location
        if 'search_item_wrong_location' in error_type:
            task_id = error_type.split('_')[1]
            task = next((t for t in self.graph.tasks if t.id == task_id), None)
            if task and details:
                item_id = details.split(' ')[0]
                item = next((i for i in self.graph.items if i.id == item_id), None)
                if item:
                    old_loc = item.location
                    item.location = task.location
                    self.fixes.append(f"Moved {item_id} from {old_loc} to {task.location} (search task {task_id})")
                    return True

        return False


def validate_and_fix_graph(graph: ScenarioGraph, max_iterations: int = 5) -> Tuple[ScenarioGraph, ValidationResult]:
    """
    Validate and fix scenario graph
    
    Args:
        graph: ScenarioGraph to validate
        max_iterations: Maximum fix iterations
    
    Returns:
        Tuple of (fixed_graph, validation_result)
    """
    validator = GraphValidator(graph)
    result = validator.validate_and_fix(max_iterations)
    
    return graph, result


if __name__ == '__main__':
    import argparse
    import json
    from procedural_generator import (
        ScenarioGraph, Location, Item, NPC, NPCInfoItem, Task, Prerequisite
    )

    parser = argparse.ArgumentParser(description="Validate and fix scenario graph (Stage 3)")
    parser.add_argument("graph_file", help="Path to JSON graph file")
    parser.add_argument("--output", help="Output JSON file path")
    parser.add_argument("--max-iterations", type=int, default=5, help="Max fix iterations")

    args = parser.parse_args()

    print(f"🔧 Validating and fixing graph...")
    print(f"   Graph: {args.graph_file}")
    print()

    graph_path = Path(args.graph_file)
    if not graph_path.exists():
        print(f"❌ Graph file not found: {graph_path}")
        sys.exit(1)

    graph_data = json.loads(graph_path.read_text())

    # Minimal reconstruction from exported JSON for CLI use
    def _prereqs(raw: list) -> List[Prerequisite]:
        return [Prerequisite(type=p['type'], id=p['id']) for p in (raw or [])]

    tasks = [
        Task(
            id=t['id'], type=t['type'], description=t.get('description', ''),
            assigned_role=t.get('assigned_role', t.get('role', '')),
            location=t.get('location', ''),
            prerequisites=_prereqs(t.get('prerequisites', [])),
            npc_id=t.get('npc_id'), target_outcomes=t.get('target_outcomes', []),
            search_items=t.get('search_items', []),
        )
        for t in graph_data.get('tasks', [])
    ]
    locations = [
        Location(id=l['id'], name=l['name'], description=l.get('description', ''), category=l.get('category', ''))
        for l in graph_data.get('locations', [])
    ]
    items = [
        Item(
            id=i['id'], name=i['name'], description=i.get('description', ''),
            location=i.get('location', ''), hidden=i.get('hidden', False),
            unlock_prerequisites=_prereqs(i.get('unlock_prerequisites', [])),
        )
        for i in graph_data.get('items', [])
    ]
    npcs = [
        NPC(
            id=n['id'], name=n['name'], role=n.get('role', ''),
            personality=n.get('personality', ''), location=n.get('location', ''),
            information_known=[
                NPCInfoItem(info_id=info.get('info_id'), confidence=info.get('confidence', 'HIGH'), description=info.get('description', ''), secret_value=info.get('secret_value'))
                for info in n.get('information_known', [])
            ],
        )
        for n in graph_data.get('npcs', [])
    ]
    graph = ScenarioGraph(
        scenario_id=graph_data['scenario_id'],
        objective=graph_data.get('objective', ''),
        locations=locations, items=items, npcs=npcs, tasks=tasks,
    )
    
    # Validate and fix
    fixed_graph, result = validate_and_fix_graph(graph, args.max_iterations)
    
    # Report results
    print()
    if result.is_valid:
        print(f"✅ Graph is valid!")
    else:
        print(f"❌ Graph validation failed:")
        for error in result.errors:
            print(f"   - {error}")
    
    if result.fixes_applied:
        print(f"\n🔧 Fixes applied: {len(result.fixes_applied)}")
        for fix in result.fixes_applied:
            print(f"   - {fix}")
    
    if result.warnings:
        print(f"\n⚠️  Warnings: {len(result.warnings)}")
        for warning in result.warnings:
            print(f"   - {warning}")
    
    # Save fixed graph
    if args.output:
        output_path = Path(args.output)
    else:
        output_path = graph_path.with_stem(graph_path.stem + '_fixed')
    
    import dataclasses
    output_path.write_text(json.dumps(dataclasses.asdict(fixed_graph), indent=2))
    print(f"\n💾 Saved to: {output_path}")
    
    sys.exit(0 if result.is_valid else 1)
