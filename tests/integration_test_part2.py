import os

import json
import urllib.request
import urllib.error
from concurrent.futures import ThreadPoolExecutor

INTERNAL_CATALOGS = ["http://catalog:5001", "http://catalog2:5001"]
INTERNAL_ORDERS = ["http://order:5002", "http://order2:5002"]
FRONTEND = os.environ.get("FRONTEND", "http://frontend:5000")
CATALOG1 = os.environ.get("CATALOG1", INTERNAL_CATALOGS[0])
CATALOG2 = os.environ.get("CATALOG2", INTERNAL_CATALOGS[1])
ORDER1 = os.environ.get("ORDER1", INTERNAL_ORDERS[0])
ORDER2 = os.environ.get("ORDER2", INTERNAL_ORDERS[1])

passed = 0
failed = 0


def api(method, url, data=None):
    body = json.dumps(data).encode() if data is not None else None

    request = urllib.request.Request(
        url,
        data=body,
        method=method,
        headers={"Content-Type": "application/json"}
    )

    try:
        with urllib.request.urlopen(request, timeout=70) as response:
            return response.status, json.load(response)

    except urllib.error.HTTPError as error:
        return error.code, json.load(error)


def check(name, condition):
    global passed, failed

    if condition:
        passed += 1
        print(f"PASS: {name}")
    else:
        failed += 1
        print(f"FAIL: {name}")


def catalogs_match():
    s1, c1 = api("GET", CATALOG1 + "/books")
    s2, c2 = api("GET", CATALOG2 + "/books")

    return (
        s1 == 200
        and s2 == 200
        and sorted(c1, key=lambda x: x["id"])
        == sorted(c2, key=lambda x: x["id"])
    )


def orders_match():
    s1, o1 = api("GET", ORDER1 + "/orders")
    s2, o2 = api("GET", ORDER2 + "/orders")

    return s1 == 200 and s2 == 200 and o1 == o2


def stock_matches(book_id, expected):
    s1, b1 = api("GET", CATALOG1 + f"/info/{book_id}")
    s2, b2 = api("GET", CATALOG2 + f"/info/{book_id}")

    return (
        s1 == 200
        and s2 == 200
        and b1["quantity"] == expected
        and b2["quantity"] == expected
    )


print("\n=== BAZAR.COM PART 2 INTEGRATION TESTS ===\n")


# 1. All services are available
services = [FRONTEND, CATALOG1, CATALOG2, ORDER1, ORDER2]

check(
    "All five services are available",
    all(api("GET", url + "/")[0] == 200 for url in services)
)


# 2. Catalog contains seven books
status, books = api("GET", CATALOG1 + "/books")

check(
    "Catalog contains seven books",
    status == 200 and len(books) == 7
)


# 3. Verify new books
expected_books = {
    5: "How to finish Project 3 on time",
    6: "Why theory classes are so hard.",
    7: "Spring in the Pioneer Valley"
}

actual_books = {
    book["id"]: book["title"] for book in books
}

check(
    "Three new books exist",
    all(
        actual_books.get(book_id) == title
        for book_id, title in expected_books.items()
    )
)


# 4. Initial catalog synchronization
check("Initial catalogs match", catalogs_match())


# 5. Initial order synchronization
check("Initial orders match", orders_match())


# 6. Round Robin configuration
status, config = api("GET", FRONTEND + "/")

check(
    "Round Robin configuration",
    status == 200
    and config.get("load_balancing") == "Round Robin"
    and config.get("catalog_replicas") == INTERNAL_CATALOGS
    and config.get("order_replicas") == INTERNAL_ORDERS
)


# 7. Search
status, books = api(
    "GET",
    FRONTEND + "/search/Distributed%20Systems"
)

check(
    "Search books",
    status == 200 and len(books) == 3
)


# 8. Case-insensitive search
status, books = api(
    "GET",
    FRONTEND + "/search/distributed%20systems"
)

check(
    "Case-insensitive search",
    status == 200 and len(books) == 3
)


# 9. Book information
status, book = api("GET", FRONTEND + "/info/1")

check(
    "Book information",
    status == 200 and book["id"] == 1
)


# 10. Repeated frontend requests
results = [
    api("GET", FRONTEND + "/info/1")
    for _ in range(6)
]

check(
    "Repeated frontend reads return identical data",
    all(
        status == 200 and book == results[0][1]
        for status, book in results
    )
)


# 11. Invalid book
status, result = api("GET", FRONTEND + "/info/999")

check("Book not found", status == 404)


# 12. Invalid stock update
status, result = api(
    "PATCH",
    CATALOG1 + "/books/4/stock",
    {"delta": -1000}
)

check("Prevent negative stock", status == 409)


# 13. Invalid order on primary
status, result = api(
    "POST",
    ORDER1 + "/orders",
    {"book_id": -1}
)

