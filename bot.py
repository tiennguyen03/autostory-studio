import os
import json
import discord
import aiohttp
from discord import app_commands
from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()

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
    if ch is None:
        try:
            ch = await bot.fetch_channel(channel_id)
        except discord.NotFound:
            return None
    return ch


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


def generate_animation_prompt(image_url: str, script_line: str, scene_insert: str) -> str:
    """Use GPT-4o Vision to generate a MidJourney animation prompt from the selected image."""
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
                    {"type": "text", "text": f"Script line: {script_line}\nShot spec: {scene_insert}\n\nDescribe the camera/subject motion for this scene:"},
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
# guild_id -> {"story_name": str, "thread_id": int, "sref_url": str | None}
active_stories = {}


@bot.event
async def on_ready():
    if GUILD_ID:
        guild = discord.Object(id=int(GUILD_ID))
        tree.copy_global_to(guild=guild)
        await tree.sync(guild=guild)
    else:
        await tree.sync()
    print(f"Bot ready: {bot.user}")


# ── /story load ──────────────────────────────────────────────────────────────

@tree.command(name="story-load", description="Load a story and create a production thread")
@app_commands.describe(story_name="Name of the story folder under stories/")
async def story_load(interaction: discord.Interaction, story_name: str):
    await interaction.response.defer()

    story_dir = os.path.join("stories", story_name)
    prompts_file = os.path.join(story_dir, "scene-prompts.json")

    if not os.path.exists(prompts_file):
        await interaction.followup.send(f"Error: `{prompts_file}` not found. Run the pipeline first.", ephemeral=True)
        return

    with open(prompts_file) as f:
        scene_prompts = json.load(f)

    # Initialize assets.json
    assets = []
    for sp in scene_prompts:
        assets.append({
            "frameId": f"{story_name}_frame_{sp['index']:03d}",
            "index": sp["index"],
            "scriptLine": sp["scriptLine"],
            "mjPrompt": sp["mjPrompt"],
            "sceneInsert": sp.get("sceneInsert", ""),
            "botPromptMessageId": None,
            "selectedImageUrl": None,
            "animPrompt": None,
            "animatedAssetUrl": None,
            "status": "PENDING",
        })
    save_assets(story_name, assets)

    # Create thread in the channel
    channel = await get_channel(int(CHANNEL_ID))
    if not channel:
        await interaction.followup.send("Error: Channel not found. Check bot-config.json channel_id.", ephemeral=True)
        return

    thread = await channel.create_thread(
        name=f"autostory-{story_name}",
        type=discord.ChannelType.public_thread,
    )

    guild_id = str(interaction.guild_id)
    active_stories[guild_id] = {
        "story_name": story_name,
        "thread_id": thread.id,
        "sref_url": None,
    }

    await interaction.followup.send(
        f"Loaded **{len(assets)}** frames for `{story_name}`.\nThread: {thread.mention}"
    )


# ── /story next ──────────────────────────────────────────────────────────────

