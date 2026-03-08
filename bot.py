import os
import json
import logging
import discord
import aiohttp
from discord import app_commands
from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)
logger = logging.getLogger(__name__)

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")
OPENAI_KEY = os.getenv("OPENAI_API_KEY")

# Load bot config
with open("bot-config.json") as f:
    BOT_CONFIG = json.load(f)

GUILD_ID = BOT_CONFIG.get("guild_id", "")
CHANNEL_ID = BOT_CONFIG.get("channel_id", "")

openai_client = OpenAI(api_key=OPENAI_KEY)

# ── Helpers ──────────────────────────────────────────────────────────────────

async def get_channel(channel_id: int):
    """Get channel from cache, fall back to API fetch."""
    ch = bot.get_channel(channel_id)
    if ch is not None:
        return ch
    try:
        ch = await bot.fetch_channel(channel_id)
        return ch
    except Exception as e:
        logger.warning("fetch_channel(%s) failed: %s", channel_id, e)
        return None


async def find_story_thread(guild_id: str):
    """Find the story thread by looking up state then searching the channel."""
    story_info = get_story_info(guild_id)
    if not story_info:
        return None, story_info

    thread = await get_channel(story_info["thread_id"])
    if thread:
        return thread, story_info

    # Fallback: search parent channel for thread by name
    logger.warning("Thread %s not in cache, searching channel...", story_info['thread_id'])
    channel = await get_channel(int(CHANNEL_ID))
    if not channel:
        return None, story_info

    thread_name = f"autostory-{story_info['story_name']}"
    for t in channel.threads:
        if t.name == thread_name:
            story_info["thread_id"] = t.id
            save_state()
            logger.info("Found thread by name: %s", t.id)
            return t, story_info

    try:
        async for t in channel.archived_threads():
            if t.name == thread_name:
                story_info["thread_id"] = t.id
                save_state()
                logger.info("Found archived thread by name: %s", t.id)
                return t, story_info
    except Exception:
        pass

    return None, story_info


async def safe_defer(interaction: discord.Interaction, ephemeral: bool = False):
    """Defer with error handling for expired/already-acknowledged interactions."""
    try:
        if interaction.response.is_done():
            return True
        await interaction.response.defer(ephemeral=ephemeral)
        return True
    except (discord.NotFound, discord.HTTPException):
        return False


def get_story_info(guild_id: str):
    """Get active story info, recovering from disk state file if needed."""
    if guild_id in active_stories:
        return active_stories[guild_id]

    state_file = os.path.join("stories", ".active_state.json")
    if os.path.exists(state_file):
        with open(state_file) as f:
            saved = json.load(f)
        if guild_id in saved:
            active_stories[guild_id] = saved[guild_id]
            return active_stories[guild_id]
    return None


def save_state():
    """Persist active_stories to disk so it survives restarts."""
    state_file = os.path.join("stories", ".active_state.json")
    with open(state_file, "w") as f:
        json.dump(active_stories, f, indent=2)


def assets_path(story_name: str) -> str:
    return os.path.join("stories", story_name, "assets.json")


def load_assets(story_name: str) -> list[dict]:
    path = assets_path(story_name)
    if os.path.exists(path):
        with open(path) as f:
            return json.load(f)
    return []


def save_assets(story_name: str, assets: list[dict]):
    with open(assets_path(story_name), "w") as f:
        json.dump(assets, f, indent=2)


async def download_video(url: str, save_path: str):
    """Download a video file from a URL."""
    os.makedirs(os.path.dirname(save_path), exist_ok=True)
    async with aiohttp.ClientSession() as session:
        async with session.get(url) as resp:
            if resp.status == 200:
                with open(save_path, "wb") as f:
                    f.write(await resp.read())


