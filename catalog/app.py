
import os
import requests
from threading import Lock, RLock
from time import perf_counter

from flask import Flask, jsonify, request
from database import init_db, get_connection

app = Flask(__name__)

REPLICA_ID = os.environ.get("REPLICA_ID", "catalog1")
REPLICA_ROLE = os.environ.get("REPLICA_ROLE", "primary")
PEER_URL = os.environ.get("PEER_URL")

FRONTEND_URL = os.getenv("FRONTEND_URL", "http://frontend:5000").rstrip("/")
FAIL_POLICY = os.getenv("INVALIDATE_FAIL_POLICY", "proceed").lower()
if FAIL_POLICY not in ("proceed", "reject"):
    raise ValueError("INVALIDATE_FAIL_POLICY must be proceed or reject")

# SQLite has one writer. Serialize transactions with manual recovery only.
WRITE_LOCK = RLock()
book_locks = {}
registry_lock = Lock()
REPLICATION_FAILED = False

init_db()


def sync_book_to_backup(book):
    if REPLICA_ROLE != "primary" or not PEER_URL:
        return False

    try:
        response = requests.put(
            f"{PEER_URL}/internal/replicate/book",
            json=dict(book),
            timeout=5
        )

        if response.status_code == 200:
            return True

        app.logger.error(
            "Replication failed: HTTP %s",
            response.status_code
        )

    except requests.RequestException as error:
        app.logger.error(
            "Backup replica unavailable: %s",
            error
        )

    return False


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
            timeout=30
        )

        return jsonify(response.json()), response.status_code

    except (requests.RequestException, ValueError):
        return jsonify({
            "error": "Primary replica response unavailable",
            "message": "Write outcome may be unknown"
        }), 503


def book_lock(book_id):
    with registry_lock:
        return book_locks.setdefault(book_id, Lock())


def invalidate(book_id, phase):
    for attempt in range(4):
        start = perf_counter()
        status = "unreachable"
        try:
            response = requests.post(
                f"{FRONTEND_URL}/cache/invalidate/{book_id}", timeout=2
            )
            status = response.status_code
        except requests.RequestException as error:
            app.logger.warning("Invalidation attempt %d failed: %s", attempt + 1, error)
        ms = round((perf_counter() - start) * 1000)
        print(f"[Invalidate] sent book={book_id} phase={phase} status={status} ms={ms}",
              flush=True)
        if status == 200:
            return True

    app.logger.warning("Invalidation failed book=%s phase=%s policy=%s",
                       book_id, phase, FAIL_POLICY)
    return FAIL_POLICY == "proceed"


def execute_replicated_update(book_id, sql, values, conflict_message):
    # Forwarded requests take this lock here. The backup must stay free
    # to handle our synchronous replication callback while forwarding.
    with book_lock(book_id):
        if REPLICATION_FAILED:
            return jsonify(error="Replication recovery required"), 503
        if not invalidate(book_id, "pre"):
            return jsonify(error="Cache invalidation failed before write"), 503

        result, status = apply_update(book_id, sql, values, conflict_message)
        if status == 200:
            if not invalidate(book_id, "post"):
                return jsonify(error="Cache invalidation failed after commit",
                               message="Write committed; do not retry blindly"), 503
        elif status in (500, 503):
            # The backup may have applied the write before the primary rolled back.
            invalidate(book_id, "post")  # Best effort, keep the original error.

    return result, status


def apply_update(
    book_id,
    sql,
    values,
    conflict_message
):
    global REPLICATION_FAILED

    with WRITE_LOCK:
        if REPLICATION_FAILED:
            return jsonify({
                "error": "Replication recovery required"
            }), 503

        connection = get_connection()

        try:
            cursor = connection.execute(sql, values)

            if cursor.rowcount == 0:
                book = connection.execute(
                    "SELECT id FROM books WHERE id = ?",
                    (book_id,)
                ).fetchone()

                connection.rollback()

                if book is None:
                    return jsonify({
                        "error": "Book not found"
                    }), 404

                return jsonify({
                    "error": conflict_message
                }), 409

            book = connection.execute(
                "SELECT * FROM books WHERE id = ?",
                (book_id,)
            ).fetchone()

            book = dict(book)

            if not sync_book_to_backup(book):
                REPLICATION_FAILED = True
                connection.rollback()

                return jsonify({
                    "error": "Replication failed",
                    "message": "Primary update rolled back; replica recovery required"
                }), 503

            connection.commit()

            return jsonify(book), 200

        except Exception:
            connection.rollback()
            REPLICATION_FAILED = True

            app.logger.exception(
                "Replicated update failed"
            )

            return jsonify({
                "error": "Database update failed",
                "message": "Replica recovery required"
            }), 500

        finally:
            connection.close()


@app.route("/", methods=["GET"])
def home():
    return jsonify({
        "service": "Catalog Service",
        "replica": REPLICA_ID,
        "role": REPLICA_ROLE,
        "status": "running",
        "database": "initialized",
        "replication_failed": REPLICATION_FAILED
    })


