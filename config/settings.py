"""Central configuration for the Beijing travel assistant.

Secrets are read from the local .env file only. Never hard-code API keys.
"""

from __future__ import annotations

import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    # Stage 0 does not require python-dotenv; the app will install it later.
    pass

ROOT = Path(__file__).resolve().parents[1]
RUNTIME_DIR = ROOT / ".runtime"


def _windows_temp() -> None:
    # Some Windows environments allow app writes only under the project. SQLite,
    # Jieba and native model loaders all need a writable temporary directory.
    if os.name != "nt":
        return
    folder = RUNTIME_DIR / "tmp"
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError:
        return
    for name in ("TEMP", "TMP", "TMPDIR", "SQLITE_TMPDIR"):
        os.environ[name] = str(folder)
    tempfile.tempdir = str(folder)


_windows_temp()

DATA_DIR = ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
CURATED_DIR = DATA_DIR / "curated"
PROCESSED_DIR = DATA_DIR / "processed"
INDEX_DIR = DATA_DIR / "indexes"
CACHE_DIR = DATA_DIR / "cache"

ATTRACTIONS_CSV = CURATED_DIR / "attractions.csv"
ATTRACTIONS_JSON = PROCESSED_DIR / "attractions.json"
SOURCES_CSV = CURATED_DIR / "sources.csv"
OSM_RAW_JSON = RAW_DIR / "osm_attractions.json"
WEATHER_CACHE_JSON = CACHE_DIR / "weather.json"

DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY", "")
DEEPSEEK_BASE_URL = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
DEEPSEEK_OFFICIAL = urlsplit(DEEPSEEK_BASE_URL).hostname == "api.deepseek.com"
DEEPSEEK_MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek-flash" if DEEPSEEK_OFFICIAL else "deepseek-chat")
# Keep legacy local .env files working after the old alias was retired.
if DEEPSEEK_OFFICIAL and DEEPSEEK_MODEL == "deepseek-chat":
    DEEPSEEK_MODEL = "deepseek-flash"

WEATHER_LAT = 39.9042
WEATHER_LON = 116.4074
WEATHER_TIMEZONE = "Asia/Shanghai"
BEIJING_TZ = timezone(timedelta(hours=8))
WEATHER_CACHE_TTL_MINUTES = int(os.getenv("WEATHER_CACHE_TTL_MINUTES", "30"))

KG_OUTPUT_DIR = RUNTIME_DIR / "kg"
KNOWLEDGE_DOCS_JSONL = RUNTIME_DIR / "knowledge_docs.jsonl"
RAG_INDEX_DIR = RUNTIME_DIR / "chroma"
RAG_MODEL_CACHE_DIR = RUNTIME_DIR / "models"
SNAPSHOT_MODEL_CACHE = CACHE_DIR / "models"
RAG_EMBEDDING_MODEL = os.getenv("RAG_EMBEDDING_MODEL", "BAAI/bge-small-zh-v1.5")
RAG_HF_ENDPOINT = os.getenv("HF_ENDPOINT", "https://hf-mirror.com")
RAG_COLLECTION_NAME = "beijing_attractions"
RAG_TOP_K = 5
RAG_CHUNK_SIZE = 450
RAG_CHUNK_OVERLAP = 80
RAG_RRF_K = 60

ROUTE_WEIGHTS = {
    "interest": 0.35,
    "time_fit": 0.25,
    "travel": 0.20,
    "diversity": 0.10,
    "cost": 0.10,
}
ROUTE_MAX_CANDIDATES = 8
ROUTE_AVERAGE_SPEED_KMH = 20.0
ROUTE_WALK_SPEED_KMH = 4.5
ROUTE_SUBURBAN_SPEED_KMH = 45.0
ROUTE_CITY_DISTANCE_KM = 12
ROUTE_TRANSFER_MINUTES = 10
ROUTE_ROAD_FACTOR = 1.35
ROUTE_LUNCH_MINUTES = 60
ROUTE_BUFFER_MINUTES = 15
ROUTE_MIN_VISIT_MINUTES = 45
ROUTE_LUNCH_START_MIN = 11 * 60 + 30
ROUTE_LUNCH_END_MIN = 13 * 60 + 30
ROUTE_OPEN_DAY_END_MIN = 22 * 60
ROUTE_START_POINT = {
    "name": "天安门广场附近",
    "lat": 39.90236,
    "lng": 116.391465,
}
ROUTE_PACE = {
    "轻松": {"max_stops": 3, "buffer_minutes": 20},
    "标准": {"max_stops": 4, "buffer_minutes": 15},
    "紧凑": {"max_stops": 5, "buffer_minutes": 10},
}

# 中国传统水墨风格：宣纸、墨色、朱红印章
WATER_INK_THEME = {
    "paper": "#F3EFE6",
    "paper_alt": "#E9E2D4",
    "paper_deep": "#DED6C6",
    "ink": "#1C1C1A",
    "ink_light": "#4A4A45",
    "ink_muted": "#7A786F",
    "seal_red": "#A63A2B",
    "seal_red_soft": "#C45A47",
    "wash": "#D8D3C6",
    "mountain": "#6E7B73",
    "water": "#8FA6A3",
    "gold": "#B08A4F",
}

def beijing_now() -> datetime:
    """Naive Beijing civil time for itinerary and forecast comparisons."""
    return datetime.now(BEIJING_TZ).replace(tzinfo=None)


APP_ENV = os.getenv("APP_ENV", "dev")
SNAPSHOT_DATE = "2026-12-13"
