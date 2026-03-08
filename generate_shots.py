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


def _parse_json_response(raw: str):
    """Strip markdown fences and parse JSON from an LLM response."""
    text = raw.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else text[3:]
        if text.endswith("```"):
            text = text[:-3]
        text = text.strip()
    return json.loads(text)


def generate_shot_plan(client: OpenAI, script_lines: list[str]) -> list[dict]:
    """Group script beats into 10-15 visual shots using GPT."""

    numbered_script = "\n".join(f"{i}: {line}" for i, line in enumerate(script_lines))

    response = client.chat.completions.create(
        model="gpt-4o",
        messages=[
            {
                "role": "system",
                "content": (
                    "You are a visual director planning shots for a cinematic short video.\n\n"
                    "Given a script (one beat per line, numbered), group the beats into 10-15 visual shots.\n\n"
                    "GROUPING RULES — combine beats into one shot when they:\n"
                    "- Occur in the same location\n"
                    "- Describe one discovery or realization\n"
                    "- Describe the same continuous action\n"
                    "- Escalate the same moment\n\n"
                    "START A NEW SHOT when:\n"
                    "- The location changes\n"
                    "- The timeline jumps (days, weeks, years)\n"
                    "- A new character appears\n"
                    "- A major reveal occurs\n\n"
                    "Each shot should contain 2-5 beats.\n"
                    "Target: 10-15 shots total.\n\n"
                    "For each shot, write a short visualSummary (one sentence describing what the camera sees).\n"
                    "The visualSummary should be a concrete, drawable scene — no abstract language.\n\n"
                    "Output format: Return ONLY a JSON array of objects:\n"
                    "[\n"
                    '  { "shotNumber": 1, "beatIndices": [0, 1, 2, 3], "beats": ["line 0 text", ...], "visualSummary": "..." },\n'
                    "  ...\n"
                    "]\n\n"
                    "No markdown fences. No explanations. Only the JSON array."
                ),
            },
            {
                "role": "user",
                "content": f"Here is the script:\n\n{numbered_script}",
            },
        ],
        temperature=0.3,
    )

    shots = _parse_json_response(response.choices[0].message.content)

    # Validate structure
    if not isinstance(shots, list) or len(shots) == 0:
        raise ValueError(f"Shot planner returned invalid output: expected list, got {type(shots)}")

    for shot in shots:
        if "shotNumber" not in shot or "beats" not in shot or "visualSummary" not in shot:
            raise ValueError(f"Shot missing required keys: {shot}")

    logger.info("Shot plan: %d beats → %d shots", len(script_lines), len(shots))
    return shots


if __name__ == "__main__":
    if len(sys.argv) < 2:
        logger.error("Usage: python3 generate_shots.py <story-name>")
        logger.error("Example: python3 generate_shots.py black-dahlia")
        logger.error("Make sure stories/<story-name>/script.txt exists first.")
        sys.exit(1)

    story_name = sys.argv[1]
    story_dir = os.path.join("stories", story_name)
    script_file = os.path.join(story_dir, "script.txt")

    if not os.path.exists(script_file):
        logger.error("Error: %s not found. Run generate_script.py first.", script_file)
        sys.exit(1)

    logger.info("Story: %s", story_name)

    with open(script_file) as f:
        raw = f.read()
    script_lines = [line.strip() for line in raw.strip().split("\n") if line.strip()]
    logger.info("Script: %d beats", len(script_lines))

    client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
    shots = generate_shot_plan(client, script_lines)

    shots_path = os.path.join(story_dir, "shots.json")
    with open(shots_path, "w") as f:
        json.dump(shots, f, indent=2)
    logger.info("Saved: %s", shots_path)

    for shot in shots:
        logger.info("[Shot %d] %s", shot["shotNumber"], shot["visualSummary"])
        for beat in shot["beats"]:
            logger.info("    - %s", beat)
