import os
import re
import sys
import json
import logging
from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)
logger = logging.getLogger(__name__)


def _parse_json_response(raw: str) -> dict:
    """Strip markdown fences and parse JSON from an LLM response."""
    text = raw.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else text[3:]
        if text.endswith("```"):
            text = text[:-3]
        text = text.strip()
    return json.loads(text)


# ── Node C: Reference Asset Builder ──────────────────────────────────────────
def generate_cref_prompt(visual_bible: dict, base_style_prompt: str) -> str:
    """Build a MidJourney prompt for generating the main character reference image."""
    main_char = visual_bible.get("mainCharacter", {})
    desc = main_char.get("description", "")
    scene_insert = f"Full body portrait, {desc}, standing, neutral pose, plain dark background"
    return base_style_prompt.replace("[INSERT SCENE HERE]", scene_insert)


def load_refs(story_dir: str) -> dict:
    """Load refs.json from story folder, or return empty defaults."""
    refs_path = os.path.join(story_dir, "refs.json")
    defaults = {"crefUrl": "", "srefUrl": "", "cw": 70, "sw": 50}
    if os.path.exists(refs_path):
        with open(refs_path) as f:
            loaded = json.load(f)
        defaults.update(loaded)
    return defaults


def init_refs(story_dir: str) -> str:
    """Create a blank refs.json if it doesn't exist. Returns the path."""
    refs_path = os.path.join(story_dir, "refs.json")
    if not os.path.exists(refs_path):
        with open(refs_path, "w") as f:
            json.dump({"crefUrl": "", "srefUrl": "", "cw": 70, "sw": 50}, f, indent=2)
    return refs_path


# ── Node D: Image Style Loader ──────────────────────────────────────────────
def load_style_prompt(path="prompts/image-style-prompt.txt") -> str:
    with open(path) as f:
        prompt = f.read().strip()
    if "[INSERT SCENE HERE]" not in prompt:
        raise ValueError("Style prompt must contain [INSERT SCENE HERE] placeholder")
    return prompt


# ── Node B: Visual Bible Generator ──────────────────────────────────────────
def generate_visual_bible(client: OpenAI, script_lines: list[str]) -> dict:
    script_text = "\n".join(script_lines)

    response = client.chat.completions.create(
        model="gpt-4o",
        messages=[
            {
                "role": "system",
                "content": (
                    "You are a visual director for a cinematic short video. "
                    "Given a script, extract a visual bible as JSON with these keys:\n"
                    '- "mainCharacter": { "name", "description" } — the primary recurring subject\n'
                    '- "secondaryCharacters": [ { "name", "description" } ] — other named figures\n'
                    '- "locations": [ { "name", "description" } ] — key settings\n'
                    '- "props": [ string ] — notable objects\n'
                    '- "doNot": [ string ] — things to avoid in images (e.g. detailed faces)\n\n'
                    "Descriptions should be visual and concrete (clothing, posture, lighting, colors). "
                    "Characters must always be described as faceless (no detailed facial features). "
                    "Return ONLY valid JSON, no markdown fences."
                ),
            },
            {"role": "user", "content": script_text},
        ],
        temperature=0.4,
    )

    return _parse_json_response(response.choices[0].message.content)


# ── Node E: Context-Aware Scene Prompt Builder (Shot-Based) ─────────────────

BANNED_WORDS = [
    "legend", "enigma", "mystery", "intrigue", "tension", "dread", "panic",
    "suspense", "haunting", "chilling", "foreboding", "ominous", "sinister",
    "eerie", "unsettling", "symbolic", "metaphor", "irony", "poetic",
    "enigmatic", "allure", "undercurrent", "imbued",
    "captivates", "fascination", "anonymity", "timelessness",
]

# Safety substitutions for graphic content → safe visual descriptions
SAFETY_SUBS = {
    "corpse": "covered body with sheet",
    "dead body": "covered body with sheet",
    "blood": "evidence markers and police tape",
    "bloodstain": "evidence markers",
    "severed": "investigators examining covered remains",
    "mutilation": "investigators examining scene",
    "mutilated": "investigators examining covered remains",
    "autopsy": "coroner reviewing reports",
    "dismembered": "investigators examining covered remains",
    "gore": "forensic evidence markers",
    "wound": "area cordoned with police tape",
    "stab": "crime scene investigators documenting evidence",
}


