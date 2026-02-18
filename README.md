# AutoStory Studio

A pipeline that transforms articles and text into cinematic short-form video content — generating narration scripts, voiceover audio, visual bibles, and MidJourney image prompts with context-aware scene generation.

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

The pipeline runs all steps automatically:
- **Step 0:** Summarizes the source article for scene context injection
- **Step 1:** Generates a cinematic script from the input
- **Step 2:** Generates voiceover audio via ElevenLabs
- **Step 3:** Creates a visual bible (characters, locations, props) + a MidJourney character reference prompt
- **Step 4:** Checks for reference image URLs in `refs.json`
- **Step 5:** Builds context-aware MidJourney scene prompts (per-frame GPT-4o calls)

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
| `article-summary.txt` | GPT-4o-mini summary for scene context injection |
| `script.txt` | Cinematic narration script |
| `voiceover.mp3` | ElevenLabs narration audio |
| `voiceover.json` | Voiceover metadata (voice, model, char count) |
| `visual-bible.json` | Characters, locations, props, do-not list |
| `cref-prompt.txt` | MidJourney prompt for character reference image |
| `refs.json` | Character and style reference URLs |
| `scene-prompts.json` | Final MidJourney prompts per scene |
| `assets.json` | Bot-managed production state per frame |
| `videos/` | Downloaded MidJourney video clips per frame |

## Running Scripts Standalone

```bash
python3 generate_script.py my-story       # Just script generation
python3 generate_images.py my-story       # Just visual bible + scene prompts
```

## Pipeline Architecture

```
Article (input.txt)
  |
Summarize (gpt-4o-mini) --> article-summary.txt
  |
Script Generation (gpt-4o) --> script.txt
  |
Voiceover (ElevenLabs TTS) --> voiceover.mp3
  |
Visual Bible (gpt-4o) --> visual-bible.json
  |
Cref Prompt --> cref-prompt.txt
  |
Context-Aware Scene Loop (gpt-4o, per-frame) --> scene-prompts.json
  |
Discord Bot --> MidJourney production workflow
```

### Context-Aware Scene Generation

Each frame is generated individually with full context:
- **Full script** — for narrative positioning
- **Article summary** — for factual accuracy and era-specific details
- **Visual bible** — characters, locations, props, constraints
- **Previous frame** — for visual continuity
- **Active location & characters** — persisted across frames

Key rules enforced:
- Character names are replaced with visual descriptions (MidJourney doesn't understand names)
- Locations are restated every frame (MidJourney has no memory between prompts)
- 12-20 concrete visual elements required per frame
- Abstract/banned words auto-detected and regenerated
- `doNot` list from visual bible merged into a single `--no` flag
- Every frame stands alone visually

## Prompts

Shared prompt templates live in `prompts/`:
- `script-structure-prompt.txt` — 7-beat narrative structure for script generation
- `image-style-prompt.txt` — Base MidJourney style with `[INSERT SCENE HERE]` placeholder

## Style

- Hand-drawn courtroom sketch, muted palette, faceless characters
- MidJourney params: `--ar 9:16 --style raw --q 2 --v 6 --no text, faces, vivid colors`
- `--cref` applied only when the main character appears in a scene
- `--sref` applied to all scenes (set automatically from the first selected frame in the bot)
- Single main character only for `--cref` (by design)
- Prompt avoids MidJourney content filter triggers: no "eerie", "unsettling", or "detailed faces"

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
| `/story-load <name>` | Load a story, create a production thread, initialize `assets.json` |
| `/story-go` | Start paced prompt flow — posts frame 1 first (style DNA), then batches of 3 |
| `/story-pause` | Pause the paced auto-posting |
| `/story-next` | Post the next single frame prompt |
| `/story-post-all` | Post all remaining prompts at once |
| `/story-animate-all` | Generate GPT-4o Vision animation prompts for all selected frames |
| `/story-status` | Show production progress (frame counts by status) |

### Paced Workflow (`/story-go`)

1. `/story-load my-story` — creates a thread, loads all frames
2. `/story-go` — posts **Frame 1 only** (no `--sref` yet)
3. Copy the prompt into `/imagine`, pick from grid, upscale, react with checkmark on the upscale
4. Bot captures the image and locks it as style DNA (`--sref`) for all future frames
5. Bot auto-posts next 3 frames with `--sref` applied
6. Each checkmark frees a slot — bot auto-posts the next prompt (max 3 concurrent)
7. Repeat until all frames are selected
8. Click **Animate** on each upscaled image in MidJourney, react with checkmark on the video to download

### Frame Status Flow

`PENDING` -> `POSTED` -> `SELECTED` -> `ANIM_READY` -> `ANIMATED`

### Thread Lookup

The bot stores the thread ID in `stories/.active_state.json`. If the thread can't be found by ID (e.g. after a bot restart or cache miss), it falls back to searching the parent channel for a thread named `autostory-<story-name>`. Loading a story deletes any existing thread with the same name.

### State Persistence

Active story state is saved to `stories/.active_state.json` so the bot recovers from restarts. Frame-level production state (status, selected images, video paths) is saved to `stories/<name>/assets.json`.
