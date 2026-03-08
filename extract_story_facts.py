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

EXTRACTION_PROMPT = """\
You are a story researcher preparing material for a cinematic short-form documentary script.

Given source text about a real event, crime, mystery, or historical case, extract the most \
story-critical facts. Do NOT write a summary. Extract structured data.

Focus on:
- The strangest, most disturbing, most curiosity-generating facts
- Timeline events that move the story forward
- Specific details people would repeat to others
- Only the people essential to the story (use role descriptions, not just names)

Output ONLY a JSON object with these keys:

- "topic": one-line description of the case/event
- "hook_candidates": array of 3-5 of the most shocking or curiosity-generating facts (short sentences)
- "timeline_points": array of 8-15 key chronological events (short, factual)
- "disturbing_details": array of 3-8 specific unsettling details that make this case memorable
- "central_figures": array of objects {"name": "...", "role": "...", "description": "..."} — only 1-4 people max
- "investigation_turns": array of 3-6 key twists (false leads, suspects, confessions, evidence)
- "final_outcome": short string describing how it ended (solved/unsolved/convicted/disappeared/etc.)
- "memorable_visuals": array of 3-6 concrete visual details that could be illustrated (objects, scenes, settings)

Rules:
- Prefer vivid, specific details over broad statements
- Do NOT include cultural commentary or legacy notes
- Do NOT include every name from the source — only the essential ones
- Keep each array item to 1-2 sentences max
- No markdown fences. No explanations. Only the JSON object."""


def _parse_json_response(raw: str) -> dict:
    """Strip markdown fences and parse JSON from an LLM response."""
    text = raw.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else text[3:]
        if text.endswith("```"):
            text = text[:-3]
        text = text.strip()
    return json.loads(text)


def _chunk_text(text: str, chunk_size: int = 8000, overlap: int = 500) -> list:
    """Split text into overlapping chunks for processing."""
    chunks = []
    start = 0
    while start < len(text):
        end = start + chunk_size
        # Try to break at a paragraph or sentence boundary
        if end < len(text):
            # Look for paragraph break near the end
            para_break = text.rfind("\n\n", start + chunk_size - 1000, end)
            if para_break > start:
                end = para_break
            else:
                # Look for sentence break
                sent_break = text.rfind(". ", start + chunk_size - 500, end)
                if sent_break > start:
                    end = sent_break + 1
        chunks.append(text[start:end])
        start = end - overlap
    return chunks


def _extract_from_text(client: OpenAI, text: str, model: str = "gpt-4o") -> dict:
    """Extract structured story facts from a single text block."""
    response = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": EXTRACTION_PROMPT},
            {"role": "user", "content": text},
        ],
        temperature=0.3,
    )
    return _parse_json_response(response.choices[0].message.content)


def _merge_facts(client: OpenAI, fact_list: list) -> dict:
    """Merge multiple chunk extractions into one deduplicated fact set."""
    combined = json.dumps(fact_list, indent=2)

    response = client.chat.completions.create(
        model="gpt-4o",
        messages=[
            {
                "role": "system",
                "content": (
                    "You are merging multiple story fact extractions from different chunks of the same article.\n\n"
                    "Combine them into a single deduplicated JSON object with the same schema:\n"
                    "- topic, hook_candidates, timeline_points, disturbing_details, central_figures, "
                    "investigation_turns, final_outcome, memorable_visuals\n\n"
                    "Rules:\n"
                    "- Remove duplicates and near-duplicates\n"
                    "- Keep the most vivid/specific version when two items overlap\n"
                    "- Put timeline_points in chronological order\n"
                    "- Limit central_figures to the 1-4 most important people\n"
                    "- Rank hook_candidates by how shocking/curiosity-generating they are\n"
                    "- Prefer disturbing details over generic facts\n"
                    "- Output ONLY the merged JSON object, no markdown fences"
                ),
            },
            {"role": "user", "content": f"Merge these extractions:\n\n{combined}"},
        ],
        temperature=0.2,
    )
    return _parse_json_response(response.choices[0].message.content)


def extract_story_facts(client: OpenAI, input_text: str) -> dict:
    """Extract structured story facts from source text.

    Short texts (<20k chars): single GPT-4o extraction.
    Long texts: chunk → extract per chunk (gpt-4o-mini) → merge (gpt-4o).
    """
    if len(input_text) < 20000:
        logger.info("Short input (%d chars) — single extraction pass", len(input_text))
        facts = _extract_from_text(client, input_text, model="gpt-4o")
    else:
        logger.info("Long input (%d chars) — chunking and extracting", len(input_text))
        chunks = _chunk_text(input_text)
        logger.info("Split into %d chunks", len(chunks))

        chunk_facts = []
        for i, chunk in enumerate(chunks):
            logger.info("Extracting from chunk %d/%d (%d chars)...", i + 1, len(chunks), len(chunk))
            facts_i = _extract_from_text(client, chunk, model="gpt-4o-mini")
            chunk_facts.append(facts_i)

        logger.info("Merging %d chunk extractions...", len(chunk_facts))
        facts = _merge_facts(client, chunk_facts)

    # Validate required keys
    required = ["topic", "hook_candidates", "timeline_points", "disturbing_details",
                "central_figures", "investigation_turns", "final_outcome", "memorable_visuals"]
    for key in required:
        if key not in facts:
            facts[key] = [] if key != "final_outcome" and key != "topic" else ""

    logger.info("Extraction complete: %s", facts.get("topic", "unknown"))
    logger.info("  hooks: %d, timeline: %d, disturbing: %d, figures: %d, turns: %d, visuals: %d",
                len(facts.get("hook_candidates", [])),
                len(facts.get("timeline_points", [])),
                len(facts.get("disturbing_details", [])),
                len(facts.get("central_figures", [])),
                len(facts.get("investigation_turns", [])),
                len(facts.get("memorable_visuals", [])))
    return facts


if __name__ == "__main__":
    if len(sys.argv) < 2:
        logger.error("Usage: python3 extract_story_facts.py <story-name>")
        logger.error("Example: python3 extract_story_facts.py black-dahlia")
        logger.error("Make sure stories/<story-name>/input.txt exists first.")
        sys.exit(1)

    story_name = sys.argv[1]
    story_dir = os.path.join("stories", story_name)
    input_path = os.path.join(story_dir, "input.txt")

    if not os.path.exists(input_path):
        logger.error("Error: %s not found.", input_path)
        sys.exit(1)

    logger.info("Story: %s", story_name)
    with open(input_path) as f:
        input_text = f.read().strip()

    client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
    facts = extract_story_facts(client, input_text)

    facts_path = os.path.join(story_dir, "story-facts.json")
    with open(facts_path, "w") as f:
        json.dump(facts, f, indent=2)
    logger.info("Saved: %s", facts_path)
