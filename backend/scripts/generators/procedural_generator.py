"""
Procedural Graph Generator
Generates valid scenario graphs using deterministic algorithms.
Structure (tasks, prerequisites, unlock chains) is procedural.
Names and descriptions are enriched with a single LLM call at the end.
"""

import json
import logging
import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Dict, Set, Tuple, Optional
from enum import Enum

logger = logging.getLogger(__name__)


class TaskType(str, Enum):
    MINIGAME = "minigame"
    NPC_LLM = "npc_llm"
    SEARCH = "search"
    HANDOFF = "handoff"
    INFO_SHARE = "info_share"


class PrerequisiteType(str, Enum):
    TASK = "task"
    OUTCOME = "outcome"
    ITEM = "item"


@dataclass
class Prerequisite:
    type: str  # "task", "outcome", "item"
    id: str
    description: Optional[str] = None


@dataclass
class Location:
    id: str
    name: str
    description: str
    category: str
    visual: str = ""


@dataclass
class Item:
    id: str
    name: str
    description: str
    location: str
    hidden: bool = False
    unlock_prerequisites: List[Prerequisite] = field(default_factory=list)
    visual: str = ""
    required_for: Optional[str] = None
    quantity: int = 1
    transferable: bool = True


@dataclass
class NPCInfoItem:
    info_id: Optional[str]
    confidence: str  # "HIGH", "MEDIUM", "LOW"
    description: str
    secret_value: Optional[str] = None
    verification_keywords: List[str] = field(default_factory=list)
    trigger_questions: List[str] = field(default_factory=list)


@dataclass
class NPCAction:
    action_id: str
    confidence: str  # "HIGH", "MEDIUM", "LOW", "VERY HIGH"
    description: str
    secret_value: Optional[str] = None
    verification_keywords: List[str] = field(default_factory=list)
    trigger_questions: List[str] = field(default_factory=list)


@dataclass
class NPCCoverOption:
    cover_id: str
    description: str
    npc_reaction: str = ""
    suspicion_level: int = 2  # 0 = trusts cover, 5 = immediately suspicious
    strengths: List[str] = field(default_factory=list)
    red_flags: List[str] = field(default_factory=list)


@dataclass
class NPC:
    id: str
    name: str
    role: str
    personality: str
    location: str
    information_known: List[NPCInfoItem] = field(default_factory=list)
    actions_available: List[NPCAction] = field(default_factory=list)
    cover_options: List[NPCCoverOption] = field(default_factory=list)
    gender: str = "person"
    ethnicity: str = ""
    age: int = 35
    clothing: str = ""
    expression: str = "neutral"
    attitude: str = "professional"
    details: str = ""
    relationships: str = ""
    story_context: str = ""


@dataclass
class Task:
    id: str
    type: str  # TaskType
    description: str
    assigned_role: str
    location: str
    prerequisites: List[Prerequisite] = field(default_factory=list)
    status: str = "locked"
    detail_description: str = ""
    act: int = 1
    completion_flavor: str = ""
    
    # Type-specific fields
    minigame_id: Optional[str] = None
    npc_id: Optional[str] = None
    npc_name: Optional[str] = None
    npc_personality: Optional[str] = None
    target_outcomes: List[str] = field(default_factory=list)
    conversation_type: Optional[str] = None  # "extraction" | "persuasion" | "diversion"
    search_items: List[str] = field(default_factory=list)
    handoff_item: Optional[str] = None
    handoff_to_role: Optional[str] = None
    info_description: Optional[str] = None


@dataclass
class ScenarioGraph:
    scenario_id: str
    objective: str
    locations: List[Location]
    items: List[Item]
    npcs: List[NPC]
    tasks: List[Task]
    timeline_minutes: int = 120
    briefing: Dict = field(default_factory=dict)
    narrative_beats: List[Dict] = field(default_factory=list)
    objective_location_id: Optional[str] = None
    objective_item_hint: Optional[str] = None


@dataclass
class GeneratorConfig:
    """Configuration for procedural generation"""
    location_count: Tuple[int, int] = (4, 8)
    items_per_location: Tuple[int, int] = (1, 3)
    npc_count: Tuple[int, int] = (2, 4)
    tasks_per_role: Tuple[int, int] = (3, 6)
    hidden_item_ratio: float = 0.3
    task_type_distribution: Dict[str, float] = field(default_factory=lambda: {
        "minigame": 0.25,
        "npc_llm": 0.30,
        "search": 0.15,
        "handoff": 0.15,
        "info_share": 0.15,
    })
    timeline_minutes: int = 120
    seed: Optional[int] = None


# Role code mapping (must match shared_data/roles.json and experience_loader.py)
ROLE_CODES = {
    "mastermind": "MM", "hacker": "H", "safe_cracker": "SC", "insider": "I",
    "driver": "D", "grifter": "G", "muscle": "M", "lookout": "L",
    "fence": "F", "cat_burglar": "CB", "cleaner": "CL", "pickpocket": "PP",
}

def _load_role_minigames() -> Dict[str, List[str]]:
    """Load per-role minigame lists from shared_data/roles.json.

    Returns a dict mapping role_id -> [minigame_id, ...].
    Also stores a '_all' key with every valid minigame ID across all roles,
    used as a last-resort fallback in _pick_minigame.
    """
    try:
        roles_path = Path(__file__).parent.parent.parent.parent / "shared_data" / "roles.json"
        with open(roles_path) as f:
            data = json.load(f)
        role_map = {
            role["role_id"]: [mg["id"] for mg in role.get("minigames", [])]
            for role in data.get("roles", [])
        }
        # Derive a global fallback from the union of all per-role minigames.
        # This guarantees the fallback only contains IDs that exist in roles.json.
        all_valid = list({mg for ids in role_map.values() for mg in ids})
        role_map["_all"] = all_valid
        return role_map
    except Exception as e:
        logger.warning(f"[minigames] Could not load roles.json: {e}")
        # Absolute last resort — wire_connecting exists for hacker and is broadly safe
        return {"_all": ["wire_connecting"]}


