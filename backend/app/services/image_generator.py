"""
Image generation service with PER-ENTITY manifest-based staleness detection.

Each experience's images are stored under generated_images/{experience_id}/.
A _manifest.json file maps each image filename to a content hash of only
that entity's visual fields. This means:

  * Editing one NPC invalidates only that NPC's image — not all 23.
  * Interrupted generation runs are resumable — the manifest is rewritten
    incrementally after each image is saved, so already-finished images
    are kept on the next run instead of being deleted and re-generated.
  * Orphaned images (for entities no longer in the scenario) are cleaned up.

Legacy (v1) manifests with a single top-level "content_hash" and a flat
list under "images" are auto-upgraded: on a match they are treated as
fully valid for the current expected set; on a mismatch every file is
treated as stale exactly once, then the new v2 manifest is written.
"""

import asyncio
import hashlib
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Awaitable, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

_generation_tasks: dict[str, bool] = {}
_MANIFEST_FILENAME = "_manifest.json"


# ------------------------------------------------------------------
# Manifest helpers
# ------------------------------------------------------------------

_LOCATION_IMAGE_FIELDS = ("id", "name", "description", "category", "visual")
_ITEM_IMAGE_FIELDS = ("id", "name", "description", "visual")
_NPC_IMAGE_FIELDS = (
    "id", "name", "role", "personality", "location",
    "gender", "ethnicity", "clothing", "expression", "attitude", "details",
)


def _pick(d: Dict, keys) -> Dict:
    return {k: d.get(k) for k in keys if k in d}


def _entity_hash(entity: Dict, fields) -> str:
    """MD5 hash of only the image-relevant fields of a single entity."""
    serialized = json.dumps(_pick(entity, fields), sort_keys=True, default=str)
    return hashlib.md5(serialized.encode()).hexdigest()


def _item_filename(item: Dict) -> str:
    return f"item_{item['id'].removeprefix('item_')}.png"


def _location_filename(loc: Dict) -> str:
    return f"location_{loc['id']}.png"


def _npc_filename(npc: Dict) -> str:
    return f"npc_{npc['id']}.png"


def _expected_hashes(
    locations: List[Dict], items: List[Dict], npcs: List[Dict]
) -> Dict[str, str]:
    """Map image filename -> per-entity content hash for the current scenario."""
    out: Dict[str, str] = {}
    for loc in locations:
        out[_location_filename(loc)] = _entity_hash(loc, _LOCATION_IMAGE_FIELDS)
    for item in items:
        out[_item_filename(item)] = _entity_hash(item, _ITEM_IMAGE_FIELDS)
    for npc in npcs:
        out[_npc_filename(npc)] = _entity_hash(npc, _NPC_IMAGE_FIELDS)
    return out


def _content_hash(experience_dict: Dict) -> str:
    """Legacy aggregate hash — kept for backward-compat tests / debug logging."""
    locations = [_pick(l, _LOCATION_IMAGE_FIELDS) for l in experience_dict.get("locations", [])]
    items_by_location = {
        loc: [_pick(i, _ITEM_IMAGE_FIELDS) for i in items]
        for loc, items in (experience_dict.get("items_by_location") or {}).items()
    }
    npcs = [_pick(n, _NPC_IMAGE_FIELDS) for n in experience_dict.get("npcs", [])]
    serialized = json.dumps(
        {"locations": locations, "items_by_location": items_by_location, "npcs": npcs},
        sort_keys=True,
        default=str,
    )
    return hashlib.md5(serialized.encode()).hexdigest()


def _expected_filenames(locations: List[Dict], items: List[Dict], npcs: List[Dict]) -> list[str]:
    """Build the exact set of image filenames expected for this experience."""
    return sorted(_expected_hashes(locations, items, npcs).keys())


@dataclass
class ImageCheckResult:
    ready: bool
    missing: list[str] = field(default_factory=list)
    stale: list[str] = field(default_factory=list)
    present: list[str] = field(default_factory=list)


def _read_manifest(experience_id: str) -> Optional[dict]:
    """Read manifest from local disk or GCS via StorageService."""
    from app.services.storage_service import storage
    key = f"generated_images/{experience_id}/{_MANIFEST_FILENAME}"
    text = storage.read_text(key)
    if text:
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            logger.warning(f"Corrupt manifest for {experience_id}, treating as missing")
    return None