check("Reject invalid order on primary", status == 400)


# 14. Invalid order on backup
status, result = api(
    "POST",
    ORDER2 + "/orders",
    {"book_id": -1}
)

check("Reject invalid order on backup", status == 400)


# Catalog replication tests
status, original = api("GET", CATALOG1 + "/info/6")
original_price = original["price"]

try:

    # 15. Primary update
    status, result = api(
        "PUT",
        CATALOG1 + "/update/6",
        {"price": original_price + 1}
    )

    _, backup = api("GET", CATALOG2 + "/info/6")

    check(
        "Primary catalog update replicated",
        status == 200
        and backup["price"] == original_price + 1
        and catalogs_match()
    )


    # 16. Backup update
    status, result = api(
        "PUT",
        CATALOG2 + "/update/6",
        {"price": original_price + 2}
    )

    _, primary = api("GET", CATALOG1 + "/info/6")

    check(
        "Backup catalog write forwarded and replicated",
        status == 200
        and primary["price"] == original_price + 2
        and catalogs_match()
    )

finally:

    # 17. Restore price
    status, result = api(
        "PUT",
        CATALOG1 + "/update/6",
        {"price": original_price}
    )

    _, primary = api("GET", CATALOG1 + "/info/6")

    check(
        "Restore original book price",
        status == 200
        and primary["price"] == original_price
        and catalogs_match()
    )


# Concurrent purchase tests
TEST_BOOK = 4

status, original = api(
    "GET",
    CATALOG1 + f"/info/{TEST_BOOK}"
)

original_quantity = original["quantity"]

try:

    # 18. Prepare test stock
    status, result = api(
        "PUT",
        CATALOG1 + f"/update/{TEST_BOOK}",
        {"quantity": 2}
    )

    prepared = (
        status == 200
        and stock_matches(TEST_BOOK, 2)
    )

    check("Prepare synchronized test stock", prepared)

    if not prepared:
        raise RuntimeError("Cannot prepare test stock")

    _, orders_before = api("GET", ORDER1 + "/orders")
    before_count = len(orders_before)


    def purchase(_):
        return api(
            "POST",
            FRONTEND + f"/purchase/{TEST_BOOK}"
        )


    with ThreadPoolExecutor(max_workers=5) as executor:
        results = list(executor.map(purchase, range(5)))

    successful = sum(
        1 for status, _ in results if status == 201
    )

    rejected = sum(
        1 for status, _ in results if status == 409
    )

    _, orders_after = api("GET", ORDER1 + "/orders")


    # 19. Successful concurrent purchases
    check(
        "Concurrent purchases: 2 successes",
        successful == 2
    )


    # 20. Rejected concurrent purchases
    check(
        "Concurrent purchases: 3 rejected",
        rejected == 3
    )


    # 21. Stock protection
    check(
        "Stock is zero on both catalog replicas",
        stock_matches(TEST_BOOK, 0)
    )


    # 22. Orders recorded
    check(
        "Successful orders recorded",
        len(orders_after) - before_count == 2
    )


    # 23. Unique order IDs
    order_ids = [
        result["order_id"]
        for status, result in results
        if status == 201
    ]

    check(
        "Successful orders have unique IDs",
        len(order_ids) == 2
        and len(set(order_ids)) == 2
    )


    # 24. Order replication
    check(
        "Orders replicated after concurrent purchases",
        orders_match()
    )


    # 25. Out-of-stock protection
    empty_results = [
        api("POST", FRONTEND + f"/purchase/{TEST_BOOK}")
        for _ in range(2)
    ]

    check(
        "Out-of-stock purchases rejected",
        all(status == 409 for status, _ in empty_results)
    )


    # 26. No invalid orders created
    _, final_orders = api("GET", ORDER1 + "/orders")

    check(
        "Rejected purchases do not create orders",
        len(final_orders) == len(orders_after)
        and orders_match()
    )

finally:

    # 27. Restore original stock
    status, result = api(
        "PUT",
        CATALOG1 + f"/update/{TEST_BOOK}",
        {"quantity": original_quantity}
    )

    check(
        "Restore original stock on both replicas",
        status == 200
        and stock_matches(TEST_BOOK, original_quantity)
    )


# 28. Final catalog synchronization
check("Final catalogs match", catalogs_match())


# 29. Final order synchronization
check("Final orders match", orders_match())


# 30. No negative stock
status, books = api("GET", CATALOG1 + "/books")

check(
    "No negative stock in catalog",
    status == 200
    and all(book["quantity"] >= 0 for book in books)
)


print("\n=== PART 2 TEST SUMMARY ===")
print("Passed:", passed)
print("Failed:", failed)
print("Total:", passed + failed)

if failed:
    raise SystemExit(1)
