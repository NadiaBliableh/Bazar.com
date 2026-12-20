
# Bazar.com - Distributed Online Bookstore

A multi-tier distributed bookstore developed for
the Distributed and Operating Systems (DOS) course.

## 1. Project Overview

Bazar.com is a small online bookstore containing
seven books in two categories:

- Distributed Systems
- Undergraduate School

The system allows clients to search for books,
retrieve book information, and purchase books.

It follows a microservices architecture using
HTTP REST APIs.

## 2. System Architecture

**Part 1 vs Part 2.** Part 1 introduced the frontend, catalog and order
services for searching, viewing and buying books. Part 2 expands the catalog
from four books to seven and adds replication, round-robin routing and caching.

| Container | Host port | Role |
|---|---:|---|
| `frontend` | 5000 | Client entry point and in-memory LRU cache |
| `catalog` | 5001 | Catalog primary for book data, prices and stock |
| `catalog2` | 5003 | Catalog backup serving reads and forwarding writes |
| `order` | 5002 | Order primary processing purchases and recording orders |
| `order2` | 5005 | Order backup serving history and forwarding purchases |

All five containers communicate through HTTP REST APIs using JSON.
Each backend primary synchronously replicates changes to its backup.

- **Search and info** follow the Part 1 client -> frontend -> catalog path
  on a miss or when caching is disabled. The frontend alternates between
  catalog replicas. A cache hit returns directly from the frontend.
- **Purchases** follow client -> frontend -> order -> catalog. A separate
  round-robin counter selects the order replica. The order primary asks
  the catalog primary to decrement stock before recording the order.
- **Server-push invalidation** removes the affected book and all searches
  before a write and again after replication and commit. Version checks
  prevent a late response from repopulating an invalidated entry.

Purchases and catalog updates send invalidation callbacks even when the cache is disabled.

## 3. Technologies

- Python 3.11
- Flask
- SQLite
- HTTP REST APIs
- Docker
- Docker Compose
- Git and GitHub

## 4. Project structure

Each service directory contains its Flask app, dependencies and Dockerfile.
Catalog and order each have a SQLite database module. Compose runs two
copies of each backend and one frontend. See [design notes](docs/design-notes.md)
for consistency guarantees, failure handling and recovery.

## 5. How to Run

### Prerequisites

Install:

- Git
- Docker Desktop with Docker Compose

Docker provides Python for the services and benchmark runner.

### Step 1: Clone the Repository

```bash
git clone --branch part-2 https://github.com/NadiaBliableh/Bazar.com.git
cd Bazar.com
```

### Step 2: Build and Start

Run the following command from the project root:

```bash
docker compose up --build -d
```

Docker Compose builds and starts the five containers listed in Section 2.

### Step 3: Verify Containers

```bash
docker compose ps
```

Wait for all five containers to be healthy.

### Step 4: Access Services

- Frontend: http://localhost:5000
- Catalog primary and backup at http://localhost:5001 and http://localhost:5003
- Order primary and backup at http://localhost:5002 and http://localhost:5005

## 6. REST API Endpoints

Replace `{id}` with an integer book ID and URL-encode topic or subject names.
Send JSON bodies with `Content-Type: application/json`. A dash means no body.
The `/internal/` routes are for replication and manual recovery.

### Frontend API (5000)

| Method | Path | JSON body | Purpose |
|---|---|---|---|
| GET | `/` | - | Show routing configuration, replicas and cache state |
| GET | `/search/{topic}` | - | Search by subject, ignoring case |
| GET | `/info/{id}` | - | Return book details, price and quantity |
| POST | `/purchase/{id}` | - | Buy one copy through the order service |
| GET | `/cache/stats` | - | Show cache configuration and counters |
| POST | `/cache/config` | `{"enabled":true}` or `{"enabled":false}` | Change mode and reset the cache if the mode changes |
| POST | `/cache/clear` | - | Clear entries and reset counters |
| POST | `/cache/invalidate/{id}` | - | Advance versions and return the removed keys and count |

### Catalog API (5001 primary, 5003 backup)

