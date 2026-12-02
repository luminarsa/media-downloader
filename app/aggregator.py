import httpx
from app.config import AGGREGATOR_BASE_URL, SOURCE_TIMEOUT_SECONDS


async def get_catalogue(media_type: str, tmdb_id: int, season: int | None = None, episode: int | None = None) -> dict:
    if media_type == "movie":
        path = f"/api/sources/movie/{tmdb_id}"
    else:
        path = f"/api/sources/tv/{tmdb_id}/{season}/{episode}"
    url = f"{AGGREGATOR_BASE_URL}{path}"
    timeout = httpx.Timeout(SOURCE_TIMEOUT_SECONDS, connect=15)
    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            response = await client.get(url, headers={"Accept": "application/json"})
            response.raise_for_status()
            data = response.json()
    except httpx.HTTPStatusError as exc:
        raise RuntimeError(f"Source aggregator returned HTTP {exc.response.status_code}") from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise RuntimeError(f"Could not retrieve source catalogue: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("results"), list):
        raise RuntimeError("Source aggregator returned an unexpected catalogue format")
    return data