def _build_name_to_desc(visual_bible: dict) -> dict:
    """Build a lookup from character names to their visual descriptions."""
    name_map = {}
    main = visual_bible.get("mainCharacter", {})
    if main.get("name"):
        name_map[main["name"].lower()] = main.get("description", "")
    for char in visual_bible.get("secondaryCharacters", []):
        if char.get("name"):
            name_map[char["name"].lower()] = char.get("description", "")
    return name_map


def _replace_names_with_descriptions(text: str, name_map: dict) -> str:
    """Replace character names in text with their visual bible descriptions."""
    for name, desc in sorted(name_map.items(), key=lambda x: -len(x[0])):
        if name in text.lower() and desc:
            text = re.sub(re.escape(name), desc, text, flags=re.IGNORECASE)
    return text


def _apply_safety_subs(text: str) -> str:
    """Replace graphic terms with safe visual descriptions for MidJourney."""
    for term, replacement in sorted(SAFETY_SUBS.items(), key=lambda x: -len(x[0])):
        text = re.sub(re.escape(term), replacement, text, flags=re.IGNORECASE)
    return text


def _generate_single_scene(
    client: OpenAI,
    shot: dict,
    full_script: str,
    story_facts_text: str,
    bible_summary: str,
    name_map: dict,
    previous_scene: str,
    current_location: str,
    current_characters: list,
) -> dict:
    """Generate a single context-aware shot spec from a shot plan entry."""

    shot_number = shot["shotNumber"]
    beats_text = "\n".join(shot["beats"])
    visual_summary = shot.get("visualSummary", "")

    context_block = ""
    if previous_scene:
        context_block += f"PREVIOUS SHOT: {previous_scene}\n"
    if current_location:
        context_block += f"CURRENT LOCATION: {current_location}\n"
    if current_characters:
        context_block += f"ACTIVE CHARACTERS: {', '.join(current_characters)}\n"

    safety_rules = "\n".join(f"  - \"{k}\" → \"{v}\"" for k, v in SAFETY_SUBS.items())

    system_prompt = (
        "You are generating a cinematic storyboard shot for MidJourney.\n\n"
        "You are given:\n"
        "- The full script (for narrative context)\n"
        "- Structured story facts (for factual accuracy, era details, and disturbing specifics)\n"
        "- The visual bible (character descriptions, locations, props, constraints)\n"
        "- The previous shot description (for continuity)\n"
        "- The current active location and characters\n"
        "- A group of script beats and a visual summary for this shot\n\n"
        "Your task: Write a highly specific, dense shot spec for the given beats.\n\n"
        "CRITICAL: MidJourney does NOT remember previous prompts. "
        "Every shot must restate all necessary visual context to stand alone.\n\n"
        "Rules:\n"
        "1. If the location has not changed, explicitly restate it with full environmental detail.\n"
        "2. NEVER use character names. Replace every name with their full visual description "
        "from the visual bible (clothing, build, posture, distinguishing features).\n"
        "3. Every shot must stand alone visually — assume MidJourney has zero context.\n"
        "4. Only describe what can be drawn or photographed. No abstract language.\n"
        "5. Use concrete objects, environment details, lighting, era-specific indicators.\n"
        "6. Maintain the correct historical time period and setting throughout.\n"
        "7. No internal thoughts, narration, or emotional abstraction.\n"
        "8. Characters are always faceless — no detailed facial features.\n"
        "9. Minimum 12-20 concrete visual elements per shot.\n"
        "10. No modern elements unless the story is set in modern times.\n"
        f"11. BANNED words (never use): {', '.join(BANNED_WORDS)}\n"
        "12. Replace abstract concepts with visual proxies: posture, distance, objects in hand, "
        "environment conditions, physical gestures, visible damage, evidence.\n"
        "13. NEVER describe explicit gore, mutilation, or graphic violence in the image prompt.\n"
        "    Use these safe visual substitutions:\n"
        f"{safety_rules}\n\n"
        "Output format:\n"
        "Return ONLY a JSON object with these keys:\n"
        '- "sceneInsert": one dense, visually specific shot spec string\n'
        '- "location": the location name for this shot (from visual bible, or new if changed)\n'
        '- "characters": array of character names present in this shot\n'
        "No markdown fences. No explanations."
    )

    user_content = (
        f"FULL SCRIPT:\n{full_script}\n\n"
        f"STORY FACTS:\n{story_facts_text}\n\n"
        f"VISUAL BIBLE:\n{bible_summary}\n\n"
        f"{context_block}\n"
        f"SHOT {shot_number} BEATS:\n{beats_text}\n\n"
        f"VISUAL SUMMARY: {visual_summary}\n\n"
        "Generate the shot spec for this shot."
    )

    response = client.chat.completions.create(
        model="gpt-4o",
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
        temperature=0.5,
    )

    return _parse_json_response(response.choices[0].message.content)


