# AutoStory Studio

A pipeline that transforms articles and text into cinematic short-form video content — extracting story facts, generating narration scripts, grouping beats into visual shots, and producing MidJourney image prompts with safety-filtered scene generation.

## Setup

```bash
pip3 install python-dotenv openai requests discord.py aiohttp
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
    "speed": 0.90,
    "stability": 0.60,
    "similarity_boost": 0.20,
    "style": 0.05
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

The pipeline runs 7 steps automatically:
- **Step 1:** Extracts structured story facts from the source (hooks, timeline, disturbing details, figures, investigation turns, outcome, visuals)
- **Step 2:** Generates a cinematic script from the structured facts (30-40 beats)
- **Step 3:** Groups beats into 10-15 visual shots
- **Step 4:** Generates voiceover audio via ElevenLabs
- **Step 5:** Creates a visual bible (characters, locations, props) + MidJourney character reference prompt
- **Step 6:** Checks for reference image URLs in `refs.json`
- **Step 7:** Builds context-aware MidJourney scene prompts (per-shot GPT-4o calls with safety layer)

### 3. Add character/style references (optional)
After Step 5, paste the generated `cref-prompt.txt` into MidJourney to create a character reference image. Then update `stories/my-story/refs.json`:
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
| `story-facts.json` | Structured fact extraction (hooks, timeline, details, figures) |
| `script.txt` | Cinematic narration script (30-40 beats) |
| `shots.json` | Shot plan — beats grouped into 10-15 visual shots |
| `voiceover.mp3` | ElevenLabs narration audio |
| `voiceover.json` | Voiceover metadata (voice, model, char count) |
| `visual-bible.json` | Characters, locations, props, do-not list |
| `cref-prompt.txt` | MidJourney prompt for character reference image |
| `refs.json` | Character and style reference URLs |
| `scene-prompts.json` | Final MidJourney prompts per shot |
| `assets.json` | Bot-managed production state per shot |
| `videos/` | Downloaded MidJourney video clips per shot |

## Running Scripts Standalone

```bash
python3 extract_story_facts.py my-story   # Extract structured facts from input
python3 generate_script.py my-story       # Generate script (requires story-facts.json)
python3 generate_shots.py my-story        # Generate shot plan (requires script.txt)
python3 generate_images.py my-story       # Visual bible + scene prompts (requires shots.json)
```

## Pipeline Architecture

```
Article (input.txt)
  |
Story Fact Extraction (gpt-4o) --> story-facts.json
  |
Script Generation (gpt-4o) --> script.txt
  |
Shot Planning (gpt-4o) --> shots.json (10-15 shots from 30-40 beats)
  |
Voiceover (ElevenLabs TTS) --> voiceover.mp3
  |
Visual Bible (gpt-4o) --> visual-bible.json
  |
Cref Prompt --> cref-prompt.txt
  |
Context-Aware Scene Loop (gpt-4o, per-shot) --> scene-prompts.json
  |