def _write_manifest(
    experience_id: str,
    cache_name: str,
    image_hashes: Dict[str, str],
    *,
    quiet: bool = False,
):
    """Write v2 manifest (per-image entity hashes) to local disk + GCS."""
    from app.services.storage_service import storage
    manifest = {
        "version": 2,
        "cache_name": cache_name,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "images": {k: image_hashes[k] for k in sorted(image_hashes)},
    }
    key = f"generated_images/{experience_id}/{_MANIFEST_FILENAME}"
    storage.write_text(key, json.dumps(manifest, indent=2))
    if not quiet:
        logger.info(f"📋 Manifest written: {len(image_hashes)} images")


def _manifest_image_hashes(manifest: Optional[dict]) -> Optional[Dict[str, str]]:
    """Return {filename: entity_hash} from a v2 manifest, or None for v1/missing."""
    if not manifest:
        return None
    images = manifest.get("images")
    if isinstance(images, dict):
        return {k: v for k, v in images.items() if isinstance(v, str)}
    return None


# ------------------------------------------------------------------
# Experience parsing
# ------------------------------------------------------------------

def parse_experience_for_generation(experience_dict: Dict) -> tuple[List[Dict], List[Dict], List[Dict]]:
    """Parse experience data to extract locations, items, and NPCs that need images."""
    locations = []
    items = []
    npcs = []

    if 'locations' in experience_dict:
        for loc in experience_dict['locations']:
            if isinstance(loc, dict):
                locations.append({
                    'name': loc.get('name', ''),
                    'id': loc.get('id', ''),
                    'visual': loc.get('visual', '')
                })
            else:
                location_id = loc.lower().replace(' ', '_').replace('-', '_')
                locations.append({'name': loc, 'id': location_id, 'visual': ''})

    if 'items_by_location' in experience_dict:
        seen_items: set[str] = set()
        for location_items in experience_dict['items_by_location'].values():
            for item in location_items:
                item_id = item.get('id', '')
                if item_id and item_id not in seen_items:
                    seen_items.add(item_id)
                    items.append({
                        'id': item_id,
                        'name': item.get('name', ''),
                        'description': item.get('description', ''),
                        'visual': item.get('visual', '')
                    })

    if 'npcs' in experience_dict:
        for npc in experience_dict['npcs']:
            npcs.append({
                'id': npc.get('id', ''),
                'name': npc.get('name', ''),
                'role': npc.get('role', ''),
                'location': npc.get('location', ''),
                'gender': npc.get('gender', 'person'),
                'ethnicity': npc.get('ethnicity', ''),
                'clothing': npc.get('clothing', ''),
                'expression': npc.get('expression', 'friendly'),
                'attitude': npc.get('attitude', 'approachable'),
                'details': npc.get('details', ''),
            })

    return locations, items, npcs


# ------------------------------------------------------------------
# Manifest-based image check
# ------------------------------------------------------------------

