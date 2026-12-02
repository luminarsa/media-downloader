import asyncio
import logging
import os
import shutil
import tempfile
from pathlib import Path
from urllib.parse import urlsplit
from starlette.background import BackgroundTask

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from app.aggregator import get_catalogue
from app.config import APP_NAME, DOWNLOAD_DIR, FFMPEG_PATH, MAX_CONCURRENT_DOWNLOADS, DOWNLOAD_TIMEOUT_SECONDS
from app.selection import collect_variants, public_variant, select_variants, _variant_languages

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
logger = logging.getLogger("lumina-media-downloader")
app = FastAPI(title=APP_NAME, version="1.0.0", description="HLS-to-MP4 downloads using Lumina's media source aggregator.")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[x.strip() for x in os.getenv("CORS_ALLOW_ORIGINS", "*").split(",") if x.strip()],
    allow_credentials=False,
    allow_methods=["GET", "OPTIONS"],
    allow_headers=["*"],
)
_download_slots = asyncio.Semaphore(MAX_CONCURRENT_DOWNLOADS)
DEFAULT_USER_AGENT = os.getenv("SOURCE_USER_AGENT", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


@app.get("/")
def root():
    return {"name": APP_NAME, "status": "running", "docs": "/docs", "health": "/health"}


@app.get("/health")
def health():
    return {"status": "healthy", "service": "media-downloader", "ffmpeg": shutil.which(FFMPEG_PATH) or FFMPEG_PATH}


async def _catalogue(media_type: str, tmdb_id: int, season: int | None = None, episode: int | None = None):
    try:
        return await get_catalogue(media_type, tmdb_id, season, episode)
    except RuntimeError as exc:
        logger.exception("Aggregator request failed")
        raise HTTPException(status_code=502, detail=str(exc)) from exc


async def _available(media_type: str, tmdb_id: int, season: int | None = None, episode: int | None = None):
    catalogue = await _catalogue(media_type, tmdb_id, season, episode)
    variants = collect_variants(catalogue)
    qualities = {str(v.get("quality")) for v in variants if v.get("quality")}
    return {
        "status": catalogue.get("status"),
        "request": catalogue.get("request"),
        "total_variants": len(variants),
        "available_variants": [public_variant(v) for v in variants],
        "available_qualities": sorted(qualities, key=lambda q: (0 if any(c.isdigit() for c in q) else 1, -int("".join(c for c in q if c.isdigit()) or 0))),
        "available_languages": sorted({code for v in variants for code in _variant_languages(v)}),
    }


@app.get("/api/download/movie/{tmdb_id}/available")
async def movie_available(tmdb_id: int):
    return await _available("movie", tmdb_id)


@app.get("/api/download/tv/{tmdb_id}/{season}/{episode}/available")
async def tv_available(tmdb_id: int, season: int, episode: int):
    if season < 1 or episode < 1:
        raise HTTPException(422, "season and episode must be >= 1")
    return await _available("tv", tmdb_id, season, episode)


def _source_headers(url: str) -> str:
    parsed = urlsplit(url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    referer = os.getenv("SOURCE_REFERER", f"{origin}/")
    configured_origin = os.getenv("SOURCE_ORIGIN", origin)
    return f"Referer: {referer}\r\nOrigin: {configured_origin}\r\n"


async def _run_ffmpeg(url: str, output: Path):
    if not shutil.which(FFMPEG_PATH) and not Path(FFMPEG_PATH).exists():
        raise HTTPException(503, "FFmpeg is not installed on this service.")

    common = [
        FFMPEG_PATH, "-hide_banner", "-loglevel", "error", "-y",
        "-user_agent", DEFAULT_USER_AGENT, "-headers", _source_headers(url),
        "-protocol_whitelist", "file,http,https,tcp,tls,crypto",
        "-allowed_extensions", "ALL", "-i", url,
        "-map", "0:v:0?", "-map", "0:a:0?",
    ]

    async def execute(command):
        process = await asyncio.create_subprocess_exec(*command, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
        try:
            _, stderr = await asyncio.wait_for(process.communicate(), timeout=DOWNLOAD_TIMEOUT_SECONDS)
        except asyncio.TimeoutError:
            process.kill()
            await process.communicate()
            raise HTTPException(504, "The media conversion exceeded the configured time limit.")
        except BaseException:
            if process.returncode is None:
                process.kill()
                await process.communicate()
            raise
        return process.returncode, stderr.decode("utf-8", errors="replace")[-3000:]

    code, error = await execute(common + ["-c", "copy", "-movflags", "+faststart", str(output)])
    if code == 0 and output.exists() and output.stat().st_size > 0:
        return
    output.unlink(missing_ok=True)

    if "403 forbidden" in error.lower() or "401 unauthorized" in error.lower():
        raise HTTPException(502, detail={
            "message": "The source server denied access to this HLS stream.",
            "ffmpeg_error": error,
            "hint": "The source may require a provider-specific Referer, Origin, cookie, or a fresh playback URL."
        })

    fallback = common + ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(output)]
    code, fallback_error = await execute(fallback)
    if code != 0 or not output.exists() or output.stat().st_size == 0:
        output.unlink(missing_ok=True)
        logger.error("FFmpeg failed: %s", fallback_error or error)
        raise HTTPException(502, detail={"message": "The selected HLS source could not be converted to MP4.", "ffmpeg_error": fallback_error or error})


async def _download(media_type: str, tmdb_id: int, season: int | None, episode: int | None, quality: str | None, lang: str | None):
    catalogue = await _catalogue(media_type, tmdb_id, season, episode)
    candidates = select_variants(catalogue, quality, lang)
    # Filename uses the requested quality, or the best matching source quality.
    chosen_quality = quality or candidates[0].get("quality") or "source"
    safe_quality = str(chosen_quality).replace("/", "-").replace("\\", "-")
    suffix = f"_S{season:02d}E{episode:02d}" if media_type == "tv" else ""
    filename = f"{media_type}_{tmdb_id}{suffix}_{safe_quality}.mp4"
    DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)

    async with _download_slots:
        temp_dir = Path(tempfile.mkdtemp(prefix="lumina-", dir=str(DOWNLOAD_DIR)))
        output = temp_dir / filename
        attempts = []
        try:
            total_attempts = sum(len(v.get("_urls") or [v["_url"]]) for v in candidates)
            attempt_number = 0
            for variant in candidates:
                for source_url in (variant.get("_urls") or [variant["_url"]]):
                    attempt_number += 1
                    try:
                        logger.info("Trying source %d/%d (%s, %s)", attempt_number, total_attempts, variant.get("quality"), variant.get("_resolver", {}).get("label"))
                        await _run_ffmpeg(source_url, output)
                        logger.info("Download succeeded using source %d/%d", attempt_number, total_attempts)
                        return FileResponse(
                            path=output,
                            media_type="video/mp4",
                            filename=filename,
                            headers={"Cache-Control": "no-store"},
                            background=BackgroundTask(shutil.rmtree, temp_dir, ignore_errors=True),
                        )
                    except HTTPException as exc:
                        output.unlink(missing_ok=True)
                        if exc.status_code in (503, 504):
                            raise
                        detail = exc.detail if isinstance(exc.detail, dict) else {"message": str(exc.detail)}
                        attempts.append({
                            "source": variant.get("_resolver", {}).get("label"),
                            "quality": variant.get("quality"),
                            "url_host": urlsplit(source_url).netloc,
                            "error": detail.get("ffmpeg_error") or detail.get("message"),
                        })
                        logger.warning("Source attempt %d/%d failed; moving to next matching source: %s", attempt_number, total_attempts, detail.get("message"))
            raise HTTPException(502, detail={
                "message": "Every source matching the requested quality and language failed.",
                "attempted_sources": len(attempts),
                "failures": attempts[-10:],
                "requested_quality": quality,
                "requested_language": lang,
            })
        except BaseException:
            shutil.rmtree(temp_dir, ignore_errors=True)
            raise


@app.get("/api/download/movie/{tmdb_id}")
async def download_movie(tmdb_id: int, quality: str | None = Query(default=None), lang: str | None = Query(default=None)):
    return await _download("movie", tmdb_id, None, None, quality, lang)


@app.get("/api/download/tv/{tmdb_id}/{season}/{episode}")
async def download_tv(tmdb_id: int, season: int, episode: int, quality: str | None = Query(default=None), lang: str | None = Query(default=None)):
    if season < 1 or episode < 1:
        raise HTTPException(422, "season and episode must be >= 1")
    return await _download("tv", tmdb_id, season, episode, quality, lang)
