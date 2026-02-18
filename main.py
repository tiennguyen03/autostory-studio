import os
import sys
from dotenv import load_dotenv
from openai import OpenAI

from generate_script import generate_script, summarize_input
from generate_voiceover import generate_voiceover, load_vo_config
from generate_images import (
    load_style_prompt, generate_visual_bible, build_scene_prompts,
    generate_cref_prompt, load_refs, init_refs,
)
import json

load_dotenv()



if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python3 main.py <story-name>")
        print("Example: python3 main.py israel-keyes")
        print("\nMake sure stories/<story-name>/input.txt exists first.")
        sys.exit(1)

    story_name = sys.argv[1]
    story_dir = os.path.join("stories", story_name)
    input_path = os.path.join(story_dir, "input.txt")

    if not os.path.exists(input_path):
        print(f"Error: {input_path} not found.")
        print(f"Create the folder and drop your article in: stories/{story_name}/input.txt")
        sys.exit(1)

    input_text = open(input_path).read().strip()
    if not input_text:
        print(f"Error: {input_path} is empty. Paste your article in and save it first.")
        sys.exit(1)

    print(f"=== AutoStory Pipeline: {story_name} ===\n")

    client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
    base_style_prompt = load_style_prompt()

    # Summarize article for scene context injection
    print("Summarizing source article for scene context...")
    article_summary = summarize_input(client, input_text)
    summary_path = os.path.join(story_dir, "article-summary.txt")
    with open(summary_path, "w") as f:
        f.write(article_summary)
    print(f"  Summary ready ({len(article_summary)} chars)\n")

    # ── Step 1: Generate Script ──────────────────────────────────────────
    print("Step 1: Script Generation")
    script = generate_script(input_text)

    script_path = os.path.join(story_dir, "script.txt")
    with open(script_path, "w") as f:
        f.write(script)

    print(f"\n{script}")
    print(f"\nSaved: {script_path}")

    script_lines = [line.strip() for line in script.strip().split("\n") if line.strip()]

    # ── Step 2: Voiceover ────────────────────────────────────────────────
    vo_config = load_vo_config()

    if not vo_config.get("voice_id"):
        print("\nStep 2: Voiceover — skipped (no voice_id in voiceover-config.json)")
    else:
        print("\nStep 2: Voiceover")
        try:
            result = generate_voiceover(script_lines, story_dir, vo_config)
            print(f"  Audio: {result['audio_path']}")
            print(f"  Metadata: {result['meta_path']}")
            print(f"  Characters used: {result['metadata']['char_count']}")
        except Exception as e:
            print(f"  Voiceover error: {e}")
            print("  Continuing pipeline without voiceover...")

    # ── Step 3: Visual Bible + Character Reference Prompt ────────────────
    print("\nStep 3: Visual Bible")
    visual_bible = generate_visual_bible(client, script_lines)

    bible_path = os.path.join(story_dir, "visual-bible.json")
    with open(bible_path, "w") as f:
        json.dump(visual_bible, f, indent=2)

    print(json.dumps(visual_bible, indent=2))
    print(f"\nSaved: {bible_path}")

    # Generate cref prompt
    cref_prompt = generate_cref_prompt(visual_bible, base_style_prompt)
    cref_prompt_path = os.path.join(story_dir, "cref-prompt.txt")
    with open(cref_prompt_path, "w") as f:
        f.write(cref_prompt)

    print(f"\nCharacter reference prompt for MidJourney:")
    print(f"  {cref_prompt}")
    print(f"\nSaved: {cref_prompt_path}")

    # ── Step 4: Check References ─────────────────────────────────────────
    refs_path = init_refs(story_dir)
    refs = load_refs(story_dir)

    if refs["crefUrl"] or refs["srefUrl"]:
        print(f"\nStep 4: References loaded from {refs_path}")
        if refs["crefUrl"]:
            print(f"  cref: {refs['crefUrl']} (cw: {refs['cw']})")
        if refs["srefUrl"]:
            print(f"  sref: {refs['srefUrl']} (sw: {refs['sw']})")
    else:
        print(f"\nStep 4: No references set yet.")
        print(f"  To add character/style references:")
        print(f"  1. Paste the cref prompt above into MidJourney")
        print(f"  2. Copy the image URL into {refs_path}")
        print(f"  Scene prompts will generate without --cref/--sref for now.")

    # ── Step 5: Scene Prompts ────────────────────────────────────────────
    print("\nStep 5: Scene Prompts")
    scene_prompts = build_scene_prompts(
        client, script_lines, visual_bible, base_style_prompt,
        article_summary=article_summary,
        sref_url=refs["srefUrl"],
        cref_url=refs["crefUrl"],
        cw=refs["cw"],
        sw=refs["sw"],
    )

    prompts_path = os.path.join(story_dir, "scene-prompts.json")
    with open(prompts_path, "w") as f:
        json.dump(scene_prompts, f, indent=2)

    for sp in scene_prompts:
        print(f"\n[{sp['index']}] {sp['scriptLine']}")
        print(f"    → {sp['mjPrompt']}")

    print(f"\nSaved: {prompts_path}")
    print(f"\n=== Done: {story_name} ===")
