# Cache measurements

3 runs of 300 sequential requests per case and mode. Means in ms.
See [CSV](results.csv) for run and pooled medians and nearest-rank p95.

| Operation | No cache (ms) | With cache (ms) | Improvement % |
|---|---:|---:|---:|
| Info | 5.290 | 2.050 | 61.25 |
| Search | 5.952 | 2.138 | 64.08 |
| Purchase | 29.246 | 29.186 | 0.20 |
| Update | 11.674 | 12.218 | -4.66 |
| Mixed | 6.304 | 3.324 | 47.27 |
| Cold info | 5.279 | 5.004 | 5.21 |
| After update | 5.416 | 5.300 | 2.13 |
| Invalidate | 2.149 | 2.193 | -2.08 |

Mixed read hit rate was 89.26% with caching. Disabled reads bypass lookup. Every tenth mixed request updates price.

Info and search are warm. Cold info clears before each request. After update times only the next read. Invalidate measures one direct POST from the runner after an info read. Both write modes include two callbacks. Negative improvement means slower with caching.

![Mean latency](latency.png)

![Cache costs](cache-costs.png)
