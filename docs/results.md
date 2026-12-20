# Cache measurements

3 runs of 300 sequential requests per case and mode. Means in ms.
See [CSV](results.csv) for run and pooled medians and nearest-rank p95.

| Operation | No cache (ms) | With cache (ms) | Improvement % |
|---|---:|---:|---:|
| Info | 6.300 | 2.090 | 66.82 |
| Search | 5.528 | 2.040 | 63.10 |
| Purchase | 29.536 | 28.822 | 2.42 |
| Update | 12.878 | 12.570 | 2.39 |
| Mixed | 5.682 | 3.554 | 37.45 |
| Cold info | 5.716 | 5.486 | 4.02 |
| After update | 5.668 | 5.912 | -4.30 |
| Invalidate | 2.288 | 2.034 | 11.06 |

Mixed read hit rate was 89.26% with caching. Disabled reads bypass lookup. Every tenth mixed request updates price.

Info and search are warm. Cold info clears before each request. After update times only the next read. Invalidate measures one direct POST from the runner after an info read. Both write modes include two callbacks. Negative improvement means slower with caching.

![Mean latency](latency.png)

![Cache costs](cache-costs.png)
