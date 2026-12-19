
import os
import requests

from threading import RLock
from flask import Flask, jsonify, request
from database import init_db, get_connection

app = Flask(__name__)

CATALOG_URL = os.environ.get(
    "CATALOG_URL",
    "http://127.0.0.1:5001"
)

REPLICA_ID = os.environ.get("REPLICA_ID", "order1")
REPLICA_ROLE = os.environ.get("REPLICA_ROLE", "primary")
PEER_URL = os.environ.get("PEER_URL")

WRITE_LOCK = RLock()
REPLICATION_FAILED = False

init_db()


def forward_write_to_primary():
    if not PEER_URL:
        return jsonify({
            "error": "Primary replica is not configured"
        }), 503

    try:
        response = requests.request(
            method=request.method,
            url=f"{PEER_URL}{request.path}",
            json=request.get_json(silent=True),
            timeout=45
        )

        return jsonify(response.json()), response.status_code

    except (requests.RequestException, ValueError):
        return jsonify({
            "error": "Primary replica response unavailable",
            "message": "Purchase outcome may be unknown"
        }), 503


def sync_order_to_backup(order):
    if REPLICA_ROLE != "primary" or not PEER_URL:
        return False

    try:
        response = requests.put(
            f"{PEER_URL}/internal/replicate/order",
            json=dict(order),
            timeout=5
        )

        if response.status_code == 200:
            return True

        app.logger.error(
            "Order replication failed: HTTP %s",
            response.status_code
        )

    except requests.RequestException as error:
        app.logger.error(
            "Order backup unavailable: %s",
            error
        )

    return False


def restore_stock(book_id):
    try:
        response = requests.patch(
            f"{CATALOG_URL}/books/{book_id}/stock",
            json={"delta": 1},
            timeout=30
        )

        if response.status_code == 200:
            return True

        app.logger.error(
            "Stock restoration failed for book %s",
            book_id
        )

    except requests.RequestException as error:
        app.logger.error(
            "Stock restoration error: %s",
            error
        )

    return False


@app.route("/", methods=["GET"])
def home():
    return jsonify({
        "service": "Order Service",
        "replica": REPLICA_ID,
        "role": REPLICA_ROLE,
        "status": "running",
        "replication_failed": REPLICATION_FAILED
    })


@app.route("/purchase/<int:book_id>", methods=["POST"])
@app.route("/orders", methods=["POST"])
def purchase_book(book_id=None):
    global REPLICATION_FAILED

    if REPLICA_ROLE == "backup":
        return forward_write_to_primary()

    if book_id is None:
        data = request.get_json(silent=True)

        if not isinstance(data, dict):
            return jsonify({
                "error": "JSON data is required"
            }), 400

        book_id = data.get("book_id")

    if (
        isinstance(book_id, bool)
        or not isinstance(book_id, int)
        or book_id <= 0
    ):
        return jsonify({
            "error": "A valid book_id is required"
        }), 400

    with WRITE_LOCK:
        if REPLICATION_FAILED:
            return jsonify({
                "error": "Order replication recovery required"
            }), 503

        # Check that the order backup is available.
        try:
            if not PEER_URL:
                return jsonify({
                    "error": "Backup replica is not configured"
                }), 503

            peer_response = requests.get(
                f"{PEER_URL}/",
                timeout=5
            )

            if peer_response.status_code != 200:
                return jsonify({
                    "error": "Order backup is unavailable"
                }), 503

        except requests.RequestException:
            return jsonify({
                "error": "Order backup is unavailable"
            }), 503

        # Query catalog before purchasing.
        try:
            query_response = requests.get(
                f"{CATALOG_URL}/info/{book_id}",
                timeout=5
            )

            if query_response.status_code != 200:
                return (
                    jsonify(query_response.json()),
                    query_response.status_code
                )

            if query_response.json()["quantity"] <= 0:
                return jsonify({
                    "error": "Book is out of stock"
                }), 409

        except (requests.RequestException, ValueError):
            return jsonify({
                "error": "Catalog Service is unavailable"
            }), 503

        # Decrease catalog stock exactly once per execution.
        try:
            response = requests.post(
                f"{CATALOG_URL}/books/{book_id}/purchase",
                timeout=30
            )

            if response.status_code != 200:
                return (
                    jsonify(response.json()),
                    response.status_code
                )

            book = response.json()

        except (requests.RequestException, ValueError):
            REPLICATION_FAILED = True

            return jsonify({
                "error": "Catalog purchase response unavailable",
                "message": "Purchase outcome may be unknown"
            }), 503

        connection = None

        try:
            connection = get_connection()

            cursor = connection.execute("""
                INSERT INTO orders
                (book_id, book_title, price)
                VALUES (?, ?, ?)
            """, (
                book["id"],
                book["title"],
                book["price"]
            ))

            order_id = cursor.lastrowid

            order = connection.execute(
                "SELECT * FROM orders WHERE id = ?",
                (order_id,)
            ).fetchone()

            order = dict(order)

            if not sync_order_to_backup(order):
                connection.rollback()
                REPLICATION_FAILED = True

                restored = restore_stock(book_id)

                return jsonify({
                    "error": "Order replication failed",
                    "stock_restored": restored,
                    "message": "Replica recovery required"
                }), 503

            connection.commit()

        except Exception:
            if connection is not None:
                connection.rollback()

            REPLICATION_FAILED = True

            app.logger.exception(
                "Order database operation failed"
            )

            restored = restore_stock(book_id)

            return jsonify({
                "error": "Order could not be saved",
                "stock_restored": restored,
                "message": "Replica recovery required"
            }), 500

        finally:
            if connection is not None:
                connection.close()

        print(f"bought book {book['title']}")

        return jsonify({
            "message": f"bought book {book['title']}",
            "order_id": order_id,
            "book_id": book["id"],
            "book_title": book["title"],
            "price": book["price"],
            "remaining_quantity": book["quantity"]
        }), 201


