"""Enrich the hand-curated senso_ji_temple_heist_5p.json with the new NPC conversation
fields introduced in the v2 rapport system:
  - verification_keywords / trigger_questions on each info_item + action
  - suspicion_level / strengths / red_flags on each cover_option
  - conversation_type on each npc_llm task
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PATH = ROOT / "shared_data" / "curated_scenarios" / "senso_ji_temple_heist_5p.json"

# ---------------------------------------------------------------------------
# NPC enrichment data
# ---------------------------------------------------------------------------

# Keyed by npc_id → {info_id|action_id → {verification_keywords, trigger_questions}}
NPC_OUTCOMES = {
    "osho": {
        "event_schedule": {
            "verification_keywords": ["3:00", "2:30", "east", "lanyard"],
            "trigger_questions": [
                "What time does the K-pop show start?",
                "How do you get backstage?",
                "When do they open doors?",
            ],
        },
        "temple_blessing": {
            "verification_keywords": ["blessing", "vouched", "incense", "staff"],
            "trigger_questions": [
                "Could I receive a blessing?",
                "Would the staff recognize me if you blessed me?",
            ],
        },
        "grant_temple_blessing": {
            "verification_keywords": ["blessing", "coordinator", "name", "incense"],
            "trigger_questions": [
                "Would you bless me before this important moment?",
                "Could you introduce me to the staff?",
            ],
        },
    },
    "hana_chan": {
        "backstage_credentials_issuance": {
            "verification_keywords": ["lanyard", "VIP", "clipboard", "pass"],
            "trigger_questions": [
                "How do I get backstage?",
                "Is there a VIP pass for this show?",
            ],
        },
        "issue_backstage_pass": {
            "verification_keywords": ["lanyard", "VIP", "backstage", "pass"],
            "trigger_questions": [
                "Can you put me on the list?",
                "Could I get a backstage pass?",
            ],
        },
    },
    "kenji": {
        "rare_first_edition_location": {
            "verification_keywords": ["Volume 1", "back room", "upstairs", "signed"],
            "trigger_questions": [
                "What's your rarest One Piece?",
                "Do you have anything really special?",
            ],
        },
        "lure_to_back_room": {
            "verification_keywords": ["upstairs", "fetch", "back room", "Volume 1"],
            "trigger_questions": [
                "Could you go grab it to show me?",
                "Would you bring down your first-edition?",
            ],
        },
    },
    "yoshi": {
        "asakusa_shortcuts": {
            "verification_keywords": ["alley", "Nakamise", "Asakusa-dori", "Kaminarimon"],
            "trigger_questions": [
                "Any shortcuts out of Asakusa?",
                "Fastest way around the crowds?",
            ],
        },
        "yoyo_performance_partnership": {
            "verification_keywords": ["Dragon's Tail", "trick", "90", "crowd"],
            "trigger_questions": [
                "Could you draw a crowd on cue?",
                "Can you do a big trick when I signal?",
            ],
        },
        "share_shortcut_map": {
            "verification_keywords": ["alley", "napkin", "shortcut", "cameras"],
            "trigger_questions": [
                "Would you draw me a route?",
                "Can you sketch the shortcut?",
            ],
        },
        "coordinate_distraction_performance": {
            "verification_keywords": ["Dragon's Tail", "trick", "cue", "signal"],
            "trigger_questions": [
                "Could you perform on my signal?",
                "Can you pull eyes at a specific moment?",
            ],
        },
    },
    "tanaka_san": {
        "scroll_resting_place": {
            "verification_keywords": ["Reliquary", "staircase", "altar", "Hondo"],
            "trigger_questions": [
                "Where are the sacred artifacts kept?",
                "Sumimasen, where is the scroll?",
            ],
        },
        "reliquary_vault_specs": {
            "verification_keywords": ["dial", "combination", "pre-war", "rotation"],
            "trigger_questions": [
                "What kind of lock protects the artifact?",
                "Could you tell me about the old vault?",
            ],
        },
        "share_records_politely": {
            "verification_keywords": ["ledger", "blueprint", "Reliquary", "staircase"],
            "trigger_questions": [
                "May I look at your records?",
                "Could you show me the old blueprints?",
            ],
        },
    },
    "tanuki": {
        "true_artifact_location": {
            "verification_keywords": ["pagoda", "hatch", "blue", "satchel"],
            "trigger_questions": [
                "Did you see the thieves?",
                "Where did they put it?",
            ],
        },
        "family_observations": {
            "verification_keywords": ["One Piece", "yo-yo", "K-pop", "driver"],
            "trigger_questions": [
                "What have you been watching today?",
                "Tell me about my friends",
            ],
        },
        "reveal_scroll_stash": {
            "verification_keywords": ["pagoda", "hatch", "cedar", "map"],
            "trigger_questions": [
                "Will you show me where it is?",
                "Can you draw me a map?",
            ],
        },
    },
}

# Keyed by npc_id → {cover_id → {suspicion_level, strengths, red_flags}}
NPC_COVERS = {
    "osho": {
        "devout_seeker": {
            "suspicion_level": 0,
            "strengths": ["spiritual matters", "asking for a blessing", "showing reverence"],
            "red_flags": ["the K-pop event specifics", "security", "the Reliquary"],
        },
        "cultural_journalist": {
            "suspicion_level": 1,
            "strengths": ["the K-pop event", "temple traditions", "event access"],
            "red_flags": ["vault or artifact questions", "pushy follow-ups"],
        },
        "lost_family_member": {
            "suspicion_level": 2,
            "strengths": ["temple staff introductions", "being walked around"],
            "red_flags": ["backstage specifics", "the vault"],
        },
    },
    "hana_chan": {
        "kpop_artist": {
            "suspicion_level": 0,
            "strengths": ["K-pop scene", "Seoul", "backstage access", "dropping names"],
            "red_flags": ["temple history", "asking technical event questions like a journalist"],
        },
        "music_journalist": {
            "suspicion_level": 2,
            "strengths": ["event coverage", "the music scene"],
            "red_flags": ["showing no credentials", "demanding backstage without a pass"],
        },
        "overexcited_fan": {
            "suspicion_level": 4,
            "strengths": ["pure fan energy"],
            "red_flags": ["anything beyond being a fan", "asking for access"],
        },
    },
    "kenji": {
        "true_fan_devotee": {
            "suspicion_level": 0,
            "strengths": ["One Piece arcs", "rare memorabilia", "manga trivia"],
            "red_flags": ["wanting to buy in bulk", "rushing him", "price haggling"],
        },
        "shy_foreign_kid": {
            "suspicion_level": 0,
            "strengths": ["innocent enthusiasm", "family-trip stories", "asking to see rare things"],
            "red_flags": ["adult business talk", "speaking too slickly"],
        },
        "reseller": {
            "suspicion_level": 5,
            "strengths": ["bulk buying conversation"],
            "red_flags": ["rare personal items", "the back room", "anything heartfelt"],
        },
    },
    "yoshi": {
        "fellow_yo_yo_enthusiast": {
            "suspicion_level": 0,
            "strengths": ["yo-yo tricks", "asking friendly favors", "street culture"],
            "red_flags": ["being overly formal", "rushing him"],
        },
        "local_delivery_driver": {
            "suspicion_level": 1,
            "strengths": ["shortcuts", "traffic", "route questions"],
            "red_flags": ["questions unrelated to driving", "asking about performances"],
        },
        "competition_recruiter": {
            "suspicion_level": 3,
            "strengths": ["yo-yo competitions", "performance schedules"],
            "red_flags": ["vague details about the competition", "no credentials"],
        },
    },
    "tanaka_san": {
        "respectful_researcher": {
            "suspicion_level": 0,
            "strengths": ["temple history", "asking humbly in Japanese", "records and ledgers"],
            "red_flags": ["rushing", "English-only speech", "impatience"],
        },
        "architecture_student": {
            "suspicion_level": 1,
            "strengths": ["old locks", "hatches", "service passages", "mechanical details"],
            "red_flags": ["modern tech questions", "impatient tone"],
        },
        "rude_english_only": {
            "suspicion_level": 5,
            "strengths": [],
            "red_flags": ["any question at all"],
        },
    },
    "tanuki": {
        "food_offering": {
            "suspicion_level": 0,
            "strengths": ["offering sake or treats", "playful banter", "bowing respect"],
            "red_flags": ["rudeness", "empty-handed demands"],
        },
        "riddle_challenger": {
            "suspicion_level": 0,
            "strengths": ["riddles", "wit", "mischief"],
            "red_flags": ["being too serious", "refusing to play along"],
        },
        "respectful_visitor": {
            "suspicion_level": 1,
            "strengths": ["temple respect", "gentle questions", "apologizing for interrupting"],
            "red_flags": ["a commanding tone", "treating him as an animal"],
        },
        "fellow_trickster": {
            "suspicion_level": 0,
            "strengths": ["mischief", "charm", "quick wit"],
            "red_flags": ["breaking character", "turning serious"],
        },
        "demanding_tourist": {
            "suspicion_level": 5,
            "strengths": [],
            "red_flags": ["any demand", "every tone"],
        },
    },
}

# npc_llm task_id → conversation_type
TASK_CONVO_TYPES = {
    "G2": "persuasion",   # Osho — grant_temple_blessing
    "G3": "persuasion",   # Hana — issue_backstage_pass
    "H2": "extraction",   # Tanaka — share records (info reveal)
    "H4": "extraction",   # Tanuki — reveal_scroll_stash (info)
    "PP2": "diversion",   # Kenji — lure to back room
    "SC2": "persuasion",  # Yoshi — coordinate distraction
    "SC4": "extraction",  # Tanaka — vault specs
    "D2": "extraction",   # Yoshi — share shortcut map (info)
}


def main() -> None:
    with PATH.open("r", encoding="utf-8") as f:
        data = json.load(f)

    # --- Enrich NPCs -------------------------------------------------------
    for npc in data.get("npcs", []):
        npc_id = npc.get("id")
        outcome_map = NPC_OUTCOMES.get(npc_id, {})
        for info in npc.get("information_known", []):
            oid = info.get("info_id")
            if oid in outcome_map:
                extra = outcome_map[oid]
                info["verification_keywords"] = extra["verification_keywords"]
                info["trigger_questions"] = extra["trigger_questions"]
        for action in npc.get("actions_available", []):
            aid = action.get("action_id")
            if aid in outcome_map:
                extra = outcome_map[aid]
                action["verification_keywords"] = extra["verification_keywords"]
                action["trigger_questions"] = extra["trigger_questions"]

        cover_map = NPC_COVERS.get(npc_id, {})
        for cover in npc.get("cover_options", []):
            cid = cover.get("cover_id")
            if cid in cover_map:
                extra = cover_map[cid]
                cover["suspicion_level"] = extra["suspicion_level"]
                cover["strengths"] = extra["strengths"]
                cover["red_flags"] = extra["red_flags"]

    # --- Enrich npc_llm tasks ---------------------------------------------
    for task in data.get("tasks", []):
        if task.get("type") != "npc_llm":
            continue
        tid = task.get("id")
        if tid in TASK_CONVO_TYPES:
            task["conversation_type"] = TASK_CONVO_TYPES[tid]

    # --- Write back -------------------------------------------------------
    with PATH.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")

    print(f"✅ Enriched {PATH.relative_to(ROOT)}")
    print(f"   NPCs enriched:  {len(NPC_OUTCOMES)}")
    print(f"   Tasks tagged:   {len(TASK_CONVO_TYPES)}")


if __name__ == "__main__":
    main()
