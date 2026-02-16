import os
import json
import discord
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
ANIMATION_STYLE = BOT_CONFIG.get("animation_style", "subtle documentary motion")

openai_client = OpenAI(api_key=OPENAI_KEY)

# ── Helpers ──────────────────────────────────────────────────────────────────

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


def generate_animation_prompt(image_url: str, script_line: str, scene_insert: str) -> str:
    """Use GPT-4o Vision to generate a motion/animation prompt from the selected image."""
    response = openai_client.chat.completions.create(
        model="gpt-4o",
        messages=[
            {
                "role": "system",
                "content": (
                    "You are a motion director for cinematic short videos. "
                    "Given an illustration and its narrative context, output a single short animation/motion prompt. "
                    "Rules:\n"
                    "- Describe subtle, documentary-style motion (slow pan, gentle zoom, parallax, drift)\n"
                    "- Avoid extreme or flashy effects\n"
                    "- Keep it to 1-2 sentences max\n"
                    "- Plain text only, no formatting or labels\n"
                    "- Consider what movement would best serve this specific scene\n"
                    f"- Overall style: {ANIMATION_STYLE}"
                ),
            },
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": f"Script line: {script_line}\nShot spec: {scene_insert}\n\nGenerate the animation prompt for this image:"},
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
active_stories = {}  # guild_id -> {"story_name": str, "thread_id": int}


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
    channel = bot.get_channel(int(CHANNEL_ID))
    if not channel:
        await interaction.followup.send("Error: Channel not found. Check bot-config.json channel_id.", ephemeral=True)
        return

    thread = await channel.create_thread(
        name=f"autostory-{story_name}",
        type=discord.ChannelType.public_thread,
    )

    guild_id = str(interaction.guild_id)
    active_stories[guild_id] = {"story_name": story_name, "thread_id": thread.id}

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

    story_name = active_stories[guild_id]["story_name"]
    thread_id = active_stories[guild_id]["thread_id"]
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

    # Build embed
    embed = discord.Embed(
        title=f"[Frame {idx + 1}/{total}] {next_frame['frameId']}",
        description=next_frame["scriptLine"],
        color=0x2F3136,
    )

    # MJ prompt might be long, split if needed
    mj_prompt = next_frame["mjPrompt"]
    if len(mj_prompt) <= 1024:
        embed.add_field(name="MidJourney Prompt", value=f"```{mj_prompt}```", inline=False)
    else:
        embed.add_field(name="MidJourney Prompt (1/2)", value=f"```{mj_prompt[:1000]}```", inline=False)
        embed.add_field(name="MidJourney Prompt (2/2)", value=f"```{mj_prompt[1000:]}```", inline=False)

    embed.set_footer(text="Copy the prompt above into /imagine. React ✅ on your chosen upscale.")

    thread = bot.get_channel(thread_id)
    if not thread:
        await interaction.followup.send("Thread not found. Load the story again.", ephemeral=True)
        return

    msg = await thread.send(embed=embed)

    # Update assets
    next_frame["botPromptMessageId"] = str(msg.id)
    next_frame["status"] = "POSTED"
    save_assets(story_name, assets)

    await interaction.followup.send(f"Posted Frame {idx + 1}/{total} in thread.", ephemeral=True)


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
    for status in ["PENDING", "POSTED", "SELECTED", "ANIM_PROMPT_READY", "ANIMATED", "DONE"]:
        count = counts.get(status, 0)
        if count > 0:
            lines.append(f"  {status}: {count}")

    await interaction.followup.send("\n".join(lines))


# ── /story set-animated ──────────────────────────────────────────────────────

@tree.command(name="story-set-animated", description="Set the animated asset URL for a frame")
@app_commands.describe(frame_id="The frame ID (e.g. db-cooper_frame_003)", url="URL of the animated clip")
async def story_set_animated(interaction: discord.Interaction, frame_id: str, url: str):
    await interaction.response.defer()

    guild_id = str(interaction.guild_id)
    if guild_id not in active_stories:
        await interaction.followup.send("No story loaded.", ephemeral=True)
        return

    story_name = active_stories[guild_id]["story_name"]
    assets = load_assets(story_name)

    for frame in assets:
        if frame["frameId"] == frame_id:
            frame["animatedAssetUrl"] = url
            frame["status"] = "ANIMATED"
            save_assets(story_name, assets)
            await interaction.followup.send(f"Updated `{frame_id}` → ANIMATED")
            return

    await interaction.followup.send(f"Frame `{frame_id}` not found.", ephemeral=True)


# ── Reaction Handler (✅ selection capture) ──────────────────────────────────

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

    # Find the current POSTED frame
    current_frame = None
    for frame in assets:
        if frame["status"] == "POSTED":
            current_frame = frame
            break

    if not current_frame:
        return

    # Get the message that was reacted to
    channel = bot.get_channel(payload.channel_id)
    if not channel:
        return

    try:
        message = await channel.fetch_message(payload.message_id)
    except discord.NotFound:
        return

    # Extract image URL from message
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
        await channel.send(f"No image found on that message. React ✅ on a message with an image attachment.")
        return

    # Update frame
    current_frame["selectedImageUrl"] = image_url
    current_frame["status"] = "SELECTED"
    save_assets(story_name, assets)

    await channel.send(f"Image captured for `{current_frame['frameId']}`. Generating animation prompt...")

    # Generate animation prompt via GPT-4o Vision
    try:
        anim_prompt = generate_animation_prompt(
            image_url,
            current_frame["scriptLine"],
            current_frame.get("sceneInsert", ""),
        )
        current_frame["animPrompt"] = anim_prompt
        current_frame["status"] = "ANIM_PROMPT_READY"
        save_assets(story_name, assets)

        await channel.send(
            f"**Animation prompt for `{current_frame['frameId']}`:**\n```{anim_prompt}```"
        )
    except Exception as e:
        await channel.send(f"Error generating animation prompt: {e}")


# ── Run ──────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    if not DISCORD_TOKEN:
        print("Error: DISCORD_TOKEN not set in .env")
        exit(1)
    if not CHANNEL_ID:
        print("Error: channel_id not set in bot-config.json")
        exit(1)
    bot.run(DISCORD_TOKEN)
