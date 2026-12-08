import os
from groq import Groq


def ask_groq(
    prompt: str,
    system_prompt: str = "You are a helpful assistant.",
    model: str = "llama-3.3-70b-versatile",
    temperature: float = 0.7,
    max_tokens: int = 1024,
) -> str:
    """Send a prompt to Groq Chat Completions API and return the reply text."""
    api_key = os.environ.get("GROQ_API_KEY")
    if not api_key:
        raise ValueError("Missing GROQ_API_KEY in environment variables.")

    client = Groq(api_key=api_key)

    completion = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt},
        ],
        temperature=temperature,
        max_tokens=max_tokens,
    )

    content = completion.choices[0].message.content
    return content or ""


if __name__ == "__main__":
    sample_reply = ask_groq("សួស្តី! ជួយប្រាប់ម្ហូបខ្មែរពេញនិយម ៣ មុខ")
    print(sample_reply)
