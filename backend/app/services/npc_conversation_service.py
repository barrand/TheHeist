"""
NPC Conversation Service — Rapport Mechanic

Core concept: Rapport is a resource the player builds (via good cover conversation)
and spends (via probing for objective information). The NPC reveals secrets only
when rapport is high enough AND the player asks the right question.

Quick responses are generated along a spectrum:
  - Rapport builder  (+rapport, no objective progress)
  - Subtle steer     (neutral rapport, mild objective progress)
  - Direct probe     (-rapport, strong objective progress)
"""

import logging
import random
import json
import re
from typing import Optional, List, Dict, Tuple
import requests

from app.models.npc import QuickResponseOption
from app.models.game_state import (
    NPCData, NPCInfoItem, NPCAction, NPCCoverOption, GameState
)
from app.core.config import get_settings

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Difficulty tables
# ---------------------------------------------------------------------------

DIFFICULTY_CONFIG = {
    "easy": {
        "starting_rapport": 2.0,
        "reveal_threshold": 4.0,        # need ~2 rapport turns before probing works
        "max_turns": 12,
        "rapport_build_range": (0.8, 1.2),
        "probe_cost_range": (0.5, 1.0),
        "fail_threshold": 0.5,
    },
    "medium": {
        "starting_rapport": 1.5,
        "reveal_threshold": 4.0,        # need ~3-4 rapport turns
        "max_turns": 14,
        "rapport_build_range": (0.5, 1.0),
        "probe_cost_range": (1.0, 1.5),
        "fail_threshold": 0.5,
    },
    "hard": {
        "starting_rapport": 1.0,
        "reveal_threshold": 4.5,        # need ~5-7 rapport turns
        "max_turns": 14,
        "rapport_build_range": (0.4, 0.7),
        "probe_cost_range": (1.5, 2.0),
        "fail_threshold": 0.5,
    },
}

RAPPORT_LABELS = {
    5.0: "Trusting",
    4.0: "Comfortable",
    3.0: "Warming Up",
    2.0: "Guarded",
    1.0: "Tense",
    0.0: "Done",
}

def rapport_label(rapport: float) -> str:
    for threshold in sorted(RAPPORT_LABELS.keys(), reverse=True):
        if rapport >= threshold:
            return RAPPORT_LABELS[threshold]
    return "Done"


# ---------------------------------------------------------------------------
# Session
# ---------------------------------------------------------------------------

class ConversationSession:
    def __init__(self, npc_id: str, player_id: str, cover_id: str,
                 difficulty: str, target_outcomes: List[str] = None,
                 task_description: str = "",
                 conversation_type: Optional[str] = None,
                 cover_suspicion: int = 2):
        self.npc_id = npc_id
        self.player_id = player_id
        self.cover_id = cover_id
        self.difficulty = difficulty
        self.target_outcomes: List[str] = target_outcomes or []
        self.task_description: str = task_description
        self.conversation_type: Optional[str] = conversation_type
        self.conversation_history: List[Dict] = []
        self.current_responses: List[QuickResponseOption] = []
        # Track which target outcomes have been revealed in THIS session (for coherence)
        self.revealed_outcomes: List[str] = []

        cfg = DIFFICULTY_CONFIG.get(difficulty, DIFFICULTY_CONFIG["medium"])
        # Cover suspicion shifts both starting rapport AND reveal threshold:
        #   suspicion 0 (perfect cover) → higher start, much lower threshold
        #   suspicion 2 (neutral)        → unchanged
        #   suspicion 5 (very sus)       → lower start, higher threshold
        suspicion_offset = (2 - cover_suspicion) * 0.6
        self.rapport: float = max(0.5, min(5.0, cfg["starting_rapport"] + suspicion_offset))
        # A perfectly trusted cover unlocks reveals much sooner; a sus cover takes longer.
        self.reveal_threshold: float = max(2.0, min(5.0, cfg["reveal_threshold"] - suspicion_offset))

    def add_message(self, text: str, is_player: bool):
        self.conversation_history.append({
            "role": "player" if is_player else "npc",
            "text": text,
        })

    @property
    def turn_count(self) -> int:
        return len([m for m in self.conversation_history if m["role"] == "player"])


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------

