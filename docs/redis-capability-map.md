# Valkey / Redis Capability Map

The T9 indexer targets **Valkey** (BSD-3, wire-compatible with Redis OSS through 7.2) as the hot coordination layer. Use `valkey/valkey:8` for core data structures, Streams, and Lua, or `valkey/valkey-bundle` when JSON, Search, Bloom, or similar module coverage is required. Redis 7.4+ commands, Redis Graph, RedisGears, and Redis Functions are not assumed.


The T9 indexer uses Valkey as a bounded hot coordination/search layer, never as a full file archive. The complete private catalog is local SQLite/FTS on T9.

| Capability | Use | Privacy / capacity rule |
| --- | --- | --- |
| RedisJSON | Aggregate run and safe hot-document metadata | No paths, filenames, hashes, or contents in pilot payloads. |
| RediSearch | Search JSON hot records | Prefix-bounded index; no full-drive ingestion. |
| Streams / consumer groups | Idempotent scan, route-review, and migration events | `XACK` only after local verification; use `XAUTOCLAIM` for abandoned work. |
| Lua / Redis Functions | Atomic job-state transitions | Pilot proves Lua; Functions wait for approved worker contract. |
| TimeSeries | Disk free, files scanned, throughput, latency, pause events | Retention and downsampling keep memory bounded. |
| Bloom / Cuckoo | Seen-hash and duplicate-candidate checks | Hashes only after a later copy/verify phase. |
| Count-Min Sketch / TopK | Route and query popularity | Approximate telemetry only. |
| t-digest | Scan/query latency percentiles | Aggregate metrics only. |
| Vector Set | Semantic lookup for explicitly safe document summaries | Deferred: never embed filenames or contents by default. |
| LangCache | Cache deterministic classification and repeat route decisions | Key only on redacted classification inputs; cache misses may use `gpt-5.6-terra` medium. |
| Hashes, sorted sets, expirations | Worker leases, retry state, priority queues, TTL-bound run artifacts | Bounded keys and memory budget; no unbounded `noeviction` growth. |

The live pilot proved JSON, RediSearch, Streams, TimeSeries, Bloom, Cuckoo, TopK, Count-Min Sketch, t-digest, and atomic Lua with aggregate-only data. Vector Set and Redis Functions require their later explicit safety contract, not a blind enablement.