@app.route("/books", methods=["GET"])
def get_books():
    with get_connection() as connection:
        books = connection.execute(
            "SELECT * FROM books"
        ).fetchall()

    return jsonify([dict(book) for book in books])


@app.route("/info/<int:book_id>", methods=["GET"])
@app.route("/books/<int:book_id>", methods=["GET"])
def get_book(book_id):
    with get_connection() as connection:
        book = connection.execute(
            "SELECT * FROM books WHERE id = ?",
            (book_id,)
        ).fetchone()

    if book is None:
        return jsonify({
            "error": "Book not found"
        }), 404

    return jsonify(dict(book))


@app.route("/search/<path:subject>", methods=["GET"])
@app.route("/books/search", methods=["GET"])
def search_books(subject=None):
    subject = subject or request.args.get("subject")

    if not subject:
        return jsonify({
            "error": "Subject is required"
        }), 400

    with get_connection() as connection:
        books = connection.execute(
            "SELECT * FROM books WHERE subject COLLATE NOCASE = ?",
            (subject,)
        ).fetchall()

    return jsonify([dict(book) for book in books])


@app.route("/update/<int:book_id>", methods=["PUT"])
@app.route("/books/<int:book_id>", methods=["PUT"])
def update_book(book_id):
    if REPLICA_ROLE == "backup":
        return forward_write_to_primary()

    data = request.get_json(silent=True)

    if not isinstance(data, dict) or not data:
        return jsonify({
            "error": "JSON data is required"
        }), 400

    updates = []

    if "price" in data:
        price = data["price"]

        if (
            isinstance(price, bool)
            or not isinstance(price, (int, float))
            or price < 0
        ):
            return jsonify({
                "error": "Price must be a non-negative number"
            }), 400

        updates.append(("price", price))

    if "quantity" in data:
        quantity = data["quantity"]

        if (
            isinstance(quantity, bool)
            or not isinstance(quantity, int)
            or quantity < 0
        ):
            return jsonify({
                "error": "Quantity must be a non-negative integer"
            }), 400

        updates.append(("quantity", quantity))

    if not updates:
        return jsonify({
            "error": "No valid fields to update"
        }), 400

    columns = ", ".join(
        f"{column} = ?"
        for column, value in updates
    )

    values = [
        value for column, value in updates
    ]

    values.append(book_id)

    return execute_replicated_update(
        book_id,
        f"UPDATE books SET {columns} WHERE id = ?",
        values,
        "Book could not be updated"
    )


@app.route("/books/<int:book_id>/purchase", methods=["POST"])
def purchase_book(book_id):
    if REPLICA_ROLE == "backup":
        return forward_write_to_primary()

    return execute_replicated_update(
        book_id,
        """
        UPDATE books
        SET quantity = quantity - 1
        WHERE id = ? AND quantity > 0
        """,
        (book_id,),
        "Book is out of stock"
    )


@app.route("/books/<int:book_id>/stock", methods=["PATCH"])
def adjust_stock(book_id):
    if REPLICA_ROLE == "backup":
        return forward_write_to_primary()

    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return jsonify({
            "error": "JSON data is required"
        }), 400

    delta = data.get("delta")

    if (
        isinstance(delta, bool)
        or not isinstance(delta, int)
        or delta == 0
    ):
        return jsonify({
            "error": "delta must be a non-zero integer"
        }), 400

    return execute_replicated_update(
        book_id,
        """
        UPDATE books
        SET quantity = quantity + ?
        WHERE id = ?
          AND quantity + ? >= 0
        """,
        (delta, book_id, delta),
        "Insufficient stock"
    )


@app.route("/internal/replicate/book", methods=["PUT"])
def replicate_book():
    if REPLICA_ROLE != "backup":
        return jsonify({
            "error": "Replication is only accepted by backup"
        }), 403

    book = request.get_json(silent=True)

    required_fields = {
        "id",
        "title",
        "subject",
        "price",
        "quantity"
    }

    if (
        not isinstance(book, dict)
        or not required_fields.issubset(book)
    ):
        return jsonify({
            "error": "Invalid book data"
        }), 400

    with book_lock(book["id"]):
        with get_connection() as connection:
            connection.execute("""
                INSERT INTO books
                (id, title, subject, price, quantity)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    title = excluded.title,
                    subject = excluded.subject,
                    price = excluded.price,
                    quantity = excluded.quantity
            """, (
                book["id"],
                book["title"],
                book["subject"],
                book["price"],
                book["quantity"]
            ))

    return jsonify({
        "message": "Book replicated successfully",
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

        with get_connection() as connection:
            books = connection.execute(
                "SELECT * FROM books"
            ).fetchall()

        for book in books:
            if not sync_book_to_backup(book):
                return jsonify({
                    "error": "Recovery failed",
                    "replication_failed": True
                }), 503

        for book in books:
            invalidate(book["id"], "recover")

        REPLICATION_FAILED = False

        return jsonify({
            "message": "Replication recovered successfully",
            "books_synchronized": len(books),
            "replication_failed": False
        }), 200

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5001)
