import os
import sys
import json
import logging
from dotenv import load_dotenv
from openai import OpenAI

from extract_story_facts import extract_story_facts
from generate_script import generate_script
from generate_shots import generate_shot_plan
from generate_voiceover import generate_voiceover, load_vo_config
from generate_images import (
    load_style_prompt, generate_visual_bible, build_scene_prompts,
    generate_cref_prompt, load_refs, init_refs,
)

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)
logger = logging.getLogger(__name__)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        logger.error("Usage: python3 main.py <story-name>")
        logger.error("Example: python3 main.py israel-keyes")
        logger.error("Make sure stories/<story-name>/input.txt exists first.")
        sys.exit(1)

    story_name = sys.argv[1]
    story_dir = os.path.join("stories", story_name)
    input_path = os.path.join(story_dir, "input.txt")

    if not os.path.exists(input_path):
        logger.error("Error: %s not found.", input_path)
        logger.error("Create the folder and drop your article in: stories/%s/input.txt", story_name)
        sys.exit(1)

    with open(input_path) as f:
        input_text = f.read().strip()
    if not input_text:
        logger.error("Error: %s is empty. Paste your article in and save it first.", input_path)
        sys.exit(1)

    logger.info("=== AutoStory Pipeline: %s ===", story_name)

    client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
    base_style_prompt = load_style_prompt()

    # ── Step 1: Extract Story Facts ──────────────────────────────────────
    logger.info("Step 1: Story Fact Extraction")
    story_facts = extract_story_facts(client, input_text)

    facts_path = os.path.join(story_dir, "story-facts.json")
    with open(facts_path, "w") as f:
        json.dump(story_facts, f, indent=2)
    logger.info("Saved: %s", facts_path)

    # Stringify facts for scene context injection
    story_facts_text = json.dumps(story_facts, indent=2)

    # ── Step 2: Generate Script ──────────────────────────────────────────
    logger.info("Step 2: Script Generation (from structured facts)")
    script = generate_script(story_facts)

    script_path = os.path.join(story_dir, "script.txt")
    with open(script_path, "w") as f:
        f.write(script)

    logger.info("Generated script:\n%s", script)
    logger.info("Saved: %s", script_path)

    script_lines = [line.strip() for line in script.strip().split("\n") if line.strip()]
    logger.info("Script: %d beats", len(script_lines))

    # ── Step 3: Shot Plan ────────────────────────────────────────────────
    logger.info("Step 3: Shot Planning (grouping %d beats into 10-15 shots)", len(script_lines))
    shots = generate_shot_plan(client, script_lines)

    shots_path = os.path.join(story_dir, "shots.json")
    with open(shots_path, "w") as f:
        json.dump(shots, f, indent=2)
    logger.info("Saved: %s (%d shots)", shots_path, len(shots))

    for shot in shots:
        logger.info("[Shot %d] %s (%d beats)", shot["shotNumber"], shot["visualSummary"], len(shot["beats"]))

    # ── Step 4: Voiceover ────────────────────────────────────────────────
    vo_config = load_vo_config()

    if not vo_config.get("voice_id"):
        logger.info("Step 4: Voiceover — skipped (no voice_id in voiceover-config.json)")
    else:
        logger.info("Step 4: Voiceover")
        try:
            result = generate_voiceover(script_lines, story_dir, vo_config)
            logger.info("Audio: %s", result['audio_path'])
            logger.info("Metadata: %s", result['meta_path'])
            logger.info("Characters used: %d", result['metadata']['char_count'])
        except Exception as e:
            logger.error("Voiceover error: %s", e)
            logger.warning("Continuing pipeline without voiceover...")

    # ── Step 5: Visual Bible + Character Reference Prompt ────────────────
    logger.info("Step 5: Visual Bible")
    visual_bible = generate_visual_bible(client, script_lines)

    bible_path = os.path.join(story_dir, "visual-bible.json")
    with open(bible_path, "w") as f:
        json.dump(visual_bible, f, indent=2)

    logger.info("Visual bible:\n%s", json.dumps(visual_bible, indent=2))
    logger.info("Saved: %s", bible_path)

    # Generate cref prompt
    cref_prompt = generate_cref_prompt(visual_bible, base_style_prompt)
    cref_prompt_path = os.path.join(story_dir, "cref-prompt.txt")
    with open(cref_prompt_path, "w") as f:
        f.write(cref_prompt)

    logger.info("Character reference prompt for MidJourney: %s", cref_prompt)
    logger.info("Saved: %s", cref_prompt_path)

    # ── Step 6: Check References ─────────────────────────────────────────
    refs_path = init_refs(story_dir)
    refs = load_refs(story_dir)

    if refs["crefUrl"] or refs["srefUrl"]:
        logger.info("Step 6: References loaded from %s", refs_path)
        if refs["crefUrl"]:
            logger.info("cref: %s (cw: %d)", refs['crefUrl'], refs['cw'])
        if refs["srefUrl"]:
            logger.info("sref: %s (sw: %d)", refs['srefUrl'], refs['sw'])
    else:
        logger.info("Step 6: No references set yet.")
        logger.info("To add character/style references:")
        logger.info("1. Paste the cref prompt above into MidJourney")
        logger.info("2. Copy the image URL into %s", refs_path)
        logger.info("Scene prompts will generate without --cref/--sref for now.")

    # ── Step 7: Scene Prompts (shot-based) ────────────────────────────────
    logger.info("Step 7: Scene Prompts (%d shots)", len(shots))
    scene_prompts = build_scene_prompts(
        client, shots, visual_bible, base_style_prompt,
        story_facts_text=story_facts_text,
        sref_url=refs["srefUrl"],
        cref_url=refs["crefUrl"],
        cw=refs["cw"],
        sw=refs["sw"],
    )

    prompts_path = os.path.join(story_dir, "scene-prompts.json")
    with open(prompts_path, "w") as f:
        json.dump(scene_prompts, f, indent=2)

    for sp in scene_prompts:
        logger.info("[Shot %d] %s", sp['shotNumber'], sp['visualSummary'])
        logger.info("    -> %s", sp['mjPrompt'][:200])

    logger.info("Saved: %s", prompts_path)
    logger.info("=== Done: %s (%d shots) ===", story_name, len(scene_prompts))