class NPCConversationService:
    """
    NPC conversation service using the Rapport mechanic.

    Quick responses carry a rapport_delta value:
      positive = builds rapport (safe, cover-appropriate conversation)
      negative = spends rapport (probing toward the objective)

    The NPC reveals information when rapport >= reveal_threshold AND the
    player's message steers toward the objective topic.
    """

    def __init__(self):
        settings = get_settings()
        self.api_key = settings.gemini_api_key
        self.npc_model = settings.gemini_npc_model
        self.quick_response_model = settings.gemini_quick_response_model
        self.base_url = "https://generativelanguage.googleapis.com/v1beta"
        self.sessions: Dict[Tuple[str, str], ConversationSession] = {}
        logger.info(f"NPC Conversation Service initialized (rapport mechanic) — NPC: {self.npc_model}, QR: {self.quick_response_model}")

    def get_session(self, player_id: str, npc_id: str) -> Optional[ConversationSession]:
        return self.sessions.get((player_id, npc_id))

    # ------------------------------------------------------------------
    # Start conversation
    # ------------------------------------------------------------------

    def start_conversation(
        self,
        npc: NPCData,
        cover_id: str,
        player_id: str,
        difficulty: str,
        game_state: GameState,
        target_outcomes: List[str] = None,
        task_description: str = "",
        conversation_type: Optional[str] = None,
    ) -> Tuple[str, List[QuickResponseOption], int]:
        """Start a new conversation. Returns (greeting, quick_responses, rapport_int)."""

        cover = next((c for c in npc.cover_options if c.cover_id == cover_id), None)
        if not cover:
            cover = npc.cover_options[0] if npc.cover_options else NPCCoverOption(
                cover_id="unknown", description="Someone at the event",
                npc_reaction="An unknown person"
            )

        cover_suspicion = getattr(cover, "suspicion_level", 2) or 2
        session = ConversationSession(
            npc.id, player_id, cover_id, difficulty,
            target_outcomes=target_outcomes or [],
            task_description=task_description,
            conversation_type=conversation_type,
            cover_suspicion=cover_suspicion,
        )
        self.sessions[(player_id, npc.id)] = session

        # Store cover in game state
        if player_id not in game_state.chosen_covers:
            game_state.chosen_covers[player_id] = {}
        game_state.chosen_covers[player_id][npc.id] = cover_id

        greeting = self._generate_greeting(npc, cover, difficulty)
        session.add_message(greeting, is_player=False)

        quick_responses = self._generate_quick_responses(npc, cover, session, difficulty)
        session.current_responses = quick_responses

        rapport_int = int(round(session.rapport))
        logger.info(f"Started conversation: {player_id} -> {npc.id} as '{cover.cover_id}' (difficulty={difficulty}, rapport={session.rapport})")
        return greeting, quick_responses, rapport_int

    # ------------------------------------------------------------------
    # Process player choice
    # ------------------------------------------------------------------

    def process_player_choice(
        self,
        response_index: int,
        player_id: str,
        npc: NPCData,
        difficulty: str,
        game_state: GameState,
    ) -> Tuple[str, List[str], int, int, List[QuickResponseOption], bool, Optional[float], List[str], bool]:
        """
        Process a quick-response choice.

        Returns: (npc_response, outcomes, rapport_int, rapport_delta_int,
                  next_quick_responses, conversation_failed, cooldown_until,
                  completed_tasks, opening_given)

        NOTE: opening_given is kept in the return signature for API compatibility
        but is always False in the rapport system.
        """
        session = self.get_session(player_id, npc.id)
        if not session:
            return ("I don't think we've met.", [], 0, 0, [], False, None, [], False)

        if response_index < 0 or response_index >= len(session.current_responses):
            response_index = 0

        chosen = session.current_responses[response_index]
        player_text = chosen.text
        rapport_delta = chosen.fit_score / 10.0  # fit_score stores rapport_delta * 10

        # Apply rapport change
        old_rapport = session.rapport
        session.rapport = max(0.0, min(5.0, session.rapport + rapport_delta))

        session.add_message(player_text, is_player=True)

        cfg = DIFFICULTY_CONFIG.get(difficulty, DIFFICULTY_CONFIG["medium"])

        logger.info(
            f"Player chose: '{player_text[:60]}' | rapport_delta={rapport_delta:+.1f} | "
            f"rapport: {old_rapport:.1f} -> {session.rapport:.1f} | turn {session.turn_count}"
        )

        # Check for failure: rapport too low
        if session.rapport <= cfg["fail_threshold"]:
            dismissal = self._generate_failure_dismissal(npc, session, player_text, difficulty)
            session.add_message(dismissal, is_player=False)
            del self.sessions[(player_id, npc.id)]
            logger.info(f"Conversation FAILED: rapport dropped to {session.rapport:.1f}")
            rapport_int = 0
            delta_int = int(round(rapport_delta * 10))
            return (dismissal, [], rapport_int, delta_int, [], True, None, [], False)

        # Check turn limit
        if session.turn_count >= cfg["max_turns"]:
            dismissal = "It's been lovely chatting, but I really must get back to my duties. Perhaps we can talk another time."
            session.add_message(dismissal, is_player=False)
            del self.sessions[(player_id, npc.id)]
            logger.info(f"Conversation timed out after {session.turn_count} turns")
            rapport_int = int(round(session.rapport))
            delta_int = int(round(rapport_delta * 10))
            return (dismissal, [], rapport_int, delta_int, [], True, None, [], False)

        # Get NPC response with outcome detection
        cover = next((c for c in npc.cover_options if c.cover_id == session.cover_id), None)
        already_achieved = set(game_state.achieved_outcomes.get(player_id, []))
        npc_response, outcomes = self._get_npc_response(
            npc, cover, session, player_text, difficulty, already_achieved
        )

        session.add_message(npc_response, is_player=False)

        # Track achieved outcomes
        completed_tasks: List[str] = []
        if outcomes:
            if player_id not in game_state.achieved_outcomes:
                game_state.achieved_outcomes[player_id] = []
            for outcome_id in outcomes:
                if outcome_id not in game_state.achieved_outcomes[player_id]:
                    game_state.achieved_outcomes[player_id].append(outcome_id)

        # Generate next quick responses
        next_responses = self._generate_quick_responses(npc, cover, session, difficulty)
        session.current_responses = next_responses

        rapport_int = int(round(session.rapport))
        delta_int = int(round(rapport_delta * 10))

        return (npc_response, outcomes, rapport_int, delta_int, next_responses,
                False, None, completed_tasks, False)

    # ------------------------------------------------------------------
    # Greeting
    # ------------------------------------------------------------------

    def _generate_greeting(self, npc: NPCData, cover: NPCCoverOption, difficulty: str) -> str:
        story_facts = f"\n=== WORLD FACTS (never contradict these) ===\n{npc.story_context}\n" if npc.story_context else ""
        prompt = f"""You are {npc.name}, a {npc.role}.
Personality: {npc.personality}
{story_facts}
Someone approaches you at the event. They claim to be: {cover.description}

Your instinct about this person: {cover.npc_reaction}

{self._difficulty_prompt(difficulty)}

Generate a SHORT greeting (1-2 sentences) that reflects your reaction to this person's cover story.
Be natural and in character. Just the dialogue, no quotes or formatting."""

        try:
            return self._call_llm(prompt, self.npc_model, temperature=0.7, max_tokens=150)
        except Exception as e:
            logger.error(f"Error generating greeting: {e}")
            return "Oh, hello there. What can I do for you?"

    # ------------------------------------------------------------------
    # Quick response generation (rapport / steer / probe spectrum)
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # Task type classification for context-aware responses
    # ------------------------------------------------------------------

    _DIVERSION_KEYWORDS = {"diversion", "distract", "draw away", "scene", "commotion", "lure"}
    _PERSUASION_KEYWORDS = {"convince", "persuade", "charm", "gain access", "grant", "unlock", "allow"}

    def _classify_task(self, session: ConversationSession) -> str:
        """Classify the player's task for context-aware quick response templates.

        Prefers session.conversation_type (set at scenario generation time),
        falls back to keyword classification on task description.
        """
        if session.conversation_type in ("extraction", "diversion", "persuasion"):
            return session.conversation_type
        desc_lower = (session.task_description or "").lower()
        if any(kw in desc_lower for kw in self._DIVERSION_KEYWORDS):
            return "diversion"
        if any(kw in desc_lower for kw in self._PERSUASION_KEYWORDS):
            return "persuasion"
        return "extraction"

    def _generate_quick_responses(
        self, npc: NPCData, cover: Optional[NPCCoverOption],
        session: ConversationSession, difficulty: str
    ) -> List[QuickResponseOption]:
        """Generate quick responses with task-context-aware templates.

        Template selection:
        - extraction (default): rapport / steer / probe
        - diversion: play it cool / plant the seed / go for it
        - persuasion: build trust / make your case / apply pressure
        """

        cfg = DIFFICULTY_CONFIG.get(difficulty, DIFFICULTY_CONFIG["medium"])
        include_wildcard = random.random() < 0.30

        rapport_build = round(random.uniform(*cfg["rapport_build_range"]), 1)
        steer_delta = round(random.uniform(-0.3, 0.3), 1)
        probe_cost = -round(random.uniform(*cfg["probe_cost_range"]), 1)
        wildcard_cost = -round(random.uniform(2.0, 3.0), 1)

        remaining_outcomes = self._remaining_outcomes_text(npc, session)

        recent = session.conversation_history[-6:]
        context = "\n".join(
            [f"{'Player' if m['role'] == 'player' else npc.name}: {m['text']}" for m in recent]
        )
        cover_desc = cover.description if cover else "Someone at the event"
        option_count = 4 if include_wildcard else 3

        task_type = self._classify_task(session)

        # Focus directive: prevent background knowledge contamination
        focus_directive = ""
        if remaining_outcomes:
            focus_directive = (
                "\nCRITICAL: The player's ONLY goal right now is the objective below. "
                "Do NOT generate responses about other topics the NPC might know about. "
                "ALL responses must relate to reaching the stated objective.\n"
            )

        spectrum = self._unified_template(
            task_type, rapport_build, steer_delta, probe_cost, wildcard_cost, include_wildcard
        )

        prompt = f"""Generate {option_count} response options for a player in a heist NPC conversation.

Player's cover identity: {cover_desc}
NPC: {npc.name}, {npc.role}
Conversation so far:
{context if context else "(conversation just started)"}

PLAYER'S SECRET OBJECTIVE:
{remaining_outcomes if remaining_outcomes else "No specific objective — just building rapport."}
{focus_directive}
Generate exactly {option_count} responses:

{spectrum}

Rules:
- Keep each response SHORT: 5-15 words. Like real dialogue.
- All must fit the conversational context (respond to what the NPC just said).
{"- The WILDCARD should be genuinely hilarious and contextually specific to this NPC/setting." if include_wildcard else ""}

Return ONLY a JSON array (no markdown):
[{{"text": "...", "rapport_delta": {rapport_build}}}, {{"text": "...", "rapport_delta": {steer_delta}}}, {{"text": "...", "rapport_delta": {probe_cost}}}{f', {{"text": "...", "rapport_delta": {wildcard_cost}, "is_wildcard": true}}' if include_wildcard else ""}]"""

        try:
            raw = self._call_llm(prompt, self.quick_response_model, temperature=0.8, max_tokens=500)
            raw = self._strip_code_fences(raw)
            parsed = json.loads(raw)

            responses = []
            for item in parsed[:option_count]:
                rd = float(item.get("rapport_delta", 0))
                wildcard = bool(item.get("is_wildcard", False))
                responses.append(QuickResponseOption(
                    text=item["text"],
                    fit_score=int(round(rd * 10)),
                    is_wildcard=wildcard,
                ))

            random.shuffle(responses)
            logger.info(f"Quick responses: {[(r.text[:40], r.fit_score/10, 'WILD' if r.is_wildcard else '') for r in responses]}")
            return responses

        except Exception as e:
            logger.error(f"Error generating quick responses: {e}", exc_info=True)
            return self._fallback_quick_responses(rapport_build, steer_delta, probe_cost)

    def _unified_template(
        self, task_type: str,
        rapport_build, steer_delta, probe_cost, wildcard_cost, include_wildcard,
    ) -> str:
        """Unified 3-tier template with task-type framing.

        Tier 1 = warm, cover-appropriate (builds rapport).
        Tier 2 = steers toward the objective, cover-appropriate angle.
        Tier 3 = directly goes for the objective using the specified tactic.
        Wildcard = funny/disastrous. NO self-descriptive labels ("APPLY PRESSURE",
        "GO FOR IT") leak into the generated dialogue — we describe intent, not label it.
        """

        if task_type == "diversion":
            tier3_goal = "Attempt to trigger the specific distraction the objective describes. Be bold and actionable."
            tier2_goal = "Plant a seed — casually mention something that could justify the NPC needing to leave their post."
        elif task_type == "persuasion":
            tier3_goal = "Make the specific ask outlined in the objective. Give a plausible, cover-consistent reason."
            tier2_goal = "Warm up the ask — mention the situation that will motivate your request, without asking yet."
        else:  # extraction
            tier3_goal = "Ask directly about the specific thing the objective calls for. Be specific, not vague."
            tier2_goal = "Naturally steer toward the objective topic using something cover-appropriate."

        wildcard = ""
        if include_wildcard:
            wildcard = f"""
4. (rapport_delta: {wildcard_cost}, is_wildcard: true):
   A wildly inappropriate, absurd, or comedic line that would derail everything.
   Must be setting-specific and genuinely funny. Examples:
   - To a receptionist: "Quick question — is your tablet Bluetooth? Mine's pairing with it."
   - To a guard: "Hypothetically, if someone needed to disappear for five minutes...?"
"""
        return f"""Write 3 SHORT in-character player lines. No labels or strategy names should appear in the text.

1. (rapport_delta: {rapport_build}):
   Warm, natural small talk consistent with the player's cover. Does NOT reference the objective.

2. (rapport_delta: {steer_delta}):
   {tier2_goal} Should sound offhand, not interrogative.

3. (rapport_delta: {probe_cost}):
   {tier3_goal} Single clear sentence.
{wildcard}"""

    # ------------------------------------------------------------------
    # NPC response + outcome detection
    # ------------------------------------------------------------------

    def _get_npc_response(
        self, npc: NPCData, cover: Optional[NPCCoverOption],
        session: ConversationSession, player_text: str, difficulty: str,
        already_achieved: set = None,
    ) -> Tuple[str, List[str]]:
        """Get NPC response and detect outcomes. Returns (text, outcome_ids)."""

        already_achieved = already_achieved or set()
        target_outcomes = set(session.target_outcomes) if session.target_outcomes else set()
        cfg = DIFFICULTY_CONFIG.get(difficulty, DIFFICULTY_CONFIG["medium"])

        cover_desc = cover.description if cover else "Someone at the event"
        trust_desc = cover.npc_reaction if cover else "An unknown person"
        cover_strengths = getattr(cover, "strengths", []) if cover else []
        cover_red_flags = getattr(cover, "red_flags", []) if cover else []

        # Separate target vs background knowledge
        target_info, target_actions, background = self._categorize_npc_knowledge(
            npc, target_outcomes, already_achieved
        )

        # Issue E: trigger questions for the remaining target outcomes
        trigger_hints = self._collect_trigger_questions(npc, target_outcomes - already_achieved)

        target_section = ""
        if target_info or target_actions:
            target_section = "=== SECRET INFORMATION (outcome IDs for the JSON) ===\n"
            if target_info:
                target_section += "Info you could share:\n" + "\n".join(target_info) + "\n"
            if target_actions:
                target_section += "Actions you could agree to:\n" + "\n".join(target_actions) + "\n"
            if trigger_hints:
                target_section += (
                    "\nThe player must ask something LIKE one of these to qualify as 'directly asked':\n"
                    + "\n".join(f"  • \"{q}\"" for q in trigger_hints) + "\n"
                )

        # Issue G: already-revealed secrets stay in context for coherence
        revealed_section = ""
        if session.revealed_outcomes:
            revealed_lines = self._already_revealed_lines(npc, session.revealed_outcomes)
            if revealed_lines:
                revealed_section = (
                    "=== Already revealed to this person in THIS conversation "
                    "(stay consistent if they follow up) ===\n"
                    + "\n".join(revealed_lines) + "\n"
                )

        background_section = ""
        if background:
            if target_info or target_actions:
                background_section = "=== Other things you know (you may briefly reference these but do NOT volunteer details or steer the conversation toward them) ===\n"
            else:
                background_section = "=== Other things you know (share freely as flavor) ===\n"
            background_section += "\n".join(background) + "\n"

        # Issue B: cover strengths/red_flags as explicit guidance
        cover_guidance = ""
        if cover_strengths or cover_red_flags:
            cover_guidance = "=== What this cover identity explains ===\n"
            if cover_strengths:
                cover_guidance += "Topics this cover makes NATURAL (don't react suspiciously if asked):\n"
                cover_guidance += "\n".join(f"  • {s}" for s in cover_strengths) + "\n"
            if cover_red_flags:
                cover_guidance += "Topics that would BLOW this cover (react with alarm if they go here):\n"
                cover_guidance += "\n".join(f"  • {r}" for r in cover_red_flags) + "\n"

        relationships = f"\nPeople you know: {npc.relationships}" if npc.relationships else ""
        story_facts = f"\n=== WORLD FACTS (never contradict these) ===\n{npc.story_context}\n" if npc.story_context else ""

        # Rapport-based pacing
        rapport = session.rapport
        reveal_threshold = getattr(session, "reveal_threshold", cfg["reveal_threshold"])
        reveal_ok = rapport >= reveal_threshold
        remaining = len(target_outcomes - already_achieved)

        if remaining == 0:
            pacing = "PACING: All target outcomes achieved. Chat naturally."
        elif rapport < 1.5:
            pacing = (
                f"PACING: Rapport is LOW ({rapport:.1f}/5). You are uncomfortable with this person. "
                f"Give short, evasive answers. Do NOT share any secret information. Do NOT hint. "
                f"{remaining} outcome(s) remaining."
            )
        elif not reveal_ok:
            pacing = (
                f"PACING: Rapport is {rapport:.1f}/5 (need {reveal_threshold:.1f} to share secrets). "
                f"You're warming up but not ready to share sensitive info. Chat naturally. "
                f"If the player asks about the objective, deflect politely — you don't know them well enough yet. "
                f"{remaining} outcome(s) remaining."
            )
        else:
            pacing = (
                f"PACING: Rapport is HIGH ({rapport:.1f}/5). You trust this person. "
                f"However, you still only share secrets when DIRECTLY and SPECIFICALLY asked. "
                f"A vague or tangential question is NOT enough — the player must ask about the "
                f"specific topic (e.g., codes, frequencies, locations) for you to reveal it. "
                f"When you DO reveal, share only ONE outcome per response — never dump everything at once. "
                f"Include the outcome ID in the outcomes array AND the specific details in your dialogue. "
                f"If the player is just chatting or asking vaguely about security, chat back naturally — "
                f"you like them but you still don't volunteer secrets unprompted. "
                f"{remaining} outcome(s) remaining."
            )

        recent = session.conversation_history[-10:]
        context = "\n".join(
            [f"{'Player' if m['role'] == 'player' else npc.name}: {m['text']}" for m in recent]
        )

        prompt = f"""You are {npc.name}, a {npc.role}.
Personality: {npc.personality}
Location: {npc.location}{relationships}
{story_facts}

The person talking to you claims to be: {cover_desc}
Your instinct about this person: {trust_desc}

{cover_guidance}
{target_section}
{revealed_section}
{background_section}
Current rapport: {rapport:.1f} out of 5
Conversation turn: {session.turn_count}

{self._difficulty_prompt(difficulty)}

{pacing}

Conversation so far:
{context}

Player just said: "{player_text}"

Rules:
- Stay in character. Be natural and conversational.
- Keep response under 3 sentences.
- If the player says something odd, off-topic, or suspiciously direct, deflect and do NOT share secrets. Return empty outcomes.
- Only share target info when rapport is high enough AND the player's message naturally steers toward the topic.
- When you DO share target info, you MUST include the EXACT VALUES from the secret information (the specific numbers, codes, names, times). Do NOT paraphrase or speak vaguely about their existence — either give the real data or don't reveal at all.
- If the player says something inconsistent with their claimed cover story, call it out naturally.

RESPOND AS JSON (no markdown, no wrapping):
{{"response": "your dialogue", "outcomes": ["id1"]}}

- "outcomes": Include outcome IDs ONLY for target info/actions you EXPLICITLY shared in THIS response. Empty array otherwise.
- Do NOT include outcome IDs in the dialogue text.
If nothing was revealed: {{"response": "your dialogue", "outcomes": []}}"""

        try:
            raw = self._call_llm(prompt, self.npc_model, temperature=0.7, max_tokens=300)
            raw = self._strip_code_fences(raw)
            parsed = json.loads(raw)
            response_text = parsed.get("response", "...").strip().strip('"')
            claimed_outcomes = parsed.get("outcomes", [])
            response_text = re.sub(r'\s*\[[\w]+\]\s*', ' ', response_text).strip()

            # Verify claimed outcomes against actual secret values in the response
            verified_outcomes = []
            for oid in claimed_outcomes:
                info_or_action = self._find_outcome(npc, oid)
                if info_or_action is None:
                    verified_outcomes.append(oid)  # Unknown outcome, trust the LLM
                elif self._verify_outcome_v2(response_text, info_or_action):
                    verified_outcomes.append(oid)
                else:
                    logger.info(f"Stripped unverified outcome '{oid}' — NPC talked around it without revealing specifics")

            # Issue G: Track what we've revealed in this session for follow-up coherence
            for oid in verified_outcomes:
                if oid not in session.revealed_outcomes:
                    session.revealed_outcomes.append(oid)

            logger.info(f"NPC response: '{response_text[:80]}' | claimed: {claimed_outcomes} | verified: {verified_outcomes} | rapport: {rapport:.1f}")
            return response_text, verified_outcomes
        except json.JSONDecodeError as e:
            logger.warning(f"Failed to parse NPC JSON: {e}. Raw: {raw[:200]}")
            return raw.strip().strip('"'), []
        except Exception as e:
            logger.error(f"Error getting NPC response: {e}", exc_info=True)
            return "Hmm, let me think about that.", []

    # ------------------------------------------------------------------
    # Failure dismissal
    # ------------------------------------------------------------------

    def _generate_failure_dismissal(
        self, npc: NPCData, session: ConversationSession,
        last_player_text: str, difficulty: str
    ) -> str:
        story_facts = f"\n=== WORLD FACTS ===\n{npc.story_context}\n" if npc.story_context else ""
        prompt = f"""You are {npc.name}, a {npc.role}.
Personality: {npc.personality}
{story_facts}
You've been talking to someone who has made you uncomfortable. You don't trust them.
The last thing they said was: "{last_player_text}"

End this conversation naturally and firmly. 1-2 sentences. Just the dialogue."""

        try:
            return self._call_llm(prompt, self.npc_model, temperature=0.7, max_tokens=150)
        except Exception as e:
            logger.error(f"Error generating dismissal: {e}")
            return "I don't think I should be talking to you anymore. Please excuse me."

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _remaining_outcomes_text(self, npc: NPCData, session: ConversationSession) -> str:
        """Build a description of what the player still needs to extract."""
        target_ids = set(session.target_outcomes)
        if not target_ids:
            return ""

        lines = []
        for item in npc.information_known:
            if item.info_id and item.info_id in target_ids:
                lines.append(f"- [{item.info_id}] {item.description}")
        for action in npc.actions_available:
            if action.action_id in target_ids:
                lines.append(f"- [{action.action_id}] {action.description}")
        return "\n".join(lines) if lines else ""

    def _categorize_npc_knowledge(
        self, npc: NPCData, target_outcomes: set, already_achieved: set
    ) -> Tuple[List[str], List[str], List[str]]:
        """Split NPC knowledge into target info, target actions, and background."""
        target_info, target_actions, background = [], [], []
        for item in npc.information_known:
            if item.info_id:
                if item.info_id in already_achieved:
                    continue
                elif item.info_id in target_outcomes:
                    secret = f"\n    EXACT VALUE TO REVEAL: \"{item.secret_value}\"" if item.secret_value else ""
                    target_info.append(f"- [{item.info_id}] {item.description}{secret}")
                else:
                    background.append(f"- {item.description} (flavor)")
            else:
                background.append(f"- {item.description} (flavor)")

        for action in npc.actions_available:
            if action.action_id in already_achieved:
                continue
            elif action.action_id in target_outcomes:
                secret = f"\n    EXACT COMMITMENT: \"{action.secret_value}\"" if action.secret_value else ""
                target_actions.append(f"- [{action.action_id}] {action.description}{secret}")
            else:
                background.append(f"- {action.description} (flavor)")

        return target_info, target_actions, background

    def _find_outcome(self, npc: NPCData, outcome_id: str):
        """Return the NPCInfoItem or NPCAction matching outcome_id, or None."""
        for item in npc.information_known:
            if item.info_id == outcome_id:
                return item
        for action in npc.actions_available:
            if action.action_id == outcome_id:
                return action
        return None

    def _verify_outcome_v2(self, response_text: str, item) -> bool:
        """Verify the NPC response reveals the secret.

        Priority:
        1. If item has verification_keywords, require at least 1 to appear (most robust).
        2. Otherwise, fall back to the token-extraction heuristic on secret_value.
        3. If no secret_value either, trust the LLM.
        """
        response_lower = response_text.lower()
        keywords = getattr(item, "verification_keywords", None) or []
        secret_value = getattr(item, "secret_value", None) or ""

        if keywords:
            # Require at least one keyword to appear (generous; keywords are curated)
            hits = [kw for kw in keywords if kw.lower() in response_lower]
            verified = len(hits) >= 1
            if not verified:
                logger.info(
                    f"Outcome verification FAILED (keywords): none of {keywords} found in response"
                )
            return verified

        if not secret_value:
            return True  # Nothing to verify against

        # Fallback: auto-extract tokens from secret_value
        tokens = re.findall(r'\b[\w.]+\b', secret_value)
        key_tokens = []
        for token in tokens:
            if re.match(r'\d', token):
                key_tokens.append(token.lower())
            elif len(token) >= 4 and token.lower() not in {
                'will', 'that', 'this', 'with', 'from', 'they', 'have', 'been',
                'were', 'their', 'about', 'would', 'could', 'should', 'exactly',
                'specific', 'agreed', 'minutes', 'disable',
            }:
                key_tokens.append(token.lower())

        if not key_tokens:
            return True

        matches = sum(1 for t in key_tokens if t in response_lower)
        threshold = max(1, len(key_tokens) // 3)  # More forgiving: 1/3 instead of 1/2
        verified = matches >= threshold
        if not verified:
            logger.info(
                f"Outcome verification FAILED (tokens): needed {threshold}/{len(key_tokens)}, "
                f"found {matches}. Tokens: {key_tokens}"
            )
        return verified

    def _collect_trigger_questions(self, npc: NPCData, outcome_ids: set) -> List[str]:
        """Collect trigger_questions examples for remaining outcomes."""
        questions = []
        for item in npc.information_known:
            if item.info_id in outcome_ids:
                questions.extend(getattr(item, "trigger_questions", None) or [])
        for action in npc.actions_available:
            if action.action_id in outcome_ids:
                questions.extend(getattr(action, "trigger_questions", None) or [])
        # Dedupe, cap at 5
        seen = set()
        unique = []
        for q in questions:
            if q not in seen:
                seen.add(q)
                unique.append(q)
        return unique[:5]

    def _already_revealed_lines(self, npc: NPCData, revealed_ids: List[str]) -> List[str]:
        """Format already-revealed secrets for the 'already shared' prompt section."""
        lines = []
        for oid in revealed_ids:
            item = self._find_outcome(npc, oid)
            if item and item.secret_value:
                lines.append(f"- [{oid}] {item.description} → \"{item.secret_value}\"")
            elif item:
                lines.append(f"- [{oid}] {item.description}")
        return lines

    def _difficulty_prompt(self, difficulty: str) -> str:
        if difficulty == "easy":
            return """Difficulty: easy
- Accept the cover story at face value. Be warm and chatty.
- Volunteer flavor details. Do NOT grill them about their backstory.
- When rapport is high and they ask about a secret — even generally — share willingly.
- Never turn hostile unless they say something outright threatening."""
        elif difficulty == "hard":
            return """Difficulty: hard
- Be observant and skeptical. Quietly cross-check their story.
- You MAY ask one cover-verification question per conversation ("Who did you say sent you?", "Which department?").
- Notice specifics that don't fit their cover and push back once.
- Even at high rapport, require the question to be DIRECT and SPECIFIC before sharing a secret.
- If they push on a red-flag topic for their cover, become visibly suspicious and shut down."""
        else:
            return """Difficulty: medium
- Treat them like a polite acquaintance: friendly but not forthcoming with strangers.
- If something in their cover feels thin, mention it in passing but don't accuse.
- At high rapport, share a secret only when the question feels natural for the topic at hand."""

    def _fallback_quick_responses(
        self, rapport_build: float, steer_delta: float, probe_cost: float
    ) -> List[QuickResponseOption]:
        responses = [
            QuickResponseOption(text="So what's your role here tonight?", fit_score=int(round(rapport_build * 10))),
            QuickResponseOption(text="Anything interesting happen tonight?", fit_score=int(round(steer_delta * 10))),
            QuickResponseOption(text="I heard there's some valuable items here.", fit_score=int(round(probe_cost * 10))),
        ]
        random.shuffle(responses)
        return responses

    def _strip_code_fences(self, raw: str) -> str:
        raw = raw.strip()
        if raw.startswith("```"):
            raw = raw.split("\n", 1)[1] if "\n" in raw else raw[3:]
            if raw.endswith("```"):
                raw = raw[:-3]
            raw = raw.strip()
        return raw

    def _call_llm(self, prompt: str, model: str, temperature: float = 0.7, max_tokens: int = 300) -> str:
        url = f"{self.base_url}/models/{model}:generateContent?key={self.api_key}"
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": temperature,
                "maxOutputTokens": max_tokens,
            }
        }
        response = requests.post(url, json=payload)
        response.raise_for_status()
        data = response.json()
        return data["candidates"][0]["content"]["parts"][0]["text"].strip()


# ---------------------------------------------------------------------------
# Global singleton
# ---------------------------------------------------------------------------

_npc_service: Optional[NPCConversationService] = None


def get_npc_conversation_service() -> NPCConversationService:
    global _npc_service
    if _npc_service is None:
        _npc_service = NPCConversationService()
    return _npc_service