@tree.command(name="story-next", description="Post the next frame prompt in the story thread")
async def story_next(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)

    guild_id = str(interaction.guild_id)
    if guild_id not in active_stories:
        await interaction.followup.send("No story loaded. Use `/story-load` first.", ephemeral=True)
        return

    story_info = active_stories[guild_id]
    story_name = story_info["story_name"]
    thread_id = story_info["thread_id"]
    sref_url = story_info.get("sref_url")
    assets = load_assets(story_name)

    # Find next PENDING frame
    next_frame = None
    for frame in assets:
        if frame["status"] == "PENDING":
            next_frame = frame
            break

    if not next_frame:
        await interaction.followup.send("All frames have been posted!", ephemeral=True)
        return

    total = len(assets)
    idx = next_frame["index"]

    # Build the MJ prompt, appending --sref if we have one
    mj_prompt = next_frame["mjPrompt"]
    if sref_url:
        mj_prompt += f" --sref {sref_url}"

    # Build embed
    embed = discord.Embed(
        title=f"[Frame {idx + 1}/{total}] {next_frame['frameId']}",
        description=next_frame["scriptLine"],
        color=0x2F3136,
    )

    if len(mj_prompt) <= 1024:
        embed.add_field(name="MidJourney Prompt", value=f"```{mj_prompt}```", inline=False)
    else:
        embed.add_field(name="MidJourney Prompt (1/2)", value=f"```{mj_prompt[:1000]}```", inline=False)
        embed.add_field(name="MidJourney Prompt (2/2)", value=f"```{mj_prompt[1000:]}```", inline=False)

    embed.set_footer(text="Copy prompt into /imagine → upscale your pick → react ✅ on it.")

    thread = await get_channel(thread_id)
    if not thread:
        await interaction.followup.send("Thread not found. Load the story again.", ephemeral=True)
        return

    msg = await thread.send(embed=embed)

    # Update assets
    next_frame["botPromptMessageId"] = str(msg.id)
    next_frame["status"] = "POSTED"
    save_assets(story_name, assets)

    await interaction.followup.send(f"Posted Frame {idx + 1}/{total} in thread.", ephemeral=True)


# ── /story post-all ──────────────────────────────────────────────────────────

@tree.command(name="story-post-all", description="Post all remaining frame prompts at once")
async def story_post_all(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)

    guild_id = str(interaction.guild_id)
    if guild_id not in active_stories:
        await interaction.followup.send("No story loaded. Use `/story-load` first.", ephemeral=True)
        return

    story_info = active_stories[guild_id]
    story_name = story_info["story_name"]
    thread_id = story_info["thread_id"]
    sref_url = story_info.get("sref_url")
    assets = load_assets(story_name)

    thread = await get_channel(thread_id)
    if not thread:
        await interaction.followup.send("Thread not found. Load the story again.", ephemeral=True)
        return

    total = len(assets)
    posted = 0

    for frame in assets:
        if frame["status"] != "PENDING":
            continue

        idx = frame["index"]
        mj_prompt = frame["mjPrompt"]
        if sref_url:
            mj_prompt += f" --sref {sref_url}"

        embed = discord.Embed(
            title=f"[Frame {idx + 1}/{total}] {frame['frameId']}",
            description=frame["scriptLine"],
            color=0x2F3136,
        )

        if len(mj_prompt) <= 1024:
            embed.add_field(name="MidJourney Prompt", value=f"```{mj_prompt}```", inline=False)
        else:
            embed.add_field(name="MidJourney Prompt (1/2)", value=f"```{mj_prompt[:1000]}```", inline=False)
            embed.add_field(name="MidJourney Prompt (2/2)", value=f"```{mj_prompt[1000:]}```", inline=False)

        embed.set_footer(text=f"React ✅ on your upscaled image for this frame.")

        msg = await thread.send(embed=embed)
        frame["botPromptMessageId"] = str(msg.id)
        frame["status"] = "POSTED"
        posted += 1

    save_assets(story_name, assets)
    await interaction.followup.send(f"Posted {posted} frame prompts in thread. Batch generate them all!", ephemeral=True)


# ── /story animate-all ───────────────────────────────────────────────────────

@tree.command(name="story-animate-all", description="Generate animation prompts for all selected frames via GPT-4o Vision")
async def story_animate_all(interaction: discord.Interaction):
    await interaction.response.defer()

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

    selected_frames = [f for f in assets if f["status"] == "SELECTED"]
    if not selected_frames:
        await interaction.followup.send("No SELECTED frames found. Select images first by reacting ✅ on them.")
        return

    await interaction.followup.send(f"Generating animation prompts for {len(selected_frames)} frames...")

    for frame in selected_frames:
        try:
            anim_prompt = generate_animation_prompt(
                frame["selectedImageUrl"],
                frame["scriptLine"],
                frame.get("sceneInsert", ""),
            )
            frame["animPrompt"] = anim_prompt
            frame["status"] = "ANIM_READY"
            save_assets(story_name, assets)

            await thread.send(
                f"**[Frame {frame['index'] + 1}] `{frame['frameId']}`**\n"
                f"Animation prompt:\n```{anim_prompt}```\n"
                f"Use your image as **Starting Frame** in MidJourney with this prompt. "
                f"Then react ✅ on the video."
            )
        except Exception as e:
            await thread.send(f"Error on `{frame['frameId']}`: {e}")

    await thread.send(f"Done — {len(selected_frames)} animation prompts generated. Batch animate them in MidJourney!")


