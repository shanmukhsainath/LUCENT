"""Sarvam language and text-translation helpers for live meeting speech."""

SARVAM_LANGUAGES = {
    "en": "en-IN",
    "hi": "hi-IN",
    "bn": "bn-IN",
    "kn": "kn-IN",
    "ml": "ml-IN",
    "mr": "mr-IN",
    "or": "or-IN",
    "pa": "pa-IN",
    "ta": "ta-IN",
    "te": "te-IN",
    "gu": "gu-IN",
    "as": "as-IN",
    "ur": "ur-IN",
    "ne": "ne-IN",
    "kok": "kok-IN",
    "ks": "ks-IN",
    "sd": "sd-IN",
    "sa": "sa-IN",
    "sat": "sat-IN",
    "mni": "mni-IN",
    "brx": "brx-IN",
    "mai": "mai-IN",
    "doi": "doi-IN",
}


def sarvam_language_code(language: str | None) -> str:
    return SARVAM_LANGUAGES.get((language or "").lower(), "en-IN")


async def translate_speech(client, text: str, source_language: str, target_language: str) -> str:
    if source_language == target_language:
        return text
    chunks = []
    remaining = text.strip()
    while remaining:
        end = min(1800, len(remaining))
        if end < len(remaining):
            boundary = remaining.rfind(" ", 0, end)
            if boundary > 0:
                end = boundary
        chunks.append(remaining[:end])
        remaining = remaining[end:].lstrip()

    translated_chunks = []
    for chunk in chunks:
        response = await client.text.translate(
            input=chunk,
            source_language_code=sarvam_language_code(source_language),
            target_language_code=sarvam_language_code(target_language),
            model="sarvam-translate:v1",
            mode="formal",
        )
        translated_chunks.append(str(response.translated_text or "").strip())
    return " ".join(part for part in translated_chunks if part) or text