class ProceduralGraphGenerator:
    """Generates valid scenario graphs using deterministic algorithms"""
    
    def __init__(self, config: GeneratorConfig = None):
        self.config = config or GeneratorConfig()
        if self.config.seed is not None:
            random.seed(self.config.seed)
        self._role_minigames: Dict[str, List[str]] = _load_role_minigames()
        self._role_mg_index: Dict[str, int] = {}

    def _pick_minigame(self, role: str) -> str:
        """Return a valid minigame ID for the given role, cycling through
        available minigames round-robin to avoid repetition.

        Uses the role-specific list from roles.json. Falls back to the union
        of all valid minigame IDs (_all) if the role has no specific list.
        Never uses hardcoded IDs that aren't in roles.json.
        """
        role_mgs = self._role_minigames.get(role, [])
        if not role_mgs:
            role_mgs = self._role_minigames.get("_all", ["wire_connecting"])

        # Shuffle on first access so the starting point varies per generation
        if role not in self._role_mg_index:
            role_mgs_copy = list(role_mgs)
            random.shuffle(role_mgs_copy)
            self._role_minigames[role] = role_mgs_copy
            self._role_mg_index[role] = 0

        idx = self._role_mg_index[role]
        pick = self._role_minigames[role][idx % len(self._role_minigames[role])]
        self._role_mg_index[role] = idx + 1
        return pick

    def _role_can_do_minigame(self, role: str) -> bool:
        """Return False for roles (like Mastermind) that have no minigames in roles.json."""
        role_mgs = self._role_minigames.get(role)
        # If roles.json was loaded and the role explicitly has an empty list, no minigames
        if role_mgs is not None and len(role_mgs) == 0:
            return False
        return True
    
    def generate(self, scenario_id: str, role_ids: List[str], progress_fn=None) -> ScenarioGraph:
        """Generate a complete scenario graph"""
        _p = progress_fn or (lambda msg: None)  # no-op if no callback provided

        # 1. LLM generates the creative setting: locations, objective, and NPC placement.
        _p(f"Generating setting with LLM (locations, objective, NPC placement)...")
        llm_setting = _generate_setting_with_llm(scenario_id, role_ids, self.config)

        # 2. Use LLM locations if available, else fall back to templates
        objective_location_id = None
        objective_item_hint = None
        if llm_setting and llm_setting.get("locations"):
            locations = [
                Location(
                    id=loc["id"],
                    name=loc["name"],
                    description=loc["description"],
                    category=loc.get("category", "Interior"),
                    visual=loc.get("visual", loc["name"].lower()),
                )
                for loc in llm_setting["locations"]
            ]
            objective = llm_setting.get("objective") or self._generate_objective(scenario_id)
            objective_location_id = llm_setting.get("objective_location_id")
            objective_item_hint = llm_setting.get("objective_item_hint")
            _p(f"Setting generated: {len(locations)} locations — {objective[:80]}")
            if objective_location_id:
                _p(f"  Objective location: {objective_location_id}, item hint: {objective_item_hint or '(none)'}")
        else:
            locations = self._generate_locations_fallback(scenario_id)
            objective = self._generate_objective(scenario_id)
            _p(f"Setting generated (fallback): {len(locations)} locations")

        # Validate objective_location_id against generated locations
        location_ids = {loc.id for loc in locations}
        if objective_location_id and objective_location_id not in location_ids:
            logger.warning(f"[setting] objective_location_id '{objective_location_id}' not in locations, falling back to last location")
            objective_location_id = locations[-1].id if locations else None
        elif not objective_location_id and locations:
            objective_location_id = locations[-1].id
            logger.info(f"[setting] No objective_location_id from LLM, defaulting to last location: {objective_location_id}")

        # npc_placement maps archetype_id -> location_id (from LLM, may be None/empty)
        npc_placement = llm_setting.get("npc_placement", {}) if llm_setting else {}

        # 3. Generate items with unlock chains
        _p(f"Building items, NPCs, and task graph...")
        items = self._generate_items(locations)
        
        # 4. Generate NPCs with contextual placement
        npcs = self._generate_npcs(locations, npc_placement)
        
        # 5. Generate task graph (the critical part)
        tasks = self._generate_task_graph(role_ids, locations, items, npcs, objective_location_id)

        task_type_counts = {}
        for t in tasks:
            task_type_counts[t.type] = task_type_counts.get(t.type, 0) + 1
        breakdown = ", ".join(f"{v}×{k}" for k, v in sorted(task_type_counts.items()))
        _p(f"Task graph built: {len(tasks)} tasks ({breakdown}), {len(npcs)} NPCs, {len(items)} items")

        graph = ScenarioGraph(
            scenario_id=scenario_id,
            objective=objective,
            locations=locations,
            items=items,
            npcs=npcs,
            tasks=tasks,
            timeline_minutes=self.config.timeline_minutes,
            objective_location_id=objective_location_id,
            objective_item_hint=objective_item_hint,
        )

        # 6. Pre-enrichment structural validation.
        #    Fix cycles/orphans NOW on the cheap raw graph so we never waste expensive
        #    LLM enrichment calls on a structurally broken graph.
        raw_cycles = _detect_cycles_raw(graph.tasks)
        if raw_cycles:
            _p(f"  Raw graph has {len(raw_cycles)} cycle(s) — attempting auto-fix...")
            from generators.graph_validator_fixer import GraphValidator
            fixer = GraphValidator(graph)
            fixer._validate_no_cycles()
            for fix_msg in fixer.fixes:
                _p(f"    {fix_msg}")
            remaining = _detect_cycles_raw(graph.tasks)
            if remaining:
                _p(f"  Could not break {len(remaining)} cycle(s) — aborting")
                raise ValueError(f"Raw graph has unresolvable cycles: {remaining}")
            _p(f"  Cycles resolved via auto-fix")

        # 6b. Assign acts based on task depth in prerequisite chains
        _assign_acts(graph.tasks)

        # 6c. Guarantee every role has at least one NPC conversation
        self._ensure_npc_task_per_role(graph)

        # 7. Enrich item/NPC/task names and full NPC profiles via LLM.
        #    This rewrites NPC info IDs (placeholder → real LLM names) and updates
        #    task target_outcomes to match.
        _enrich_graph_with_llm(graph, role_ids, progress_fn=progress_fn)

        # 7b. Swap diversion task outcomes FIRST so subsequent steps reference
        #     the correct post-swap outcome IDs (not the originals that get replaced).
        self._fix_diversion_outcomes(graph)

        # 7c. Protect the objective item (must run AFTER enrichment so items have real names)
        if graph.objective_item_hint:
            self._protect_objective_item(graph)
            _p(f"Objective item protection applied")

        # 8. Post-enrichment graph guarantees — run AFTER enrichment so these use
        #    the real LLM-generated outcome IDs, not placeholder stubs.
        if len(role_ids) > 1:
            self._ensure_cross_role_chain(graph.tasks)
        self._ensure_minimum_cross_role_tasks(graph.tasks, role_ids, graph.items)

        # 8b. Enforce narrative ordering: climax tasks need cross-role prereqs
        if graph.objective_location_id and len(role_ids) > 1:
            self._enforce_narrative_ordering(graph, role_ids)
            _p(f"Narrative ordering enforced for objective location: {graph.objective_location_id}")

        # 8c. Prune NPCs with zero task references (after cross-role conversions may orphan NPCs)
        self._prune_unused_npcs(graph)

        # 8e. Post-enrichment structural check — the cross-role wiring can
        #     introduce new edges. Try to fix before aborting.
        post_cycles = _detect_cycles_raw(graph.tasks)
        if post_cycles:
            _p(f"  Post-enrichment cross-role wiring introduced {len(post_cycles)} cycle(s) — attempting auto-fix...")
            from generators.graph_validator_fixer import GraphValidator
            fixer = GraphValidator(graph)
            fixer._validate_no_cycles()
            for fix_msg in fixer.fixes:
                _p(f"    {fix_msg}")
            remaining = _detect_cycles_raw(graph.tasks)
            if remaining:
                _p(f"  Could not break {len(remaining)} cycle(s) — aborting")
                raise ValueError(f"Post-enrichment cycles: {remaining}")
            _p(f"  Post-enrichment cycles resolved via auto-fix")

        # 9. Narrative enrichment — briefing, beats, per-task flavor text
        _enrich_narrative_with_llm(graph, role_ids, progress_fn=progress_fn)

        return graph
    
    def _generate_locations_fallback(self, scenario_id: str) -> List[Location]:
        """Generic fallback locations used only when LLM generation fails."""
        location_count = random.randint(*self.config.location_count)
        scenario_theme = scenario_id.replace("_", " ")
        templates = [
            ("entry_point", "Entry Point", "Exterior", "Initial access point"),
            ("main_area", "Main Area", "Interior", "Primary operational area"),
            ("secure_area", "Secure Area", "Interior", "Restricted access zone"),
            ("control_room", "Control Room", "Interior", "Security and systems hub"),
            ("target_room", "Target Room", "Interior", "Final objective location"),
        ]
        selected = random.sample(templates, min(location_count, len(templates)))
        return [
            Location(id=loc_id, name=name, description=desc, category=cat,
                     visual=f"{name.lower()} in a {scenario_theme} setting, dramatic lighting")
            for loc_id, name, cat, desc in selected
        ]
    
    def _generate_items(self, locations: List[Location]) -> List[Item]:
        """Generate items with logical unlock chains"""
        items = []
        item_counter = 1
        
        for location in locations:
            item_count = random.randint(*self.config.items_per_location)
            
            for _ in range(item_count):
                item_id = f"item_{item_counter}"
                is_hidden = random.random() < self.config.hidden_item_ratio
                
                items.append(Item(
                    id=item_id,
                    name=f"Item {item_counter}",
                    description=f"A useful item found at {location.name}",
                    location=location.id,
                    hidden=is_hidden,
                    unlock_prerequisites=[],  # Will be filled in task generation
                    visual=f"generic item {item_counter}"
                ))
                item_counter += 1
        
        return items
    
    def _generate_npcs(self, locations: List[Location], npc_placement: Dict[str, str] = None) -> List[NPC]:
        """Generate NPCs with outcomes (information and actions).

        npc_placement maps archetype_id -> location_id from the LLM setting call.
        Falls back to random.choice when an archetype has no placement or the dict is empty.
        """
        npc_placement = npc_placement or {}
        npc_count = random.randint(*self.config.npc_count)
        location_id_set = {loc.id for loc in locations}
        location_by_id = {loc.id: loc for loc in locations}
        
        # Common NPC archetypes
        npc_templates = [
            ("security_guard", "Security Guard", "guard", "Cautious and rule-following"),
            ("janitor", "Janitor", "maintenance", "Friendly but observant"),
            ("curator", "Curator", "curator", "Knowledgeable and proud"),
            ("receptionist", "Receptionist", "receptionist", "Professional and helpful"),
            ("it_specialist", "IT Specialist", "IT", "Technical and distracted"),
            ("manager", "Manager", "manager", "Busy and authoritative"),
        ]
        
        selected_npc_templates = random.sample(
            npc_templates,
            min(npc_count, len(npc_templates))
        )
        
        npcs = []
        for i, (npc_id, name, role, personality) in enumerate(selected_npc_templates):
            # Use LLM-suggested placement if valid, else fall back to random
            suggested_loc_id = npc_placement.get(npc_id)
            if suggested_loc_id and suggested_loc_id in location_id_set:
                location = location_by_id[suggested_loc_id]
            else:
                location = random.choice(locations)
            
            # Each NPC has 1-2 information items and 1-2 actions
            info_count = random.randint(1, 2)
            action_count = random.randint(1, 2)
            
            information_known = []
            for j in range(info_count):
                info_id = f"{npc_id}_info_{j+1}"
                information_known.append(NPCInfoItem(
                    info_id=info_id,
                    confidence=random.choice(["HIGH", "MEDIUM", "LOW"]),
                    description=f"Information from {name}"
                ))
            
            actions_available = []
            for j in range(action_count):
                action_id = f"{npc_id}_action_{j+1}"
                actions_available.append(NPCAction(
                    action_id=action_id,
                    confidence=random.choice(["HIGH", "MEDIUM", "LOW"]),
                    description=f"Action performed by {name}"
                ))
            
            # Generate cover options
            cover_options = [
                NPCCoverOption(
                    cover_id="direct",
                    description="Be direct and honest",
                    npc_reaction="Suspicious but may help if convinced"
                ),
                NPCCoverOption(
                    cover_id="lie",
                    description="Use a false cover story",
                    npc_reaction="May believe or may see through it"
                ),
            ]
            
            npcs.append(NPC(
                id=npc_id,
                name=name,
                role=role,
                personality=personality,
                location=location.id,
                information_known=information_known,
                actions_available=actions_available,
                cover_options=cover_options,
                gender=random.choice(["man", "woman", "person"]),
                expression=random.choice(["neutral", "friendly", "stern"]),
                attitude=random.choice(["professional", "casual", "suspicious"]),
            ))
        
        return npcs
    
    def _generate_task_graph(
        self,
        role_ids: List[str],
        locations: List[Location],
        items: List[Item],
        npcs: List[NPC],
        objective_location_id: Optional[str] = None,
    ) -> List[Task]:
        """
        Generate a valid task dependency graph.
        
        Algorithm:
        1. Create starting tasks for each role (no prerequisites, never at objective location)
        2. Create chains of tasks with dependencies
        3. Ensure all tasks are reachable from starting tasks
        4. Add cross-role dependencies (handoffs, info shares)
        5. Link hidden items to task unlocks
        """
        tasks = []
        task_counters = {role: 1 for role in role_ids}
        self._role_used_npcs: Dict[str, Set[str]] = {role: set() for role in role_ids}
        
        # Track available prerequisite sources
        available_task_ids: Set[str] = set()

        # Pre-seed with all NPC outcomes — NPCs are present from game start, so any role
        # can reference their outcomes as "info to share" without waiting for tasks to run.
        npc_outcomes = self._get_all_npc_outcomes(npcs)
        available_outcomes: Set[str] = set(npc_outcomes)

        # Items acquired by ANY role's search tasks so far (used for prerequisite
        # tracking and search-item deconfliction — NOT for handoff eligibility).
        available_items: Set[str] = set()

        # Items acquired by EACH role's search tasks — only these can be
        # handed off, since the player must actually have the item in inventory.
        role_acquired_items: Dict[str, Set[str]] = {}

        # Build items_by_location mapping (ALL items - hidden and non-hidden)
        items_by_location = {}
        items_by_id = {item.id: item for item in items}
        for item in items:
            if item.location not in items_by_location:
                items_by_location[item.location] = []
            items_by_location[item.location].append(item.id)
        
        assigned_items: Set[str] = set()   # items claimed by search tasks
        handoff_items: Set[str] = set()    # items claimed by handoff tasks

        for role in role_ids:
            role_code = ROLE_CODES.get(role, role[:2].upper())
            tasks_for_role = random.randint(*self.config.tasks_per_role)
            prev_task_id: Optional[str] = None  # tracks the preceding task for this role
            
            for task_num in range(1, tasks_for_role + 1):
                task_id = f"{role_code}{task_num}"
                
                # First task for each role is a starting task
                if task_num == 1:
                    task = self._create_starting_task(
                        task_id, role, locations, npcs,
                        exclude_location_id=objective_location_id,
                    )
                else:
                    # Create task with dependencies on previous tasks.
                    # prev_task_id is passed so the dependent task ALWAYS chains
                    # from its immediate predecessor, preventing dead-end tasks.
                    task = self._create_dependent_task(
                        task_id,
                        role,
                        role_ids,
                        locations,
                        items,
                        npcs,
                        available_task_ids,
                        available_outcomes,
                        available_items,
                        prev_task_id=prev_task_id,
                        assigned_items=assigned_items,
                        handoff_items=handoff_items,
                        role_acquired_items=role_acquired_items,
                    )
                
                # If it's a search task, populate items (ensuring no duplicates)
                if task.type == TaskType.SEARCH.value:
                    location_items = items_by_location.get(task.location, [])
                    available_location_items = [
                        item_id for item_id in location_items
                        if item_id not in assigned_items
                        and item_id not in handoff_items  # don't search for items already reserved by a handoff
                    ]
                    # Starting search tasks (no prerequisites) can only use non-hidden items
                    # - no "earlier" tasks exist to unlock hidden items
                    if not task.prerequisites:
                        available_location_items = [
                            item_id for item_id in available_location_items
                            if not items_by_id[item_id].hidden
                        ]
                    
                    if available_location_items:
                        num_items = min(random.randint(1, 2), len(available_location_items))
                        selected_items = random.sample(available_location_items, num_items)
                        task.search_items = selected_items
                        assigned_items.update(selected_items)
                    else:
                        # No items available - convert to minigame or npc_llm for no-minigame roles
                        if self._role_can_do_minigame(task.assigned_role):
                            mg = self._pick_minigame(task.assigned_role)
                            task.type = TaskType.MINIGAME.value
                            task.minigame_id = mg
                            task.description = f"Complete {mg.replace('_', ' ')}"
                        elif npcs:
                            npc = self._pick_npc_for_role(role, npcs)
                            npc_outcomes = (
                                [i.info_id for i in npc.information_known if i.info_id]
                                + [a.action_id for a in npc.actions_available]
                            )
                            task.type = TaskType.NPC_LLM.value
                            task.description = f"Talk to {npc.name}"
                            task.location = npc.location
                            task.npc_id = npc.id
                            task.npc_name = npc.name
                            task.npc_personality = npc.personality
                            task.target_outcomes = (
                                random.sample(npc_outcomes, min(1, len(npc_outcomes)))
                                if npc_outcomes else []
                            )
                        else:
                            task.type = TaskType.INFO_SHARE.value
                            task.description = "Share intelligence with the team"
                        task.search_items = []
                
                tasks.append(task)
                available_task_ids.add(task_id)
                prev_task_id = task_id  # track for next iteration's mandatory prereq
                
                # If this is an NPC task, add its outcomes as available
                if task.type == TaskType.NPC_LLM.value and task.target_outcomes:
                    available_outcomes.update(task.target_outcomes)
                
                # If this is a search task, add its items as available
                if task.type == TaskType.SEARCH.value and task.search_items:
                    available_items.update(task.search_items)
                    role_acquired_items.setdefault(role, set()).update(task.search_items)

                # If this is a handoff task, reserve its item so search tasks can't claim it
                if task.type == TaskType.HANDOFF.value and task.handoff_item:
                    handoff_items.add(task.handoff_item)
        
        # Link hidden items to task prerequisites (avoid circular: unlock tasks must not include search task for this item)
        self._link_hidden_items_to_tasks(items, tasks)
        
        return tasks
    
    def _pick_npc_for_role(self, role: str, npcs: List[NPC]) -> NPC:
        """Pick an NPC for this role, preferring ones not yet used by this role."""
        used = self._role_used_npcs.get(role, set())
        unused = [n for n in npcs if n.id not in used]
        pick = random.choice(unused) if unused else random.choice(npcs)
        self._role_used_npcs.setdefault(role, set()).add(pick.id)
        return pick

    def _create_starting_task(
        self,
        task_id: str,
        role: str,
        locations: List[Location],
        npcs: List[NPC] = None,
        exclude_location_id: Optional[str] = None,
    ) -> Task:
        """Create a starting task (no prerequisites, never at the objective location)"""
        # Filter out the objective location for starting tasks
        safe_locations = [loc for loc in locations if loc.id != exclude_location_id] if exclude_location_id else locations
        if not safe_locations:
            safe_locations = locations  # edge case: only one location
        location = random.choice(safe_locations)

        # Roles with no minigames (e.g. Mastermind) start with an NPC or search task
        if not self._role_can_do_minigame(role):
            if npcs:
                npc = self._pick_npc_for_role(role, npcs)
                npc_outcomes = [i.info_id for i in npc.information_known if i.info_id]
                target_outcomes = [random.choice(npc_outcomes)] if npc_outcomes else []
                return Task(
                    id=task_id,
                    type=TaskType.NPC_LLM.value,
                    description=f"Talk to {npc.name}",
                    assigned_role=role,
                    location=npc.location,
                    prerequisites=[],
                    status="locked",
                    npc_id=npc.id,
                    npc_name=npc.name,
                    npc_personality=npc.personality,
                    target_outcomes=target_outcomes,
                )
            return Task(
                id=task_id,
                type=TaskType.SEARCH.value,
                description=f"Search for items at {location.name}",
                assigned_role=role,
                location=location.id,
                prerequisites=[],
                status="locked",
                search_items=[],
            )

        task_type = random.choice([TaskType.MINIGAME, TaskType.SEARCH])

        if task_type == TaskType.MINIGAME:
            minigame = self._pick_minigame(role)
            return Task(
                id=task_id,
                type=task_type.value,
                description=f"Complete {minigame.replace('_', ' ')}",
                assigned_role=role,
                location=location.id,
                prerequisites=[],
                status="locked",
                minigame_id=minigame
            )
        else:
            return Task(
                id=task_id,
                type=task_type.value,
                description=f"Search for items at {location.name}",
                assigned_role=role,
                location=location.id,
                prerequisites=[],
                status="locked",
                search_items=[]
            )
    
    def _create_dependent_task(
        self,
        task_id: str,
        role: str,
        role_ids: List[str],
        locations: List[Location],
        items: List[Item],
        npcs: List[NPC],
        available_task_ids: Set[str],
        available_outcomes: Set[str],
        available_items: Set[str],
        prev_task_id: Optional[str] = None,
        assigned_items: Optional[Set[str]] = None,
        handoff_items: Optional[Set[str]] = None,
        role_acquired_items: Optional[Dict[str, Set[str]]] = None,
    ) -> Task:
        """Create a task with dependencies"""
        
        # Choose task type based on distribution.
        # If the role can't do minigames, redistribute minigame weight across the
        # other types proportionally rather than dumping everything into npc_llm.
        if not self._role_can_do_minigame(role):
            dist = {k: v for k, v in self.config.task_type_distribution.items() if k != "minigame"}
            total = sum(dist.values()) or 1.0
            dist = {k: v / total for k, v in dist.items()}
            task_type = self._weighted_choice(dist)
        else:
            task_type = self._weighted_choice(self.config.task_type_distribution)
        location = random.choice(locations)
        
        # Build prerequisites. Always chain from the immediate predecessor for this
        # role (prevents dead-end tasks). Optionally add one outcome prereq on top.
        if prev_task_id:
            prerequisites = [Prerequisite(type="task", id=prev_task_id)]
            # 40% chance to also require one outcome, giving the graph more richness
            if available_outcomes and random.random() < 0.4:
                oid = random.choice(list(available_outcomes))
                prerequisites.append(Prerequisite(type="outcome", id=oid))
        else:
            prerequisites = self._create_prerequisites(
                available_task_ids,
                available_outcomes,
                available_items,
                min_prereqs=1,
                max_prereqs=2
            )
        
        if task_type == "minigame":
            minigame = self._pick_minigame(role)
            return Task(
                id=task_id,
                type=task_type,
                description=f"Complete {minigame.replace('_', ' ')}",
                assigned_role=role,
                location=location.id,
                prerequisites=prerequisites,
                minigame_id=minigame
            )
        
        elif task_type == "npc_llm":
            if npcs:
                npc = self._pick_npc_for_role(role, npcs)
                npc_all_outcomes = [item.info_id for item in npc.information_known if item.info_id] + \
                                   [action.action_id for action in npc.actions_available]
                
                target_outcomes = random.sample(
                    npc_all_outcomes,
                    min(random.randint(1, 2), len(npc_all_outcomes))
                ) if npc_all_outcomes else []
                
                return Task(
                    id=task_id,
                    type=task_type,
                    description=f"Talk to {npc.name}",
                    assigned_role=role,
                    location=npc.location,
                    prerequisites=prerequisites,
                    npc_id=npc.id,
                    npc_name=npc.name,
                    npc_personality=npc.personality,
                    target_outcomes=target_outcomes
                )
            else:
                task_type = "search"
        
        if task_type == "search":
            # Note: search_items will be empty here
            # They will be populated later by inline logic during task generation
            return Task(
                id=task_id,
                type=task_type,
                description=f"Search {location.name}",
                assigned_role=role,
                location=location.id,
                prerequisites=prerequisites,
                search_items=[]  # Populated during task generation
            )
        
        elif task_type == "handoff":
            # Pick another role to hand off to
            other_roles = [r for r in role_ids if r != role]
            my_items = (role_acquired_items or {}).get(role, set())
            if other_roles and my_items:
                target_role = random.choice(other_roles)
                _handoff  = handoff_items or set()
                # Only items THIS role acquired from search tasks can be
                # handed off — items from other roles' searches aren't in
                # this player's inventory.
                handoff_candidates = [
                    item_id for item_id in my_items
                    if item_id not in _handoff
                ]
                if handoff_candidates:
                    handoff_item = random.choice(handoff_candidates)
                    return Task(
                        id=task_id,
                        type="handoff",
                        description=f"Hand off item to {target_role}",
                        assigned_role=role,
                        location=location.id,
                        prerequisites=prerequisites,
                        handoff_item=handoff_item,
                        handoff_to_role=target_role
                    )
                task_type = "npc_llm"
            else:
                # Can't create handoff, fall back to role-appropriate task
                if self._role_can_do_minigame(role):
                    mg = self._pick_minigame(role)
                    return Task(
                        id=task_id,
                        type="minigame",
                        description=f"Complete {mg.replace('_', ' ')}",
                        assigned_role=role,
                        location=location.id,
                        prerequisites=prerequisites,
                        minigame_id=mg
                    )
                return Task(
                    id=task_id, type="search",
                    description=f"Search {location.name}",
                    assigned_role=role, location=location.id,
                    prerequisites=prerequisites, search_items=[],
                )
        
        elif task_type == "info_share":
            # Verbal information share (requires prior knowledge)
            if available_outcomes:
                outcome_id = random.choice(list(available_outcomes))
                # Add the outcome as an explicit Outcome prerequisite so the validator
                # can trace the cross-role info chain (Rule 39)
                outcome_prereq = Prerequisite(type="outcome", id=outcome_id)
                prereqs_with_outcome = prerequisites + [outcome_prereq] if outcome_id not in [p.id for p in prerequisites] else prerequisites
                return Task(
                    id=task_id,
                    type=task_type,
                    description=f"Share information with team",
                    assigned_role=role,
                    location=location.id,
                    prerequisites=prereqs_with_outcome,
                    info_description=f"Information about {outcome_id}"
                )
            else:
                # No info to share yet, fall back to role-appropriate task
                if self._role_can_do_minigame(role):
                    mg = self._pick_minigame(role)
                    return Task(
                        id=task_id,
                        type="minigame",
                        description=f"Complete {mg.replace('_', ' ')}",
                        assigned_role=role,
                        location=location.id,
                        prerequisites=prerequisites,
                        minigame_id=mg
                    )
                return Task(
                    id=task_id, type="search",
                    description=f"Search {location.name}",
                    assigned_role=role, location=location.id,
                    prerequisites=prerequisites, search_items=[],
                )
        
        # Default fallback — use role-appropriate task
        if self._role_can_do_minigame(role):
            mg = self._pick_minigame(role)
            return Task(
                id=task_id,
                type=TaskType.MINIGAME.value,
                description=f"Complete {mg.replace('_', ' ')}",
                assigned_role=role,
                location=location.id,
                prerequisites=prerequisites,
                minigame_id=mg
            )
        return Task(
            id=task_id, type="search",
            description=f"Search {location.name}",
            assigned_role=role, location=location.id,
            prerequisites=prerequisites, search_items=[],
        )
    
    def _create_prerequisites(
        self,
        available_task_ids: Set[str],
        available_outcomes: Set[str],
        available_items: Set[str],
        min_prereqs: int = 1,
        max_prereqs: int = 2
    ) -> List[Prerequisite]:
        """Create a list of prerequisites from available sources"""
        
        prereq_count = random.randint(min_prereqs, max_prereqs)
        prerequisites = []
        
        # Build pool of available prerequisites
        # For now, only use task and outcome prerequisites (not item prerequisites)
        # This avoids complex item-reachability issues
        prereq_pool = []
        
        for task_id in available_task_ids:
            prereq_pool.append(("task", task_id))
        
        for outcome_id in available_outcomes:
            prereq_pool.append(("outcome", outcome_id))
        
        # Note: Skipping item prerequisites for simplicity
        # Items are accessed via search tasks, which have task prerequisites
        
        if not prereq_pool:
            return []
        
        # Sample prerequisites
        selected = random.sample(
            prereq_pool,
            min(prereq_count, len(prereq_pool))
        )
        
        for prereq_type, prereq_id in selected:
            prerequisites.append(Prerequisite(
                type=prereq_type,
                id=prereq_id,
                description=None
            ))
        
        return prerequisites
    
    def _link_hidden_items_to_tasks(self, items: List[Item], tasks: List[Task]) -> None:
        """Ensure hidden items have unlock prerequisites without circular dependencies.
        
        A hidden item's unlock_prerequisites must NOT include the search task that
        looks for it (would create circular: task needs item, item needs task).
        
        After assigning unlock_prerequisites to hidden items, we propagate those
        prerequisites to the search tasks that reference the item.  This guarantees
        the search task only becomes available when the item is actually visible.
        """
        # Build map: item_id -> set of task_ids that search for this item
        tasks_searching_for_item: Dict[str, Set[str]] = {}
        task_by_id: Dict[str, Task] = {}
        for task in tasks:
            task_by_id[task.id] = task
            if task.type == TaskType.SEARCH.value:
                for item_id in task.search_items:
                    if item_id not in tasks_searching_for_item:
                        tasks_searching_for_item[item_id] = set()
                    tasks_searching_for_item[item_id].add(task.id)
        
        all_task_ids = {t.id for t in tasks}
        
        for item in items:
            if item.hidden and not item.unlock_prerequisites:
                # Forbidden: tasks that search for this item (would create circular dependency)
                forbidden_tasks = tasks_searching_for_item.get(item.id, set())
                valid_tasks = list(all_task_ids - forbidden_tasks)
                
                if not valid_tasks:
                    item.hidden = False
                    continue
                
                prereq_count = random.randint(1, min(2, len(valid_tasks)))
                selected_tasks = random.sample(valid_tasks, prereq_count)
                
                for task_id in selected_tasks:
                    item.unlock_prerequisites.append(Prerequisite(
                        type="task",
                        id=task_id,
                        description=None
                    ))

        # Propagate: for every hidden item referenced by a search task,
        # ensure the search task's prerequisites include the item's
        # unlock_prerequisites so the task only appears when the item
        # is visible to the player.
        for item in items:
            if not item.hidden or not item.unlock_prerequisites:
                continue
            for search_task_id in tasks_searching_for_item.get(item.id, set()):
                search_task = task_by_id.get(search_task_id)
                if not search_task:
                    continue
                existing_prereq_ids = {
                    (p.type, p.id) for p in search_task.prerequisites
                }
                for unlock_prereq in item.unlock_prerequisites:
                    key = (unlock_prereq.type, unlock_prereq.id)
                    if key not in existing_prereq_ids:
                        search_task.prerequisites.append(Prerequisite(
                            type=unlock_prereq.type,
                            id=unlock_prereq.id,
                            description=unlock_prereq.description,
                        ))
                        existing_prereq_ids.add(key)
    
    @staticmethod
    def _match_objective_item(hint: str, items: List[Item], obj_loc: Optional[str]) -> Optional[Item]:
        """Score each item against the objective hint and return the best match.

        Strategies (highest score wins):
          1. Exact substring match -> score 100
          2. Word overlap ratio -> (shared / hint_words) * 80
          3. Location bonus -> +10 if item is at the objective location
        Minimum threshold: 40.
        """
        import re as _re
        stopwords = {'the', 'a', 'an', 'of', 'in', 'at', 'for', 'and', 'to'}
        hint_lower = hint.lower()
        hint_words = set(_re.findall(r'\w{2,}', hint_lower)) - stopwords

        best_item, best_score = None, 0.0
        for item in items:
            name_lower = item.name.lower()
            name_words = set(_re.findall(r'\w{2,}', name_lower)) - stopwords

            if hint_lower in name_lower or name_lower in hint_lower:
                score = 100.0
            elif hint_words and name_words:
                overlap = len(hint_words & name_words)
                score = (overlap / len(hint_words)) * 80.0
            else:
                score = 0.0

            if obj_loc and item.location == obj_loc:
                score += 10.0

            if score > best_score:
                best_score = score
                best_item = item

        if best_score >= 40.0:
            return best_item
        return None

    def _protect_objective_item(self, graph: ScenarioGraph) -> None:
        """Make the objective item hidden and gated behind Act 2+ tasks from multiple roles.

        Runs AFTER LLM enrichment so items have their real names for fuzzy matching.
        """
        hint = graph.objective_item_hint
        obj_loc = graph.objective_location_id
        if not hint:
            return

        matched_item = self._match_objective_item(hint, graph.items, obj_loc)

        # Fallback: first item at the objective location (hidden or not)
        if not matched_item and obj_loc:
            for item in graph.items:
                if item.location == obj_loc:
                    matched_item = item
                    break

        if not matched_item:
            logger.warning(f"[protect-objective] Could not match objective item hint '{hint}' to any item")
            return

        logger.info(f"[protect-objective] Matched objective hint '{hint}' to item '{matched_item.name}' ({matched_item.id})")

        matched_item.hidden = True

        # Gate behind Act 2+ tasks from each role (one per role)
        roles_in_graph = set(t.assigned_role for t in graph.tasks)
        task_by_id = {t.id: t for t in graph.tasks}
        existing_prereq_ids = {(p.type, p.id) for p in matched_item.unlock_prerequisites}

        for role in roles_in_graph:
            role_tasks = sorted(
                [t for t in graph.tasks if t.assigned_role == role and t.act >= 2],
                key=lambda t: t.act, reverse=True,
            )
            if not role_tasks:
                role_tasks = [t for t in graph.tasks if t.assigned_role == role and t.prerequisites]
            if role_tasks:
                gate_task = role_tasks[0]
                key = ("task", gate_task.id)
                if key not in existing_prereq_ids:
                    matched_item.unlock_prerequisites.append(
                        Prerequisite(type="task", id=gate_task.id)
                    )
                    existing_prereq_ids.add(key)
                    logger.info(f"[protect-objective] Gated '{matched_item.name}' behind {gate_task.id} ({role})")

        # Handle starting search tasks that reference this item
        for task in graph.tasks:
            if task.type == TaskType.SEARCH.value and matched_item.id in task.search_items:
                if not task.prerequisites:
                    # Starting search task references objective item — remove it
                    task.search_items = [sid for sid in task.search_items if sid != matched_item.id]
                    logger.info(f"[protect-objective] Removed '{matched_item.name}' from starting search {task.id}")
                    if not task.search_items:
                        if self._role_can_do_minigame(task.assigned_role):
                            mg = self._pick_minigame(task.assigned_role)
                            task.type = TaskType.MINIGAME.value
                            task.minigame_id = mg
                            task.description = f"Complete {mg.replace('_', ' ')}"
                        else:
                            task.type = TaskType.INFO_SHARE.value
                            task.description = "Share intelligence with the team"

        # Propagate unlock prereqs to search tasks that reference this item
        for task in graph.tasks:
            if task.type == TaskType.SEARCH.value and matched_item.id in task.search_items:
                existing = {(p.type, p.id) for p in task.prerequisites}
                for prereq in matched_item.unlock_prerequisites:
                    key = (prereq.type, prereq.id)
                    if key not in existing and prereq.id != task.id:
                        task.prerequisites.append(
                            Prerequisite(type=prereq.type, id=prereq.id)
                        )
                        existing.add(key)

    def _enforce_narrative_ordering(self, graph: ScenarioGraph, role_ids: List[str]) -> None:
        """Ensure climax tasks (at objective location) have cross-role prerequisites.

        If a climax task has zero cross-role prereqs, inject one from a different role.
        If this invalidates a starting task (removes its zero-prereq status), promote
        the next task in the chain to become the new starting task.
        """
        obj_loc = graph.objective_location_id
        if not obj_loc:
            return

        task_by_id = {t.id: t for t in graph.tasks}
        role_code_map = {role: ROLE_CODES.get(role, role[:2].upper()) for role in role_ids}

        # Find climax tasks: tasks at the objective location
        climax_tasks = [t for t in graph.tasks if t.location == obj_loc]
        if not climax_tasks:
            return

        # Build a map of outcomes produced by each role
        role_outcomes: Dict[str, List[str]] = {}
        for t in graph.tasks:
            if t.type == TaskType.NPC_LLM.value and t.target_outcomes:
                role_outcomes.setdefault(t.assigned_role, []).extend(t.target_outcomes)

        # Also find completed tasks per role for task-type prereqs
        role_completed_tasks: Dict[str, List[str]] = {}
        for t in graph.tasks:
            role_completed_tasks.setdefault(t.assigned_role, []).append(t.id)

        for ct in climax_tasks:
            # Check if any prerequisite is from a different role
            has_cross_role = False
            for prereq in ct.prerequisites:
                if prereq.type == "task":
                    prereq_task = task_by_id.get(prereq.id)
                    if prereq_task and prereq_task.assigned_role != ct.assigned_role:
                        has_cross_role = True
                        break
                elif prereq.type == "outcome":
                    for r, oids in role_outcomes.items():
                        if r != ct.assigned_role and prereq.id in oids:
                            has_cross_role = True
                            break
                if has_cross_role:
                    break

            if has_cross_role:
                continue

            # Inject a cross-role prereq
            injected = False
            for other_role in role_ids:
                if other_role == ct.assigned_role:
                    continue
                # Prefer an outcome prereq
                outcomes = role_outcomes.get(other_role, [])
                if outcomes:
                    oid = outcomes[0]
                    ct.prerequisites.append(Prerequisite(type="outcome", id=oid,
                                                          description=f"Intel from {other_role}"))
                    logger.info(f"[narrative-ordering] Added cross-role outcome prereq '{oid}' to climax task {ct.id}")
                    injected = True
                    break
                # Fallback: require a task from the other role
                other_tasks = [tid for tid in role_completed_tasks.get(other_role, [])
                               if tid != ct.id]
                if other_tasks:
                    ct.prerequisites.append(Prerequisite(type="task", id=other_tasks[0]))
                    logger.info(f"[narrative-ordering] Added cross-role task prereq '{other_tasks[0]}' to climax task {ct.id}")
                    injected = True
                    break

            # If this task was previously a starting task (now has prereqs), fix the role's chain
            if injected and ct.id in [t.id for t in graph.tasks if not any(
                    p for p in task_by_id.get(t.id, ct).prerequisites
                    if p != ct.prerequisites[-1]  # ignore the one we just added
            )]:
                self._fix_starting_task_after_injection(graph, ct, role_ids)

    def _fix_starting_task_after_injection(self, graph: ScenarioGraph, modified_task: Task, role_ids: List[str]) -> None:
        """If adding prereqs to a task leaves its role with no starting tasks, fix it."""
        role = modified_task.assigned_role
        role_tasks = [t for t in graph.tasks if t.assigned_role == role]
        has_starting = any(not t.prerequisites for t in role_tasks)
        if has_starting:
            return

        # Find the task that chains directly from the modified task and promote it
        role_code = ROLE_CODES.get(role, role[:2].upper())
        role_tasks_sorted = sorted(role_tasks, key=lambda t: int(t.id[len(role_code):]) if t.id[len(role_code):].isdigit() else 0)

        for rt in role_tasks_sorted:
            if rt.id == modified_task.id:
                continue
            if rt.location != graph.objective_location_id:
                rt.prerequisites = []
                logger.info(f"[narrative-ordering] Promoted {rt.id} to starting task for {role}")
                return

        # If all tasks are at objective location, promote the first non-modified task
        for rt in role_tasks_sorted:
            if rt.id != modified_task.id:
                rt.prerequisites = []
                logger.info(f"[narrative-ordering] Promoted {rt.id} to starting task for {role} (fallback)")
                return

    def _ensure_npc_task_per_role(self, graph: ScenarioGraph) -> None:
        """Guarantee every role has at least one npc_llm task.

        Converts a mid-chain minigame task to npc_llm, preferring tasks whose
        location already hosts an NPC to avoid breaking movement flow.
        Runs BEFORE enrichment so the LLM gives the converted task a proper description.
        """
        if not graph.npcs:
            return

        npc_by_location: Dict[str, List[NPC]] = {}
        for npc in graph.npcs:
            npc_by_location.setdefault(npc.location, []).append(npc)

        roles_in_graph = set(t.assigned_role for t in graph.tasks)

        for role in roles_in_graph:
            role_tasks = sorted(
                [t for t in graph.tasks if t.assigned_role == role],
                key=lambda t: t.act,
            )
            if any(t.type == TaskType.NPC_LLM for t in role_tasks):
                continue

            candidates = [
                t for t in role_tasks
                if t.type == TaskType.MINIGAME
                and t != role_tasks[0]
                and t != role_tasks[-1]
            ]
            if not candidates:
                candidates = [
                    t for t in role_tasks
                    if t.type == TaskType.MINIGAME and t != role_tasks[0]
                ]
            if not candidates:
                logger.warning(f"[npc-guarantee] No convertible task for {role}")
                continue

            same_loc = [c for c in candidates if c.location in npc_by_location]
            chosen = same_loc[0] if same_loc else candidates[0]

            if chosen.location in npc_by_location:
                npc = self._pick_npc_for_role(role, npc_by_location[chosen.location])
            else:
                npc = self._pick_npc_for_role(role, graph.npcs)
                chosen.location = npc.location

            npc_outcomes = (
                [i.info_id for i in npc.information_known if i.info_id]
                + [a.action_id for a in npc.actions_available]
            )
            target = random.sample(npc_outcomes, min(1, len(npc_outcomes))) if npc_outcomes else []

            chosen.type = TaskType.NPC_LLM
            chosen.minigame_id = None
            chosen.npc_id = npc.id
            chosen.npc_name = npc.name
            chosen.npc_personality = npc.personality
            chosen.target_outcomes = target
            chosen.description = f"Talk to {npc.name}"

            logger.info(
                f"[npc-guarantee] Converted {chosen.id} ({role}) from minigame to npc_llm "
                f"with {npc.id} at {chosen.location}"
            )

    def _prune_unused_npcs(self, graph: ScenarioGraph) -> None:
        """Remove NPCs with zero task references."""
        referenced_npc_ids = set()
        for task in graph.tasks:
            if task.npc_id:
                referenced_npc_ids.add(task.npc_id)

        before = len(graph.npcs)
        pruned = [npc for npc in graph.npcs if npc.id not in referenced_npc_ids]
        graph.npcs = [npc for npc in graph.npcs if npc.id in referenced_npc_ids]
        after = len(graph.npcs)

        if pruned:
            logger.info(f"[npc-pruning] Removed {before - after} unused NPCs: {[n.name for n in pruned]}")

    def _fix_diversion_outcomes(self, graph: ScenarioGraph) -> None:
        """Ensure tasks with diversion/distraction descriptions target NPC actions, not info.

        After enrichment, task descriptions may say 'create a diversion' but target
        info outcomes. Swap to action outcomes from the same NPC when available.
        """
        diversion_keywords = {"diversion", "distract", "draw away", "scene", "commotion", "lure"}
        npc_by_id = {npc.id: npc for npc in graph.npcs}

        for task in graph.tasks:
            if task.type != TaskType.NPC_LLM.value or not task.npc_id:
                continue
            desc_lower = task.description.lower()
            if not any(kw in desc_lower for kw in diversion_keywords):
                continue

            npc = npc_by_id.get(task.npc_id)
            if not npc:
                continue

            # Check if current target_outcomes are info IDs (not action IDs)
            info_ids = {i.info_id for i in npc.information_known if i.info_id}
            action_ids = {a.action_id for a in npc.actions_available}
            current_targets = set(task.target_outcomes)

            if current_targets & info_ids and action_ids:
                new_targets = list(action_ids)[:1]
                logger.info(
                    f"[diversion-fix] Task {task.id} '{task.description[:40]}': "
                    f"swapped info targets {list(current_targets & info_ids)} → action targets {new_targets}"
                )
                task.target_outcomes = new_targets

    def _ensure_minimum_cross_role_tasks(self, tasks: List[Task], role_ids: List[str], items: List = None) -> None:
        """Guarantee at least MIN_HANDOFF handoff and MIN_INFO_SHARE info_share tasks exist.

        Candidate pool includes minigame, search, AND npc_llm dependent tasks so this
        works even when all tasks are npc_llm (e.g. Mastermind-heavy scenarios).
        Minimums match the validator's Rule 17 thresholds exactly.
        """
        MIN_HANDOFF = 3   # matches validator Rule 17 minimum
        MIN_INFO_SHARE = 2

        handoff_count = sum(1 for t in tasks if t.type == TaskType.HANDOFF.value)
        info_share_count = sum(1 for t in tasks if t.type == TaskType.INFO_SHARE.value)

        # Collect all real outcome IDs from NPC tasks (after enrichment these are real names)
        available_outcomes = []
        for t in tasks:
            if t.type == TaskType.NPC_LLM.value:
                available_outcomes.extend(t.target_outcomes)

        # Build per-role ordered task lists so we can determine which search tasks
        # PRECEDE a given handoff task. A role can only hand off items they have
        # already picked up — items from search tasks that come AFTER the handoff
        # in the chain are not yet in the player's inventory.
        items_by_id: Dict[str, "Item"] = {item.id: item for item in (items or [])}
        role_task_order: Dict[str, List[str]] = {}
        for t in tasks:
            role_task_order.setdefault(t.assigned_role, []).append(t.id)
        for role_key in role_task_order:
            role_code = ROLE_CODES.get(role_key, role_key[:2].upper())
            role_task_order[role_key].sort(
                key=lambda tid: int(tid[len(role_code):]) if tid[len(role_code):].isdigit() else 0
            )

        def _items_available_before(role: str, task_id: str) -> List[str]:
            """Return non-hidden item IDs role R will have acquired before reaching task_id.

            Only includes items from search tasks that appear earlier in the role's
            ordered task chain. Hidden items are excluded — they require prerequisites
            and can't be reliably pre-acquired for a handoff.
            """
            ordered = role_task_order.get(role, [])
            try:
                cutoff = ordered.index(task_id)
            except ValueError:
                return []
            result = []
            for earlier_id in ordered[:cutoff]:
                for t2 in tasks:
                    if t2.id == earlier_id and t2.type == TaskType.SEARCH.value:
                        for item_id in (t2.search_items or []):
                            item_obj = items_by_id.get(item_id)
                            if item_obj and not item_obj.hidden:
                                result.append(item_id)
            return result

        items_in_any_search: Set[str] = {
            item_id
            for t in tasks
            if t.type == TaskType.SEARCH.value
            for item_id in (t.search_items or [])
        }

        # Items already claimed by a handoff task (from the initial graph build)
        items_in_handoffs: Set[str] = {
            t.handoff_item for t in tasks
            if t.type == TaskType.HANDOFF.value and t.handoff_item
        }

        # Candidates: dependent tasks (have prerequisites), not escape tasks.
        # Include npc_llm so we can always find candidates even in mastermind-heavy scenarios,
        # but protect the last npc_llm task for any role (every role needs at least one).
        npc_count_by_role: Dict[str, int] = {}
        for t in tasks:
            if t.type == TaskType.NPC_LLM.value:
                npc_count_by_role[t.assigned_role] = npc_count_by_role.get(t.assigned_role, 0) + 1

        candidates = [
            t for t in tasks
            if t.prerequisites
            and t.type in (TaskType.MINIGAME.value, TaskType.SEARCH.value, TaskType.NPC_LLM.value)
            and not getattr(t, "_is_escape", False)
            and not (t.type == TaskType.NPC_LLM.value and npc_count_by_role.get(t.assigned_role, 0) <= 1)
        ]

        # Shuffle to vary which tasks get converted across runs
        random.shuffle(candidates)
        idx = 0

        while handoff_count < MIN_HANDOFF and idx < len(candidates):
            t = candidates[idx]
            role = t.assigned_role
            other_roles = [r for r in role_ids if r != role]
            if not other_roles:
                idx += 1
                continue

            # Items in OTHER roles' search tasks — grabbing these would cause a conflict
            # because the other role will pick up the item first, leaving none for us.
            other_role_search_items: Set[str] = {
                item_id
                for t2 in tasks
                if t2.assigned_role != role and t2.type == TaskType.SEARCH.value
                for item_id in (t2.search_items or [])
            }

            # Only items the role picked up from search tasks BEFORE this task.
            # The player must actually have the item in inventory to hand it off.
            role_pool = [
                item_id for item_id in _items_available_before(role, t.id)
                if item_id not in items_in_handoffs
                and item_id not in other_role_search_items
            ]

            if not role_pool:
                logger.info(f"[cross-role] No acquirable item for {role} handoff — skipping {t.id}")
                idx += 1
                continue

            if t.type == TaskType.NPC_LLM.value and npc_count_by_role.get(role, 0) <= 1:
                idx += 1
                continue

            chosen_item = random.choice(role_pool)
            items_in_handoffs.add(chosen_item)

            if t.type == TaskType.NPC_LLM.value:
                npc_count_by_role[role] = npc_count_by_role.get(role, 0) - 1

            t.type = TaskType.HANDOFF.value
            t.handoff_to_role = random.choice(other_roles)
            t.handoff_item = chosen_item
            t.search_items = []
            t.npc_id = None
            t.npc_name = None
            t.minigame_id = None
            t.target_outcomes = []
            t.description = f"Hand off to {t.handoff_to_role.replace('_', ' ')}"
            handoff_count += 1
            candidates.pop(idx)
            logger.info(f"[cross-role] Converted {t.id} ({role}) to handoff → {t.handoff_to_role} (item: {t.handoff_item})")

        while info_share_count < MIN_INFO_SHARE and idx < len(candidates):
            if available_outcomes:
                t = candidates[idx]
                if t.type == TaskType.NPC_LLM.value and npc_count_by_role.get(t.assigned_role, 0) <= 1:
                    idx += 1
                    continue
                oid = random.choice(available_outcomes)
                if t.type == TaskType.NPC_LLM.value:
                    npc_count_by_role[t.assigned_role] = npc_count_by_role.get(t.assigned_role, 0) - 1
                # For npc_llm → info_share: keep the prerequisite chain, clear NPC fields
                t.type = TaskType.INFO_SHARE.value
                t.info_description = f"Information about {oid}"
                t.npc_id = None
                t.npc_name = None
                t.minigame_id = None
                t.target_outcomes = []
                t.description = "Share intelligence with the team"
                # Ensure the outcome is an explicit prerequisite for Rule 39 tracing
                if oid not in [p.id for p in t.prerequisites]:
                    t.prerequisites.append(Prerequisite(type="outcome", id=oid))
                info_share_count += 1
                candidates.pop(idx)
                logger.info(f"[cross-role] Converted {t.id} ({t.assigned_role}) to info_share (outcome: {oid})")
            else:
                idx += 1

    def _ensure_cross_role_chain(self, tasks: List[Task]) -> None:
        """Guarantee at least one outcome flows from one role's NPC task to a different role's prerequisite.

        If no such chain exists after generation, inject one by adding an Outcome prerequisite
        to the first eligible dependent task of a different role. This ensures Rule 39 passes.
        """
        # Map: outcome_id -> set of roles that learned it via NPC_LLM target_outcomes
        outcome_learned_by: Dict[str, Set[str]] = {}
        for t in tasks:
            if t.type == TaskType.NPC_LLM.value:
                for oid in t.target_outcomes:
                    outcome_learned_by.setdefault(oid, set()).add(t.assigned_role)

        if not outcome_learned_by:
            return  # No NPC outcomes exist — nothing to chain

        # Map: outcome_id -> set of roles that already require it as a prerequisite
        outcome_required_by: Dict[str, Set[str]] = {}
        for t in tasks:
            for prereq in t.prerequisites:
                if prereq.type == "outcome":
                    outcome_required_by.setdefault(prereq.id, set()).add(t.assigned_role)

        # Check if a cross-role chain already exists
        for oid, learning_roles in outcome_learned_by.items():
            requiring_roles = outcome_required_by.get(oid, set())
            for lr in learning_roles:
                for rr in requiring_roles:
                    if lr != rr:
                        return  # Chain already exists — nothing to do

        # No chain found — inject one. Pick the first outcome and find a dependent
        # task for a different role to add it to.
        for oid, learning_roles in outcome_learned_by.items():
            for learning_role in learning_roles:
                # Find a dependent task (has prerequisites) assigned to a DIFFERENT role
                candidates = [
                    t for t in tasks
                    if t.assigned_role != learning_role
                    and t.prerequisites
                    and t.type not in (TaskType.HANDOFF.value, TaskType.INFO_SHARE.value)
                    and oid not in [p.id for p in t.prerequisites]
                ]
                if candidates:
                    target = candidates[0]
                    target.prerequisites.append(
                        Prerequisite(type="outcome", id=oid,
                                     description=f"Received intel from {learning_role}")
                    )
                    logger.info(
                        f"[cross-role] Injected Outcome `{oid}` (from {learning_role}) "
                        f"as prerequisite on {target.id} ({target.assigned_role})"
                    )
                    return  # One chain is enough

    def _append_escape_tasks(
        self,
        tasks: List[Task],
        role_ids: List[str],
        locations: List[Location],
    ) -> List[Task]:
        """Append a final escape task per role after the main graph is complete.

        Each escape task:
        - Prerequisites: the last task in that role's existing chain
        - Location: the first location (entry point becomes the exit)
        - Type: search (all roles can do this; enrichment rewrites it as extraction)
        - Marked with _is_escape=True so the enrichment prompt uses extraction narrative
        """
        exit_location = locations[0].id if locations else "any"
        tasks_by_role: Dict[str, List[Task]] = {}
        for t in tasks:
            tasks_by_role.setdefault(t.assigned_role, []).append(t)

        escape_tasks = []
        for role in role_ids:
            role_code = ROLE_CODES.get(role, role[:2].upper())
            role_tasks = tasks_by_role.get(role, [])
            # Find the last task in the role's chain (highest task number)
            if role_tasks:
                last_task = max(role_tasks, key=lambda t: t.id)
                prereq = [Prerequisite(type="task", id=last_task.id)]
                escape_task_id = f"{role_code}{len(role_tasks) + 1}"
            else:
                prereq = []
                escape_task_id = f"{role_code}1"

            escape_task = Task(
                id=escape_task_id,
                type=TaskType.SEARCH.value,
                description=f"Escape with the crew",
                assigned_role=role,
                location=exit_location,
                prerequisites=prereq,
                status="locked",
                search_items=[],
            )
            # Tag for enrichment prompt to write extraction narrative
            object.__setattr__(escape_task, "_is_escape", True) if False else None
            escape_task.__dict__["_is_escape"] = True
            escape_tasks.append(escape_task)

        return tasks + escape_tasks

    def _get_all_npc_outcomes(self, npcs: List[NPC]) -> List[str]:
        """Get all outcome IDs from all NPCs"""
        outcomes = []
        for npc in npcs:
            for info in npc.information_known:
                if info.info_id:
                    outcomes.append(info.info_id)
            for action in npc.actions_available:
                outcomes.append(action.action_id)
        return outcomes
    
    def _populate_search_tasks(self, tasks: List[Task], items: List[Item]) -> None:
        """Populate search tasks with items from their locations"""
        
        # Build location -> items mapping
        items_by_location = {}
        for item in items:
            if item.location not in items_by_location:
                items_by_location[item.location] = []
            items_by_location[item.location].append(item.id)
        
        # Track which items have been assigned
        assigned_items: Set[str] = set()
        
        # Populate search tasks
        for task in tasks:
            if task.type == TaskType.SEARCH.value:
                location_items = items_by_location.get(task.location, [])
                # Only use items that haven't been assigned to another task
                available_items = [item_id for item_id in location_items if item_id not in assigned_items]
                
                if available_items:
                    # Assign 1-2 items from this location
                    num_items = min(random.randint(1, 2), len(available_items))
                    selected_items = random.sample(available_items, num_items)
                    task.search_items = selected_items
                    assigned_items.update(selected_items)
    
    def _weighted_choice(self, distribution: Dict[str, float]) -> str:
        """Choose a random item based on weighted distribution"""
        items = list(distribution.keys())
        weights = list(distribution.values())
        return random.choices(items, weights=weights, k=1)[0]
    
    def _generate_objective(self, scenario_id: str) -> str:
        """Generate objective based on scenario type"""
        if "museum" in scenario_id:
            return "Steal the priceless artifact from the museum vault"
        elif "bank" in scenario_id:
            return "Infiltrate the bank and access the vault"
        elif "office" in scenario_id:
            return "Steal confidential documents from the executive suite"
        elif "mansion" in scenario_id:
            return "Break into the panic room and retrieve the hidden assets"
        elif "casino" in scenario_id:
            return "Crack the casino vault and walk out with the chips"
        elif "train" in scenario_id:
            return "Board the armored train and steal the guarded cargo"
        elif "lab" in scenario_id or "research" in scenario_id:
            return "Extract the prototype from the secure research facility"
        elif "art" in scenario_id or "gallery" in scenario_id:
            return "Swap the famous painting with a convincing forgery"
        elif "police" in scenario_id or "evidence" in scenario_id:
            return "Recover the evidence from the police station before it's processed"
        elif "prison" in scenario_id or "detention" in scenario_id:
            return "Extract the target from custody without triggering a lockdown"
        elif "dock" in scenario_id or "ship" in scenario_id or "port" in scenario_id:
            return "Locate and retrieve the cargo from the guarded shipping yard"
        else:
            return "Complete the heist successfully"