def generate_animation_prompt(image_url: str, beats: list[str], scene_insert: str) -> str:
    """Use GPT-4o Vision to generate a MidJourney animation prompt from the selected image."""
    beats_text = "\n".join(beats)
    response = openai_client.chat.completions.create(
        model="gpt-4o",
        messages=[
            {
                "role": "system",
                "content": (
                    "You are a motion director for cinematic short videos. "
                    "Given an illustration and its narrative context, output a short MidJourney animation prompt. "
                    "Rules:\n"
                    "- Output ONLY the text prompt, nothing else\n"
                    "- Describe the motion/camera movement (slow pan, gentle zoom, drift, parallax)\n"
                    "- Keep it to 1-2 sentences describing what moves and how\n"
                    "- Subtle, documentary-style motion only — no extreme or flashy effects\n"
                    "- Do NOT include any MidJourney parameters (no --motion, --ar, etc.)\n"
                    "- Do NOT include style description — only describe the movement\n"
                    "- Plain text only, no formatting or labels"
                ),
            },
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": f"Script beats:\n{beats_text}\n\nShot spec: {scene_insert}\n\nDescribe the camera/subject motion for this scene:"},
                    {"type": "image_url", "image_url": {"url": image_url}},
                ],
            },
        ],
        temperature=0.6,
        max_tokens=150,
    )
    return response.choices[0].message.content.strip()


# ── Bot Setup ────────────────────────────────────────────────────────────────

intents = discord.Intents.default()
intents.message_content = True
intents.reactions = True

bot = discord.Client(intents=intents)
tree = app_commands.CommandTree(bot)

# Track active story and thread per guild
# guild_id -> {"story_name": str, "thread_id": int, "sref_url": str | None, "paced": bool}
active_stories = {}

MAX_CONCURRENT = 3


async def post_shot_prompt(thread, shot_asset, total, sref_url, story_name, assets):
    """Post a single shot prompt to the thread. Returns the sent message."""
    shot_num = shot_asset["shotNumber"]
    mj_prompt = shot_asset["mjPrompt"]
    if sref_url and "--sref" not in mj_prompt:
        mj_prompt += f" --sref {sref_url}"

    # Count progress
    done = sum(1 for s in assets if s["status"] in ("SELECTED", "ANIM_READY", "ANIMATED"))
    in_flight = sum(1 for s in assets if s["status"] == "POSTED")

    # Beats preview (first beat as the headline)
    beats_preview = shot_asset["beats"][0] if shot_asset["beats"] else ""
    header = f"**[Shot {shot_num}/{total}]** — _{beats_preview}_"

    embed = discord.Embed(
        title="MidJourney Prompt",
        color=0x2F3136,
    )

    if len(mj_prompt) <= 1024:
        embed.add_field(name="Copy this into /imagine", value=f"```{mj_prompt}```", inline=False)
    else:
        embed.add_field(name="Prompt (1/2)", value=f"```{mj_prompt[:1000]}```", inline=False)
        embed.add_field(name="Prompt (2/2)", value=f"```{mj_prompt[1000:]}```", inline=False)

    # Show all beats in the embed
    beats_text = "\n".join(f"- {b}" for b in shot_asset["beats"])
    if len(beats_text) <= 1024:
        embed.add_field(name="Beats", value=beats_text, inline=False)

    embed.set_footer(text=f"Queue: {in_flight + 1}/{MAX_CONCURRENT} | Done: {done}/{total} | React \u2705 on your pick")

    try:
        msg = await thread.send(content=header, embed=embed)
        logger.info("Shot %d posted to thread %s, msg %s", shot_num, thread.id, msg.id)
    except Exception as e:
        logger.error("Shot %d failed to post: %s", shot_num, e)
        prompt_text = f"{header}\n\n```\n{mj_prompt}\n```"
        msg = await thread.send(content=prompt_text)
        logger.warning("Shot %d posted as plain text, msg %s", shot_num, msg.id)

    shot_asset["botPromptMessageId"] = str(msg.id)
    shot_asset["status"] = "POSTED"
    save_assets(story_name, assets)
    return msg