| Method | Path | JSON body | Purpose |
|---|---|---|---|
| GET | `/` | - | Show replica role, database status and replication failure flag |
| GET | `/books` | - | List all books |
| GET | `/info/{id}` or `/books/{id}` | - | Read one book |
| GET | `/search/{subject}` or `/books/search?subject={subject}` | - | Match a subject exactly, ignoring case |
| PUT | `/update/{id}` or `/books/{id}` | `{"price":12.5,"quantity":10}` | Set either or both fields. Price must be nonnegative and quantity a nonnegative integer |
| PATCH | `/books/{id}/stock` | `{"delta":-1}` | Add a nonzero integer. Returns 409 if stock would go negative |
| POST | `/books/{id}/purchase` | - | Decrement stock by one without creating an order. Returns 409 if sold out |
| PUT | `/internal/replicate/book` | `{"id":2,"title":"RPCs for Noobs","subject":"Distributed Systems","price":12,"quantity":10}` | Backup only. Insert or replace the book data without further callbacks |
| POST | `/internal/recover` | - | Primary only. Replay all books to the backup |

### Order API (5002 primary, 5005 backup)

| Method | Path | JSON body | Purpose |
|---|---|---|---|
| GET | `/` | - | Show replica role and replication failure flag |
| GET | `/orders` | - | List orders by descending ID |
| POST | `/orders` | `{"book_id":2}` | Purchase one copy using a positive integer book ID |
| POST | `/purchase/{id}` | - | Purchase one copy using the path ID |
| PUT | `/internal/replicate/order` | `{"id":1,"book_id":2,"book_title":"RPCs for Noobs","price":12,"created_at":"2026-01-01 12:00:00"}` | Backup only. Insert or update the supplied order |
| POST | `/internal/recover` | - | Primary only. Replay and compare orders. Purchases remain paused |
| POST | `/internal/resume` | `{"stock_verified":true}` | Primary only. After manual stock verification, check order replicas and catalog status before resuming |

## 7. API Testing Examples

Run these commands in order in one PowerShell session against an idle lab
stack. The example temporarily adds a copy of book 2, buys it and checks
the resulting stock. The purchase creates a permanent order.

### Search books and get book details

```powershell
Invoke-RestMethod -Uri "http://127.0.0.1:5000/search/Distributed%20Systems"
$book = Invoke-RestMethod -Uri "http://127.0.0.1:5000/info/2"
$book
```

### Update stock through the catalog backup

```powershell
$body = @{quantity = $book.quantity + 1} | ConvertTo-Json
Invoke-RestMethod -Uri "http://127.0.0.1:5003/books/2" -Method Put -ContentType "application/json" -Body $body
```

### Purchase a book and check order history

```powershell
$purchase = Invoke-RestMethod -Uri "http://127.0.0.1:5000/purchase/2" -Method Post
$purchase
$orders = Invoke-RestMethod -Uri "http://127.0.0.1:5002/orders"
$orders | Where-Object { $_.id -eq $purchase.order_id }
```

### Verify the original quantity and inspect cache statistics

The comparison should return `True`.

```powershell
$after = Invoke-RestMethod -Uri "http://127.0.0.1:5000/info/2"
$after.quantity -eq $book.quantity
Invoke-RestMethod -Uri "http://127.0.0.1:5000/cache/stats"
```

## 8. Data Persistence

The Catalog and Order services use separate
SQLite databases.

Docker named volumes preserve the databases
when containers are stopped or recreated.

To restart the application:

```bash
docker compose down
docker compose up -d
```

Do not use `docker compose down -v` unless
you intentionally want to delete stored data.

## 9. Concurrency

The application supports multiple HTTP requests.

Catalog stock is decreased using a conditional
SQLite UPDATE operation that prevents quantity
from becoming negative.

A concurrency test with five purchase requests
and an initial stock of two resulted in:

- 2 successful purchases
- 3 rejected purchases
- Final stock: 0

This test demonstrated correct stock handling
for the tested scenario.

## 10. Cache controls and Part 2 tests

Compose defaults to CACHE_ENABLED=true, CACHE_MAX_ENTRIES=100 and CACHE_LOG=true.
Set these in a root .env file and run `docker compose up --build -d` to apply
changes. Use CACHE_LOG=false to suppress frontend cache and round-robin logs.
The catalog uses FRONTEND_URL=http://frontend:5000 and INVALIDATE_FAIL_POLICY=proceed.
Choose reject for a 503 on failed invalidation. A post-commit 503 can mean the
write already took effect. Check the replicas before retrying.

