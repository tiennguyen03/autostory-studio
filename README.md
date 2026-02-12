# AutoStory Studio

A pipeline that transforms articles and text into cinematic short-form video content — generating narration scripts, visual bibles, and MidJourney image prompts.

## Setup

```bash
pip3 install python-dotenv openai requests
```

Create a `.env` file:
```
OPENAI_API_KEY=your-key
ELEVENLABS_API_KEY=your-key
DISCORD_TOKEN=your-token
```

## Usage

### 1. Create a story folder
```bash
mkdir -p stories/my-story
```

Drop your article/text into `stories/my-story/input.txt`.

### 2. Run the pipeline
```bash
python3 main.py my-story
```

The pipeline runs step-by-step with confirmation prompts:
- **Step 1:** Generates a cinematic script from the input
- **Step 2:** Creates a visual bible (characters, locations, props) + a MidJourney character reference prompt
- **Step 3:** Checks for reference image URLs in `refs.json`
- **Step 4:** Builds MidJourney-ready scene prompts

### 3. Add character/style references (optional)
After Step 2, paste the generated `cref-prompt.txt` into MidJourney to create a character reference image. Then update `stories/my-story/refs.json`:
```json
{
  "crefUrl": "your-midjourney-image-url",
  "srefUrl": "your-style-reference-url",
  "cw": 70,
  "sw": 50
}
```
Re-run the pipeline to generate scene prompts with `--cref` and `--sref`.

## Output (per story)

| File | Description |
|------|-------------|
| `input.txt` | Source article |
| `script.txt` | Cinematic narration script |
| `visual-bible.json` | Characters, locations, props, do-not list |
| `cref-prompt.txt` | MidJourney prompt for character reference image |
| `refs.json` | Character and style reference URLs |
| `scene-prompts.json` | Final MidJourney prompts per scene |

## Prompts

Shared prompt templates live in `prompts/`:
- `script-structure-prompt.txt` — 7-part narrative structure for script generation
- `image-style-prompt.txt` — Base MidJourney style with `[INSERT SCENE HERE]` placeholder