def check_images_exist(
    experience_id: str,
    experience_dict: Dict,
    cache_name: str = "",
) -> ImageCheckResult:
    """
    Check which images are present vs. missing vs. stale, per-entity.

    For each expected image:
      * present — file exists on disk/GCS AND its manifest entry hash matches
                  the current entity's content hash.
      * missing — file doesn't exist OR no manifest entry OR hash mismatch.

    Stale = any existing file on disk whose filename is either no longer
    expected (entity removed) OR whose manifest entry hash no longer
    matches the current entity hash (entity edited).
    """
    from app.services.storage_service import storage

    locations, items, npcs = parse_experience_for_generation(experience_dict)
    expected_hashes = _expected_hashes(locations, items, npcs)
    expected = sorted(expected_hashes.keys())
    prefix = f"generated_images/{experience_id}"

    manifest = _read_manifest(experience_id)
    manifest_hashes = _manifest_image_hashes(manifest)

    # Legacy v1 manifest: single top-level content_hash, flat image list.
    # Treat as valid iff its aggregate hash matches today's aggregate hash.
    legacy_purge_all = False
    if manifest_hashes is None and manifest is not None:
        legacy_hash = manifest.get("content_hash")
        if legacy_hash and legacy_hash == _content_hash(experience_dict):
            logger.info(
                f"📋 Legacy v1 manifest matches for {experience_id} "
                f"(hash={legacy_hash[:8]}) — treating all expected images as valid"
            )
            manifest_hashes = dict(expected_hashes)
        else:
            logger.info(
                f"🔄 Legacy v1 manifest stale for {experience_id} — "
                f"purging untrusted on-disk images"
            )
            manifest_hashes = {}
            legacy_purge_all = True

    if manifest_hashes is None:
        manifest_hashes = {}
        if manifest is None:
            logger.info(f"📋 No manifest for {experience_id} — first-time generation")

    present: list[str] = []
    missing: list[str] = []
    for fname in expected:
        key = f"{prefix}/{fname}"
        file_exists = storage.exists(key)
        cached_hash = manifest_hashes.get(fname)
        if file_exists and cached_hash == expected_hashes[fname]:
            present.append(fname)
        else:
            missing.append(fname)

    # Stale = on-disk PNGs that are either not expected anymore or whose
    # manifest hash no longer matches.  Only these get deleted.
    images_dir = Path(__file__).parent.parent.parent / "generated_images" / experience_id
    stale: list[str] = []
    if images_dir.is_dir():
        expected_set = set(expected)
        for f in images_dir.iterdir():
            if not (f.is_file() and f.suffix == ".png"):
                continue
            fname = f.name
            if fname not in expected_set:
                stale.append(fname)
                continue
            cached = manifest_hashes.get(fname)
            if cached is not None and cached != expected_hashes[fname]:
                stale.append(fname)
            elif cached is None and legacy_purge_all:
                # Legacy mismatch: we can't trust any on-disk file's contents.
                stale.append(fname)

    if not missing:
        logger.info(
            f"✅ All {len(expected)} images up-to-date for {experience_id}"
        )
        return ImageCheckResult(ready=True, present=present)

    logger.info(
        f"🎨 {experience_id}: {len(present)} cached, "
        f"{len(missing)} to generate, {len(stale)} stale to remove"
    )
    return ImageCheckResult(
        ready=False, missing=missing, stale=stale, present=present
    )


# ------------------------------------------------------------------
# Main generation entry point
# ------------------------------------------------------------------