async def auto_post_next(guild_id: str):
    """If paced mode is on, post the next prompt(s) if there's capacity."""
    story_info = active_stories.get(guild_id)
    if not story_info or not story_info.get("paced"):
        return

    story_name = story_info["story_name"]
    sref_url = story_info.get("sref_url")
    assets = load_assets(story_name)

    thread = await get_channel(story_info["thread_id"])
    if not thread:
        return

    pending = [s for s in assets if s["status"] == "PENDING"]
    in_flight = sum(1 for s in assets if s["status"] == "POSTED")

    if not pending and in_flight == 0:
        all_done = all(s["status"] in ("SELECTED", "ANIM_READY", "ANIMATED") for s in assets)
        if all_done:
            story_info["paced"] = False
            await thread.send("All shots selected! Use `/story-animate-all` or animate each image in MidJourney.")
        return

    if not pending:
        return

    if sref_url and in_flight == 0:
        await thread.send("Style DNA locked. Posting prompts with `--sref` applied...")

    total = len(assets)
    while True:
        assets = load_assets(story_name)
        in_flight = sum(1 for s in assets if s["status"] == "POSTED")
        if in_flight >= MAX_CONCURRENT:
            break

        next_shot = None
        for shot in assets:
            if shot["status"] == "PENDING":
                next_shot = shot
                break

        if not next_shot:
            break

        await post_shot_prompt(thread, next_shot, total, sref_url, story_name, assets)


@bot.event
async def on_ready():
    if GUILD_ID:
        guild = discord.Object(id=int(GUILD_ID))
        tree.copy_global_to(guild=guild)
        await tree.sync(guild=guild)
    else:
        await tree.sync()
    logger.info("Bot ready: %s", bot.user)


# ── /story-load ──────────────────────────────────────────────────────────────

@tree.command(name="story-load", description="Load a story and create a production thread")
@app_commands.describe(story_name="Name of the story folder under stories/")
async def story_load(interaction: discord.Interaction, story_name: str):
    if not await safe_defer(interaction):
        return

    story_dir = os.path.join("stories", story_name)
    prompts_file = os.path.join(story_dir, "scene-prompts.json")

    if not os.path.exists(prompts_file):
        await interaction.followup.send(f"Error: `{prompts_file}` not found. Run the pipeline first.", ephemeral=True)
        return

    with open(prompts_file) as f:
        scene_prompts = json.load(f)

    # Initialize assets.json (shot-based)
    assets = []
    for sp in scene_prompts:
        assets.append({
            "shotNumber": sp["shotNumber"],
            "beats": sp["beats"],
            "visualSummary": sp.get("visualSummary", ""),
            "mjPrompt": sp["mjPrompt"],
            "sceneInsert": sp.get("sceneInsert", ""),
            "botPromptMessageId": None,
            "selectedImageUrl": None,
            "animPrompt": None,
            "animatedAssetUrl": None,
            "status": "PENDING",
        })
    save_assets(story_name, assets)

    guild_id = str(interaction.guild_id)

    channel = await get_channel(int(CHANNEL_ID))
    if not channel:
        await interaction.followup.send("Error: Channel not found. Check bot-config.json channel_id.", ephemeral=True)
        return

    # Clean up existing threads for this story
    thread_name = f"autostory-{story_name}"
    try:
        archived = [t async for t in channel.archived_threads()]
    except Exception:
        archived = []
    all_threads = list(channel.threads) + archived
    for t in all_threads:
        if t.name == thread_name:
            try:
                await t.delete()
            except Exception:
                pass

    # Also delete the previously tracked thread if different
    if guild_id in active_stories:
        old_thread_id = active_stories[guild_id].get("thread_id")
        if old_thread_id:
            old_thread = await get_channel(old_thread_id)
            if old_thread and old_thread.name != thread_name:
                try:
                    await old_thread.delete()
                except Exception:
                    pass

    thread = await channel.create_thread(
        name=thread_name,
        type=discord.ChannelType.public_thread,
    )
    active_stories[guild_id] = {
        "story_name": story_name,
        "thread_id": thread.id,
        "sref_url": None,
        "paced": False,
    }
    save_state()

    await interaction.followup.send(
        f"Loaded **{len(assets)}** shots for `{story_name}`.\nThread: {thread.mention}"
    )


