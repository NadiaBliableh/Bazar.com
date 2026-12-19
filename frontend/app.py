
import os
from collections import OrderedDict
import requests

from threading import Lock
from urllib.parse import quote
from flask import Flask, jsonify, request

app = Flask(__name__)

# Backend replica URLs

CATALOG_URLS = [
    url.strip()
    for url in os.environ.get(
        "CATALOG_URLS",
        os.environ.get("CATALOG_URL", "http://127.0.0.1:5001")
    ).split(",")
    if url.strip()
]

ORDER_URLS = [
    url.strip()
    for url in os.environ.get(
        "ORDER_URLS",
        os.environ.get("ORDER_URL", "http://127.0.0.1:5002")
    ).split(",")
    if url.strip()
]


# Round Robin configuration

catalog_index = 0
order_index = 0

catalog_lock = Lock()
order_lock = Lock()


# In-memory cache configuration

CACHE_ENABLED = os.environ.get(
    "CACHE_ENABLED", "false"
).lower() in ("true", "1", "yes")

CACHE_LOG = os.getenv("CACHE_LOG", "true").lower() in ("true", "1", "yes")
CACHE_MAX_ENTRIES = max(0, int(os.getenv("CACHE_MAX_ENTRIES", "100")))
cache = OrderedDict()
cache_lock = Lock()
cache_hits = cache_misses = evictions = 0
book_versions = {}
search_version = generation = 0


def trace(message):
    if CACHE_LOG:
        print(message, flush=True)


def version(book_id):
    # Called under cache_lock. A clear also fences all outstanding misses.
    return generation, (search_version if book_id is None else book_versions.get(book_id, 0))


def get_cached_data(key, book_id=None):
    global cache_hits, cache_misses
    with cache_lock:
        if not CACHE_ENABLED:
            return False, None, None
        if key in cache:
            cache_hits += 1
            cache.move_to_end(key)
            trace(f"[Cache HIT] {key}")
            return True, cache[key], None

        cache_misses += 1
        trace(f"[Cache MISS] {key}")
        return False, None, version(book_id)


def store_cached_data(key, data, snapshot, book_id=None):
    global evictions
    if snapshot is None:
        return
    with cache_lock:
        if snapshot != version(book_id):
            print(f"[Cache SKIP-STORE stale] {key}", flush=True)
            return
        cache[key] = data
        cache.move_to_end(key)
        if len(cache) > CACHE_MAX_ENTRIES:
            cache.popitem(last=False)
            evictions += 1
        trace(f"[Cache STORE] {key}")


@app.post("/cache/invalidate/<int:book_id>")
def invalidate(book_id):
    global search_version
    with cache_lock:
        book_versions[book_id] = book_versions.get(book_id, 0) + 1
        search_version += 1
        removed = [k for k in cache if k == f"info:{book_id}" or k.startswith("search:")]
        for key in removed:
            del cache[key]
    print(f"[Cache INVALIDATE] book={book_id} removed={len(removed)}", flush=True)
    return jsonify(book_id=book_id, removed=removed, count=len(removed))


def reset_cache():
    global generation, cache_hits, cache_misses, evictions
    generation += 1
    cache.clear()
    book_versions.clear()
    cache_hits = cache_misses = evictions = 0


@app.post("/cache/clear")
def clear_cache():
    with cache_lock:
        reset_cache()
    return jsonify(get_cache_stats())


@app.post("/cache/config")
def configure_cache():
    global CACHE_ENABLED
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not isinstance(data.get("enabled"), bool):
        return jsonify(error="enabled must be a boolean"), 400
    with cache_lock:
        if CACHE_ENABLED != data["enabled"]:
            CACHE_ENABLED = data["enabled"]
            reset_cache()
    return jsonify(get_cache_stats())


def get_cache_stats():

    with cache_lock:

        total = cache_hits + cache_misses

        hit_rate = (
            round(cache_hits / total * 100, 2)
            if total > 0 else 0
        )

        return {
            "enabled": CACHE_ENABLED,
            "entries": len(cache),
            "max_entries": CACHE_MAX_ENTRIES,
            "log": CACHE_LOG,
            "evictions": evictions,
            "hits": cache_hits,
            "misses": cache_misses,
            "total_lookups": total,
            "hit_rate_percent": hit_rate
        }


# Round Robin functions

def get_catalog_url():
    global catalog_index

    with catalog_lock:
        url = CATALOG_URLS[catalog_index]
        catalog_index = (
            catalog_index + 1
        ) % len(CATALOG_URLS)

    trace(f"[Round Robin] Catalog selected: {url}")

    return url


def get_order_url():
    global order_index

    with order_lock:
        url = ORDER_URLS[order_index]
        order_index = (
            order_index + 1
        ) % len(ORDER_URLS)

    trace(f"[Round Robin] Order selected: {url}")

    return url


# Frontend endpoints

@app.route("/", methods=["GET"])
def home():

    return jsonify({
        "service": "Front-end Service",
        "status": "running",
        "load_balancing": "Round Robin",
        "catalog_replicas": CATALOG_URLS,
        "order_replicas": ORDER_URLS,
        "cache_enabled": CACHE_ENABLED
    })


@app.route("/cache/stats", methods=["GET"])
def cache_stats():

    return jsonify(get_cache_stats())


@app.route("/search/<string:topic>", methods=["GET"])
def search(topic):

    cache_key = f"search:{topic}"

    # Check cache before contacting catalog
    found, cached_books, snapshot = get_cached_data(cache_key)

    if found:
        return jsonify(cached_books), 200

    # Cache miss: use Round Robin
    catalog_url = get_catalog_url()

    try:
        response = requests.get(
            f"{catalog_url}/search/{quote(topic, safe='')}",
            timeout=5
        )

        books = response.json()

        # Cache successful search results only
        if response.status_code == 200:
            store_cached_data(cache_key, books, snapshot)

        return jsonify(books), response.status_code

    except (requests.RequestException, ValueError):

        return jsonify({
            "error": "Catalog Service is unavailable"
        }), 503


@app.route("/info/<int:item_number>", methods=["GET"])
def info(item_number):

    cache_key = f"info:{item_number}"

    # Check cache before contacting catalog
    found, cached_book, snapshot = get_cached_data(cache_key, item_number)

    if found:
        return jsonify(cached_book), 200

    # Cache miss: use Round Robin
    catalog_url = get_catalog_url()

    try:
        response = requests.get(
            f"{catalog_url}/info/{item_number}",
            timeout=5
        )

        book = response.json()

        if response.status_code == 200:
            store_cached_data(cache_key, book, snapshot, item_number)

        return jsonify(book), response.status_code

    except (requests.RequestException, ValueError):

        return jsonify({
            "error": "Catalog Service is unavailable"
        }), 503


@app.route("/purchase/<int:item_number>", methods=["POST"])
def purchase(item_number):

    # Purchase requests are never cached
    order_url = get_order_url()

    try:
        response = requests.post(
            f"{order_url}/purchase/{item_number}",
            timeout=60
        )

        return jsonify(
            response.json()
        ), response.status_code

    except (requests.RequestException, ValueError):

        return jsonify({
            "error": "Order Service response unavailable",
            "message": "Purchase outcome may be unknown"
        }), 503


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
