# Heist Missions, Catalog, and Signature Minigames — Plan

Living document: brainstorm, terminology, and build recommendations for curated missions and mission-specific minigame beats.

---

## 1. Terminology

| Term | Meaning |
|------|---------|
| **Mission** | Catalog entry the player picks: theme, objective, suggested roles. (Replaces overloading the word “scenario” for this layer.) |
| **Experience** | Full playable content: tasks, NPCs, items, narrative beats, prerequisites. Loaded at runtime from curated JSON (or generated fallback). |

**Generator / pipeline** produces **experiences** for a given **mission** + roles.

---

## 2. Mission rename (implementation summary)

- Catalog: `scenarios.json` → `missions.json`; `scenario_id` → `mission_id`.
- API / WebSocket: e.g. `select_scenario` → `select_mission`; payloads use `mission` where appropriate.
- UI copy: “Scenario” → “Mission” where it refers to the catalog choice.
- **Do not** rename every script that says “scenario” — scripts that generate *experiences* can keep internal names if clearer; runtime-facing names should say **mission** for the catalog.

Full file-by-file refactor is tracked separately; this doc focuses on **what** we’re building.

---

## 3. Mission brainstorm (exhaustive-ish list by activity type)

Each line: **name** — setting / verb / tension / strong roles / what makes it different.

### Steal / retrieve

1. **Museum Gala Vault** (existing curated 2p) — gala + vault; Cat Burglar + Safe Cracker; elegant classic.
2. **Penthouse Safe** — rooftop party, owner one room away; Pickpocket, Grifter, Safe Cracker; intimate pressure.
3. **Sunken Cargo** — harbor / scuttled boat before dawn; Muscle, Lookout, Driver; gritty, no vault.
4. **Armored Convoy** — highway rest stop; Driver, Insider, Muscle; moving target, tactical.

### Plant / place

5. **The Bug Job** — tech HQ launch; plant bugs in CEO / server / boardroom; Insider, Hacker, Grifter; multi-target corporate.
6. **The Frame** — rival’s mansion poker night; plant false evidence; Cleaner, Grifter, Pickpocket; reverse-heist.

### Swap / replace

7. **Gallery Forgery** — private viewing; swap painting, survive expert inspection; Fence, Cat Burglar, Grifter; slow-burn social tension.
8. **The Double** — airport cargo / customs; swap crate contents; Insider, Driver, Muscle, Fence; logistics heist.

### Extract (person)

9. **The Jailbreak** — transfer chaos; quiet witness extraction; Muscle, Driver, Insider, Grifter; escort + timing.
10. **Embassy Exit** — diplomatic reception; defecting family; Grifter, Insider, Lookout, Driver; cold-war social chess.

### Intercept

11. **Rooftop Exchange** — two rooftops, criminal handoff; Cat Burglar, Lookout, Pickpocket; vertical, fast.
12. **The Train Job** — overnight sleeper; intercept encrypted laptop; Pickpocket, Grifter, Hacker; closed moving environment.

### Sabotage

13. **The Blackout** — substation under financial district; kill rival’s backup power; Hacker, Muscle, Lookout; industrial, gritty.
14. **Race Day** — F1 paddock; sabotage telemetry so client’s rival DNFs; Hacker, Insider, Grifter; flashy, crowded.

### Hack / data

15. **Server Heist** — remote data center, ferry-only access; physical extraction of records; Hacker, Safe Cracker, Cat Burglar; sterile tech-thriller.
16. **The Auction** — warehouse dark-web auction; steal master ledger; Hacker, Pickpocket, Fence; everyone is dangerous.

### Con / swindle

17. **The Long Con** — cruise ship; fake investment group, trapped if it fails; Grifter, Fence, Insider, Pickpocket; multi-day social.
18. **The Sting** — derby day; fake fixed race, take kingpin’s money; Grifter, Fence, Lookout; classic con energy.

### Escape / clean up

19. **The Vanishing Act** — police evidence warehouse; destroy incriminating evidence, leave no trace; Cleaner, Cat Burglar, Hacker; meta cover-up.
20. **Cold Case** — abandoned bunker before demolition; classified docs; Safe Cracker, Muscle, Lookout; exploration + environment.