def build_scene_prompts(
    client: OpenAI,
    shots: list[dict],
    visual_bible: dict,
    base_style_prompt: str,
    story_facts_text: str = "",
    sref_url: str = "",
    cref_url: str = "",
    cw: int = 70,
    sw: int = 50,
) -> list[dict]:
    """Build MidJourney prompts from shot plan entries."""
    bible_summary = json.dumps(visual_bible, indent=2)

    # Build full script from all beats across all shots
    all_beats = []
    for shot in shots:
        all_beats.extend(shot["beats"])
    full_script = "\n".join(f"{i}: {line}" for i, line in enumerate(all_beats))

    name_map = _build_name_to_desc(visual_bible)
    main_name = visual_bible.get("mainCharacter", {}).get("name", "").lower()

    # doNot constraints from visual bible → MidJourney --no flags
    do_not = visual_bible.get("doNot", [])

    # Context state that persists across shots
    current_location = None
    current_characters = []
    previous_scene = None

    results = []

    for shot in shots:
        shot_num = shot["shotNumber"]
        logger.info("Shot %d/%d...", shot_num, len(shots))

        scene_data = _generate_single_scene(
            client=client,
            shot=shot,
            full_script=full_script,
            story_facts_text=story_facts_text or "(no story facts provided)",
            bible_summary=bible_summary,
            name_map=name_map,
            previous_scene=previous_scene,
            current_location=current_location or "",
            current_characters=current_characters,
        )

        scene_insert = scene_data.get("sceneInsert", "")

        # Replace any remaining character names with visual descriptions
        scene_insert = _replace_names_with_descriptions(scene_insert, name_map)

        # Apply safety substitutions for graphic content
        scene_insert = _apply_safety_subs(scene_insert)

        # Update location continuity
        new_location = scene_data.get("location", "")
        if new_location:
            current_location = new_location
        current_characters = scene_data.get("characters", [])

        # Store for next iteration
        previous_scene = scene_insert

        # Quality check: banned words (up to 3 retry attempts)
        for retry in range(3):
            insert_lower = scene_insert.lower()
            found = [w for w in BANNED_WORDS if w in insert_lower]
            if not found:
                break
            if retry < 2:
                logger.warning("Banned words in shot %d: %s — retrying (%d/3)...", shot_num, found, retry + 1)
                scene_data = _generate_single_scene(
                    client=client,
                    shot=shot,
                    full_script=full_script,
                    story_facts_text=story_facts_text or "(no story facts provided)",
                    bible_summary=bible_summary,
                    name_map=name_map,
                    previous_scene=results[-1]["sceneInsert"] if results else "",
                    current_location=current_location or "",
                    current_characters=current_characters,
                )
                scene_insert = scene_data.get("sceneInsert", scene_insert)
                scene_insert = _replace_names_with_descriptions(scene_insert, name_map)
                scene_insert = _apply_safety_subs(scene_insert)
                previous_scene = scene_insert
            else:
                logger.warning("Shot %d still has banned words after 3 attempts: %s — accepting", shot_num, found)

        # Build final MidJourney prompt
        mj_prompt = base_style_prompt.replace("[INSERT SCENE HERE]", scene_insert)

        # Merge doNot constraints into single --no flag
        if do_not:
            no_idx = -1
            no_prefix = "--no "
            for variant in ["\u2013no ", "--no "]:
                if variant in mj_prompt:
                    no_idx = mj_prompt.index(variant)
                    no_prefix = variant
                    break

            if no_idx >= 0:
                rest = mj_prompt[no_idx + len(no_prefix):]
                next_flag = -1
                for ci, ch in enumerate(rest):
                    if rest[ci:ci+2] in ("--", "\u2013") and ci > 0 and rest[ci-1] == " ":
                        next_flag = ci - 1
                        break
                if next_flag == -1:
                    existing_no = rest
                    after = ""
                else:
                    existing_no = rest[:next_flag]
                    after = rest[next_flag:]
                for item in do_not:
                    if item.lower() not in existing_no.lower():
                        existing_no += f", {item}"
                mj_prompt = mj_prompt[:no_idx] + f"{no_prefix}{existing_no}" + after
            else:
                combined = ", ".join(do_not)
                mj_prompt += f" --no {combined}"

        # Append reference parameters
        beats_text = " ".join(shot["beats"]).lower()
        has_main_char = main_name and main_name in beats_text
        if sref_url:
            mj_prompt += f" --sref {sref_url} --sw {sw}"
        if cref_url and has_main_char:
            mj_prompt += f" --cref {cref_url} --cw {cw}"

        results.append({
            "shotNumber": shot_num,
            "beats": shot["beats"],
            "visualSummary": shot.get("visualSummary", ""),
            "sceneInsert": scene_insert,
            "mjPrompt": mj_prompt,
        })

    return results