@app.route("/orders", methods=["GET"])
def get_orders():
    with get_connection() as connection:
        orders = connection.execute(
            "SELECT * FROM orders ORDER BY id DESC"
        ).fetchall()

    return jsonify([
        dict(order) for order in orders
    ])


@app.route("/internal/replicate/order", methods=["PUT"])
def replicate_order():
    if REPLICA_ROLE != "backup":
        return jsonify({
            "error": "Replication is only accepted by backup"
        }), 403

    order = request.get_json(silent=True)

    required_fields = {
        "id",
        "book_id",
        "book_title",
        "price",
        "created_at"
    }

    if (
        not isinstance(order, dict)
        or not required_fields.issubset(order)
    ):
        return jsonify({
            "error": "Invalid order data"
        }), 400

    with WRITE_LOCK:
        with get_connection() as connection:
            connection.execute("""
                INSERT INTO orders
                (id, book_id, book_title, price, created_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    book_id = excluded.book_id,
                    book_title = excluded.book_title,
                    price = excluded.price,
                    created_at = excluded.created_at
            """, (
                order["id"],
                order["book_id"],
                order["book_title"],
                order["price"],
                order["created_at"]
            ))

    return jsonify({
        "message": "Order replicated successfully",
        "replica": REPLICA_ID
    }), 200

@app.route("/internal/recover", methods=["POST"])
def recover_replication():
    global REPLICATION_FAILED

    if REPLICA_ROLE != "primary":
        return jsonify({
            "error": "Recovery is only allowed on primary"
        }), 403

    with WRITE_LOCK:
        REPLICATION_FAILED = True

        try:
            with get_connection() as connection:
                orders = connection.execute(
                    "SELECT * FROM orders ORDER BY id"
                ).fetchall()

            for order in orders:
                if not sync_order_to_backup(order):
                    return jsonify({
                        "error": "Recovery failed"
                    }), 503

            response = requests.get(
                f"{PEER_URL}/orders",
                timeout=5
            )
            response.raise_for_status()

            primary_orders = [dict(o) for o in orders]
            backup_orders = sorted(
                response.json(),
                key=lambda o: o["id"]
            )

            if primary_orders != backup_orders:
                return jsonify({
                    "error": "Database mismatch",
                    "message": "Manual reconciliation required"
                }), 409

            return jsonify({
                "message": "Order databases synchronized",
                "orders_synchronized": len(orders),
                "replication_failed": True,
                "note": "Verify catalog stock before resuming purchases"
            }), 200

        except Exception:
            app.logger.exception("Order recovery failed")

            return jsonify({
                "error": "Recovery failed"
            }), 503

@app.route("/internal/resume", methods=["POST"])
def resume_purchases():
    global REPLICATION_FAILED

    if REPLICA_ROLE != "primary":
        return jsonify({
            "error": "Resume is only allowed on primary"
        }), 403

    data = request.get_json(silent=True)

    if (
        not isinstance(data, dict)
        or data.get("stock_verified") is not True
    ):
        return jsonify({
            "error": "Manual stock verification is required"
        }), 400

    with WRITE_LOCK:
        try:
            with get_connection() as connection:
                orders = connection.execute(
                    "SELECT * FROM orders ORDER BY id"
                ).fetchall()

            primary_orders = [dict(o) for o in orders]

            response = requests.get(
                f"{PEER_URL}/orders",
                timeout=5
            )
            response.raise_for_status()

            backup_orders = sorted(
                response.json(),
                key=lambda o: o["id"]
            )

            if primary_orders != backup_orders:
                return jsonify({
                    "error": "Order databases do not match"
                }), 409

            response = requests.get(
                f"{CATALOG_URL}/",
                timeout=5
            )
            response.raise_for_status()

            if response.json().get("replication_failed") is not False:
                return jsonify({
                    "error": "Catalog recovery required"
                }), 503

            REPLICATION_FAILED = False

            return jsonify({
                "message": "Purchases resumed successfully",
                "replication_failed": False
            }), 200

        except Exception:
            app.logger.exception("Resume failed")

            return jsonify({
                "error": "Unable to resume purchases"
            }), 503

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5002)
