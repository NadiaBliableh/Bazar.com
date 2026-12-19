
import os
import requests

from threading import Lock
from urllib.parse import quote
from flask import Flask, jsonify

app = Flask(__name__)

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

catalog_index = 0
order_index = 0

catalog_lock = Lock()
order_lock = Lock()


def get_catalog_url():
    global catalog_index

    with catalog_lock:
        url = CATALOG_URLS[catalog_index]
        catalog_index = (catalog_index + 1) % len(CATALOG_URLS)

    print(f"[Round Robin] Catalog selected: {url}", flush=True)

    return url


def get_order_url():
    global order_index

    with order_lock:
        url = ORDER_URLS[order_index]
        order_index = (order_index + 1) % len(ORDER_URLS)

    print(f"[Round Robin] Order selected: {url}", flush=True)

    return url


@app.route("/", methods=["GET"])
def home():
    return jsonify({
        "service": "Front-end Service",
        "status": "running",
        "load_balancing": "Round Robin",
        "catalog_replicas": CATALOG_URLS,
        "order_replicas": ORDER_URLS
    })


@app.route("/search/<string:topic>", methods=["GET"])
def search(topic):
    catalog_url = get_catalog_url()

    try:
        response = requests.get(
            f"{catalog_url}/search/{quote(topic, safe='')}",
            timeout=5
        )

        books = response.json()

        print(f"\nSearch results for: {topic}", flush=True)

        if isinstance(books, list):
            for book in books:
                print(
                    f"ID: {book['id']} | "
                    f"Title: {book['title']} | "
                    f"Price: ${book['price']} | "
                    f"Quantity: {book['quantity']}",
                    flush=True
                )
        else:
            print(books, flush=True)

        return jsonify(books), response.status_code

    except (requests.RequestException, ValueError):
        return jsonify({
            "error": "Catalog Service is unavailable"
        }), 503


@app.route("/info/<int:item_number>", methods=["GET"])
def info(item_number):
    catalog_url = get_catalog_url()

    try:
        response = requests.get(
            f"{catalog_url}/info/{item_number}",
            timeout=5
        )

        book = response.json()

        print(
            f"\nBook information for ID {item_number}:",
            flush=True
        )

        if response.status_code == 200:
            print(
                f"Title: {book['title']}\n"
                f"Subject: {book['subject']}\n"
                f"Price: ${book['price']}\n"
                f"Quantity: {book['quantity']}",
                flush=True
            )
        else:
            print(book, flush=True)

        return jsonify(book), response.status_code

    except (requests.RequestException, ValueError):
        return jsonify({
            "error": "Catalog Service is unavailable"
        }), 503


@app.route("/purchase/<int:item_number>", methods=["POST"])
def purchase(item_number):
    order_url = get_order_url()

    try:
        response = requests.post(
            f"{order_url}/purchase/{item_number}",
            timeout=60
        )

        return jsonify(response.json()), response.status_code

    except (requests.RequestException, ValueError):
        return jsonify({
            "error": "Order Service response unavailable",
            "message": "Purchase outcome may be unknown"
        }), 503


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
