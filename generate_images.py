import os
import re
import sys
import json
from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()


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
    prompt = open(path).read().strip()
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

    return json.loads(response.choices[0].message.content)


# ── Node E: Context-Aware Scene Prompt Builder ──────────────────────────────

BANNED_WORDS = [
    "legend", "enigma", "mystery", "intrigue", "tension", "dread", "panic",
    "suspense", "haunting", "chilling", "foreboding", "ominous", "sinister",
    "eerie", "unsettling", "symbolic", "metaphor", "irony", "poetic",
]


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


def _generate_single_scene(
    client: OpenAI,
    index: int,
    script_line: str,
    full_script: str,
    article_summary: str,
    bible_summary: str,
    name_map: dict,
    previous_scene: str,
    current_location: str,
    current_characters: list,
) -> dict:
    """Generate a single context-aware shot spec."""

    context_block = ""
    if previous_scene:
        context_block += f"PREVIOUS FRAME: {previous_scene}\n"
    if current_location:
        context_block += f"CURRENT LOCATION: {current_location}\n"
    if current_characters:
        context_block += f"ACTIVE CHARACTERS: {', '.join(current_characters)}\n"

    system_prompt = (
        "You are generating a cinematic storyboard frame for MidJourney.\n\n"
        "You are given:\n"
        "- The full script (for narrative context)\n"
        "- A summarized source article (for factual accuracy and era details)\n"
        "- The visual bible (character descriptions, locations, props, constraints)\n"
        "- The previous frame description (for continuity)\n"
        "- The current active location and characters\n\n"
        "Your task: Write a highly specific, dense shot spec for the given script line.\n\n"
        "CRITICAL: MidJourney does NOT remember previous prompts. "
        "Every frame must restate all necessary visual context to stand alone.\n\n"
        "Rules:\n"
        "1. If the location has not changed, explicitly restate it with full environmental detail.\n"
        "2. NEVER use character names. Replace every name with their full visual description "
        "from the visual bible (clothing, build, posture, distinguishing features).\n"
        "3. Every frame must stand alone visually — assume MidJourney has zero context.\n"
        "4. Only describe what can be drawn or photographed. No abstract language.\n"
        "5. Use concrete objects, environment details, lighting, era-specific indicators.\n"
        "6. Maintain the correct historical time period and setting throughout.\n"
        "7. No internal thoughts, narration, or emotional abstraction.\n"
        "8. Characters are always faceless — no detailed facial features.\n"
        "9. Minimum 12-20 concrete visual elements per frame.\n"
        "10. No modern elements unless the story is set in modern times.\n"
        "11. No explicit gore.\n"
        f"12. BANNED words (never use): {', '.join(BANNED_WORDS)}\n"
        "13. Replace abstract concepts with visual proxies: posture, distance, objects in hand, "
        "environment conditions, physical gestures, visible damage, evidence.\n\n"
        "Output format:\n"
        "Return ONLY a JSON object with these keys:\n"
        '- "sceneInsert": one dense, visually specific shot spec string\n'
        '- "location": the location name for this frame (from visual bible, or new if changed)\n'
        '- "characters": array of character names present in this frame\n'
        "No markdown fences. No explanations."
    )

    user_content = (
        f"FULL SCRIPT:\n{full_script}\n\n"
        f"SOURCE ARTICLE SUMMARY:\n{article_summary}\n\n"
        f"VISUAL BIBLE:\n{bible_summary}\n\n"
        f"{context_block}\n"
        f"CURRENT SCRIPT LINE (index {index}):\n{script_line}\n\n"
        "Generate the shot spec for this frame."
    )

    response = client.chat.completions.create(
        model="gpt-4o",
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
        temperature=0.5,
    )

    raw = response.choices[0].message.content.strip()
    # Strip markdown fences if present
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[1] if "\n" in raw else raw[3:]
        if raw.endswith("```"):
            raw = raw[:-3]
        raw = raw.strip()

    return json.loads(raw)


