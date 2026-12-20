import os
from time import perf_counter
from threading import Event, Lock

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


INFO = FRONTEND + "/info/1"
SEARCH = FRONTEND + "/search/Distributed%20Systems"
STATS = FRONTEND + "/cache/stats"


def call(method, url, data=None):
    status, result = api(method, url, data)
    if status not in (200, 201):
        raise RuntimeError((url, status, result))
    return result


def search_book():
    return next(b for b in call("GET", SEARCH) if b["id"] == 1)


def concurrent_buys():
    count = 5
    call("PUT", CATALOG1 + "/update/1", {"quantity": count})
    completed = 0
    lock = Lock()
    done = Event()
    ready = Event()

    def buy(_):
        nonlocal completed
        result = call("POST", FRONTEND + "/purchase/1")
        with lock:
            completed += 1
        return result["remaining_quantity"]

    def read():
        samples = []
        while not done.is_set():
            # A concurrent buy may already be visible before its reply.
            with lock:
                upper = count - completed
            quantity = call("GET", INFO)["quantity"]
            samples.append(0 <= quantity <= upper)
            ready.set()
        return bool(samples) and all(samples) and call("GET", INFO)["quantity"] == 0

    with ThreadPoolExecutor(max_workers=count + 2) as pool:
        readers = [pool.submit(read) for _ in range(2)]
        try:
            ready.wait(5)
            remaining = list(pool.map(buy, range(count)))
        finally:
            done.set()
        check("Each buy decrements once", sorted(remaining) == list(range(count)))
        check("Concurrent reads respect completed buys", all(r.result() for r in readers))
    check("Final frontend and both catalogs agree",
          call("GET", INFO)["quantity"] == 0 and stock_matches(1, 0))


enabled = call("GET", STATS)["enabled"]
print("Consistency tests, cache enabled =", enabled)
original = call("GET", CATALOG1 + "/info/1")
try:
    call("PUT", CATALOG1 + "/update/1", {"quantity": 10})
    call("POST", FRONTEND + "/cache/clear")
    first = call("GET", INFO)
    cold = call("GET", STATS)
    second = call("GET", INFO)
    warm = call("GET", STATS)
    if enabled:
        check("Miss then hit", first == second and cold["misses"] == 1
              and cold["hits"] == 0 and warm["hits"] == warm["misses"] == 1)
    else:
        check("Cache bypass", first == second and warm["total_lookups"] == warm["entries"] == 0)

    call("POST", FRONTEND + "/purchase/1")
    start = perf_counter()
    quantity = call("GET", INFO)["quantity"]
    print(f"First read after purchase: {(perf_counter()-start)*1000:.3f} ms")
    check("Immediate purchase visibility", quantity == 9)
    check("First read misses when enabled",
          call("GET", STATS)["misses"] == warm["misses"] + int(enabled))

    search_book()
    for offset, url in enumerate([CATALOG1, CATALOG2], 1):
        price = original["price"] + offset
        call("PUT", url + "/update/1", {"price": price})
        check(f"Catalog {offset} price visible in info and search",
              call("GET", INFO)["price"] == search_book()["price"] == price)

    call("PATCH", CATALOG1 + "/books/1/stock", {"delta": 1})
    check("Search reflects stock change", search_book()["quantity"] == 10)
    concurrent_buys()
finally:
    call("PUT", CATALOG1 + "/update/1", {"price": original["price"],
                                        "quantity": original["quantity"]})
    check("Original book restored", call("GET", INFO) == original)

check("Catalog replicas agree", catalogs_match())
check("Order replicas agree", orders_match())
print("Passed:", passed, "Failed:", failed, "Total:", passed + failed)
if failed:
    raise SystemExit(1)
