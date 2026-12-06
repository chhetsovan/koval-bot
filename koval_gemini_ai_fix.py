"""
Koval Bot - Google Gemini API fix

HOW TO APPLY:
1. In koval_bot.py, replace the old AI_KEY and AI_MODEL lines with the
   configuration below.
2. Replace the old LAST_AI_ERROR and ai() function with the code below.
3. Keep your existing SYSTEM variable and other bot commands unchanged.
4. Set GEMINI_API_KEY in Railway Variables. AI_MODEL is optional.

This is a drop-in code patch, NOT the complete 2,041-line koval_bot.py file.
"""

import asyncio
import os
import httpx

# Google Gemini only (do not fall back to ANTHROPIC_API_KEY)
AI_KEY = os.getenv("GEMINI_API_KEY", "").strip()
AI_MODEL = os.getenv("AI_MODEL", "gemini-2.5-flash").strip()

LAST_AI_ERROR = ""


async def ai(prompt, system=SYSTEM):
    global LAST_AI_ERROR
    LAST_AI_ERROR = ""

    if not AI_KEY:
        LAST_AI_ERROR = "GEMINI_API_KEY មិនទាន់កំណត់ក្នុង Railway Variables"
        print("[AI]", LAST_AI_ERROR)
        return None

    url = (
        "https://generativelanguage.googleapis.com/v1beta/"
        f"models/{AI_MODEL}:generateContent"
    )

    headers = {
        "x-goog-api-key": AI_KEY,
        "Content-Type": "application/json",
    }

    payload = {
        "systemInstruction": {
            "parts": [{"text": system}]
        },
        "contents": [{
            "role": "user",
            "parts": [{"text": prompt}],
        }],
        "generationConfig": {
            "maxOutputTokens": 2000,
            "temperature": 0.7,
        },
    }

    timeout = httpx.Timeout(
        connect=15,
        read=60,
        write=15,
        pool=15,
    )

    async with httpx.AsyncClient(timeout=timeout) as client:
        for attempt in range(3):
            try:
                response = await client.post(
                    url,
                    headers=headers,
                    json=payload,
                )

                if response.status_code == 200:
                    data = response.json()
                    candidates = data.get("candidates") or []

                    if not candidates:
                        LAST_AI_ERROR = "Gemini មិនបានផ្តល់ចម្លើយ"
                        print("[AI]", LAST_AI_ERROR)
                        return None

                    parts = (
                        candidates[0].get("content", {}).get("parts", [])
                    )
                    answer = "".join(
                        part.get("text", "") for part in parts
                    ).strip()

                    if answer:
                        return answer

                    LAST_AI_ERROR = (
                        "Gemini បានផ្តល់ចម្លើយទទេ "
                        f"(finishReason={candidates[0].get('finishReason')})"
                    )
                    print("[AI]", LAST_AI_ERROR)
                    return None

                if response.status_code in (429, 500, 502, 503, 504):
                    LAST_AI_ERROR = f"Gemini HTTP {response.status_code}"
                    print(
                        "[AI] Retry",
                        attempt + 1,
                        LAST_AI_ERROR,
                        response.text[:200],
                    )
                    if attempt < 2:
                        await asyncio.sleep(2 ** attempt)
                        continue
                    return None

                LAST_AI_ERROR = (
                    f"Gemini HTTP {response.status_code}: "
                    f"{response.text[:300]}"
                )
                print("[AI]", LAST_AI_ERROR)
                return None

            except httpx.TimeoutException as exc:
                LAST_AI_ERROR = f"Gemini Timeout: {exc!r}"
                print("[AI]", LAST_AI_ERROR)

            except httpx.TransportError as exc:
                LAST_AI_ERROR = f"Gemini Connection Error: {exc!r}"
                print("[AI]", LAST_AI_ERROR)

            except Exception as exc:
                LAST_AI_ERROR = f"Gemini Error: {exc!r}"
                print("[AI]", LAST_AI_ERROR)
                return None

            if attempt < 2:
                await asyncio.sleep(2 ** attempt)

    return None
