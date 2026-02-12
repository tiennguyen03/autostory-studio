import os
from dotenv import load_dotenv
from openai import OpenAI
import requests

load_dotenv()

# --- OpenAI ---
def test_openai():
    client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
    response = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": "Say hello in one sentence."}],
    )
    print("OpenAI:", response.choices[0].message.content)

# --- ElevenLabs ---
def test_elevenlabs():
    api_key = os.getenv("ELEVENLABS_API_KEY")
    url = "https://api.elevenlabs.io/v1/user/subscription"
    headers = {"xi-api-key": api_key}
    response = requests.get(url, headers=headers)
    response.raise_for_status()
    sub = response.json()
    print(f"ElevenLabs: Connected — tier: {sub.get('tier')}, characters remaining: {sub.get('character_count')}/{sub.get('character_limit')}")

if __name__ == "__main__":
    print("Testing API connections...\n")
    try:
        test_openai()
    except Exception as e:
        print(f"OpenAI error: {e}")
    try:
        test_elevenlabs()
    except Exception as e:
        print(f"ElevenLabs error: {e}")