Discord Bot --> MidJourney production workflow
```

### Source Fact Extraction

Instead of a generic summary, the pipeline extracts structured story facts:
- **hook_candidates** — most shocking/curiosity-generating facts
- **timeline_points** — key chronological events
- **disturbing_details** — unforgettable specifics people would repeat
- **central_figures** — only 1-4 essential people with roles
- **investigation_turns** — twists, false leads, suspect developments
- **final_outcome** — how the case ended
- **memorable_visuals** — concrete illustratable scenes

For long articles (>20k chars), the text is chunked with overlap, facts extracted per chunk via gpt-4o-mini, then merged and deduplicated via gpt-4o.

### Shot Planning

Beats are grouped into visual shots (10-15 total) instead of generating one image per beat. Grouping rules:
- Same location → same shot
- Same discovery/action → same shot
- Location change, timeline jump, new character, or major reveal → new shot

### Context-Aware Scene Generation

Each shot is generated individually with full context:
- **Full script** — for narrative positioning
- **Story facts** — for factual accuracy, era details, and disturbing specifics
- **Visual bible** — characters, locations, props, constraints
- **Previous shot** — for visual continuity
- **Active location & characters** — persisted across shots

Key rules enforced:
- Character names replaced with visual descriptions (MidJourney doesn't understand names)
- Locations restated every shot (MidJourney has no memory between prompts)
- 12-20 concrete visual elements required per shot
- Abstract/banned words auto-detected and regenerated (3 retries)
- Safety substitutions for graphic content (corpse → covered body, blood → evidence markers, etc.)
- `doNot` list from visual bible merged into `--no` flag
- Every shot stands alone visually

## Prompts

Shared prompt templates live in `prompts/`:
- `script-structure-prompt.txt` — 7-section narrative structure (Hook → Context → Small Twist → Plot Twist → Extra Disturbing Detail → Final Consequence → Reveal)
- `image-style-prompt.txt` — Base MidJourney style with `[INSERT SCENE HERE]` placeholder

## Style

- Hand-drawn courtroom sketch, muted palette, faceless characters
- MidJourney params: `--ar 9:16 --style raw --q 2 --v 6 --no text, faces, vivid colors`
- `--cref` applied only when the main character appears in a shot
- `--sref` applied to all shots (set automatically from the first selected image in the bot)
- Single main character only for `--cref` (by design)
- Prompt avoids MidJourney content filter triggers via banned words list and safety substitutions

## Discord Production Bot

A Discord bot (`bot.py`) that acts as a production console for the manual MidJourney workflow.

### Bot Setup

1. Set your Discord server and channel IDs in `bot-config.json`:
```json
{
  "guild_id": "your-guild-id",
  "channel_id": "your-channel-id"
}
```

2. Enable **Message Content Intent** in the Discord Developer Portal.

3. Bot permissions needed (set in Server Settings > Roles):
   - Send Messages
   - Send Messages in Threads
   - Create Public Threads
   - Manage Threads
   - Embed Links
   - Read Message History
   - Add Reactions

4. Run the bot:
```bash
python3 bot.py
```

### Bot Commands

| Command | Description |
|---------|-------------|
| `/story-load <name>` | Load a story, create a production thread, initialize shot-based `assets.json` |
| `/story-go` | Start paced prompt flow — posts shot 1 first (style DNA), then batches of 3 |
| `/story-pause` | Pause the paced auto-posting |
| `/story-next` | Post the next single shot prompt |
| `/story-post-all` | Post all remaining prompts at once |
| `/story-animate-all` | Generate GPT-4o Vision animation prompts for all selected shots |
| `/story-status` | Show production progress (shot counts by status) |

### Paced Workflow (`/story-go`)

1. `/story-load my-story` — creates a thread, loads all shots
2. `/story-go` — posts **Shot 1 only** (no `--sref` yet)
3. Copy the prompt into `/imagine`, pick from grid, upscale, react ✅ on the upscale
4. Bot captures the image and locks it as style DNA (`--sref`) for all future shots
5. Bot auto-posts next 3 shots with `--sref` applied
6. Each ✅ frees a slot — bot auto-posts the next prompt (max 3 concurrent)
7. Repeat until all shots are selected
8. `/story-animate-all` — generates animation prompts
9. Use each upscaled image as Starting Frame in MidJourney with the animation prompt
10. React ✅ on the video to download

### Shot Status Flow

`PENDING` → `POSTED` → `SELECTED` → `ANIM_READY` → `ANIMATED`

### Thread Lookup

The bot stores the thread ID in `stories/.active_state.json`. If the thread can't be found by ID (e.g. after a bot restart or cache miss), it falls back to searching the parent channel for a thread named `autostory-<story-name>`. Loading a story deletes any existing thread with the same name.

### State Persistence

Active story state is saved to `stories/.active_state.json` so the bot recovers from restarts. Shot-level production state (status, selected images, video paths) is saved to `stories/<name>/assets.json`.
