import os
import sys
from dotenv import load_dotenv
from openai import OpenAI

from generate_script import generate_script
from generate_images import load_style_prompt, generate_visual_bible, build_scene_prompts
import json

load_dotenv()


def confirm(step_name):
    """Ask user to confirm before proceeding to next step."""
    response = input(f"\nProceed to: {step_name}? [Y/n] ").strip().lower()
    if response in ("n", "no"):
        print("Stopped.")
        sys.exit(0)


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

    # ── Step 1: Generate Script ──────────────────────────────────────────
    print("Step 1: Script Generation")
    script = generate_script(input_text)

    script_path = os.path.join(story_dir, "script.txt")
    with open(script_path, "w") as f:
        f.write(script)

    print(f"\n{script}")
    print(f"\nSaved: {script_path}")

    # ── Step 2: Visual Bible ─────────────────────────────────────────────
    confirm("Visual Bible Generation")

    script_lines = [line.strip() for line in script.strip().split("\n") if line.strip()]

    print("\nStep 2: Visual Bible")
    visual_bible = generate_visual_bible(client, script_lines)

    bible_path = os.path.join(story_dir, "visual-bible.json")
    with open(bible_path, "w") as f:
        json.dump(visual_bible, f, indent=2)

    print(json.dumps(visual_bible, indent=2))
    print(f"\nSaved: {bible_path}")

    # ── Step 3: Scene Prompts ────────────────────────────────────────────
    confirm("Scene Prompt Generation")

    print("\nStep 3: Scene Prompts")
    base_style_prompt = load_style_prompt()
    scene_prompts = build_scene_prompts(client, script_lines, visual_bible, base_style_prompt)

    prompts_path = os.path.join(story_dir, "scene-prompts.json")
    with open(prompts_path, "w") as f:
        json.dump(scene_prompts, f, indent=2)

    for sp in scene_prompts:
        print(f"\n[{sp['index']}] {sp['scriptLine']}")
        print(f"    → {sp['mjPrompt']}")

    print(f"\nSaved: {prompts_path}")
    print(f"\n=== Done: {story_name} ===")