Run from the project root with Docker Desktop and a recent Compose supporting
!override. The host tests use Python 3.11 and its standard library. Run without
other writers. Each successful pair of suites records eight real orders and
restores the original catalog stock and prices. Run the pair again after
switching modes. Runtime changes last until the frontend restarts.

### Windows CMD

```bat
set FRONTEND=http://127.0.0.1:5000
set CATALOG1=http://127.0.0.1:5001
set CATALOG2=http://127.0.0.1:5003
set ORDER1=http://127.0.0.1:5002
set ORDER2=http://127.0.0.1:5005
curl -H "Content-Type: application/json" -d "{\"enabled\":false}" %FRONTEND%/cache/config
python tests/integration_test_part2.py
python tests/consistency_test.py
curl -H "Content-Type: application/json" -d "{\"enabled\":true}" %FRONTEND%/cache/config
python tests/integration_test_part2.py
python tests/consistency_test.py
curl %FRONTEND%/cache/stats
curl -X POST %FRONTEND%/cache/clear
```

### Bash

```bash
export FRONTEND=http://127.0.0.1:5000
export CATALOG1=http://127.0.0.1:5001 CATALOG2=http://127.0.0.1:5003
export ORDER1=http://127.0.0.1:5002 ORDER2=http://127.0.0.1:5005
for mode in false true; do
  curl -H 'Content-Type: application/json' -d "{\"enabled\":$mode}" "$FRONTEND/cache/config"
  python3 tests/integration_test_part2.py
  python3 tests/consistency_test.py
done
curl "$FRONTEND/cache/stats"
curl -X POST "$FRONTEND/cache/clear"
```

POST /cache/invalidate/{id} removes one info entry and every search.
POST /cache/clear resets entries and counters. GET /cache/stats reports
capacity, logging, enabled state, entries, evictions and lookup statistics.
See the saved [off](docs/test-output-cache-off.txt), [on](docs/test-output-cache-on.txt)
and [consistency](docs/consistency-test-output.txt) runs.

### Experiments in Windows CMD or Bash

These same commands work in both shells. The separate project uses temporary
databases, publishes no ports and installs matplotlib only in its runner.
Finish with the down command even if the experiment fails.

```bash
docker compose -p bazarlabbench -f docker-compose.yml -f tests/benchmark.yml build runner
docker compose -p bazarlabbench -f docker-compose.yml -f tests/benchmark.yml up --build -d --wait
docker compose -p bazarlabbench -f docker-compose.yml -f tests/benchmark.yml run --rm runner
docker compose -p bazarlabbench -f docker-compose.yml -f tests/benchmark.yml down
```

The runner executes tests/experiments.py with 300 requests per case and
three repetitions. Replace `run --rm runner` with `run --rm -e N=30 -e REPS=1 runner`
for a quick run. Each run replaces the [report](docs/results.md), CSV and charts.
Running directly against persistent services leaves purchase history behind.

## 11. Stopping the Application

Stop and remove containers:

```bash
docker compose down
```

Persistent Docker volumes are retained.

## 12. Known Limitations

- One frontend holds the only cache. A restart loses cached entries and
  runtime settings. A frontend outage blocks the client entry point.
- Strong consistency is not guaranteed during failures or network partitions.
  Under `proceed`, a disconnected frontend may serve stale entries indefinitely.
  Reads overlapping replication can also see different snapshots.
- Recovery is manual. Pause traffic, reconcile replicas and stock, clear the
  cache and verify the system before resuming purchases. See the
  [recovery procedure](docs/design-notes.md#recovery-and-next-steps).
- Stock changes and order recording are separate transactions. If recording
  fails, the order service attempts to restore stock. Compensation can fail,
  and that failure scenario has not been directly tested.
- The benchmark uses one client sending sequential requests. It measures
  latency on temporary databases. Concurrent throughput, sustained load and
  failure recovery require separate tests.
- The lab has seven predefined books and no GUI, authentication or payments.

## 13. Future Improvements

- Replicate the frontend and track invalidation acknowledgements from each cache.
- Persist versions and replay missed invalidations after recovery.
- Add a read barrier during replication, idempotent purchase IDs and
  coordinated recovery for inventory and orders.
- Test concurrent clients, partitions and compensation failures. Add
  centralized logs and monitoring for replication health.
- Authenticate administrative routes and add access controls, inventory
  management tools and a graphical storefront.

## 14. Documentation

Additional documentation and test results
are stored in the `docs/` directory.
