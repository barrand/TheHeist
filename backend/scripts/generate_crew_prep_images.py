#!/usr/bin/env python3
"""
Generate crew heist preparation images for the landing page.

Creates varied scenes of the heist crew planning, gearing up, and
getting ready for the job — using the same character designs from
generate_role_images_gendered.py for visual consistency.
"""

from pathlib import Path
from google import genai
from google.genai import types
from config import GEMINI_API_KEY
import time
import random

HEIST_ART_STYLE = """2D illustration, comic book art style,
bold thick outlines, cell-shaded, flat colors with subtle gradients,
Borderlands game aesthetic, graphic novel style,
vibrant saturated colors, stylized proportions, hand-drawn look,
inked linework, simplified details, NOT photorealistic,
set in year 2020, contemporary setting (not futuristic)"""

# Pulled directly from generate_role_images_gendered.py ROLE_DESIGNS
# so characters look the same across all generated images
ROLE_CHARS = {
    "mastermind": {
        "male": "distinguished 40-year-old Indian man in a tailored suit with rolled-up sleeves and tactical vest over dress shirt, wearing smart glasses, confident and calculating expression",
        "female": "distinguished 40-year-old Indian woman in a tailored suit with rolled-up sleeves and tactical vest over dress shirt, wearing smart glasses, confident and calculating expression",
    },
    "hacker": {
        "male": "young Korean man in a tech hoodie with cyberpunk patches, fingerless gloves, and AR glasses, focused and intense expression",
        "female": "young Korean woman in a tech hoodie with cyberpunk patches, fingerless gloves, and AR glasses, focused and intense expression",
    },
    "safe_cracker": {
        "male": "Middle Eastern man in a worn leather jacket with a tool belt of precision instruments, magnifying headset, concentrated and precise expression",
        "female": "Middle Eastern woman in a worn leather jacket with a tool belt of precision instruments, magnifying headset, concentrated and precise expression",
    },
    "driver": {
        "male": "Latino man in a leather racing jacket with sponsor patches, driving gloves, and aviator sunglasses, cool and confident expression",
        "female": "Latina woman in a leather racing jacket with sponsor patches, driving gloves, and aviator sunglasses, cool and confident expression",
    },
    "muscle": {
        "male": "imposing Polynesian man with muscular build in tactical gear, reinforced vest, fingerless tactical gloves, quiet intensity expression",
        "female": "imposing Polynesian woman with muscular build in tactical gear, reinforced vest, fingerless tactical gloves, quiet intensity expression",
    },
    "lookout": {
        "male": "sharp-eyed young South Asian man in tactical urban wear, binoculars around neck, night vision goggles on head, alert and observant expression",
        "female": "sharp-eyed young South Asian woman in tactical urban wear, binoculars around neck, night vision goggles on head, alert and observant expression",
    },
    "cat_burglar": {
        "male": "agile Japanese man in black stealth suit with climbing harness and soft-soled boots, goggles pushed up on forehead, focused and fearless expression",
        "female": "agile Japanese woman in black stealth suit with climbing harness and soft-soled boots, goggles pushed up on forehead, focused and fearless expression",
    },
    "cleaner": {
        "male": "meticulous Scandinavian man in a professional dark suit with latex gloves tucked in pocket, calm and methodical expression",
        "female": "meticulous Scandinavian woman in a professional dark suit with latex gloves tucked in pocket, calm and methodical expression",
    },
    "fence": {
        "male": "street-smart 40-year-old white man in a vintage jacket covered in pins and patches, multiple rings, shrewd and calculating expression",
        "female": "street-smart 40-year-old white woman in a vintage jacket covered in pins and patches, multiple rings, shrewd and calculating expression",
    },
    "grifter": {
        "male": "charismatic European man in an expensive designer suit with silk pocket square, charming smile",
        "female": "charismatic European woman in an expensive designer suit with silk pocket square, charming smile",
    },
    "insider": {
        "male": "professional Black man in a crisp business suit with company ID badge, trustworthy and professional expression",
        "female": "professional Black woman in a crisp business suit with company ID badge, trustworthy and professional expression",
    },
    "pickpocket": {
        "male": "street-smart young Southeast Asian man in casual street clothes with light jacket and hidden pockets, innocent and unassuming expression",
        "female": "street-smart young Southeast Asian woman in casual street clothes with light jacket and hidden pockets, innocent and unassuming expression",
    },
}


def get_crew_description(role_ids):
    """Build crew description string from role IDs, randomly picking gender per character."""
    parts = []
    for role_id in role_ids:
        if role_id in ROLE_CHARS:
            gender = random.choice(["male", "female"])
            parts.append(ROLE_CHARS[role_id][gender])
    return "; ".join(parts)