def _generate_setting_with_llm(
    scenario_id: str,
    role_ids: List[str],
    config: "GeneratorConfig",
) -> Optional[Dict]:
    """
    Ask the LLM to invent the physical setting for this heist: locations, objective,
    and contextual NPC placement.

    Returns a dict with 'locations', 'objective', and 'npc_placement', or None on failure.
    Locations and NPC placement are creative and specific to this scenario run.
    """
    try:
        from config import GEMINI_API_KEY, GEMINI_EXPERIENCE_MODEL
        import google.generativeai as genai
        genai.configure(api_key=GEMINI_API_KEY)
        model = genai.GenerativeModel(
            model_name=GEMINI_EXPERIENCE_MODEL,
            generation_config={"temperature": 1.0, "response_mime_type": "application/json"}
        )
    except Exception as e:
        logger.warning(f"[setting] LLM unavailable, using fallback locations: {e}")
        return None

    location_count = random.randint(*config.location_count)
    roles_str = ", ".join(role_ids)
    scenario_name = scenario_id.replace("_", " ")

    # Fixed NPC archetypes that the generator always uses
    npc_archetypes = [
        "security_guard", "janitor", "curator",
        "receptionist", "it_specialist", "manager"
    ]
    npc_archetypes_str = ", ".join(npc_archetypes)

    prompt = f"""You are a creative heist game designer. Invent a vivid, specific setting for this heist.

SCENARIO: {scenario_name}
ROLES: {roles_str}
NUMBER OF LOCATIONS: {location_count}

Design {location_count} distinct locations the players will move through — from entry point to final objective.
Make them creative, atmospheric, and specific to the scenario (not generic). Each location should feel like
a real place with character. IDs must be snake_case, unique, and concise.

Also write a single compelling objective sentence (what the crew is trying to accomplish).

Identify the FINAL TARGET location (vault, safe room, server room — where the climax happens) and the
physical object the crew is stealing or retrieving.

Finally, for each NPC archetype below, assign the most contextually appropriate location ID from your list.
Place people where they would realistically work: a security_guard at an entrance or checkpoint, a janitor
in maintenance or back corridors, a curator near the exhibit or vault, a manager in an office, etc.

NPC archetypes to place: {npc_archetypes_str}

Return ONLY this JSON:
{{
  "objective": "One punchy sentence describing the heist goal",
  "objective_location_id": "the snake_case location_id where the final target/climax happens",
  "objective_item_hint": "Short name of the physical object being stolen (e.g. 'The Star of Lyra diamond')",
  "locations": [
    {{
      "id": "snake_case_id",
      "name": "Display Name",
      "category": "Interior or Exterior label",
      "description": "One atmospheric sentence describing the space",
      "visual": "Short visual prompt for image generation (10-15 words)"
    }}
  ],
  "npc_placement": {{
    "security_guard": "location_id_from_above",
    "janitor": "location_id_from_above",
    "curator": "location_id_from_above",
    "receptionist": "location_id_from_above",
    "it_specialist": "location_id_from_above",
    "manager": "location_id_from_above"
  }}
}}"""

    try:
        response = model.generate_content(prompt)
        data = json.loads(response.text)
        locs = data.get("locations", [])
        if not locs:
            return None
        logger.info(
            f"[setting] LLM generated {len(locs)} locations for {scenario_id} "
            f"with {len(data.get('npc_placement', {}))} NPC placements"
        )
        return data
    except Exception as e:
        logger.warning(f"[setting] LLM setting generation failed, using fallback: {e}")
        return None


