# Lumina Media Downloader

FastAPI service that uses the Lumina Media Source Aggregator to discover real source variants, selects a matching language/quality, converts the selected HLS stream to MP4 with FFmpeg, and returns the file as a browser download.

## Architecture

- **Media Source Aggregator**: discovers and resolves provider sources. This service consumes its existing catalogue endpoints.
- **Media Downloader**: lists actual variants, applies exact quality/language selection, runs FFmpeg, and delivers the MP4.

The downloader does not maintain a hardcoded quality catalogue and does not claim a source is downloadable unless the aggregator returned a usable HTTP(S) variant URL.

## API

### Available variants

- `GET /api/download/movie/{tmdb_id}/available`
- `GET /api/download/tv/{tmdb_id}/{season}/{episode}/available`

These return the source variants actually returned by the aggregator, including quality, language, format, subtitle availability, and a list of available quality/language values. Source URLs are intentionally not exposed in this response.

### Download

- `GET /api/download/movie/{tmdb_id}?quality=720&lang=eng`
- `GET /api/download/tv/{tmdb_id}/{season}/{episode}?quality=720&lang=eng`

Parameters:

- `quality`: optional. Values such as `720`, `720p`, `1080`, or `1080p` match the numeric height in the aggregator's quality label. If omitted, the downloader selects the highest numeric quality available for the selected language.
- `lang`: optional. Accepts ISO language codes and common aliases, including `eng` / `english` for English. If omitted, English is preferred when available; otherwise the best available variant is selected.
- If a requested quality or language is unavailable, the API returns HTTP 404 with the available alternatives instead of silently substituting another variant.

A successful request returns an `video/mp4` attachment. FFmpeg first attempts a fast stream-copy/remux and falls back to H.264/AAC transcoding only when needed. Temporary files are isolated per request and removed after the response is sent.

## Local development

Requires Python 3.11+ and FFmpeg on the system PATH.

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\\Scripts\\activate
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --reload
```

Open `/docs` for the interactive API documentation and `/health` for the health check.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `AGGREGATOR_BASE_URL` | `https://media-source-aggregator-1.onrender.com` | Base URL of the deployed source aggregator |
| `FFMPEG_PATH` | `ffmpeg` | FFmpeg executable path |
| `DOWNLOAD_DIR` | `/tmp/lumina-downloads` | Temporary working directory |
| `MAX_CONCURRENT_DOWNLOADS` | `2` | Maximum simultaneous FFmpeg jobs per instance |
| `SOURCE_TIMEOUT_SECONDS` | `120` | Aggregator request timeout |
| `DOWNLOAD_TIMEOUT_SECONDS` | `14400` | Maximum time allowed for one FFmpeg conversion |
| `CORS_ALLOW_ORIGINS` | `*` | Comma-separated browser origins |

Set secrets and environment-specific values in the hosting provider dashboard. Do not commit credentials.

## Deployment

The included Dockerfile installs FFmpeg in the runtime image. The Render Blueprint uses Docker and exposes `/health` as its health-check path. Configure `AGGREGATOR_BASE_URL` in the Render environment if the aggregator's address changes.

Long-running HLS downloads require a host with sufficient request duration, memory, CPU, and outbound bandwidth. The service uses ephemeral temporary storage; completed files are delivered directly in the response and are not retained as a permanent library.
