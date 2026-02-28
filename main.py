import os
import json
import logging
import sqlite3
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Dict
from urllib.parse import unquote, urlparse

import httpx
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse
from fastapi.responses import Response

app = FastAPI(title="API_URL Proxy")

API_URL = os.getenv("API_URL", "").rstrip("/")
if not API_URL:
    raise RuntimeError("环境变量 API_URL 未配置")
API_KEY = os.getenv("API_KEY", "").strip()
FILE_BASE_URL = os.getenv("FILE_BASE_URL", "").rstrip("/")
DATA_DIR = Path(os.getenv("DATA_DIR", "data")).resolve()
IMG_DIR = DATA_DIR / "img"
FILE_DIR = DATA_DIR / "file"
DB_PATH = DATA_DIR / "music_cache.db"
LOGS_DIR = Path("logs")

for folder in (DATA_DIR, IMG_DIR, FILE_DIR, LOGS_DIR):
    folder.mkdir(parents=True, exist_ok=True)

HOP_BY_HOP_HEADERS = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
}


class SnowflakeGenerator:
    EPOCH = 1704067200000
    MACHINE_ID_BITS = 10
    SEQUENCE_BITS = 12
    MAX_MACHINE_ID = (1 << MACHINE_ID_BITS) - 1
    MAX_SEQUENCE = (1 << SEQUENCE_BITS) - 1
    MACHINE_SHIFT = SEQUENCE_BITS
    TIMESTAMP_SHIFT = MACHINE_ID_BITS + SEQUENCE_BITS

    def __init__(self, machine_id: int):
        self.machine_id = machine_id & self.MAX_MACHINE_ID
        self.sequence = 0
        self.last_timestamp = -1
        self._lock = threading.Lock()

    @staticmethod
    def _current_millis() -> int:
        return int(time.time() * 1000)

    def next_id(self) -> int:
        with self._lock:
            timestamp = self._current_millis()
            if timestamp < self.last_timestamp:
                timestamp = self.last_timestamp
            if timestamp == self.last_timestamp:
                self.sequence = (self.sequence + 1) & self.MAX_SEQUENCE
                if self.sequence == 0:
                    while timestamp <= self.last_timestamp:
                        timestamp = self._current_millis()
            else:
                self.sequence = 0

            self.last_timestamp = timestamp
            return (
                ((timestamp - self.EPOCH) << self.TIMESTAMP_SHIFT)
                | (self.machine_id << self.MACHINE_SHIFT)
                | self.sequence
            )


def _init_db() -> None:
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS music_cache (
                id TEXT PRIMARY KEY,
                source TEXT NOT NULL,
                songId TEXT NOT NULL,
                quality TEXT NOT NULL,
                name TEXT,
                singer TEXT,
                interval TEXT,
                albumName TEXT,
                img TEXT,
                img_filename TEXT,
                url TEXT,
                file_name TEXT,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_music_cache_songId ON music_cache(songId)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_music_cache_composite ON music_cache(source, songId, quality)"
        )
        conn.commit()


def _db_fetch_by_source_song_quality(source: str, song_id: str, quality: str) -> sqlite3.Row | None:
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM music_cache WHERE source = ? AND songId = ? AND quality = ? ORDER BY created_at DESC LIMIT 1",
            (source, song_id, quality),
        ).fetchone()
    return row


def _db_insert(item: Dict[str, str]) -> None:
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            INSERT INTO music_cache (
                id, source, songId, quality, name, singer, interval,
                albumName, img, img_filename, url, file_name
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                item["id"],
                item["source"],
                item["songId"],
                item["quality"],
                item["name"],
                item["singer"],
                item["interval"],
                item["albumName"],
                item["img"],
                item["img_filename"],
                item["url"],
                item["file_name"],
            ),
        )
        conn.commit()


def _guess_ext_from_url(url: str, fallback: str) -> str:
    parsed = urlparse(url)
    suffix = Path(parsed.path).suffix.lower()
    if suffix and len(suffix) <= 8:
        return suffix
    return fallback


def _build_public_url(request: Request, route: str, filename: str) -> str:
    if FILE_BASE_URL:
        base = FILE_BASE_URL.rstrip("/")
        return f"{base}/{route}/{filename}"
    base = str(request.base_url).rstrip("/")
    return f"{base}/data/{route}/{filename}"


def _parse_music_info(music_info_raw: str | None) -> Dict[str, str]:
    if not music_info_raw:
        return {}
    try:
        decoded = unquote(music_info_raw)
        payload = json.loads(decoded)
        if isinstance(payload, dict):
            return payload
    except Exception:
        pass
    return {}


async def _download_to_file(client: httpx.AsyncClient, url: str, folder: Path, fallback_ext: str) -> str:
    if not url:
        return ""
    ext = _guess_ext_from_url(url, fallback_ext)
    filename = f"{uuid.uuid4().hex}{ext}"
    local_path = folder / filename
    resp = await client.get(url)
    resp.raise_for_status()
    local_path.write_bytes(resp.content)
    return filename


def _get_log_file() -> Path:
    today = datetime.now().strftime("%Y-%m-%d")
    return LOGS_DIR / f"{today}.log"


def _log_message(message: str):
    log_file = _get_log_file()
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with open(log_file, "a", encoding="utf-8") as f:
        f.write(f"[{timestamp}] {message}\n")
    print(message)


