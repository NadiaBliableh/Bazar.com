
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

The application consists of three independent
microservices:

### Frontend Service (Port 5000)

Receives client requests and forwards them to
the appropriate backend service.

### Catalog Service (Port 5001)

Manages book information, prices, categories,
and available stock.

### Order Service (Port 5002)

Processes purchases, communicates with the
Catalog Service, and records successful orders.

### Communication Flow

Search and information requests:

Client -> Frontend -> Catalog

Purchase requests:

Client -> Frontend -> Order -> Catalog

All services communicate using HTTP REST APIs
and exchange JSON responses.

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
git clone https://github.com/NadiaBliableh/Bazar.com.git
cd Bazar.com
```

### Step 2: Build and Start

Run the following command from the project root:

```bash
docker compose up --build -d
```

Docker Compose builds and starts all three
microservices in separate Linux containers.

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

### Frontend API

| Method | Endpoint | Description |
|---|---|---|
| GET | /search/{topic} | Search books |
| GET | /info/{id} | Retrieve book details |
| POST | /purchase/{id} | Purchase a book |

### Catalog API

| Method | Endpoint | Description |
|---|---|---|
| GET | /books | Retrieve all books |
| GET | /books/{id} | Retrieve a book |
| GET | /books/search?subject=... | Search by subject |
| PUT | /books/{id} | Update book information |
| POST | /books/{id}/purchase | Decrease stock |

### Order API

| Method | Endpoint | Description |
|---|---|---|
| POST | /orders | Create an order |
| GET | /orders | Retrieve order history |

## 7. API Testing Examples

### Search Books

Open in a browser:

http://localhost:5000/search/Distributed%20Systems

### Get Book Details

http://localhost:5000/info/2

### Purchase a Book

Run in PowerShell:

```powershell
Invoke-RestMethod -Uri "http://localhost:5000/purchase/2" -Method POST
```

### Check Order History

http://localhost:5002/orders

### Update Book Stock

Run in PowerShell:

```powershell
Invoke-RestMethod -Uri "http://localhost:5001/books/4" -Method PUT -ContentType "application/json" -Body '{"quantity":10}'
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
changes. Use CACHE_LOG=false to quiet the frontend hit, miss and routing logs.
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

- The bookstore contains seven predefined books.
- No graphical user interface is implemented.
- No authentication or payment system is included.
- Cross-service transactions are not fully atomic.
- A failure between stock decrement and order
  recording may lead to inconsistent data.
- Extensive load and failure-recovery testing
  has not been performed.
- If order recording fails after inventory is
  decremented, the Order Service attempts to
  restore stock through the Catalog Service.
  This is best-effort compensation, not a
  guaranteed distributed transaction.
- The compensation failure scenario has not
  been directly tested.

## 13. Future Improvements

Possible extensions include:

- Improved distributed transaction handling
- Authentication and authorization
- Inventory management endpoints
- Monitoring and centralized logging
- A graphical user interface

## 14. Documentation

Additional documentation and test results
are stored in the `docs/` directory.
