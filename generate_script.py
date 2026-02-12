import os
import sys
from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()

SCRIPT_STRUCTURE = open("prompts/script-structure-prompt.txt").read()


def summarize_input(client: OpenAI, input_text: str) -> str:
    """Condense long input text to key facts and dramatic moments."""
    response = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[
            {
                "role": "system",
                "content": (
                    "You are a research assistant. Summarize the following text into its key facts, "
                    "characters, dramatic events, twists, and outcomes. Keep all specific names, dates, "
                    "and locations. Be concise but preserve every dramatic detail. Max 2000 words."
                ),
            },
            {"role": "user", "content": input_text},
        ],
        temperature=0.3,
    )
    return response.choices[0].message.content


def generate_script(input_text: str) -> str:
    client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

    # Summarize if input is long (rough token estimate: 1 token ~ 4 chars)
    if len(input_text) > 20000:
        print("Input is long — summarizing first...")
        input_text = summarize_input(client, input_text)
        print(f"Summary ready ({len(input_text)} chars)\n")

    response = client.chat.completions.create(
        model="gpt-4o",
        messages=[
            {
                "role": "system",
                "content": (
                    "You are a cinematic script writer. Follow the structure and style rules below EXACTLY. "
                    "The user will provide source material (an article or text). "
                    "Extract the most dramatic story from it and write a script following this format:\n\n"
                    f"{SCRIPT_STRUCTURE}"
                ),
            },
            {
                "role": "user",
                "content": f"Here is the source material. Generate the script:\n\n{input_text}",
            },
        ],
        temperature=0.9,
    )

    return response.choices[0].message.content

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python3 generate_script.py <story-name>")
        print("Example: python3 generate_script.py db-cooper")
        print("\nMake sure stories/<story-name>/input.txt exists first.")
        sys.exit(1)

    story_name = sys.argv[1]
    story_dir = os.path.join("stories", story_name)
    input_path = os.path.join(story_dir, "input.txt")

    if not os.path.exists(input_path):
        print(f"Error: {input_path} not found.")
        print(f"Create the folder and drop your article in: stories/{story_name}/input.txt")
        sys.exit(1)

    print(f"Story: {story_name}")
    print(f"Reading input from: {input_path}\n")

    input_text = open(input_path).read()
    script = generate_script(input_text)
    print(script)

    script_path = os.path.join(story_dir, "script.txt")
    with open(script_path, "w") as f:
        f.write(script)
    print(f"\nScript saved to: {script_path}")
