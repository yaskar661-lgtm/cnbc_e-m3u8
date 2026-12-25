import re
import threading
import time
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

from flask import Flask, jsonify, redirect, request
import requests

BASE_URL = "https://www.cnbce.com"
PAGE_URL = f"{BASE_URL}/canli-yayin"
SOURCE_API = f"{BASE_URL}/api/live-stream/source?test=1"
CACHE_TTL_SECONDS = 3600  # 1 saat

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Referer": PAGE_URL,
    "Origin": BASE_URL,
    "X-Requested-With": "XMLHttpRequest",
}


def upgrade_max_res(url: str) -> str:
    # max_res=720 (veya max_res=720p) varsa 1080 / 1080p yap
    return re.sub(r"([?&]max_res=)720(p?)(?=&|$)", r"\g<1>1080\2", url)


def merge_query_params(target_url: str, source_query: str) -> str:
    if not source_query:
        return target_url

    parsed_target = urlparse(target_url)
    base_params = dict(parse_qsl(parsed_target.query, keep_blank_values=True))
    cached_params = dict(parse_qsl(source_query, keep_blank_values=True))

    # Önbellekteki query parametrelerini ekle (hedefte zaten varsa koru)
    for k, v in cached_params.items():
        base_params.setdefault(k, v)

    merged_query = urlencode(base_params)
    return urlunparse(parsed_target._replace(query=merged_query))


class CnbceResolver:
    def __init__(self, cache_ttl: int = CACHE_TTL_SECONDS):
        self.session = requests.Session()
        self.session.headers.update(HEADERS)
        self.cache_ttl = cache_ttl
        self._lock = threading.Lock()
        self._cached_url: str | None = None
        self._expires_at: float = 0.0
        self._warmed = False

    def _warmup(self) -> None:
        if not self._warmed:
            self.session.get(PAGE_URL, timeout=15)
            self._warmed = True

    def resolve(self, force_refresh: bool = False) -> str:
        with self._lock:
            now = time.time()
            if not force_refresh and self._cached_url and now < self._expires_at:
                return self._cached_url

            self._warmup()
            resp = self.session.post(SOURCE_API, timeout=15)
            resp.raise_for_status()

            payload = resp.json()
            source = payload.get("source")
            if not source:
                raise ValueError(f"Beklenmeyen yanıt: {payload}")

            stream_url = urljoin(BASE_URL, source)
            stream_url = upgrade_max_res(stream_url)

            self._cached_url = stream_url
            self._expires_at = now + self.cache_ttl
            return stream_url

    def get_cached_query(self) -> str:
        url = self.resolve()
        return urlparse(url).query


app = Flask(__name__)
resolver = CnbceResolver(cache_ttl=CACHE_TTL_SECONDS)


@app.route("/stream.m3u8")
def stream():
    force = request.args.get("refresh") in ("1", "true", "yes")
    try:
        master_url = resolver.resolve(force_refresh=force)
        return redirect(master_url, code=302)
    except Exception as exc:
        return jsonify({"error": str(exc)}), 502


@app.route("/redirect")
def redirect_with_cached_query():
    target_url = request.args.get("url", "").strip()
    if not target_url:
        return jsonify({"error": "url parametresi zorunlu"}), 400

    parsed = urlparse(target_url)
    if parsed.scheme not in ("http", "https"):
        return jsonify({"error": "Geçersiz URL şeması"}), 400

    try:
        cached_query = resolver.get_cached_query()
        final_url = merge_query_params(target_url, cached_query)
        final_url = upgrade_max_res(final_url)
        return redirect(final_url, code=302)
    except Exception as exc:
        return jsonify({"error": str(exc)}), 502


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, threaded=True)