# ── /story status ────────────────────────────────────────────────────────────

@tree.command(name="story-status", description="Show production progress for the active story")
async def story_status(interaction: discord.Interaction):
    await interaction.response.defer()

    guild_id = str(interaction.guild_id)
    if guild_id not in active_stories:
        await interaction.followup.send("No story loaded.", ephemeral=True)
        return

    story_name = active_stories[guild_id]["story_name"]
    assets = load_assets(story_name)

    counts = {}
    for frame in assets:
        s = frame["status"]
        counts[s] = counts.get(s, 0) + 1

    lines = [f"**{story_name}** — {len(assets)} frames"]
    for status in ["PENDING", "POSTED", "SELECTED", "ANIM_READY", "ANIMATED"]:
        count = counts.get(status, 0)
        if count > 0:
            lines.append(f"  {status}: {count}")

    sref = active_stories[guild_id].get("sref_url")
    if sref:
        lines.append(f"\n  Style ref: set from frame 0")

    await interaction.followup.send("\n".join(lines))


# ── Reaction Handler (✅ selection + video capture) ──────────────────────────

@bot.event
async def on_raw_reaction_add(payload: discord.RawReactionActionEvent):
    if str(payload.emoji) != "✅":
        return
    if payload.user_id == bot.user.id:
        return

    guild_id = str(payload.guild_id)
    if guild_id not in active_stories:
        return

    story_info = active_stories[guild_id]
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

    if video_url:
        # ── Path B: Video capture (frame should be SELECTED or ANIM_READY) ──
        current_frame = None
        for frame in assets:
            if frame["status"] in ("SELECTED", "ANIM_READY"):
                current_frame = frame
                break

        if not current_frame:
            await channel.send("No frame waiting for a video. Select an image first.")
            return

        # Download video
        videos_dir = os.path.join("stories", story_name, "videos")
        video_path = os.path.join(videos_dir, f"{current_frame['frameId']}.mp4")

        await channel.send(f"Downloading video for `{current_frame['frameId']}`...")

        try:
            await download_video(video_url, video_path)
            current_frame["animatedAssetUrl"] = video_path
            current_frame["status"] = "ANIMATED"
            save_assets(story_name, assets)
            await channel.send(f"Video saved for `{current_frame['frameId']}`")
        except Exception as e:
            await channel.send(f"Error downloading video: {e}")
        return

    # ── Path A: Image capture (frame should be POSTED) ──
    current_frame = None
    for frame in assets:
        if frame["status"] == "POSTED":
            current_frame = frame
            break

    if not current_frame:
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

    # Save image selection
    current_frame["selectedImageUrl"] = image_url
    current_frame["status"] = "SELECTED"
    save_assets(story_name, assets)

    # First selected image becomes the sref for all future frames
    if story_info.get("sref_url") is None:
        story_info["sref_url"] = image_url
        await channel.send(
            f"Image captured for `{current_frame['frameId']}` (set as style reference for future frames)."
        )
    else:
        await channel.send(f"Image captured for `{current_frame['frameId']}`.")


# ── Run ──────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    if not DISCORD_TOKEN:
        print("Error: DISCORD_TOKEN not set in .env")
        exit(1)
    if not CHANNEL_ID:
        print("Error: channel_id not set in bot-config.json")
        exit(1)
    bot.run(DISCORD_TOKEN)
