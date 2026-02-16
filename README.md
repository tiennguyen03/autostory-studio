# AutoStory Studio

A pipeline that transforms articles and text into cinematic short-form video content — generating narration scripts, voiceover audio, visual bibles, and MidJourney image prompts.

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

Set your ElevenLabs voice in `voiceover-config.json`:
```json
{
  "voice_id": "your-voice-id",
  "model_id": "eleven_multilingual_v2",
  "output_format": "mp3_44100_128",
  "voice_settings": {
    "stability": 0.5,
    "similarity_boost": 0.75,
    "style": 0.0
  }
}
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
- **Step 2:** Generates voiceover audio via ElevenLabs
- **Step 3:** Creates a visual bible (characters, locations, props) + a MidJourney character reference prompt
- **Step 4:** Checks for reference image URLs in `refs.json`
- **Step 5:** Builds MidJourney-ready scene prompts

### 3. Add character/style references (optional)
After Step 3, paste the generated `cref-prompt.txt` into MidJourney to create a character reference image. Then update `stories/my-story/refs.json`:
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
| `voiceover.mp3` | ElevenLabs narration audio |
| `voiceover.json` | Voiceover metadata (voice, model, char count) |
| `visual-bible.json` | Characters, locations, props, do-not list |
| `cref-prompt.txt` | MidJourney prompt for character reference image |
| `refs.json` | Character and style reference URLs |
| `scene-prompts.json` | Final MidJourney prompts per scene |

## Running Scripts Standalone

You can also run individual nodes independently:
```bash
python3 generate_script.py my-story       # Just script generation
python3 generate_images.py my-story       # Just visual bible + scene prompts
```

## Pipeline Architecture

```
Node A (generate_script.py)
  Article → summarize (gpt-4o-mini) → script (gpt-4o)

Node VO (generate_voiceover.py)
  Script → text prep → ElevenLabs TTS → voiceover.mp3

Node B (generate_images.py)
  Script → visual bible JSON (characters, locations, props)

Node C (generate_images.py)
  Visual bible → cref MidJourney prompt → user provides URLs in refs.json

Node D (generate_images.py)
  Loads base style prompt from prompts/image-style-prompt.txt

Node E (generate_images.py)
  Script lines + visual bible + style → shot spec scene inserts → MidJourney prompts
```

Scene inserts are shot specs (not narration) — they describe only what the camera sees. Abstract words like "legend", "mystery", "tension" are banned and auto-regenerated if detected.

## Prompts

Shared prompt templates live in `prompts/`:
- `script-structure-prompt.txt` — 7-part narrative structure for script generation
- `image-style-prompt.txt` — Base MidJourney style with `[INSERT SCENE HERE]` placeholder

## Style

- Hand-drawn courtroom sketch, muted palette, faceless characters
- MidJourney params: `--ar 9:16 --style raw --q 2 --v 6 --no text`
- `--cref` applied only when the main character appears in a scene
- `--sref` applied to all scenes when provided
- Single main character only for `--cref` (by design)
