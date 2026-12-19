# Cache measurements

3 runs of 300 sequential requests per case and mode. Means in ms.
See [CSV](results.csv) for run and pooled medians and nearest-rank p95.

| Operation | No cache (ms) | With cache (ms) | Improvement % |
|---|---:|---:|---:|
| Info | 12.408 | 4.682 | 62.26 |
| Search | 15.140 | 5.377 | 64.49 |
| Purchase | 112.213 | 88.823 | 20.84 |
| Update | 30.653 | 31.473 | -2.67 |
| Mixed | 17.141 | 9.458 | 44.83 |
| Cold info | 15.126 | 14.349 | 5.14 |
| After update | 15.275 | 25.023 | -63.81 |
| Invalidate | 6.121 | 5.360 | 12.43 |

Mixed read hit rate was 89.26% with caching. Disabled reads bypass lookup. Every tenth mixed request updates price.

Info and search are warm. Cold info clears before each request. After update times only the next read. Invalidate measures one direct POST from the runner after an info read. Both write modes include two callbacks. Negative improvement means slower with caching.

![Mean latency](latency.png)

![Cache costs](cache-costs.png)

## Interpretation

The runner used Docker networking, temporary SQLite storage and CACHE_LOG=false.
The order of the modes alternated across runs. Purchases bypass the cache, so
the observed difference in purchase time cannot be attributed to cache hits.
The direct POST is a proxy for one callback, measured from a different client.

All 900 enabled post-update reads missed. The median was 11.16 ms and p95 was
31.71 ms. Slow outliers raised the third run's mean to 45.02 ms and the pooled
mean to 25.02 ms. No observations were discarded.