def _clean_llm_json(text: str) -> str:
    """Strip markdown code fences and fix common LLM JSON syntax issues."""
    import re as _re
    text = text.strip()
    # Strip ```json ... ``` or ``` ... ``` fences
    if text.startswith("```"):
        lines = text.split("\n")
        text = "\n".join(lines[1:])  # drop opening fence line
        if text.rstrip().endswith("```"):
            text = text.rstrip()[:-3].rstrip()
    # Remove trailing commas before } or ] (most common LLM mistake)
    text = _re.sub(r',(\s*[}\]])', r'\1', text)
    return text.strip()


def _assign_acts(tasks: List["Task"]) -> None:
    """Assign act numbers (1-3) to tasks based on prerequisite depth.

    Act 1 (Infiltration): tasks at depth 0-1
    Act 2 (Execution): tasks in the middle of chains
    Act 3 (Extraction): tasks at the deepest level / escape tasks
    """
    depth: Dict[str, int] = {}
    for t in tasks:
        depth[t.id] = 0

    changed = True
    while changed:
        changed = False
        for t in tasks:
            for prereq in t.prerequisites:
                if prereq.type == "task" and prereq.id in depth:
                    new_depth = depth[prereq.id] + 1
                    if new_depth > depth[t.id]:
                        depth[t.id] = new_depth
                        changed = True

    if not depth:
        return

    max_depth = max(depth.values()) if depth else 0
    for t in tasks:
        is_escape = getattr(t, "__dict__", {}).get("_is_escape", False)
        d = depth.get(t.id, 0)
        if is_escape or (max_depth > 2 and d >= max_depth):
            t.act = 3
        elif max_depth <= 2:
            t.act = 2 if d > 0 else 1
        else:
            third = max_depth / 3.0
            if d < third:
                t.act = 1
            elif d < 2 * third:
                t.act = 2
            else:
                t.act = 3