# ── /story-next ──────────────────────────────────────────────────────────────

@tree.command(name="story-next", description="Post the next shot prompt in the story thread")
async def story_next(interaction: discord.Interaction):
    if not await safe_defer(interaction, ephemeral=True):
        return

    guild_id = str(interaction.guild_id)
    thread, story_info = await find_story_thread(guild_id)
    if not story_info:
        await interaction.followup.send("No story loaded. Use `/story-load` first.", ephemeral=True)
        return
    if not thread:
        await interaction.followup.send("Thread not found. Load the story again.", ephemeral=True)
        return
    story_name = story_info["story_name"]
    sref_url = story_info.get("sref_url")
    assets = load_assets(story_name)

    next_shot = None
    for shot in assets:
        if shot["status"] == "PENDING":
            next_shot = shot
            break

    if not next_shot:
        await interaction.followup.send("All shots have been posted!", ephemeral=True)
        return

    total = len(assets)
    await post_shot_prompt(thread, next_shot, total, sref_url, story_name, assets)
    await interaction.followup.send(f"Posted Shot {next_shot['shotNumber']}/{total} in thread.", ephemeral=True)


# ── /story-post-all ──────────────────────────────────────────────────────────

@tree.command(name="story-post-all", description="Post all remaining shot prompts at once")
async def story_post_all(interaction: discord.Interaction):
    if not await safe_defer(interaction, ephemeral=True):
        return

    guild_id = str(interaction.guild_id)
    thread, story_info = await find_story_thread(guild_id)
    if not story_info:
        await interaction.followup.send("No story loaded. Use `/story-load` first.", ephemeral=True)
        return
    if not thread:
        await interaction.followup.send("Thread not found. Load the story again.", ephemeral=True)
        return
    story_name = story_info["story_name"]
    sref_url = story_info.get("sref_url")
    assets = load_assets(story_name)

    total = len(assets)
    posted = 0

    for shot in assets:
        if shot["status"] != "PENDING":
            continue
        await post_shot_prompt(thread, shot, total, sref_url, story_name, assets)
        posted += 1

    await interaction.followup.send(f"Posted {posted} shot prompts in thread.", ephemeral=True)


# ── /story-go (paced prompt workflow) ─────────────────────────────────────────

@tree.command(name="story-go", description="Start paced prompt flow — posts up to 3 at a time, auto-advances on check")
async def story_go(interaction: discord.Interaction):
    if not await safe_defer(interaction, ephemeral=True):
        return

    guild_id = str(interaction.guild_id)
    thread, story_info = await find_story_thread(guild_id)
    if not story_info:
        await interaction.followup.send("No story loaded. Use `/story-load` first.", ephemeral=True)
        return
    if not thread:
        await interaction.followup.send("Thread not found. Load the story again.", ephemeral=True)
        return
    story_name = story_info["story_name"]
    sref_url = story_info.get("sref_url")
    assets = load_assets(story_name)

    story_info["paced"] = True

    pending = [s for s in assets if s["status"] == "PENDING"]
    if not pending:
        await interaction.followup.send("No pending shots to post.", ephemeral=True)
        return

    total = len(assets)
    posted = 0

    if not sref_url:
        shot = pending[0]
        await post_shot_prompt(thread, shot, total, sref_url, story_name, assets)
        posted = 1
        await interaction.followup.send(
            f"Posted Shot {shot['shotNumber']} — this sets the style DNA.\n"
            f"`/imagine` it, upscale your pick, react ✅. Then I'll batch the rest with `--sref`.",
            ephemeral=True,
        )
    else:
        in_flight = sum(1 for s in assets if s["status"] == "POSTED")
        for shot in pending:
            if in_flight >= MAX_CONCURRENT:
                break
            await post_shot_prompt(thread, shot, total, sref_url, story_name, assets)
            in_flight += 1
            posted += 1

        remaining = sum(1 for s in assets if s["status"] == "PENDING")
        await interaction.followup.send(
            f"Paced mode ON — posted {posted} prompts ({remaining} queued). "
            f"React ✅ on your picks and I'll keep feeding you prompts.",
            ephemeral=True,
        )


