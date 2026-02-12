import os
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


# ── Node E: Scene Prompt Builder ────────────────────────────────────────────
def build_scene_prompts(
    client: OpenAI,
    script_lines: list[str],
    visual_bible: dict,
    base_style_prompt: str,
    sref_url: str = "",
    cref_url: str = "",
    cw: int = 70,
    sw: int = 50,
) -> list[dict]:
    bible_summary = json.dumps(visual_bible, indent=2)

    BANNED_WORDS = [
        "legend", "enigma", "mystery", "intrigue", "tension", "dread", "panic",
        "suspense", "haunting", "chilling", "foreboding", "ominous", "sinister",
        "eerie", "unsettling", "symbolic", "metaphor", "irony", "poetic",
    ]

    SHOT_SPEC_PROMPT = (
        "You are a storyboard shot spec writer. For each numbered script line, write a compact "
        "shot spec describing ONLY what the camera sees. This is NOT narration.\n\n"
        "Each shot spec must prioritize in this order:\n"
        "1) SUBJECTS: who/what is visible (main recurring subject first if present)\n"
        "2) ACTION: what is physically happening\n"
        "3) SETTING: where it takes place\n"
        "4) PROPS: key visible objects\n"
        "5) LIGHTING/WEATHER: concrete cues (night, rain, fluorescent light, fog, etc.)\n"
        "6) CAMERA (optional): framing or angle if helpful (wide shot, close-up, overhead)\n\n"
        "HARD RULES:\n"
        "- Only describe what can be drawn or photographed. No abstract story words.\n"
        f"- BANNED words (never use): {', '.join(BANNED_WORDS)}\n"
        "- Replace abstract concepts with visual equivalents: posture, distance, objects in hand, "
        "environment conditions, physical gestures, visible damage, evidence.\n"
        "- If the script line is conceptual (time passing, investigation, uncertainty), depict a "
        "concrete visual proxy — physical materials, documents, equipment, environments, or objects "
        "that would plausibly exist in that scenario and era. No readable text.\n"
        "- Characters are always faceless — never describe facial features.\n"
        "- Main recurring subject described first when present.\n"
        "- Secondary subjects described generically with a role descriptor.\n"
        "- Avoid hyper-specific model codes or niche jargon unless visually important.\n"
        "- Format: single line of comma-separated fragments, OR up to two short literal lines max.\n"
        "- No poetic phrasing. No long narrative sentences.\n\n"
        "Use the visual bible below for consistent character/location/prop descriptions:\n"
        f"{bible_summary}\n\n"
        "Return ONLY a JSON array of objects with keys: \"index\" (int) and \"sceneInsert\" (string). "
        "No markdown fences."
    )

    numbered = "\n".join(f"{i}: {line}" for i, line in enumerate(script_lines))

    response = client.chat.completions.create(
        model="gpt-4o",
        messages=[
            {"role": "system", "content": SHOT_SPEC_PROMPT},
            {"role": "user", "content": numbered},
        ],
        temperature=0.5,
    )

    scene_inserts = json.loads(response.choices[0].message.content)

    # Quality check: flag inserts that contain banned words or lack concrete nouns
    bad_indices = []
    for item in scene_inserts:
        insert_lower = item["sceneInsert"].lower()
        if any(word in insert_lower for word in BANNED_WORDS):
            bad_indices.append(item["index"])

    # Regenerate flagged inserts
    if bad_indices:
        bad_lines = "\n".join(f"{i}: {script_lines[i]}" for i in bad_indices if i < len(script_lines))
        retry = client.chat.completions.create(
            model="gpt-4o",
            messages=[
                {"role": "system", "content": SHOT_SPEC_PROMPT},
                {
                    "role": "user",
                    "content": (
                        "The following shot specs contained abstract/banned words. "
                        "Rewrite them with ONLY concrete, drawable details:\n\n" + bad_lines
                    ),
                },
            ],
            temperature=0.4,
        )
        fixes = json.loads(retry.choices[0].message.content)
        fix_map = {item["index"]: item["sceneInsert"] for item in fixes}
        for item in scene_inserts:
            if item["index"] in fix_map:
                item["sceneInsert"] = fix_map[item["index"]]

    # Build final MidJourney prompts
    results = []
    main_name = visual_bible.get("mainCharacter", {}).get("name", "").lower()

    for item in scene_inserts:
        idx = item["index"]
        scene_insert = item["sceneInsert"]
        script_line = script_lines[idx] if idx < len(script_lines) else ""

        # Replace placeholder in base style prompt
        mj_prompt = base_style_prompt.replace("[INSERT SCENE HERE]", scene_insert)

        # Determine if main character is in this scene
        has_main_char = main_name and main_name in script_line.lower()

        # Append reference parameters
        if sref_url:
            mj_prompt += f" --sref {sref_url} --sw {sw}"
        if cref_url and has_main_char:
            mj_prompt += f" --cref {cref_url} --cw {cw}"

        results.append({
            "index": idx,
            "scriptLine": script_line,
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

    # Node E: Build scene prompts
    print("Building scene prompts...")
    scene_prompts = build_scene_prompts(client, script_lines, visual_bible, base_style_prompt)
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
