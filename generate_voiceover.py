import os
import re
import json
import time
import logging
import requests
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

DEFAULT_CONFIG = {
    "voice_id": "",
    "model_id": "eleven_multilingual_v2",
    "output_format": "mp3_44100_128",
    "voice_settings": {
        "stability": 0.5,
        "similarity_boost": 0.75,
        "style": 0.0,
    },
}


def load_vo_config(path="voiceover-config.json") -> dict:
    """Load voiceover config, merging with defaults."""
    config = dict(DEFAULT_CONFIG)
    if os.path.exists(path):
        with open(path) as f:
            loaded = json.load(f)
        config.update(loaded)
    return config


def prep_text(script_lines: list[str]) -> str:
    """Prepare script lines for TTS: clean, normalize, add micro-pauses."""
    text = "\n".join(script_lines)

    # Normalize curly quotes to straight
    text = text.replace("\u2018", "'").replace("\u2019", "'")
    text = text.replace("\u201c", '"').replace("\u201d", '"')

    # Collapse double spaces
    text = re.sub(r"  +", " ", text)

    # Clean abbreviations for pronunciation
    text = re.sub(r"F\.B\.I\.", "FBI", text)
    text = re.sub(r"U\.S\.A?\.", "USA", text)
    text = re.sub(r"D\.C\.", "DC", text)

    return text.strip()


def generate_voiceover(script_lines: list[str], story_dir: str, config: dict) -> dict:
    """Generate voiceover audio via ElevenLabs TTS API."""
    api_key = os.getenv("ELEVENLABS_API_KEY")
    if not api_key:
        raise ValueError("ELEVENLABS_API_KEY not set in .env")

    voice_id = config.get("voice_id", "")
    if not voice_id:
        raise ValueError("voice_id is empty in voiceover-config.json")

    prepared_text = prep_text(script_lines)

    url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"
    headers = {
        "xi-api-key": api_key,
        "Content-Type": "application/json",
    }
    params = {"output_format": config.get("output_format", "mp3_44100_128")}
    voice_settings = dict(config.get("voice_settings", DEFAULT_CONFIG["voice_settings"]))
    speed = voice_settings.pop("speed", None)
    body = {
        "text": prepared_text,
        "model_id": config.get("model_id", "eleven_multilingual_v2"),
        "voice_settings": voice_settings,
    }
    if speed is not None:
        body["speed"] = speed

    # Retry with backoff for rate limits
    for attempt in range(3):
        response = requests.post(url, headers=headers, params=params, json=body)

        if response.status_code == 200:
            break
        elif response.status_code == 429:
            wait = 2 ** (attempt + 1)
            logger.warning("Rate limited, retrying in %ds...", wait)
            time.sleep(wait)
        else:
            error_detail = response.text
            raise RuntimeError(
                f"ElevenLabs API error {response.status_code}: {error_detail}"
            )
    else:
        raise RuntimeError("ElevenLabs API rate limit exceeded after 3 retries")

    # Save audio
    audio_path = os.path.join(story_dir, "voiceover.mp3")
    with open(audio_path, "wb") as f:
        f.write(response.content)

    # Save metadata
    metadata = {
        "voice_id": voice_id,
        "model_id": config.get("model_id"),
        "output_format": config.get("output_format"),
        "line_count": len(script_lines),
        "char_count": len(prepared_text),
    }
    meta_path = os.path.join(story_dir, "voiceover.json")
    with open(meta_path, "w") as f:
        json.dump(metadata, f, indent=2)

    return {"audio_path": audio_path, "meta_path": meta_path, "metadata": metadata}