# ── Main Pipeline ────────────────────────────────────────────────────────────
if __name__ == "__main__":
    if len(sys.argv) < 2:
        logger.error("Usage: python3 generate_images.py <story-name>")
        logger.error("Example: python3 generate_images.py db-cooper")
        sys.exit(1)

    story_name = sys.argv[1]
    story_dir = os.path.join("stories", story_name)

    # Try shots.json first (new pipeline), fall back to script.txt (legacy)
    shots_file = os.path.join(story_dir, "shots.json")
    script_file = os.path.join(story_dir, "script.txt")

    if os.path.exists(shots_file):
        logger.info("Story: %s (shot-based)", story_name)
        with open(shots_file) as f:
            shots = json.load(f)
        # Collect all beats for visual bible
        all_beats = []
        for shot in shots:
            all_beats.extend(shot["beats"])
        script_lines = all_beats
    elif os.path.exists(script_file):
        logger.error("Error: %s not found. Run generate_shots.py first.", shots_file)
        logger.error("(Or run the full pipeline via main.py)")
        sys.exit(1)
    else:
        logger.error("Error: No shots.json or script.txt found for %s", story_name)
        sys.exit(1)

    client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

    # Node B: Visual Bible
    logger.info("Generating visual bible...")
    visual_bible = generate_visual_bible(client, script_lines)
    bible_path = os.path.join(story_dir, "visual-bible.json")
    with open(bible_path, "w") as f:
        json.dump(visual_bible, f, indent=2)
    logger.info("Saved: %s", bible_path)

    # Node D: Load style prompt
    base_style_prompt = load_style_prompt()
    logger.info("Style prompt loaded (%d chars)", len(base_style_prompt))

    # Load story facts if available
    facts_path = os.path.join(story_dir, "story-facts.json")
    story_facts_text = ""
    if os.path.exists(facts_path):
        with open(facts_path) as f:
            story_facts_text = f.read().strip()
        logger.info("Story facts loaded (%d chars)", len(story_facts_text))
    else:
        logger.warning("No story-facts.json found — scene prompts will lack source context")

    # Node E: Build scene prompts (shot-based)
    logger.info("Building scene prompts from %d shots...", len(shots))
    scene_prompts = build_scene_prompts(
        client, shots, visual_bible, base_style_prompt,
        story_facts_text=story_facts_text,
    )
    prompts_path = os.path.join(story_dir, "scene-prompts.json")
    with open(prompts_path, "w") as f:
        json.dump(scene_prompts, f, indent=2)
    logger.info("Saved: %s", prompts_path)

    # Print prompts for review
    logger.info("=" * 60)
    for sp in scene_prompts:
        logger.info("[Shot %d] %s", sp['shotNumber'], sp['visualSummary'])
        logger.info("    -> %s", sp['mjPrompt'][:200])
    logger.info("=" * 60)