PREP_SCENES = [
    {
        "name": "rooftop_scope",
        "roles": ["cat_burglar", "lookout", "mastermind"],
        "action": """on a rooftop at night overlooking the target building,
        one looking through binoculars, another checking a tablet with the building layout,
        third pointing at the target, city skyline in background, wind blowing clothes""",
        "mood": "moonlight and city glow, deep blue and orange skyline, dramatic rooftop cinematic",
    },
    {
        "name": "getaway_car",
        "roles": ["driver", "cleaner", "muscle"],
        "action": """working on a sleek black getaway car in an underground parking garage,
        the driver behind the wheel adjusting mirrors, one loading gear into the trunk,
        another checking a map spread on the hood, all business no posing,
        exhaust smoke, reflective wet floor""",
        "mood": "red tail-light glow, concrete gray and neon reflections, underground garage cinematic",
    },
    {
        "name": "strategy_huddle",
        "roles": ["mastermind", "driver", "lookout", "muscle"],
        "action": """standing in a tight circle going over the final plan,
        one pointing at a city map pinned to a warehouse wall,
        everyone nodding with determined expressions, last-minute strategy review""",
        "mood": "neon purple and pink lighting from window signs outside, urban night atmosphere",
    },
    {
        "name": "gear_up",
        "roles": ["cat_burglar", "muscle", "driver"],
        "action": """loading tactical gear into black duffel bags on a warehouse table,
        checking equipment, strapping on harnesses and tools,
        confident and ready expressions, focused preparation""",
        "mood": "harsh overhead fluorescent light, green and cyan tones, warehouse industrial setting",
    },
]


def generate_single_image(client, scene, output_dir):
    crew_description = get_crew_description(scene["roles"])

    prompt = f"""{HEIST_ART_STYLE}.

Group shot of heist crew preparing for a job: {crew_description}.

The crew is {scene['action']}.

Camera angle: Medium group shot, cinematic composition.
All characters visible from waist up.
Urban heist setting background.
{scene['mood']}.

Group composition, dynamic poses, stylized illustration style, bold comic book aesthetic."""

    output_file = output_dir / f"crew_heist_prep_{scene['name']}.png"

    display = prompt[:150] + "..."
    print(f"  📝 Prompt: {display}")
    print(f"  👥 Roles: {', '.join(scene['roles'])}")
    print(f"  🚀 Calling Imagen 4.0...")

    response = client.models.generate_images(
        model="imagen-4.0-generate-001",
        prompt=prompt,
        config=types.GenerateImagesConfig(
            number_of_images=1,
            aspect_ratio="16:9",
            safety_filter_level="block_low_and_above",
            person_generation="allow_adult",
        ),
    )

    if response.generated_images:
        with open(output_file, "wb") as f:
            f.write(response.generated_images[0].image.image_bytes)
        print(f"  ✅ Saved: {output_file.name}")
        return str(output_file)
    else:
        print(f"  ❌ No image generated for {scene['name']}")
        return None


def main():
    print("=" * 60)
    print("GENERATING HEIST PREP IMAGES FOR LANDING PAGE")
    print(f"Scenes to generate: {len(PREP_SCENES)}")
    print("=" * 60)

    client = genai.Client(api_key=GEMINI_API_KEY)

    output_dir = Path(__file__).parent / "output" / "static_images"
    output_dir.mkdir(parents=True, exist_ok=True)

    results = []
    for i, scene in enumerate(PREP_SCENES, 1):
        print(f"\n[{i}/{len(PREP_SCENES)}] Scene: {scene['name']}")
        try:
            path = generate_single_image(client, scene, output_dir)
            results.append((scene["name"], path))
        except Exception as e:
            print(f"  ❌ Error: {e}")
            results.append((scene["name"], None))

        if i < len(PREP_SCENES):
            print("  ⏳ Waiting 6s (rate limit)...")
            time.sleep(6)

    print("\n" + "=" * 60)
    print("RESULTS")
    print("=" * 60)
    success = sum(1 for _, p in results if p)
    print(f"✅ Generated: {success}/{len(PREP_SCENES)}")
    for name, path in results:
        status = "✅" if path else "❌"
        print(f"  {status} {name}")

    if success > 0:
        print(f"\n📁 Output: {output_dir}")
        print(f"\n📋 Next steps:")
        print(f"   cp {output_dir}/crew_heist_prep_*.png ../../frontend/assets/static/")


if __name__ == "__main__":
    main()