# ── /story-pause ──────────────────────────────────────────────────────────────

@tree.command(name="story-pause", description="Pause the paced prompt flow")
async def story_pause(interaction: discord.Interaction):
    if not await safe_defer(interaction, ephemeral=True):
        return

    guild_id = str(interaction.guild_id)
    story_info = get_story_info(guild_id)
    if not story_info:
        await interaction.followup.send("No story loaded.", ephemeral=True)
        return

    story_info["paced"] = False
    save_state()
    await interaction.followup.send("Paced mode OFF. Use `/story-go` to resume.", ephemeral=True)


# ── /story-animate-all ───────────────────────────────────────────────────────

@tree.command(name="story-animate-all", description="Generate animation prompts for all selected shots via GPT-4o Vision")
async def story_animate_all(interaction: discord.Interaction):
    if not await safe_defer(interaction):
        return

    guild_id = str(interaction.guild_id)
    if guild_id not in active_stories:
        await interaction.followup.send("No story loaded.", ephemeral=True)
        return

    story_info = active_stories[guild_id]
    story_name = story_info["story_name"]
    thread_id = story_info["thread_id"]
    assets = load_assets(story_name)

    thread = await get_channel(thread_id)
    if not thread:
        await interaction.followup.send("Thread not found.", ephemeral=True)
        return

    selected = [s for s in assets if s["status"] == "SELECTED"]
    if not selected:
        await interaction.followup.send("No SELECTED shots found. Select images first by reacting ✅.")
        return

    await interaction.followup.send(f"Generating animation prompts for {len(selected)} shots...")

    for shot_asset in selected:
        try:
            anim_prompt = generate_animation_prompt(
                shot_asset["selectedImageUrl"],
                shot_asset.get("beats", []),
                shot_asset.get("sceneInsert", ""),
            )
            shot_asset["animPrompt"] = anim_prompt
            shot_asset["status"] = "ANIM_READY"
            save_assets(story_name, assets)

            await thread.send(
                f"**[Shot {shot_asset['shotNumber']}]**\n"
                f"Animation prompt:\n```{anim_prompt}```\n"
                f"Use your image as **Starting Frame** in MidJourney with this prompt. "
                f"Then react ✅ on the video."
            )
        except Exception as e:
            logger.error("Animation prompt error for shot %d: %s", shot_asset['shotNumber'], e)
            await thread.send(f"Error on Shot {shot_asset['shotNumber']}: {e}")

    await thread.send(f"Done — {len(selected)} animation prompts generated.")


# ── /story-status ────────────────────────────────────────────────────────────

@tree.command(name="story-status", description="Show production progress for the active story")
async def story_status(interaction: discord.Interaction):
    if not await safe_defer(interaction):
        return

    guild_id = str(interaction.guild_id)
    story_info = get_story_info(guild_id)
    if not story_info:
        await interaction.followup.send("No story loaded.", ephemeral=True)
        return

    story_name = story_info["story_name"]
    assets = load_assets(story_name)

    counts = {}
    for shot in assets:
        s = shot["status"]
        counts[s] = counts.get(s, 0) + 1

    lines = [f"**{story_name}** — {len(assets)} shots"]
    for status in ["PENDING", "POSTED", "SELECTED", "ANIM_READY", "ANIMATED"]:
        count = counts.get(status, 0)
        if count > 0:
            lines.append(f"  {status}: {count}")

    if story_info.get("sref_url"):
        lines.append(f"\n  Style ref: set from shot 1")
    if story_info.get("paced"):
        lines.append(f"  Paced mode: ON")

    await interaction.followup.send("\n".join(lines))