def _detect_cycles_raw(tasks: List["Task"]) -> List[str]:
    """Return a list of cycle descriptions found in the raw task prerequisite graph.

    Uses DFS with a colour-marking algorithm (white/grey/black). Only follows
    task-type prerequisites (not item/outcome edges which can't form cycles).
    Called BEFORE LLM enrichment so cycles are caught on the cheap raw graph.
    """
    task_map = {t.id: t for t in tasks}
    WHITE, GREY, BLACK = 0, 1, 2
    colour = {tid: WHITE for tid in task_map}
    cycles: List[str] = []

    def dfs(node_id: str, path: List[str]) -> None:
        colour[node_id] = GREY
        path.append(node_id)
        task = task_map.get(node_id)
        if task:
            for prereq in task.prerequisites:
                if prereq.type != "task" or prereq.id not in task_map:
                    continue
                if colour[prereq.id] == GREY:
                    # Found a back-edge → cycle
                    cycle_start = path.index(prereq.id)
                    cycle_path = " -> ".join(path[cycle_start:] + [prereq.id])
                    cycles.append(cycle_path)
                elif colour[prereq.id] == WHITE:
                    dfs(prereq.id, path)
        path.pop()
        colour[node_id] = BLACK

    for tid in list(task_map):
        if colour[tid] == WHITE:
            dfs(tid, [])

    return cycles


