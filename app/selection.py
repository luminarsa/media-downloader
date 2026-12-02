import re
from fastapi import HTTPException

_LANG_ALIASES = {"eng": "en", "english": "en", "en-us": "en", "en-gb": "en", "spa": "es", "fre": "fr", "fra": "fr", "ger": "de", "deu": "de", "por": "pt"}

def lang_code(value):
    if not value:
        return None
    raw = str(value).strip().lower().replace("_", "-")
    return _LANG_ALIASES.get(raw, raw.split("-", 1)[0])

def quality_number(value):
    if value is None:
        return 0
    text = str(value).lower().strip()
    match = re.search(r"(\d{3,4})\s*p?", text)
    if match:
        return int(match.group(1))
    match = re.search(r"(\d{3,4})", text)
    return int(match.group(1)) if match else 0

def _variant_languages(variant):
    values = [variant.get("language_code"), variant.get("language"), variant.get("lang")]
    values.extend(variant.get("multi_languages") or [])
    for track in variant.get("audio_tracks") or []:
        if isinstance(track, dict):
            values.extend([track.get("language_code"), track.get("language"), track.get("lang")])
    return {lang_code(v) for v in values if lang_code(v)}

def _variant_urls(variant):
    details = variant.get("url_details") or {}
    candidates = details.get("playback_candidates") or []
    urls = []
    for candidate in candidates:
        url = candidate.get("url") if isinstance(candidate, dict) else None
        if isinstance(url, str) and url.startswith(("https://", "http://")) and url not in urls:
            urls.append(url)
    url = variant.get("url")
    if isinstance(url, str) and url.startswith(("https://", "http://")) and url not in urls:
        urls.append(url)
    return urls

def collect_variants(catalogue):
    output = []
    for resolver in catalogue.get("results", []):
        if not isinstance(resolver, dict) or not resolver.get("success"):
            continue
        for variant in resolver.get("variants", []):
            if not isinstance(variant, dict):
                continue
            urls = _variant_urls(variant)
            if not urls:
                continue
            output.append({**variant, "_url": urls[0], "_urls": urls, "_resolver": {
                "id": resolver.get("id"), "label": resolver.get("label"),
                "engine": resolver.get("resolve_engine"), "engine_tag": resolver.get("engine_tag")
            }})
    return output

def public_variant(variant):
    return {"quality": variant.get("quality"), "quality_height": quality_number(variant.get("quality")),
            "language": variant.get("language"), "language_code": variant.get("language_code"),
            "format": variant.get("type"), "has_subtitles": bool(variant.get("has_subtitles")),
            "subtitles": [{"language": t.get("language_name") or t.get("language"), "language_code": t.get("language_code"), "label": t.get("label")}
                          for t in (variant.get("available_subtitles") or []) if isinstance(t, dict)],
            "source": variant["_resolver"].get("label")}

def select_variants(catalogue, quality, language):
    """Return every matching source, ordered by preferred language and quality."""
    variants = collect_variants(catalogue)
    if not variants:
        raise HTTPException(404, detail={"message": "No downloadable source variants were returned.", "status": catalogue.get("status")})

    requested_lang = lang_code(language) if language else None
    if requested_lang:
        candidates = [v for v in variants if requested_lang in _variant_languages(v)]
        if not candidates:
            available = sorted({code for v in variants for code in _variant_languages(v)})
            raise HTTPException(404, detail={"message": f"No source is available in language '{language}'.", "available_languages": available})
    else:
        english = [v for v in variants if "en" in _variant_languages(v)]
        candidates = english or variants

    if quality is not None:
        requested_height = quality_number(quality)
        if requested_height:
            candidates = [v for v in candidates if quality_number(v.get("quality")) == requested_height]
        else:
            candidates = [v for v in candidates if str(v.get("quality", "")).lower() == str(quality).lower()]
        if not candidates:
            raise HTTPException(404, detail={
                "message": f"Requested quality '{quality}' is not available for the selected language.",
                "available_variants": [public_variant(v) for v in variants]
            })

    # Highest quality is attempted first; every other matching source remains
    # eligible as a fallback when quality was not explicitly constrained.
    candidates.sort(key=lambda v: quality_number(v.get("quality")), reverse=True)
    return candidates

def select_variant(catalogue, quality, language):
    """Backward-compatible single-result helper."""
    return select_variants(catalogue, quality, language)[0]