async def generate_all_images_for_experience(
    experience_id: str,
    experience_dict: Dict,
    cache_name: str = "",
    broadcast: Optional[Callable[[str], Awaitable[None]]] = None,
) -> bool:
    """
    Generate all images for an experience at game start.
    Uses manifest-based staleness detection to avoid regenerating
    images that already match the current scenario version.
    """
    # Wait if another generation is in progress for this experience
    if experience_id in _generation_tasks:
        logger.info(f"🎨 Images already generating for {experience_id}, waiting...")
        while experience_id in _generation_tasks:
            await asyncio.sleep(0.5)
        return True

    check = check_images_exist(experience_id, experience_dict, cache_name)

    # Build current manifest state: seed with existing cached entries that
    # are still valid, so incremental writes preserve them.
    all_locations, all_items, all_npcs = parse_experience_for_generation(experience_dict)
    expected_hashes = _expected_hashes(all_locations, all_items, all_npcs)
    live_manifest: Dict[str, str] = {
        fname: expected_hashes[fname] for fname in check.present
    }

    # Remove stale files BEFORE writing the seed manifest so the on-disk
    # and manifest states are consistent.
    from app.services.storage_service import storage
    if check.stale:
        logger.info(
            f"🗑️ Removing {len(check.stale)} stale/orphaned images for {experience_id}"
        )
        for fname in check.stale:
            storage.delete_local(f"generated_images/{experience_id}/{fname}")

    # Persist the seed manifest immediately so an interrupted run still
    # leaves a valid record of what's cached.
    _write_manifest(experience_id, cache_name, live_manifest, quiet=True)

    if check.ready:
        return True

    if broadcast:
        total = len(check.missing)
        await broadcast(f"🖼️ Generating {total} images...")

    # Filter input lists down to ONLY the entities whose images are missing.
    missing_set = set(check.missing)
    locations = [l for l in all_locations if _location_filename(l) in missing_set]
    items = [i for i in all_items if _item_filename(i) in missing_set]
    npcs = [n for n in all_npcs if _npc_filename(n) in missing_set]

    scenario_id = experience_dict.get("scenario_id", "")
    objective = experience_dict.get("objective", "")
    scenario_context = scenario_id.replace("_", " ") if scenario_id else ""
    if objective:
        scenario_context = f"{scenario_context} — {objective}" if scenario_context else objective

    logger.info(
        f"🎨 Generating images for {experience_id}: "
        f"{len(locations)} locations, {len(items)} items, {len(npcs)} NPCs "
        f"(skipping {len(check.present)} already-cached)"
    )
    if scenario_context:
        logger.info(f"🎨 Scenario context: {scenario_context}")

    try:
        import sys
        scripts_dir = Path(__file__).parent.parent.parent / "scripts"
        if str(scripts_dir) not in sys.path:
            sys.path.insert(0, str(scripts_dir))

        from generate_location_images import generate_all_location_images
        from generate_item_images import generate_all_item_images
        from generate_npc_images import generate_all_npc_images

        _generation_tasks[experience_id] = True

        phase_completed = [0]
        phase_total = [0]
        current_phase = [""]
        phase_filenames: list[str] = []
        phase_index = [0]

        def _commit_current_image():
            """Mark the next entity in the current phase as done and persist manifest."""
            idx = phase_index[0]
            if idx < len(phase_filenames):
                fname = phase_filenames[idx]
                key = f"generated_images/{experience_id}/{fname}"
                if storage.exists(key):
                    live_manifest[fname] = expected_hashes[fname]
                    _write_manifest(experience_id, cache_name, live_manifest, quiet=True)
            phase_index[0] = idx + 1

        async def _on_image_done():
            _commit_current_image()
            phase_completed[0] += 1
            if broadcast:
                await broadcast(
                    f"🎨 {current_phase[0]} ({phase_completed[0]}/{phase_total[0]})"
                )

        def _start_phase(label: str, filenames: list[str]):
            current_phase[0] = label
            phase_completed[0] = 0
            phase_total[0] = len(filenames)
            phase_filenames[:] = filenames
            phase_index[0] = 0

        logger.info("🎨 Step 1/3: Generating location images...")
        _start_phase("Rendering locations", [_location_filename(l) for l in locations])
        if broadcast and locations:
            await broadcast(f"🖼️ Rendering {len(locations)} locations...")
        if locations:
            await generate_all_location_images(
                experience_id, locations,
                on_progress=_on_image_done,
                scenario_context=scenario_context,
            )

        logger.info("🎨 Step 2/3: Generating item images...")
        _start_phase("Drawing items", [_item_filename(i) for i in items])
        if broadcast and items:
            await broadcast(f"🔧 Drawing {len(items)} items...")
        if items:
            await generate_all_item_images(
                experience_id, items, on_progress=_on_image_done
            )

        logger.info("🎨 Step 3/3: Generating NPC images...")
        _start_phase("Sketching characters", [_npc_filename(n) for n in npcs])
        if broadcast and npcs:
            await broadcast(f"🎭 Sketching {len(npcs)} characters...")
        if npcs:
            await generate_all_npc_images(
                experience_id, npcs, on_progress=_on_image_done
            )

        # Final manifest write — rewrite the whole thing so any out-of-order
        # commits or gaps are reconciled with the full expected set.
        final_manifest = {
            fname: expected_hashes[fname]
            for fname in expected_hashes
            if storage.exists(f"generated_images/{experience_id}/{fname}")
        }
        _write_manifest(experience_id, cache_name, final_manifest)
        storage.sync_local_to_gcs(f"generated_images/{experience_id}")

        logger.info(
            f"✅ All images generated for {experience_id} "
            f"({len(final_manifest)}/{len(expected_hashes)} present)"
        )
        return True

    except Exception as e:
        logger.error(f"❌ Image generation failed for {experience_id}: {e}")
        return False
    finally:
        _generation_tasks.pop(experience_id, None)