def _enrich_graph_with_llm(graph: ScenarioGraph, role_ids: List[str], progress_fn=None) -> None:
    """
    Replace placeholder names/descriptions with scenario-specific content via two LLM calls:
      1. Items + tasks (fast, compact)
      2. Full NPC profiles (personality, relationships, information_known with named IDs,
         actions_available with named IDs, 3 cover story options each)
    Mutates the graph in-place. Silently falls back to placeholders if a call fails.
    """
    try:
        from config import GEMINI_API_KEY, GEMINI_EXPERIENCE_MODEL
        import google.generativeai as genai
        genai.configure(api_key=GEMINI_API_KEY)
        model = genai.GenerativeModel(
            model_name=GEMINI_EXPERIENCE_MODEL,
            generation_config={"temperature": 0.8, "response_mime_type": "application/json"}
        )
    except Exception as e:
        logger.warning(f"LLM enrichment skipped (import failed): {e}")
        return

    _p = progress_fn or (lambda msg: None)

    scenario_id = graph.scenario_id
    scenario_name = scenario_id.replace("_", " ")
    location_names = {loc.id: loc.name for loc in graph.locations}
    roles_str = ", ".join(role_ids)
    locations_str = ", ".join(location_names.values())

    # --- Call 1: Locations + Items + tasks ---
    locations_ctx = [
        {"id": loc.id, "name": loc.name, "category": loc.category, "description": loc.description}
        for loc in graph.locations
    ]
    obj_loc = getattr(graph, 'objective_location_id', None)
    obj_hint = getattr(graph, 'objective_item_hint', None)
    tagged_objective = False
    items_ctx = []
    for item in graph.items:
        entry = {"id": item.id, "location": location_names.get(item.location, item.location), "hidden": item.hidden}
        if obj_hint and obj_loc and item.location == obj_loc and not tagged_objective:
            entry["is_objective_target"] = True
            entry["name_hint"] = obj_hint
            tagged_objective = True
        items_ctx.append(entry)
    tasks_ctx = [
        {"id": t.id, "type": t.type, "role": t.assigned_role, "location": location_names.get(t.location, t.location),
         "npc_id": t.npc_id, "is_escape": getattr(t, "_is_escape", False)}
        for t in graph.tasks
    ]

    items_tasks_prompt = f"""You are a heist game writer. Given the structure below, write compelling names and descriptions.

SCENARIO: {scenario_name}
ROLES: {roles_str}

LOCATIONS (give each a vivid name specific to this scenario, a one-sentence atmospheric description, and a detailed visual prompt for image generation — 20-30 words describing the space, lighting, key objects, and mood):
{json.dumps(locations_ctx, indent=2)}

ITEMS (give each a name, short description, and a visual description for image generation).
IMPORTANT: The item marked "is_objective_target" is the heist's prize. Name it to match or closely reference its "name_hint".
{json.dumps(items_ctx, indent=2)}

TASKS (give each a short action-oriented description, 8-15 words; escape tasks should read as extraction/getaway narrative):
{json.dumps(tasks_ctx, indent=2)}

Return ONLY this JSON (no markdown):
{{
  "locations": [{{"id": "loc_id", "name": "Vivid Location Name", "description": "One atmospheric sentence", "visual": "Detailed visual prompt for image gen, 20-30 words"}}],
  "items": [{{"id": "item_1", "name": "...", "description": "...", "visual": "..."}}],
  "tasks": [{{"id": "MM1", "description": "..."}}]
}}"""

    _p(f"Enriching locations, items, and tasks via LLM ({len(graph.locations)} locations, {len(graph.items)} items, {len(graph.tasks)} tasks)...")
    try:
        response = model.generate_content(items_tasks_prompt)
        data = json.loads(_clean_llm_json(response.text))

        loc_map = {l["id"]: l for l in data.get("locations", [])}
        for loc in graph.locations:
            if loc.id in loc_map:
                enriched = loc_map[loc.id]
                loc.name = enriched.get("name", loc.name)
                loc.description = enriched.get("description", loc.description)
                loc.visual = enriched.get("visual", loc.visual)

        item_map = {i["id"]: i for i in data.get("items", [])}
        for item in graph.items:
            if item.id in item_map:
                enriched = item_map[item.id]
                item.name = enriched.get("name", item.name)
                item.description = enriched.get("description", item.description)
                item.visual = enriched.get("visual", item.visual)

        task_map = {t["id"]: t for t in data.get("tasks", [])}
        for task in graph.tasks:
            if task.id in task_map:
                task.description = task_map[task.id].get("description", task.description)

        logger.info(f"[enrichment] Enriched {len(loc_map)} locations, {len(item_map)} items, {len(task_map)} tasks")
        _p(f"Enriched: {len(loc_map)} locations, {len(item_map)} items, {len(task_map)} tasks")
    except Exception as e:
        logger.warning(f"[enrichment] Locations/items/tasks LLM call failed: {e}")
        _p(f"Warning: enrichment failed ({e}), using placeholders")

    # --- Call 2: Full NPC profiles ---
    # Build per-NPC task context so the LLM knows what each NPC needs to provide
    npc_task_ctx: Dict[str, List[str]] = {}
    for t in graph.tasks:
        if t.type == "npc_llm" and t.npc_id:
            npc_task_ctx.setdefault(t.npc_id, []).append(
                f"{t.id} ({t.assigned_role}): {t.description}"
            )
    # NPC roster summary for cross-references in relationships
    npc_roster = [
        {"id": n.id, "role": n.role, "location": location_names.get(n.location, n.location)}
        for n in graph.npcs
    ]
    npcs_ctx = [
        {
            "id": npc.id,
            "role": npc.role,
            "location": location_names.get(npc.location, npc.location),
            "tasks_targeting_this_npc": npc_task_ctx.get(npc.id, []),
        }
        for npc in graph.npcs
    ]

    npc_prompt = f"""You are a heist game character writer. Create rich, grounded NPC profiles for this scenario.

SCENARIO: {scenario_name}
SETTING OBJECTIVE: {graph.objective}
PLAYER ROLES: {roles_str}
ALL LOCATIONS: {locations_str}
ALL NPCS (for cross-references): {json.dumps(npc_roster)}

For each NPC below, write a complete profile. The NPC must feel like a real person embedded in this specific scenario.

RULES:
- `personality`: 2-3 sentences. Grounded in their job, location, and emotional state right now.
- `relationships`: 1-2 sentences cross-referencing other NPCs by name. How do they know each other?
- `story_context`: 1 sentence. What is their role in tonight's events?
- `information_known`: Real, specific facts this NPC knows about the heist target. Each must have a
  named snake_case `id` that tasks can reference as a target outcome or prerequisite.
  Include 1-3 HIGH/MEDIUM/LOW items. Make the descriptions concrete (names, locations, times, codes).
  CRITICAL: Each item MUST include:
    - `secret_value`: EXACT concrete data the NPC would reveal (e.g., "7-4-9-2", "2.5 kHz", "Marco Bianchi", "10:45 PM").
    - `verification_keywords`: 2-4 SHORT tokens that MUST appear in the NPC's response for it to count
      as a reveal. Choose distinctive, hard-to-paraphrase words (numbers, proper nouns, specific terms).
      Example: for secret "Password is 'Chronos2024!'" → ["chronos2024", "password"].
    - `trigger_questions`: 2-3 short example questions that should qualify as "directly asked" about
      this topic. Example: ["What's the password?", "How do I log in?", "Is there a code?"].
- `actions_available`: What can players convince this NPC to DO? Each has a named snake_case `id`.
  0-2 items. If none, return empty array. Each action MUST include:
    - `secret_value`: Specific commitment (e.g., "Will disable east wing cameras at 10:45 PM for 3 minutes").
    - `verification_keywords`: 2-4 tokens the NPC must say when agreeing (e.g., ["10:45", "cameras", "east"]).
    - `trigger_questions`: 2-3 example asks (e.g., ["Can you cover for me?", "Will you kill the cameras?"]).
- `cover_options`: Exactly 3 player cover identities. Each has:
    - `cover_id`: short label.
    - `description`: one-sentence cover the player uses.
    - `npc_reaction`: short pacing hint (do not address the player in 2nd person).
    - `suspicion_level`: integer 0-5. 0 = NPC fully trusts this cover. 5 = instantly suspicious.
      At least ONE cover should be 0-1 (clearly best), one should be 2-3 (workable), one should be 3-5 (risky).
    - `strengths`: 2-3 topics this cover makes NATURAL to ask about without raising flags.
    - `red_flags`: 2-3 topics that would immediately BLOW this cover if the player asked about them.

NPCS TO PROFILE:
{json.dumps(npcs_ctx, indent=2)}

Return ONLY this JSON (no markdown):
{{
  "npcs": [
    {{
      "id": "security_guard",
      "name": "First Last",
      "gender": "male|female|person",
      "ethnicity": "...",
      "age": 45,
      "clothing": "...",
      "expression": "...",
      "attitude": "...",
      "details": "Small physical detail (prop, accessory, posture)",
      "personality": "...",
      "relationships": "...",
      "story_context": "...",
      "information_known": [
        {{"id": "snake_case_outcome_id", "confidence": "HIGH", "description": "What the NPC knows about...", "secret_value": "The exact code/frequency/name/time", "verification_keywords": ["token1", "token2"], "trigger_questions": ["Example player question?", "Another natural ask?"]}}
      ],
      "actions_available": [
        {{"id": "snake_case_action_id", "confidence": "HIGH", "description": "What they do when convinced...", "secret_value": "Specific commitment details", "verification_keywords": ["token1", "token2"], "trigger_questions": ["Can you...?", "Would you...?"]}}
      ],
      "cover_options": [
        {{"cover_id": "label", "description": "Player's cover identity sentence", "npc_reaction": "Short pacing hint", "suspicion_level": 2, "strengths": ["topic1", "topic2"], "red_flags": ["topic1", "topic2"]}}
      ]
    }}
  ]
}}"""

    def _try_parse_npc_response(raw_text: str) -> Optional[Dict]:
        """Try to parse NPC profile response, cleaning common LLM JSON issues."""
        try:
            return json.loads(_clean_llm_json(raw_text))
        except json.JSONDecodeError:
            return None

    npc_names = [npc.id for npc in graph.npcs]
    _p(f"Building full NPC profiles via LLM ({len(npc_names)} NPCs: {', '.join(npc_names)})...")

    data = None
    for attempt in range(2):
        try:
            if attempt > 0:
                _p(f"  Retrying NPC profile call (attempt {attempt+1}/2)...")
            response = model.generate_content(npc_prompt)
            data = _try_parse_npc_response(response.text)
            if data:
                break
            logger.warning(f"[enrichment] NPC JSON parse failed (attempt {attempt+1}/2), retrying...")
        except Exception as e:
            logger.warning(f"[enrichment] NPC LLM call error (attempt {attempt+1}/2): {e}")

    if not data:
        logger.warning(f"[enrichment] NPC profile call failed after 2 attempts, keeping placeholders")
        _p(f"Warning: NPC profile enrichment failed after 2 attempts, using placeholders")
        return

    try:
        npc_map = {n["id"]: n for n in data.get("npcs", [])}
        for npc in graph.npcs:
            enriched = npc_map.get(npc.id)
            if not enriched:
                continue

            npc.name = enriched.get("name", npc.name)
            npc.gender = enriched.get("gender", npc.gender)
            npc.ethnicity = enriched.get("ethnicity", npc.ethnicity)
            npc.age = int(enriched.get("age", npc.age))
            npc.clothing = enriched.get("clothing", npc.clothing)
            npc.expression = enriched.get("expression", npc.expression)
            npc.attitude = enriched.get("attitude", npc.attitude)
            npc.details = enriched.get("details", npc.details)
            npc.personality = enriched.get("personality", npc.personality)
            npc.relationships = enriched.get("relationships", npc.relationships)
            npc.story_context = enriched.get("story_context", npc.story_context)

            npc.information_known = [
                NPCInfoItem(
                    info_id=info.get("id"),
                    confidence=info.get("confidence", "MEDIUM"),
                    description=info.get("description", ""),
                    secret_value=info.get("secret_value"),
                    verification_keywords=info.get("verification_keywords") or [],
                    trigger_questions=info.get("trigger_questions") or [],
                )
                for info in enriched.get("information_known", [])
            ]
            npc.actions_available = [
                NPCAction(
                    action_id=action.get("id", "action"),
                    confidence=action.get("confidence", "MEDIUM"),
                    description=action.get("description", ""),
                    secret_value=action.get("secret_value"),
                    verification_keywords=action.get("verification_keywords") or [],
                    trigger_questions=action.get("trigger_questions") or [],
                )
                for action in enriched.get("actions_available", [])
            ]
            npc.cover_options = [
                NPCCoverOption(
                    cover_id=cover.get("cover_id", f"cover_{i}"),
                    description=cover.get("description", ""),
                    npc_reaction=cover.get("npc_reaction", ""),
                    suspicion_level=int(cover.get("suspicion_level", 2)),
                    strengths=cover.get("strengths") or [],
                    red_flags=cover.get("red_flags") or [],
                )
                for i, cover in enumerate(enriched.get("cover_options", []))
            ]

            # Re-wire npc_llm tasks to use enriched outcome IDs.
            # Each task gets exactly ONE outcome so conversations are focused.
            if npc.information_known:
                info_ids = {i.info_id for i in npc.information_known if i.info_id}
                action_ids = {a.action_id for a in npc.actions_available if a.action_id}
                real_ids = list(info_ids) + list(action_ids)
                if real_ids:
                    npc_tasks = [t for t in graph.tasks if t.type == "npc_llm" and t.npc_id == npc.id]
                    diversion_kw = {"divert", "divers", "distract", "draw away", "commotion", "lure", "scene"}
                    for i, task in enumerate(npc_tasks):
                        # Round-robin: each task gets one unique outcome
                        outcome_idx = i % len(real_ids)
                        outcome_id = real_ids[outcome_idx]
                        task.target_outcomes = [outcome_id]

                        # Tag conversation_type based on outcome class + task description
                        desc_lower = (task.description or "").lower()
                        detail_lower = (task.detail_description or "").lower()
                        combined = desc_lower + " " + detail_lower
                        if outcome_id in action_ids:
                            if any(kw in combined for kw in diversion_kw):
                                task.conversation_type = "diversion"
                            else:
                                task.conversation_type = "persuasion"
                        else:
                            task.conversation_type = "extraction"

        logger.info(f"[enrichment] Enriched {len(npc_map)} NPCs with full profiles")
        enriched_names = [npc.name for npc in graph.npcs if npc.name != npc.id]
        _p(f"NPC profiles complete: {', '.join(enriched_names) if enriched_names else f'{len(npc_map)} NPCs enriched'}")
    except Exception as e:
        logger.warning(f"[enrichment] NPC profile application failed: {e}")
        _p(f"Warning: NPC profile application failed ({e})")