def _setup_logging():
    log_file = _get_log_file()
    handler = logging.FileHandler(log_file, encoding="utf-8")
    handler.setFormatter(logging.Formatter("[%(asctime)s] %(levelname)s: %(message)s", datefmt="%Y-%m-%d %H:%M:%S"))
    logger = logging.getLogger()
    logger.setLevel(logging.INFO)
    logger.addHandler(handler)
    uvicorn_logger = logging.getLogger("uvicorn.access")
    uvicorn_logger.addHandler(handler)


_init_db()
machine_id = int(os.getenv("MACHINE_ID", "1"))
snowflake = SnowflakeGenerator(machine_id=machine_id)


def _safe_decode(data: bytes) -> str:
    if not data:
        return ""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.hex()


def _filter_request_headers(headers: Dict[str, str]) -> Dict[str, str]:
    return {
        key: value
        for key, value in headers.items()
        if key.lower() not in {"host", "content-length"}
    }


def _filter_response_headers(headers: Dict[str, str]) -> Dict[str, str]:
    return {
        key: value
        for key, value in headers.items()
        if key.lower() not in HOP_BY_HOP_HEADERS
    }


@app.api_route("/url", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"])
async def proxy_url(request: Request) -> Response:
    target_url = f"{API_URL}/url"
    incoming_body = await request.body()
    incoming_headers = _filter_request_headers(dict(request.headers))
    has_api_key_header = any(key.lower() == "x-api-key" for key in incoming_headers)
    if API_KEY and not has_api_key_header:
        incoming_headers["X-API-Key"] = API_KEY
    incoming_query = list(request.query_params.multi_items())
    query_map = dict(request.query_params)
    source = query_map.get("source", "")
    song_id = query_map.get("songId", "")
    quality = query_map.get("quality", "")
    music_info = _parse_music_info(query_map.get("musicInfo"))

    if source and song_id and quality:
        cache_row = _db_fetch_by_source_song_quality(source, song_id, quality)
        if cache_row:
            cached_payload = {
                "code": 200,
                "url": _build_public_url(request, "file", cache_row["file_name"]),
                "name": cache_row["name"] or "",
                "singer": cache_row["singer"] or "",
                "interval": cache_row["interval"] or "",
                "albumName": cache_row["albumName"] or "",
                "img": _build_public_url(request, "img", cache_row["img_filename"]) if cache_row["img_filename"] else "",
                "message": "成功(本地缓存)",
                "type": 1,
                "source": cache_row["source"] or "",
                "songId": cache_row["songId"] or "",
                "quality": cache_row["quality"] or "",
            }
            response_bytes = json.dumps(cached_payload, ensure_ascii=False).encode("utf-8")
            _log_message(f"[CACHE HIT] source={source} songId={song_id} quality={quality} -> {cached_payload}")
            return Response(
                content=response_bytes,
                status_code=200,
                media_type="application/json; charset=utf-8",
            )

    _log_message(
        f"[IN] method={request.method} path=/url query={incoming_query} "
        f"headers={incoming_headers} body={_safe_decode(incoming_body)}"
    )

    async with httpx.AsyncClient(timeout=None, follow_redirects=True) as client:
        upstream_response = await client.request(
            method=request.method,
            url=target_url,
            params=incoming_query,
            headers=incoming_headers,
            content=incoming_body,
        )

    outgoing_headers = _filter_response_headers(dict(upstream_response.headers))

    _log_message(
        f"[OUT] status={upstream_response.status_code} headers={outgoing_headers} "
        f"body={_safe_decode(upstream_response.content)}"
    )

    if upstream_response.status_code == 200:
        try:
            upstream_json = upstream_response.json()
            if int(upstream_json.get("code", -1)) == 200 and upstream_json.get("url") and song_id:
                async with httpx.AsyncClient(timeout=None, follow_redirects=True) as dl_client:
                    img_filename = await _download_to_file(
                        dl_client,
                        music_info.get("img", ""),
                        IMG_DIR,
                        ".jpg",
                    ) if music_info.get("img") else ""
                    file_name = await _download_to_file(
                        dl_client,
                        upstream_json["url"],
                        FILE_DIR,
                        ".mp3",
                    )

                _db_insert(
                    {
                        "id": str(snowflake.next_id()),
                        "source": source,
                        "songId": song_id,
                        "quality": quality,
                        "name": str(music_info.get("name", "")),
                        "singer": str(music_info.get("singer", "")),
                        "interval": str(music_info.get("interval", "")),
                        "albumName": str(music_info.get("albumName", "")),
                        "img": str(music_info.get("img", "")),
                        "img_filename": img_filename,
                        "url": str(upstream_json.get("url", "")),
                        "file_name": file_name,
                    }
                )
        except Exception as exc:
            _log_message(f"[CACHE SAVE FAILED] songId={song_id} error={exc}")

    return Response(
        content=upstream_response.content,
        status_code=upstream_response.status_code,
        headers=outgoing_headers,
        media_type=upstream_response.headers.get("content-type"),
    )


@app.get("/data/img/{filename}")
async def serve_img(filename: str):
    safe_name = os.path.basename(filename)
    target = IMG_DIR / safe_name
    if not target.exists():
        return Response(status_code=404)
    return FileResponse(target)


@app.get("/data/file/{filename}")
async def serve_file(filename: str):
    safe_name = os.path.basename(filename)
    target = FILE_DIR / safe_name
    if not target.exists():
        return Response(status_code=404)
    return FileResponse(target)


if __name__ == "__main__":
    _setup_logging()
    host = os.getenv("HOST", "0.0.0.0")
    port = int(os.getenv("PORT", "8000"))
    uvicorn.run(app, host=host, port=port)