### Role coverage note

Cleaner is the thinnest in the list above; fold Cleaner tasks into **Frame**, **Vanishing Act**, or evidence-heavy missions when curating.

---

## 4. Picking the initial catalog (e.g. nine missions: 3×2p, 3×3p, 3×4p)

**Principles**

- Mix **verbs**: steal, plant, swap, extract, intercept, sabotage, con, clean up — not all “crack the vault.”
- Mix **settings**: gala, industrial, mobile, corporate, outdoor, diplomatic, etc.
- Each mission should have a clear **fantasy** one sentence long.
- Align **suggested roles** with implemented minigames in `shared_data/roles.json`.

**Process**

1. Shortlist ~12 from the brainstorm.
2. Cut duplicates (two vault galas, two dock jobs).
3. Assign player counts; ensure each count has distinct verbs/settings.
4. Lock **mission_id** slugs and one-line summaries for `missions.json`.
5. Author **experiences** one at a time (Museum Gala first, then next highest-value mission).

---

## 5. Signature minigame per mission (recommendation)

**Goal:** One **memorable mechanical beat** per mission so players remember the job by what they *did*, not only the wallpaper.

**Constraint:** Minigames today are **role-scoped** in `roles.json`. Mission-specific IDs need a deliberate extension.

### Tier A — Cheap (preferred default)

- Same Flutter minigame, **different copy / timing / difficulty** (parameters only).
- **Feels** unique; **zero** new screens.
- Example: same `dial_rotation` with “vault” vs “submarine hatch” strings and different target windows.

### Tier B — Medium

- **One new interaction widget** reused across 2–3 missions with different skins (e.g. shared “pressure / timing meter” for race sabotage and later for something else).
- Spreads implementation cost.

### Tier C — Expensive (flagship only)

- **Bespoke** minigame for a hero mission (e.g. dedicated laser-grid or forgery-inspection UI).
- Use sparingly (e.g. 1 per chapter or per major release).

### Implementation pattern (when ready)

- Curated task JSON: `minigame_id` may be **mission-scoped** (e.g. `gallery_inspection_timer`).
- Flutter: small **registry** — `(mission_id, minigame_id)` → widget; if unregistered, fall back to role default for that task.
- Document each new ID in one place (e.g. `design/MINIGAME_REGISTRY.md` or inline in this plan).

**Rule of thumb:** Ship most missions on **Tier A**; add **Tier B** when a mission truly needs a new feel; **Tier C** only for showcase missions.

---

## 6. Optional: Cursor Skill for authoring experiences

**Purpose:** Encode once: JSON schema, task-type rules, cross-role dependency patterns, valid `minigame_id` per role, NPC shape, narrative beats — so each new curated file is consistent.

**When:** Useful when authoring **many** experiences (8+ after Museum Gala). Not required for the first 1–2.

**Where:** Project skill at `.cursor/skills/curate-heist-experience/SKILL.md` (team-shared).

**What it should include (concise):**

- Link or excerpt: canonical example `shared_data/curated_scenarios/museum_gala_vault_2p.json`.
- Checklist: starter tasks per role, handoff/info_share balance, objective item hidden + unlock prereqs, NPC diversion vs extraction outcomes.
- Valid minigame IDs from `roles.json`.

---

## 7. Phased work (high level)

| Phase | Work |
|-------|------|
| A | Finalize **9–12 mission** picks from brainstorm; write `missions.json` summaries + `mission_id`s. |
| B | **Rename** catalog layer scenario → mission (runtime + data files). |
| C | Author **curated experiences** mission-by-mission; playtest each. |
| D | **Signature minigames:** Tier A param skins first; schedule Tier B/C per flagship mission. |
| E | (Optional) Add **Cursor skill** for experience authoring. |
| F | Static **mission cards** / art aligned to final mission list. |

---

## 8. Open decisions

- [ ] Final nine (or twelve) missions and player-count split.
- [ ] Whether `curated_scenarios/` renames to `curated_experiences/` for clarity.
- [ ] Which mission gets first **Tier B** or **Tier C** minigame after Museum Gala.

---

*Last updated: aligned with brainstorm on missions, rename to “mission,” and signature minigame tiers.*