def _enrich_narrative_with_llm(graph: "ScenarioGraph", role_ids: List[str], progress_fn=None) -> None:
    """3rd LLM enrichment call: narrative layer.

    Produces briefing, narrative_beats, and per-task detail_description
    and completion_flavor. Mutates the graph in-place.
    """
    try:
        from config import GEMINI_API_KEY, GEMINI_EXPERIENCE_MODEL
        import google.generativeai as genai
        genai.configure(api_key=GEMINI_API_KEY)
        model = genai.GenerativeModel(
            model_name=GEMINI_EXPERIENCE_MODEL,
            generation_config={"temperature": 0.9, "response_mime_type": "application/json"}
        )
    except Exception as e:
        logger.warning(f"[narrative] LLM unavailable, skipping narrative enrichment: {e}")
        return

    _p = progress_fn or (lambda msg: None)

    ACT_NAMES = {1: "Infiltration", 2: "Execution", 3: "Extraction"}
    scenario_name = graph.scenario_id.replace("_", " ")
    location_names = {loc.id: loc.name for loc in graph.locations}
    roles_str = ", ".join(role_ids)
    npc_names = {npc.id: npc.name for npc in graph.npcs}

    tasks_ctx = [
        {
            "id": t.id,
            "act": t.act,
            "act_name": ACT_NAMES.get(t.act, "?"),
            "type": t.type,
            "role": t.assigned_role,
            "description": t.description,
            "location": location_names.get(t.location, t.location),
            "npc_name": npc_names.get(t.npc_id, "") if t.npc_id else "",
            "prereqs": [p.id for p in t.prerequisites if p.type == "task"],
        }
        for t in graph.tasks
    ]

    prompt = f"""You are a heist game narrative writer. Write the story layer for this heist scenario.

SCENARIO: {scenario_name}
OBJECTIVE: {graph.objective}
ROLES: {roles_str}
LOCATIONS: {", ".join(location_names.values())}

TASK GRAPH (in execution order):
{json.dumps(tasks_ctx, indent=2)}

Write the following. Use second person ("you", "your earpiece crackles"). Reference teammates
by role name (e.g. "the Hacker"), never by player name. NEVER reveal puzzle solutions, codes,
or task mechanics. Escalate tension across acts.

1. BRIEFING: A team briefing delivered before the heist starts.
   - "overview": 2-3 dramatic sentences setting the scene for all players.
   - "role_briefings": A dict mapping each role_id to 2-3 sentences explaining
     that role's part of the plan and how they depend on teammates.

2. NARRATIVE BEATS: 6-10 story moments broadcast to all players at key moments.
   Each beat has:
   - "trigger": one of "game_start", "task_completed:<task_id>", "all_tasks_complete"
   - "text": 1-2 atmospheric sentences. Earpiece chatter, environmental cues, tension escalation.
   Include at least: 1 game_start beat, 2-3 mid-heist beats tied to important tasks, 1 all_tasks_complete beat.

3. PER-TASK NARRATIVE: For EACH task, provide:
   - "detail_description": 2-3 sentences setting the scene at the location.
     Add stakes and tension. Do NOT repeat the task instruction.
   - "completion_flavor": 1-2 sentences broadcast to OTHER players when this task
     completes, framed as earpiece radio chatter. E.g. "Earpiece: 'Hacker's in the
     system. Safe Cracker, you're up.'"

Return ONLY this JSON (no markdown):
{{
  "briefing": {{
    "overview": "...",
    "role_briefings": {{{", ".join(f'"{r}": "..."' for r in role_ids)}}}
  }},
  "narrative_beats": [
    {{"trigger": "game_start", "text": "..."}},
    {{"trigger": "task_completed:XX1", "text": "..."}},
    {{"trigger": "all_tasks_complete", "text": "..."}}
  ],
  "tasks": [
    {{"id": "XX1", "detail_description": "...", "completion_flavor": "..."}}
  ]
}}"""

    _p(f"Writing narrative layer via LLM (briefing, beats, task flavor)...")

    try:
        response = model.generate_content(prompt)
        data = json.loads(_clean_llm_json(response.text))

        if "briefing" in data:
            graph.briefing = data["briefing"]
            logger.info(f"[narrative] Briefing generated with {len(data['briefing'].get('role_briefings', {}))} role briefs")

        if "narrative_beats" in data:
            graph.narrative_beats = data["narrative_beats"]
            logger.info(f"[narrative] {len(graph.narrative_beats)} narrative beats generated")

        task_map = {t["id"]: t for t in data.get("tasks", [])}
        enriched_count = 0
        for task in graph.tasks:
            if task.id in task_map:
                t_data = task_map[task.id]
                task.detail_description = t_data.get("detail_description", task.detail_description)
                task.completion_flavor = t_data.get("completion_flavor", task.completion_flavor)
                enriched_count += 1

        _p(f"Narrative layer complete: briefing, {len(graph.narrative_beats)} beats, {enriched_count} task flavors")
    except Exception as e:
        logger.warning(f"[narrative] Narrative LLM call failed: {e}")
        _p(f"Warning: narrative enrichment failed ({e}), skipping")


def generate_scenario_graph(
    scenario_id: str,
    role_ids: List[str],
    config: GeneratorConfig = None,
    progress_fn: Optional[callable] = None,
) -> ScenarioGraph:
    """Main entry point for procedural graph generation.

    Args:
        progress_fn: Optional callable(msg: str) invoked at each major step.
                     Useful for streaming progress to a UI during long LLM calls.
    """
    generator = ProceduralGraphGenerator(config)
    graph = generator.generate(scenario_id, role_ids, progress_fn=progress_fn)
    return graph