def build_scene_prompts(
    client: OpenAI,
    script_lines: list[str],
    visual_bible: dict,
    base_style_prompt: str,
    article_summary: str = "",
    sref_url: str = "",
    cref_url: str = "",
    cw: int = 70,
    sw: int = 50,
) -> list[dict]:
    bible_summary = json.dumps(visual_bible, indent=2)
    full_script = "\n".join(f"{i}: {line}" for i, line in enumerate(script_lines))
    name_map = _build_name_to_desc(visual_bible)
    main_name = visual_bible.get("mainCharacter", {}).get("name", "").lower()

    # doNot constraints from visual bible → MidJourney --no flags
    do_not = visual_bible.get("doNot", [])
    no_flags = " ".join(f"--no {item}" for item in do_not) if do_not else ""

    # Context state that persists across frames
    current_location = None
    current_characters = []
    previous_scene = None

    results = []

    for i, line in enumerate(script_lines):
        print(f"  Frame {i + 1}/{len(script_lines)}...")

        scene_data = _generate_single_scene(
            client=client,
            index=i,
            script_line=line,
            full_script=full_script,
            article_summary=article_summary or "(no article summary provided)",
            bible_summary=bible_summary,
            name_map=name_map,
            previous_scene=previous_scene,
            current_location=current_location or "",
            current_characters=current_characters,
        )

        scene_insert = scene_data.get("sceneInsert", "")

        # Phase 3: Enforce visual bible — replace any remaining character names
        scene_insert = _replace_names_with_descriptions(scene_insert, name_map)

        # Phase 4: Update location continuity
        new_location = scene_data.get("location", "")
        if new_location:
            current_location = new_location
        current_characters = scene_data.get("characters", [])

        # Store for next iteration
        previous_scene = scene_insert

        # Quality check: banned words
        insert_lower = scene_insert.lower()
        if any(word in insert_lower for word in BANNED_WORDS):
            print(f"    Banned word detected in frame {i}, regenerating...")
            scene_data = _generate_single_scene(
                client=client,
                index=i,
                script_line=line,
                full_script=full_script,
                article_summary=article_summary or "(no article summary provided)",
                bible_summary=bible_summary,
                name_map=name_map,
                previous_scene=results[-1]["sceneInsert"] if results else "",
                current_location=current_location or "",
                current_characters=current_characters,
            )
            scene_insert = scene_data.get("sceneInsert", scene_insert)
            scene_insert = _replace_names_with_descriptions(scene_insert, name_map)
            previous_scene = scene_insert

        # Phase 6: Build final MidJourney prompt
        mj_prompt = base_style_prompt.replace("[INSERT SCENE HERE]", scene_insert)

        # Phase 7: Merge doNot constraints into single --no flag
        # Handle both en-dash (–) and double-hyphen (--) variants
        if do_not:
            # Find existing --no or –no in prompt
            no_idx = -1
            no_prefix = "--no "
            for variant in ["\u2013no ", "--no "]:
                if variant in mj_prompt:
                    no_idx = mj_prompt.index(variant)
                    no_prefix = variant
                    break

            if no_idx >= 0:
                rest = mj_prompt[no_idx + len(no_prefix):]
                # Find end: next flag (--/–) or end of string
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
        has_main_char = main_name and main_name in line.lower()
        if sref_url:
            mj_prompt += f" --sref {sref_url} --sw {sw}"
        if cref_url and has_main_char:
            mj_prompt += f" --cref {cref_url} --cw {cw}"

        results.append({
            "index": i,
            "scriptLine": line,
            "sceneInsert": scene_insert,
            "mjPrompt": mj_prompt,
        })

    return results


# ── Main Pipeline ────────────────────────────────────────────────────────────
if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python3 generate_images.py <story-name>")
        print("Example: python3 generate_images.py db-cooper")
        sys.exit(1)

    story_name = sys.argv[1]
    story_dir = os.path.join("stories", story_name)
    script_file = os.path.join(story_dir, "script.txt")

    if not os.path.exists(script_file):
        print(f"Error: {script_file} not found. Run generate_script.py first.")
        sys.exit(1)

    print(f"Story: {story_name}")
    print(f"Reading script from: {script_file}\n")

    # Parse script lines (one sentence per line, skip blanks)
    raw = open(script_file).read()
    script_lines = [line.strip() for line in raw.strip().split("\n") if line.strip()]

    client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

    # Node B: Visual Bible
    print("Generating visual bible...")
    visual_bible = generate_visual_bible(client, script_lines)
    bible_path = os.path.join(story_dir, "visual-bible.json")
    with open(bible_path, "w") as f:
        json.dump(visual_bible, f, indent=2)
    print(f"Saved: {bible_path}\n")

    # Node D: Load style prompt
    base_style_prompt = load_style_prompt()
    print(f"Style prompt loaded ({len(base_style_prompt)} chars)\n")

    # Load article summary if available
    summary_path = os.path.join(story_dir, "article-summary.txt")
    article_summary = ""
    if os.path.exists(summary_path):
        article_summary = open(summary_path).read().strip()
        print(f"Article summary loaded ({len(article_summary)} chars)\n")
    else:
        input_path = os.path.join(story_dir, "input.txt")
        if os.path.exists(input_path):
            article_summary = open(input_path).read().strip()
            print(f"Using raw input as article context ({len(article_summary)} chars)\n")

    # Node E: Build scene prompts (context-aware)
    print("Building context-aware scene prompts...")
    scene_prompts = build_scene_prompts(
        client, script_lines, visual_bible, base_style_prompt,
        article_summary=article_summary,
    )
    prompts_path = os.path.join(story_dir, "scene-prompts.json")
    with open(prompts_path, "w") as f:
        json.dump(scene_prompts, f, indent=2)
    print(f"Saved: {prompts_path}\n")

    # Print prompts for review
    print("=" * 60)
    for sp in scene_prompts:
        print(f"\n[{sp['index']}] {sp['scriptLine']}")
        print(f"    → {sp['mjPrompt']}")
    print("\n" + "=" * 60)