# ── Reaction Handler (check selection + video capture) ───────────────────────

@bot.event
async def on_raw_reaction_add(payload: discord.RawReactionActionEvent):
    if str(payload.emoji) != "\u2705":
        return
    if payload.user_id == bot.user.id:
        return

    guild_id = str(payload.guild_id)
    story_info = get_story_info(guild_id)
    if not story_info:
        return

    if payload.channel_id != story_info["thread_id"]:
        return

    story_name = story_info["story_name"]
    assets = load_assets(story_name)

    channel = await get_channel(payload.channel_id)
    if not channel:
        return

    try:
        message = await channel.fetch_message(payload.message_id)
    except discord.NotFound:
        return

    # Check if message has a video attachment
    video_url = None
    for attachment in message.attachments:
        if attachment.content_type and attachment.content_type.startswith("video/"):
            video_url = attachment.url
            break

    # Helper: find shot by message ID, fall back to status-based matching
    msg_id = str(payload.message_id)

    def find_shot_by_msg(statuses):
        """Match shot by botPromptMessageId first, fall back to first shot with matching status."""
        for shot in assets:
            if str(shot.get("botPromptMessageId")) == msg_id:
                return shot
        for shot in assets:
            if shot["status"] in statuses:
                return shot
        return None

    if video_url:
        # ── Path B: Video capture ──
        current = find_shot_by_msg(("SELECTED", "ANIM_READY"))

        if not current:
            await channel.send("No shot waiting for a video. Select an image first.")
            return

        videos_dir = os.path.join("stories", story_name, "videos")
        video_path = os.path.join(videos_dir, f"shot_{current['shotNumber']:03d}.mp4")

        await channel.send(f"Downloading video for Shot {current['shotNumber']}...")

        try:
            await download_video(video_url, video_path)
            current["animatedAssetUrl"] = video_path
            current["status"] = "ANIMATED"
            save_assets(story_name, assets)
            await channel.send(f"Video saved for Shot {current['shotNumber']}")
        except Exception as e:
            logger.error("Video download error for shot %d: %s", current['shotNumber'], e)
            await channel.send(f"Error downloading video: {e}")
        return

    # ── Path A: Image capture ──
    current = find_shot_by_msg(("POSTED",))

    if not current:
        return

    # Extract image URL
    image_url = None
    for attachment in message.attachments:
        if attachment.content_type and attachment.content_type.startswith("image/"):
            image_url = attachment.url
            break
    if not image_url:
        for embed in message.embeds:
            if embed.image:
                image_url = embed.image.url
                break
            if embed.thumbnail:
                image_url = embed.thumbnail.url
                break

    if not image_url:
        await channel.send("No image found on that message. React ✅ on a message with an image.")
        return

    current["selectedImageUrl"] = image_url
    current["status"] = "SELECTED"
    save_assets(story_name, assets)

    # First selected image becomes the sref for all future shots
    if story_info.get("sref_url") is None:
        story_info["sref_url"] = image_url
        save_state()
        await channel.send(
            f"Image captured for Shot {current['shotNumber']} (set as style reference for future shots)."
        )
    else:
        await channel.send(f"Image captured for Shot {current['shotNumber']}.")

    # Auto-post next prompt if paced mode is on
    await auto_post_next(guild_id)


# ── Run ──────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    if not DISCORD_TOKEN:
        logger.error("DISCORD_TOKEN not set in .env")
        exit(1)
    if not CHANNEL_ID:
        logger.error("channel_id not set in bot-config.json")
        exit(1)
    bot.run(DISCORD_TOKEN)
