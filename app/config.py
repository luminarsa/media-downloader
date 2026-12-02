import os
from pathlib import Path

APP_NAME = os.getenv("APP_NAME", "Lumina Media Downloader")
AGGREGATOR_BASE_URL = os.getenv("AGGREGATOR_BASE_URL", "https://media-source-aggregator-1.onrender.com").rstrip("/")
FFMPEG_PATH = os.getenv("FFMPEG_PATH", "ffmpeg")
DOWNLOAD_DIR = Path(os.getenv("DOWNLOAD_DIR", "/tmp/lumina-downloads"))
MAX_CONCURRENT_DOWNLOADS = max(1, int(os.getenv("MAX_CONCURRENT_DOWNLOADS", "2")))
SOURCE_TIMEOUT_SECONDS = float(os.getenv("SOURCE_TIMEOUT_SECONDS", "120"))
DOWNLOAD_TIMEOUT_SECONDS = float(os.getenv("DOWNLOAD_TIMEOUT_SECONDS", "14400"))
