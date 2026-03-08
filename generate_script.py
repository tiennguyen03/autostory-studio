import os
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

with open("prompts/script-structure-prompt.txt") as _f:
    SCRIPT_STRUCTURE = _f.read()


def summarize_input(client: OpenAI, input_text: str) -> str:
    """Condense long input text to key facts and dramatic moments.

    NOTE: This is a legacy utility kept for backward compatibility.
    The primary pipeline now uses extract_story_facts.py instead.
    """
    response = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[
            {
                "role": "system",
                "content": (
                    "You are a research assistant. Summarize the following text into its key facts, "
                    "characters, dramatic events, twists, and outcomes. Keep all specific names, dates, "
                    "and locations. Be concise but preserve every dramatic detail. Max 2000 words."
                ),
            },
            {"role": "user", "content": input_text},
        ],
        temperature=0.3,
    )
    return response.choices[0].message.content


def _format_facts_for_script(story_facts: dict) -> str:
    """Format structured story facts into a clear text block for the script generator."""
    parts = []

    topic = story_facts.get("topic", "")
    if topic:
        parts.append(f"TOPIC: {topic}")

    hooks = story_facts.get("hook_candidates", [])
    if hooks:
        parts.append("HOOK CANDIDATES (most shocking facts):")
        for h in hooks:
            parts.append(f"  - {h}")

    timeline = story_facts.get("timeline_points", [])
    if timeline:
        parts.append("\nTIMELINE (chronological events):")
        for t in timeline:
            parts.append(f"  - {t}")

    disturbing = story_facts.get("disturbing_details", [])
    if disturbing:
        parts.append("\nDISTURBING DETAILS (unforgettable specifics):")
        for d in disturbing:
            parts.append(f"  - {d}")

    figures = story_facts.get("central_figures", [])
    if figures:
        parts.append("\nCENTRAL FIGURES:")
        for fig in figures:
            if isinstance(fig, dict):
                parts.append(f"  - {fig.get('name', 'Unknown')}: {fig.get('role', '')} — {fig.get('description', '')}")
            else:
                parts.append(f"  - {fig}")

    turns = story_facts.get("investigation_turns", [])
    if turns:
        parts.append("\nINVESTIGATION TURNS:")
        for t in turns:
            parts.append(f"  - {t}")

    outcome = story_facts.get("final_outcome", "")
    if outcome:
        parts.append(f"\nFINAL OUTCOME: {outcome}")

    visuals = story_facts.get("memorable_visuals", [])
    if visuals:
        parts.append("\nMEMORABLE VISUALS:")
        for v in visuals:
            parts.append(f"  - {v}")

    return "\n".join(parts)


def generate_script(story_facts: dict) -> str:
    """Generate a cinematic script from structured story facts."""
    client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

    facts_text = _format_facts_for_script(story_facts)

    response = client.chat.completions.create(
        model="gpt-4o",
        messages=[
            {
                "role": "system",
                "content": (
                    "You are a cinematic script writer. Follow the structure and style rules below EXACTLY. "
                    "You will receive structured story facts extracted from source material. "
                    "Use these facts to write a script following this format:\n\n"
                    f"{SCRIPT_STRUCTURE}"
                ),
            },
            {
                "role": "user",
                "content": (
                    "Here are the structured story facts. Generate the script from these:\n\n"
                    f"{facts_text}"
                ),
            },
        ],
        temperature=0.9,
    )

    return response.choices[0].message.content


if __name__ == "__main__":
    if len(sys.argv) < 2:
        logger.error("Usage: python3 generate_script.py <story-name>")
        logger.error("Example: python3 generate_script.py db-cooper")
        logger.error("Make sure stories/<story-name>/story-facts.json exists first.")
        logger.error("Run extract_story_facts.py first if needed.")
        sys.exit(1)

    story_name = sys.argv[1]
    story_dir = os.path.join("stories", story_name)
    facts_path = os.path.join(story_dir, "story-facts.json")

    if not os.path.exists(facts_path):
        logger.error("Error: %s not found. Run extract_story_facts.py first.", facts_path)
        sys.exit(1)

    logger.info("Story: %s", story_name)
    logger.info("Reading story facts from: %s", facts_path)

    with open(facts_path) as f:
        story_facts = json.load(f)

    script = generate_script(story_facts)
    logger.info("Generated script:\n%s", script)

    script_path = os.path.join(story_dir, "script.txt")
    with open(script_path, "w") as f:
        f.write(script)
    logger.info("Script saved to: %s", script_path)
