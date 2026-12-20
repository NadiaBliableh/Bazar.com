# Bazar.com Lab 2 design notes

## Request paths and ownership

One Flask frontend listens on port 5000. Two independent round-robin counters
choose a catalog for each uncached read and an order service for each purchase.
Each counter has its own lock. A cache hit does not advance either counter.
All calls between services use HTTP and JSON.

| Service | Compose address | Host port | Responsibility |
|---|---|---:|---|
| Frontend | frontend:5000 | 5000 | Routing and in-memory cache |
| Catalog primary | catalog:5001 | 5001 | Authoritative book updates |
| Catalog backup | catalog2:5001 | 5003 | Reads, forwarding, replicated rows |
| Order primary | order:5002 | 5002 | Purchase processing and order IDs |
| Order backup | order2:5002 | 5005 | Forwarding and replicated orders |

Each backend has a separate SQLite file and a separate persistent volume.
A replica sees another replica's changes through explicit REST calls.
Compose health checks verify that the HTTP services respond. A healthy
response alone does not prove that the databases match. The primary also
exposes its replication_failed flag.

The catalog starts independently of the frontend. The order services wait
for the catalogs, then the frontend waits for all four backends. The callback
URL is a runtime dependency for writes. There is no startup callback, which
avoids a circular health dependency.

## One purchase from start to finish

1. The frontend forwards POST /purchase/1. An order backup forwards the request
   to the primary. The primary serializes purchase processing, checks its peer,
   and reads the current book directly from the catalog.
2. The order primary calls POST /books/1/purchase. The catalog owns the stock
   check and mutation. A conditional SQL update decrements only positive stock.
   A second buyer cannot rely on an earlier availability check to oversell.
3. The catalog follows the protocol below. After success, the order primary
   inserts an order using the returned title and price. It sends the complete
   record, including its ID and timestamp, to the backup before local commit.
4. A successful response includes the order ID and remaining quantity. If
   order persistence fails after stock changed, the order service attempts
   compensation through PATCH /books/1/stock. Compensation is itself a new
   catalog write, with the same invalidations.

There is no atomic transaction across these services. A crash or a lost
response can leave a decrement without a matching order. Check both the
order log and inventory before repeating an uncertain purchase.

## Catalog write protocol

PUT /update/{id}, PUT /books/{id}, stock adjustments and purchase decrements
converge on one function after request validation. The primary does the work
even if the client selected the backup.

1. Acquire the lock for the book. Check the replication failure flag.
2. Send POST /cache/invalidate/{id} and wait for HTTP 200. The frontend
   removes info for that ID and all topic searches. Each search contains
   price and quantity. Removing all searches also covers case variants.
3. Execute the SQL update inside a transaction. A missing row returns 404.
   A failed stock condition returns 409. Neither commits a write. Dropping a
   valid cache entry on these paths costs one future miss.
4. Read the updated row inside that transaction. Synchronously PUT it to
   /internal/replicate/book. The backup locks the book, upserts the supplied
   row and commits before acknowledging. It never sends another callback or
   forwards this internal request. The primary commits after acknowledgement.
5. Send a second invalidation and wait for the response before releasing the
   per-book lock. Then return the result.

The lock registry has a short mutex for creating or finding a lock. The
primary serializes SQLite write transactions and recovery with a separate
lock. SQLite permits only one writer at a time. Both invalidation calls run
outside that database lock, so a slow callback for book 1 does not by itself
block a transaction for book 2. A backup forwarding a client write waits
without holding its local book lock. Otherwise it would block the incoming
replication request that the primary needs to finish the same write.

## Why two callbacks and a version check are necessary

Consider a book with quantity 10. The first callback removes a cached 10.
A reader now misses and reaches a replica before the decrement. If its
response arrives quickly, it can cache 10 again. The second callback removes
that value after both replicas hold 9. A subsequent read fetches 9.

Now suppose that same reader's response arrives *after* the second callback.
Deleting a key twice cannot remove a value that has yet to arrive. The
frontend therefore records the following state under cache_lock.

- Each info miss captures the book's version. A search miss captures one
  global search version. Every invalidation advances both affected versions,
  even when it finds no keys.
- The reader releases the mutex before making the catalog request. On a
  successful response it reacquires the mutex and compares the captured
  version with the current one. Comparison and insertion happen together.
  A mismatch logs SKIP-STORE and leaves the cache untouched.
- A clear or a change of enabled state advances a generation shared by all
  keys. This prevents a response from an earlier cache lifetime from
  repopulating an empty cache. Requests started while disabled never store.

An overlapping read can still return its earlier snapshot to its caller.
During replication the backup may expose a new row before primary commit.
The healthy-operation guarantee is freshness for reads begun after a
successful write returns, assuming no intervening writes. The protocol
does not guarantee a single global order for every overlapping read.
The concurrency test bounds each read by purchases already acknowledged
when it began and checks final stock against both replicas.

## Capacity, timing and failures

The OrderedDict stores info and search responses together. A hit moves a
key to the newest position. A store beyond capacity evicts the oldest key.
Evictions count capacity removals only. The default limit is 100 entries.
The limit applies to cached responses. Lock and version metadata can grow
with distinct IDs. This is a small, fixed-catalog lab.

Each write pays for synchronous replication and two callback round trips,
even with caching disabled. This keeps the write protocol stable across
runtime changes. The benchmark times each client operation with perf_counter.
It excludes setup and warm-up from the measured interval. The direct
invalidation timing estimates one call. The off/on write comparison cannot
isolate the cost of removing both callbacks.

Each phase tries once plus up to three retries with a two-second request
timeout. Repeated removals are safe. The catalog logs phase, status and
elapsed time for each attempt.

- **proceed** logs a warning after failed attempts and allows progress.
  Restarting the frontend drops its cache. A partitioned frontend can
  remain reachable by readers and serve stale entries indefinitely.
- **reject** returns 503 if the pre callback fails, before mutation. A
  failed post callback returns 503 **after commit**. The committed write
  remains on both replicas. For purchases this can prevent order creation
  after a decrement. Reconcile manually before retrying.
- A replication failure rolls back the primary transaction and blocks
  further primary writes pending recovery. A lost acknowledgement can
  leave the backup ahead. Failure flags live in process memory. Restarting
  a process does not reconcile data.

## Recovery and next steps

Pause client traffic during repair. Inspect both /books and /orders lists,
the primary flags and the relevant service logs. Determine the intended
stock and reconcile ambiguous orders. POST /internal/recover on the catalog
primary replays primary rows to the backup. It does not purge extra rows.
Verify both lists and clear the frontend cache before reopening reads.
For order recovery, POST /internal/recover on the order primary and compare
the logs. After verifying stock, POST /internal/resume with
`{"stock_verified": true}` on the order primary. Recheck both flags and
replica contents. These administrative endpoints assume a trusted lab network.

The single frontend is a failure point. Multiple frontend workers would
each need invalidations and acknowledgement tracking. Future work could
add durable update versions, a replayable invalidation log, authenticated
administrative routes and idempotent purchase IDs. A coordinated commit
or read barrier would be needed for stricter visibility during replication.
