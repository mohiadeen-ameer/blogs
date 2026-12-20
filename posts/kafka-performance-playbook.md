This playbook started as my notes from five sources: a Confluent white paper written for **Kafka 2.5**, a 2020 deep dive on tail latency, two conference talks, and a production tuning case study. They're still good on the *why*, but several of their defaults are wrong on **Kafka 4.x**, and none of them cover Strimzi's `v1` API. So I put everything in one place and checked it against **Kafka 4.4.0 and Strimzi 1.4.0**.

If I had to sum it up in one sentence: **pick a goal per topic, keep durability on, batch and compress at the producer, scale consumers with concurrency, and prove it with a benchmark in your own cluster, including what happens when a broker dies.**

<div class="stat-strip">
  <div><b>4.4.0</b><span>Kafka version checked</span></div>
  <div><b>1.4.0</b><span>Strimzi version checked</span></div>
  <div><b>10</b><span>rules that hold almost everywhere</span></div>
  <div><b>13</b><span>benchmark scenarios to run</span></div>
</div>

```mermaid
flowchart TB
  subgraph R1["1 · Decide"]
    direction LR
    G[Goal per topic] --> D[Durability baseline] --> P[Partition count]
  end
  subgraph R2["2 · Tune"]
    direction LR
    PR[Producer batching] --> CO[Consumer concurrency] --> BR[Broker settings]
  end
  subgraph R3["3 · Run and prove"]
    direction LR
    ST[Strimzi cluster] --> MO[Monitor] --> BE[Benchmark]
  end
  R1 --> R2 --> R3
  classDef build fill:#4f46e5,stroke:#a5b4fc,color:#fff
  classDef ship fill:#0f766e,stroke:#5eead4,color:#fff
  classDef sec fill:#b45309,stroke:#fcd34d,color:#fff
  classDef store fill:#334155,stroke:#94a3b8,color:#fff
  classDef good fill:#15803d,stroke:#86efac,color:#fff
  classDef bad fill:#b91c1c,stroke:#fca5a5,color:#fff
  class G,D,P store
  class PR,CO,BR build
  class ST,MO,BE good
```

> [!NOTE]
> This is a reference, not a story. Section 1 is the one-page cheat sheet, sections 3–9 explain why, section 10 is the Strimzi layer, section 11 is a benchmarking guide (a scenario plan, the tools, and scripts for throughput, latency and broker failure), and section 13 is a risk register you can paste into a design review. Anything that came from an older source has been checked against Kafka 4.x and flagged where it changed.

## 1. TL;DR cheat sheet

**Ten rules that hold in almost every project:**

1. **Pick the goal first.** Throughput, latency, durability, availability — you can't max all four. Decide per topic, not per cluster.
2. **Durability is non-negotiable where money or state is involved.** `acks=all` + `enable.idempotence=true` + RF=3 + `min.insync.replicas=2`. Tune performance *inside* that envelope, never the other way round.
3. **Batching is the #1 producer lever.** `linger.ms` 5–20 and `batch.size` 64–256 KB, then measure. Bigger batches help throughput *and* usually tail latency, because they cut request rate.
4. **Always compress at the producer.** `lz4` or `zstd` as the default candidates; benchmark all four codecs on *real* payloads. Keep broker/topic `compression.type=producer` so the broker never recompresses.
5. **Partitions are a design-time decision.** Size them from measured per-partition throughput (section 7.1); adding later reshuffles keys and breaks per-key ordering.
6. **Consumers scale by partitions *or* by in-process concurrency.** If per-record work is slow (I/O, DB calls), in-process parallelism beats adding partitions. In Kafka 4.2+, consider **share groups (queues)** when you don't need strict ordering.
7. **Commit offsets after processing, not before.** `enable.auto.commit=false` for anything that matters; make consumers idempotent regardless.
8. **Use the new consumer group protocol** (`group.protocol=consumer`, KIP-848) — GA since 4.0, and 4.3 starts warning on `classic`.
9. **Benchmark with your real message shape**, in the environment where clients actually run, and keep the numbers as a baseline you can re-run any day.
10. **Watch four things above all:** `UnderReplicatedPartitions`, request queue time, consumer lag, and producer `record-queue-time`/`request-latency` p99.

**Starting-point producer config (Java client 4.x, "durable + fast" profile):**

```properties
# Durability (these are already the defaults since Kafka 3.0 — set them explicitly anyway)
acks=all
enable.idempotence=true
max.in.flight.requests.per.connection=5
delivery.timeout.ms=120000

# Throughput (tune these with the benchmark kit)
linger.ms=10
batch.size=131072
compression.type=lz4
buffer.memory=67108864
```

**Starting-point consumer config:**

```properties
group.protocol=consumer
enable.auto.commit=false
fetch.min.bytes=1          # raise to ~100000 for throughput-bound consumers
fetch.max.wait.ms=500
max.poll.records=500       # lower if per-record processing is slow
isolation.level=read_committed   # only if producers use transactions
```


## 2. What changed since the source material

The source material (Confluent white paper written for Kafka 2.5, a 2020 latency post, a 2023 producer/consumer tuning walkthrough, and two conference talks) is still conceptually correct, but several **defaults and mechanisms have changed**. Treat the table below as the authoritative correction layer.

| Topic | What older sources say | Kafka 4.x reality | Action |
|---|---|---|---|
| **ZooKeeper** | Talk Q&A: "ZooKeeper removal coming soon" | Removed in Kafka 4.0. KRaft only. Strimzi dropped ZooKeeper after 0.45. | Run KRaft with dedicated controller nodes in production. |
| **`acks` default** | White paper: default `1` | Default `all` since Kafka 3.0 | If you see `acks=1` in a config, it was set deliberately — question why. |
| **`enable.idempotence` default** | White paper: default `false` | Default `true` since 3.0 (Java client) | Leave on. Note: librdkafka-based clients (Go/Python/.NET/C) still default to `false` — set it explicitly there. |
| **`linger.ms` default** | 0 ms | **5 ms** since 4.0 (KIP-1030) — larger batches usually give similar or lower latency | Latency-critical producers that relied on 0 should re-benchmark. |
| **`num.recovery.threads.per.data.dir`** | Default 1 | Default 2 since 4.0 (KIP-1030) | Still raise to number of disks for JBOD/RAID. |
| **`log.message.format.version`** | "Keep it up to date to avoid down-conversion" | Old message formats (v0/v1) removed in 4.0; setting gone | Nothing to do on 4.x. Very old clients (<0.11) can't connect at all. |
| **Consumer rebalance protocol** | Classic eager/cooperative, `session.timeout.ms` 10 s | KIP-848 `group.protocol=consumer` GA since 4.0; heartbeats and assignment are broker-driven; 4.3 logs a warning for `classic` (KIP-1274) | Migrate consumers. With the new protocol, session/heartbeat timeouts are broker-side group configs, not client configs. |
| **`session.timeout.ms` default** | 10 000 ms | 45 000 ms since 3.0 (classic protocol only) | Only relevant if still on `classic`. |
| **Parallel scaling beyond partitions** | Confluent `parallel-consumer` library | Upstream `confluentinc/parallel-consumer` is marked **no longer maintained** (pinned to old clients; community fork exists). Kafka **share groups** (KIP-932) are production-ready since **4.2** | New designs: prefer share groups or your own bounded worker pool. Don't take a new dependency on the upstream library. |
| **Streams EOS** | `processing.guarantee=exactly_once` | `exactly_once` / `exactly_once_beta` removed in 4.0 | Use `exactly_once_v2`. |
| **Streams rebalancing** | Client-side assignment | KIP-1071 Streams rebalance protocol production-ready (core features) in 4.2 | Evaluate for large Streams apps. |
| **Compression levels** | Codec only | Per-codec level configs since 3.8 (`compression.gzip.level`, `compression.lz4.level`, `compression.zstd.level`) | Add level to your codec sweep. |
| **Java versions** | Java 8/11 | Kafka 4.0: brokers need Java 17+, clients Java 11+. 4.2 adds Java 25 support | Run brokers on 17/21/25. |
| **Unclean election & ELR** | Only `unclean.leader.election.enable` | KIP-966 Eligible Leader Replicas (4.0+) improves safe leader choice in KRaft | Keep unclean election off; read the ELR notes for your version. |
| **Perf tools** | `kafka-producer-perf-test.sh --producer-props … --producer.config …`, `kafka-consumer-perf-test.sh --messages …` | 4.2 standardised options (KIP-1147): `--producer-props` → `--command-property`, `--producer.config`/`--consumer.config` → `--command-config`, consumer `--messages` → `--num-records`; producer perf test gains `--bootstrap-server` and `--reporting-interval`. Old names still work but are removed in 5.0. `kafka-e2e-latency.sh` also available | Use the new names (the kit in section 11 does). Run each tool with `--help` on your version before scripting. |
| **Tiered storage** | Not covered | Production feature; 4.3 adds follower fetch from tiered offset (KIP-1023) | Consider for long-retention topics — decouples retention from broker disk. |
| **Broker cordoning** | Not covered | 4.3: `cordoned.log.dirs` (KIP-1066); Strimzi 1.2 uses it during auto-rebalance on scale-down | Use for safe decommissioning. |
| **Poison messages in share groups** | Not covered | 4.4 adds a dead-letter queue for share groups (KIP-1191), configured dynamically; records become eligible once the `share.version` feature is upgraded to 2 | Use it instead of hand-rolled DLQ topics for queue-style consumers. |
| **Perf-test keys** | Keyless records only | 4.4 adds `--key-distribution` (`range` or `random`), `--record-key-range` and `--random-seed` to `kafka-producer-perf-test.sh` (KIP-1299) | Use keyed runs when your real traffic is keyed — partition skew changes the results. |
| **Storage formatting** | Not covered | 4.4 (KIP-1170): a broker must be the same version as, or newer than, the `kafka-storage` tool that formatted its directory | Format with the broker's own version; don't format with a newer CLI. |
| **Strimzi API** | `v1beta2` in most blog examples | Strimzi 1.0+ supports **only `kafka.strimzi.io/v1`** | Convert CRs before upgrading to 1.x. |
| **Strimzi consumer-lag metrics** | `spec.kafkaExporter` | Deprecated in Strimzi 1.4.0; replaced by `spec.extraMetrics` (same metric names). Its regexes must match the **whole** topic/group name | Migrate; change `topicRegex: orders` to `orders.*` if you relied on partial matches. |

**Current versions at time of writing (December 2026):** Kafka 4.4.0 (22 October 2026) and 4.3.2 (23 October 2026, includes a data-safety fix for tiered storage) are the latest releases. Strimzi 1.4.0 (14 December 2026) supports Kafka 4.3.0, 4.3.1, 4.3.2 and 4.4.0 (default, metadata version `4.4-IV2`). Re-check both before copying version numbers.

> [!TIP]
> Every row above is a place where an older blog post, white paper or talk will steer you wrong on Kafka 4.x. If you only read one section of this post before touching a config, read this one.


## 3. Start with service goals, not configs

### 3.1 The four goals

| Goal | Definition | Typical use cases | Main cost |
|---|---|---|---|
| **Throughput** | Bytes/records moved per second producer→broker→consumer | Log shipping to S3/Elastic, CDC, clickstream, CSV/batch ingestion | Added latency (batching), memory |
| **Latency** | Time from `send()` to `poll()` returning the record | Chat, next-best-offer at point of sale, fraud checks, IoT alerts | Lower efficiency, more requests, needs headroom |
| **Durability** | Committed records are never lost | Payments, event-sourced microservices, sinks to systems of record | Replication latency, lower single-producer throughput |
| **Availability** | Minimal downtime on failure | Shared platform clusters with 100+ applications | Weaker durability knobs, recovery-time trade-offs |

### 3.2 How to decide

- Force the conversation about **business requirements**: what must never fail, and what latency is *actually* needed. A client asking for "2 ms per message" usually means "fast enough for a human"; ask what happens at 20 ms, 100 ms, 1 s.
- Kafka is a **general-purpose streaming platform, not a microsecond HFT bus**. A well-run cluster gives low double-digit millisecond producer latency (≈20–30 ms p50 with durability on; teens if pushed); **sub-10 ms with `acks=all` is an unreasonable default target**. Payment chains typically tolerate end-to-end budgets in the 1–3 s range across many services.
- **Non-performance objectives come first**: durability, ordering, availability. Performance tuning happens inside those constraints.
- **Apply goals per topic.** Broker-level config sets defaults; topic-level overrides let a payments topic and a metrics topic coexist on one cluster.

### 3.3 The three-step loop

```mermaid
flowchart TB
  subgraph R1["Decide"]
    direction LR
    A[Goal per topic] --> A2[Durability first]
  end
  subgraph R2["Configure"]
    direction LR
    B[Cluster] --> B2[Clients]
  end
  subgraph R3["Measure"]
    direction LR
    C[Benchmark] --> C2[Monitor] --> C3[Keep a baseline]
  end
  R1 --> R2 --> R3
  R3 -. data, load or versions change .-> RE([Run the loop again])
  classDef build fill:#4f46e5,stroke:#a5b4fc,color:#fff
  classDef ship fill:#0f766e,stroke:#5eead4,color:#fff
  classDef sec fill:#b45309,stroke:#fcd34d,color:#fff
  classDef store fill:#334155,stroke:#94a3b8,color:#fff
  classDef good fill:#15803d,stroke:#86efac,color:#fff
  classDef bad fill:#b91c1c,stroke:#fca5a5,color:#fff
  class A,A2 store
  class B,B2 build
  class C,C2,C3 good
  class RE sec
```


## 4. How a record travels: end-to-end latency anatomy

### 4.1 Producer send path

```mermaid
flowchart TB
  subgraph R1["Your thread"]
    direction LR
    S["send() returns Future"] --> SER[Serialize] --> P[Partitioner]
  end
  subgraph R2["Record accumulator"]
    direction LR
    ACC[Per-partition batch] --> TRIG(["batch.size or linger.ms"]) --> CMP[Compress batch]
  end
  subgraph R3["Network and broker"]
    direction LR
    SND[Sender I/O thread] --> L[Leader appends] --> F[Followers replicate]
  end
  subgraph R4["Outcome"]
    direction LR
    ACK[Ack completes Future] ~~~ RT(["Retriable error: retry until delivery.timeout.ms"])
  end
  R1 --> R2 --> R3 --> R4
  classDef build fill:#4f46e5,stroke:#a5b4fc,color:#fff
  classDef ship fill:#0f766e,stroke:#5eead4,color:#fff
  classDef sec fill:#b45309,stroke:#fcd34d,color:#fff
  classDef store fill:#334155,stroke:#94a3b8,color:#fff
  classDef good fill:#15803d,stroke:#86efac,color:#fff
  classDef bad fill:#b91c1c,stroke:#fca5a5,color:#fff
  class S,SER,P build
  class ACC,TRIG,CMP store
  class SND,L,F ship
  class ACK good
  class RT sec
```

**Inside the producer and the leader broker:**

```mermaid
flowchart TB
  subgraph R1["Producer client"]
    direction LR
    SEND["send(record, callback)"] --> SER[Serializer] --> PART[Partitioner]
  end
  subgraph R2["RecordAccumulator · buffer.memory"]
    direction LR
    Q0[P0 batches] ~~~ Q1[P1 batches] ~~~ Q2[P2 batches]
  end
  IO[Sender I/O thread]
  subgraph R3["Leader broker"]
    direction LR
    NET[Network threads] --> RQ[Request queue] --> IOT[I/O threads] --> PC[Page cache]
  end
  subgraph R4["Response"]
    direction LR
    FOL[In-sync followers] --> RESP["ProduceResponse → callback"]
  end
  R1 --> R2 --> IO
  IO -->|ProduceRequest| R3
  R3 -->|replicate| R4
  R4 -. retriable error .-> RETRY(["Retry until delivery.timeout.ms"])
  classDef build fill:#4f46e5,stroke:#a5b4fc,color:#fff
  classDef ship fill:#0f766e,stroke:#5eead4,color:#fff
  classDef sec fill:#b45309,stroke:#fcd34d,color:#fff
  classDef store fill:#334155,stroke:#94a3b8,color:#fff
  classDef good fill:#15803d,stroke:#86efac,color:#fff
  classDef bad fill:#b91c1c,stroke:#fca5a5,color:#fff
  class SEND,SER,PART build
  class Q0,Q1,Q2,IO store
  class NET,RQ,IOT,PC,FOL ship
  class RESP good
  class RETRY sec
```

Key facts:

- `send()` never blocks on the network. It blocks only if `buffer.memory` is exhausted (up to `max.block.ms`) or metadata is missing.
- Batching is **per partition**. Records going to different partitions can't share a batch — so a producer spraying across hundreds of partitions batches poorly.
- For keyless records, the **sticky partitioner** (KIP-480, default since 2.4) fills one partition's batch before moving on, improving batching without extra delay.
- Callbacks run on the **single producer I/O thread**. Heavy work in a callback throttles the whole producer.
- Messages land in the broker's **page cache** first and are flushed by the OS. Durability comes from replication, not fsync — which is why `acks=all` matters.

### 4.2 The five components of end-to-end latency

End-to-end latency = time from `KafkaProducer.send()` to `KafkaConsumer.poll()` returning the record.

**Message lifecycle — produce, persist, consume:**

```mermaid
flowchart TB
  subgraph R1["Produce"]
    direction LR
    APP[Application] --> KP[KafkaProducer]
  end
  subgraph R2["Persist"]
    direction LR
    F1[Follower 1]
    LEAD[Leader replica]
    F2[Follower 2]
    LEAD -->|replicate| F1
    LEAD -->|replicate| F2
  end
  subgraph R3["Consume"]
    direction LR
    KC[KafkaConsumer] --> PROC[Processing logic]
  end
  R1 -->|"produce, then ack"| R2
  R2 -->|committed records only| R3
  classDef build fill:#4f46e5,stroke:#a5b4fc,color:#fff
  classDef ship fill:#0f766e,stroke:#5eead4,color:#fff
  classDef sec fill:#b45309,stroke:#fcd34d,color:#fff
  classDef store fill:#334155,stroke:#94a3b8,color:#fff
  classDef good fill:#15803d,stroke:#86efac,color:#fff
  classDef bad fill:#b91c1c,stroke:#fca5a5,color:#fff
  class APP,KP build
  class LEAD,F1,F2 ship
  class KC,PROC good
```

**Where the time goes:**

```mermaid
flowchart TB
  subgraph R1["Before the record is committed"]
    direction LR
    A["① Produce time"] --> B["② Publish time"] --> C["③ Commit time"]
  end
  subgraph R2["After the record is committed"]
    direction LR
    D["④ Catch-up time"] --> E["⑤ Fetch time"]
  end
  R1 --> R2
  classDef build fill:#4f46e5,stroke:#a5b4fc,color:#fff
  classDef ship fill:#0f766e,stroke:#5eead4,color:#fff
  classDef sec fill:#b45309,stroke:#fcd34d,color:#fff
  classDef store fill:#334155,stroke:#94a3b8,color:#fff
  classDef good fill:#15803d,stroke:#86efac,color:#fff
  classDef bad fill:#b91c1c,stroke:#fca5a5,color:#fff
  class A,B build
  class C ship
  class D,E good
```

| Component | Dominated by | Main levers |
|---|---|---|
| Produce | `linger.ms`, batch fill rate, waiting for free in-flight slot | `linger.ms`, `batch.size`, broker ack speed |
| Publish | Network RTT; at load, broker request **queueing** | Broker CPU/IO headroom, `num.io.threads`, fewer requests |
| Commit | Slowest ISR follower; replication load; partitions per broker | RF, `num.replica.fetchers`, even broker load, separate replication listener |
| Catch-up | Consumer throughput vs produce rate | Consumer parallelism, processing speed |
| Fetch | `fetch.min.bytes` / `fetch.max.wait.ms` | Defaults are latency-optimised |

**Important relationships:**

- **Producer latency** (what the producer sees) = produce + publish (if `acks≥1`) + commit (if `acks=all`) + response. Changing `acks` changes *producer* latency, but publish and commit are **always** part of end-to-end latency — consumers only ever see committed records.
- **`min.insync.replicas` does not change latency.** The leader waits for *all current ISR members*, not the minimum. `min.insync.replicas` only decides whether writes are *accepted* when the ISR shrinks — it's an availability/durability knob.
- **Queueing theory bites.** Broker wait time grows roughly with busy%/idle% (Kingman's formula) — latency explodes as any resource (CPU, disk, network) nears 100%. Keep headroom, and keep brokers **evenly** loaded: tail latency is set by the slowest broker.
- **Tail latency (p95–p99) is driven by bursts**: many clients sending at once, large requests blocking small ones (head-of-line blocking), synchronized metadata refreshes (micro-bursting).

```quiz
{"q": "Your topic has replication factor 3. You raise min.insync.replicas from 1 to 2. What happens to producer latency with acks=all?", "options": ["It roughly doubles, because the leader now waits for two replicas", "Nothing changes — the leader always waits for all current in-sync replicas", "It drops, because fewer replicas need to acknowledge"], "answer": 1, "why": "With acks=all the leader waits for every replica currently in the ISR, whatever min.insync.replicas says. That setting only decides whether writes are accepted when the ISR shrinks."}
```

### 4.3 Consumer poll loop

```mermaid
flowchart TB
  subgraph R1["Fetch"]
    direction LR
    SUB[subscribe] --> POLL["poll(timeout)"] --> FETCH[Background fetch]
  end
  subgraph R2["Process"]
    direction LR
    DESER["Deserialize ≤ max.poll.records"] --> PROC[Process records] --> COMMIT([Commit offsets])
  end
  subgraph R3["Then"]
    direction LR
    NEXT(["Back to poll()"]) ~~~ REB["Too slow: rebalance"]
  end
  R1 --> R2 --> R3
  classDef build fill:#4f46e5,stroke:#a5b4fc,color:#fff
  classDef ship fill:#0f766e,stroke:#5eead4,color:#fff
  classDef sec fill:#b45309,stroke:#fcd34d,color:#fff
  classDef store fill:#334155,stroke:#94a3b8,color:#fff
  classDef good fill:#15803d,stroke:#86efac,color:#fff
  classDef bad fill:#b91c1c,stroke:#fca5a5,color:#fff
  class SUB,POLL,FETCH ship
  class DESER,PROC build
  class COMMIT,NEXT good
  class REB bad
```

**Inside the consumer:**

```mermaid
flowchart TB
  subgraph R1["Kafka cluster"]
    direction LR
    L0[Leader P0] ~~~ L1[Leader P1] ~~~ GC[Group coordinator]
  end
  subgraph R2["Consumer client"]
    direction LR
    FET[Fetcher] --> LOOP["poll() loop"] --> DES[Deserializer] --> APP[Your processing]
  end
  R1 -->|"fetch, heartbeat, assignment"| R2
  R2 --> CM(["Commit to __consumer_offsets"])
  classDef build fill:#4f46e5,stroke:#a5b4fc,color:#fff
  classDef ship fill:#0f766e,stroke:#5eead4,color:#fff
  classDef sec fill:#b45309,stroke:#fcd34d,color:#fff
  classDef store fill:#334155,stroke:#94a3b8,color:#fff
  classDef good fill:#15803d,stroke:#86efac,color:#fff
  classDef bad fill:#b91c1c,stroke:#fca5a5,color:#fff
  class L0,L1 ship
  class GC,CM store
  class FET,LOOP,DES,APP build
```

The poll loop both **fetches data** and (with the classic protocol) proves **liveness**. Slow processing between polls is the most common cause of "mystery" rebalances.


## 5. Producer tuning

### 5.1 The core levers

| Config | 4.x default | What it does | Throughput setting | Latency setting |
|---|---|---|---|---|
| `batch.size` | 16384 (16 KB) | Max bytes per partition batch | 100 000–256 000 | default |
| `linger.ms` | **5** | Max wait for a batch to fill | 10–100 | 0–5 |
| `compression.type` | `none` | Codec applied to whole batch | `lz4` / `zstd` | `none` or `lz4` |
| `acks` | `all` | Replication required before ack | `all` (keep) | `all` (keep); `1` only if loss is acceptable |
| `buffer.memory` | 32 MB | Total memory for unsent records | Raise with many partitions | default |
| `max.in.flight.requests.per.connection` | 5 | Unacked requests per broker | 5 | 5 |
| `max.request.size` | 1 MB | Max request size (caps batch) | Raise with big batches/messages | default |
| `delivery.timeout.ms` | 120 000 | Upper bound for send + retries | Set to business validity of a message | same |

**How batching triggers:** a batch is sent when **either** it reaches `batch.size` **or** `linger.ms` elapses — whichever first. With a high produce rate, batches fill before linger expires, so linger adds nothing. With a low rate, linger is what creates batching.

**Why batching often *reduces* tail latency:** in Confluent's 108-partition, 90-producer test, moving `linger.ms` from 0 to 5 cut produce requests from about 2 800/s to 1 100/s and reduced both p50 and (much more) p99 producer latency. Raising `batch.size` from 16 KB to 128 KB changed nothing there, because per-producer throughput was too low to fill batches — **`batch.size` only matters if linger gives it time to fill.**

**Batching compounds across three hops:** producer→broker, broker→follower (replication), broker→consumer. Better producer batches mean fewer, larger requests at every stage.

### 5.2 Compression

- Compression is applied **per batch**, so better batching = better ratio.
- It is **transparent to consumers** — the client detects and decompresses automatically. No consumer code change, no redeploy.
- **Compress at the producer, not the broker.** Leave topic/broker `compression.type=producer`; the broker then writes the producer's compressed batch as-is. If the topic codec differs from the producer's, the broker must decompress and recompress — wasted broker CPU.
- The broker always decompresses to **validate**; that cost is unavoidable.
- Expect **2× to 8×** size reduction on typical JSON/text — which shrinks broker storage, replication traffic and network.

| Codec | Character | Notes |
|---|---|---|
| `lz4` | Fast, good ratio | Confluent's general default recommendation |
| `zstd` | Best ratio at moderate CPU; level-tunable | Strong choice for high-volume or long-retention topics |
| `snappy` | Fast, moderate ratio | May need native library availability checks in locked-down enterprise builds |
| `gzip` | Best-ish ratio, **CPU heavy** | Generally avoid for throughput-critical producers |

**Pick per topic by measurement.** Codec performance depends on data shape (repeated JSON keys compress very well; random or already-compressed data does not). Mark Teehan's heuristic — zstd for numeric-heavy data, snappy for text-heavy — is a reasonable *hypothesis to test*, not a rule. Sweep all four codecs (and levels) in the benchmark kit.

### 5.3 Acks, idempotence, ordering and retries

- `acks=0`: fire-and-forget; loss invisible to the producer.
- `acks=1`: leader wrote it; lost if the leader dies before followers copy it.
- `acks=all` (`-1`): all current ISR members have it; safe while ≥1 ISR survives.

Measured cost of durability (Mark Teehan's laptop demo, 300-byte messages): **27 MB/s (acks=0) → 17 MB/s (acks=1) → 6 MB/s (acks=all)**, i.e. roughly 25 % of fire-and-forget throughput. On real clusters the gap is much smaller (Confluent measured 195 → 161 MB/s going from `acks=1` to `all` with 9 producers) — the fix is **more producer parallelism or batching**, not weaker acks.

**Retries create two problems — duplicates and reordering.** Idempotence solves both: brokers track per-producer sequence numbers, drop duplicates, and preserve order even with up to 5 in-flight requests.

- Keep `enable.idempotence=true` (default). Catch and handle the fatal error it raises if guarantees can't be maintained.
- Only if idempotence is off: set the producer's max in-flight requests per connection to `1` to preserve order under retries (at a throughput cost).
- **Don't hand-roll retries with `retries=0` + resend in the callback** — each resend gets a new sequence number, so duplicate detection no longer works.
- Set `delivery.timeout.ms` to how long a message is *useful* for the business.

**Aggressive batching widens the in-memory loss window.** A producer crash loses whatever sits unsent in `buffer.memory`. Mitigate with: an outbox or reconciliation job for records left in a non-terminal state, and idempotent consumers (retries and reconciliation will cause redelivery).

### 5.4 Producer design patterns

- **Fewer, busier producers beat many idle ones.** In Confluent's test, going from 90 to 900 producers at the same total 90 MB/s raised median latency 60 % and **tripled p99**, and pushed a 9-broker cluster to ~100 % CPU. Share one `KafkaProducer` per process (it's thread-safe).
- **Limit each producer's partition fan-out** where the design allows, so each partition's batch actually fills.
- **For huge client counts** (e.g. 100 000 devices), put a proxy/aggregation tier (e.g. an HTTP bridge or edge collector) in front of Kafka.
- **Keep callbacks trivial**; hand work off to another executor.
- **Priority lanes:** if some records need a fast path, a dedicated topic (or dedicated partitions with a custom partitioner) for priority traffic isolates it from bulk traffic.

### 5.5 Non-Java clients

Config names mostly match, but **defaults differ**. Always print the effective config at startup.

| Client | Watch out for |
|---|---|
| librdkafka family (confluent-kafka-go, -python, -dotnet) | `enable.idempotence` defaults to **false**; linger via `linger.ms` (alias `queue.buffering.max.ms`); also `batch.num.messages` caps batch record count |
| franz-go, Sarama (Go) | Own option names and defaults; verify acks, idempotence and linger explicitly |
| KIP-848 support | Check your client version supports `group.protocol=consumer` (librdkafka GA from 2.12 era) |


## 6. Consumer tuning and scaling

### 6.1 Fetch and poll configs

| Config | Default | Effect |
|---|---|---|
| `fetch.min.bytes` | 1 | Broker replies as soon as 1 byte is available (latency-optimised). Raise to ~100 000 for throughput: fewer fetch requests, less broker CPU |
| `fetch.max.wait.ms` | 500 | Max wait for `fetch.min.bytes` to accumulate |
| `max.partition.fetch.bytes` | 1 MB | Per-partition cap per fetch |
| `fetch.max.bytes` | 50 MB | Per-request cap |
| `max.poll.records` | 500 | Records returned per `poll()` — **lower it when per-record work is slow** |
| `max.poll.interval.ms` | 300 000 | Max time between polls before the consumer is kicked out |
| `enable.auto.commit` | true | Periodic commit during `poll()` — at-most/at-least-once ambiguity |
| `isolation.level` | read_uncommitted | Set `read_committed` when producers use transactions |
| `group.protocol` | classic | Set `consumer` for KIP-848 |
| `client.rack` | — | Enables follower fetching from same-AZ replica (with broker `replica.selector.class`) |

**Consumers are usually faster than producers** — Mark Teehan's rule of thumb is 3–5× producer throughput for pure consumption — so a lagging consumer almost always means **processing** is the bottleneck, not fetching.

### 6.2 Capacity math you should do before writing code

Per-record processing time dominates. With a single thread:

> max throughput ≈ 1 / processing time per record

The consumer demo in the source material simulated 20 ms of work per record → ceiling of **50 records/s per thread** → 10 000 records ≈ 200 s. The measured ~4 minutes matches the math. No Kafka config fixes that; only concurrency does.

**Required concurrency (Little's law):**

> in-flight workers needed ≈ arrival rate (records/s) × processing time (s)

Example: 5 000 records/s × 20 ms = **100 concurrent workers**. With 12 partitions, that means you need in-process parallelism (or share groups), not just more consumers.

```quiz
{"q": "A consumer does 20 ms of work per record and must keep up with 5,000 records/s. The topic has 12 partitions. What's the fix?", "options": ["Add more partitions until there are 100", "Tune fetch.min.bytes and max.poll.records", "Add in-process concurrency (a bounded worker pool) or use a share group"], "answer": 2, "why": "Little's law: 5,000 × 0.02 s = 100 records in flight. Twelve partitions can't give you that, and no fetch setting fixes slow processing. You need about 100 concurrent workers."}
```

### 6.3 Partitions vs consumers

```mermaid
flowchart TB
  subgraph A["More partitions than consumers"]
    direction LR
    a1[P0] --> ac1[C1]
    a2[P1] --> ac1
    a3[P2] --> ac2[C2]
    a4[P3] --> ac2
  end
  subgraph B["Partitions = consumers (max parallelism)"]
    direction LR
    b1[P0] --> bc1[C1]
    b2[P1] --> bc2[C2]
    b3[P2] --> bc3[C3]
  end
  subgraph C["More consumers than partitions"]
    direction LR
    c1[P0] --> cc1[C1]
    c2[P1] --> cc2[C2]
    cc3["C3 (idle standby)"]
  end
  A ~~~ B ~~~ C
  classDef build fill:#4f46e5,stroke:#a5b4fc,color:#fff
  classDef ship fill:#0f766e,stroke:#5eead4,color:#fff
  classDef sec fill:#b45309,stroke:#fcd34d,color:#fff
  classDef store fill:#334155,stroke:#94a3b8,color:#fff
  classDef good fill:#15803d,stroke:#86efac,color:#fff
  classDef bad fill:#b91c1c,stroke:#fca5a5,color:#fff
  class a1,a2,a3,a4,b1,b2,b3,c1,c2 store
  class ac1,ac2,bc1,bc2,bc3,cc1,cc2 build
  class cc3 sec
```

- Within one consumer group, a partition is owned by **exactly one** consumer (classic and KIP-848 groups).
- Extra consumers sit idle — they don't add throughput, but they can take over faster on failure. Generally not worth running deliberately.
- Scaling pattern for Kubernetes: run fewer consumers than partitions normally (e.g. 2 pods on 12 partitions) and scale up to one-per-partition for peaks (month-end, payday). This only works if the partition count was chosen with peak in mind.

### 6.4 Four ways to scale processing (in order of complexity)

| # | Approach | Parallelism cap | Ordering | When to use |
|---|---|---|---|---|
| 1 | Single-threaded consumer | 1 | Per partition | Cheap processing, low volume |
| 2 | One consumer per partition (threads/coroutines/virtual threads/pods) | #partitions | Per partition | Default for most services |
| 3 | Consumer + bounded worker pool, key-aware dispatch | Pool size (independent of partitions) | Per key if you hash keys to workers | Slow I/O-bound processing where ordering per key matters |
| 4a | **Share groups** (Kafka 4.2+, KIP-932) | #consumers in share group (not capped by partitions) | **None** | Queue-style work: jobs, tasks, notifications |
| 4b | Parallel-consumer library pattern | Thread pool per consumer | Unordered / key / partition modes | Existing users only — see status note below |

**Demo results (10 000 records, 20 ms simulated work each, 5 partitions):**

| Approach | Time |
|---|---|
| 1 consumer, single thread | ~237 s |
| 5 consumers (one per partition) | ~47 s |
| 1 parallel-consumer instance, 100 threads, key ordering | ~2 s |
| 5 parallel-consumer instances | ~0.7 s |

That's 3–4 orders of magnitude from concurrency alone.

**The parallel consumer pattern:**

```mermaid
flowchart TB
  subgraph R1["Topic · 5 partitions"]
    direction LR
    P0[P0] ~~~ P1[P1] ~~~ P2["P2 … P4"]
  end
  subgraph R2["One consumer instance"]
    direction LR
    POLLER[Single poller] --> DISP(["Dispatch: unordered, key or partition"])
  end
  subgraph R3["Worker pool · e.g. 100 threads"]
    direction LR
    W1[Worker 1] ~~~ W2[Worker 2] ~~~ WN[Worker N]
  end
  subgraph R4["Commit"]
    direction LR
    TRK[Offset tracker] --> GC([Commit to coordinator])
  end
  R1 --> R2 --> R3 --> R4
  R2 -. workers saturated .-> PAUSE([Pause partitions])
  classDef build fill:#4f46e5,stroke:#a5b4fc,color:#fff
  classDef ship fill:#0f766e,stroke:#5eead4,color:#fff
  classDef sec fill:#b45309,stroke:#fcd34d,color:#fff
  classDef store fill:#334155,stroke:#94a3b8,color:#fff
  classDef good fill:#15803d,stroke:#86efac,color:#fff
  classDef bad fill:#b91c1c,stroke:#fca5a5,color:#fff
  class P0,P1,P2 store
  class POLLER,DISP build
  class W1,W2,WN ship
  class TRK,GC good
  class PAUSE sec
```

**Parallel-consumer status (important):** the upstream `confluentinc/parallel-consumer` repository now carries a "no longer maintained" notice and pointer to a community fork; it was pinned to old `kafka-clients` versions. The **pattern** is still valid; the **dependency** is a supply-chain risk for new projects.

**Share groups in brief (Kafka 4.2+):**

- Multiple consumers can read the **same partition** cooperatively; each record is acquired with a time-limited lock and individually acknowledged: **accept**, **release** (retry), **reject** (unprocessable), or **renew** (extend processing time).
- Delivery attempts are counted per record. Since Kafka 4.4, records that keep failing can go to a **dead-letter queue** (KIP-1191) once the `share.version` feature is upgraded to 2.
- No ordering guarantees, and currently no exactly-once with share groups.
- On clusters with fewer than 3 brokers, set these before first use (they configure the internal `__share_group_state` topic):

  ```properties
  share.coordinator.state.topic.replication.factor=1
  share.coordinator.state.topic.min.isr=1
  ```

- Client support outside Java may still be preview — check your client.

**Building pattern 3 yourself (sketch):**

```java
// One consumer thread per partition set; N worker lanes; records with the same key
// always go to the same lane → per-key ordering preserved.
int lane = Math.floorMod(Objects.hashCode(record.key()), lanes.length);
lanes[lane].submit(() -> process(record));
// Track the highest *contiguous* completed offset per partition and commit only that.
// Pause partitions (consumer.pause) when lanes are saturated; resume when drained.
```

The hard parts are **contiguous offset tracking** and **backpressure** (pause/resume) — that is exactly what the libraries encapsulate, so budget for testing.

### 6.5 Offset commit strategies

| Strategy | Guarantee | Cost | Notes |
|---|---|---|---|
| Auto-commit (`enable.auto.commit=true`) | Ambiguous — offsets may be committed before processing finishes | Lowest | Fine for metrics/logs where loss or duplicates don't matter |
| Manual, per batch (`commitAsync` after processing all records from `poll()`, `commitSync` on shutdown/revoke) | At-least-once | Low | **Recommended default** |
| Manual, per record (`commitSync` each record) | At-least-once, smallest replay window | High — every commit is a write to `__consumer_offsets` | Only for very slow, expensive records |
| Transactional consume-process-produce (`sendOffsetsToTransaction`) | Exactly-once within Kafka | Medium | Kafka→Kafka pipelines; consumers use `read_committed` |
| Offsets stored in external DB in the same transaction as the side effect | Effectively exactly-once to that DB | Medium | Use a `ConsumerRebalanceListener` to load/store offsets on assign/revoke |

**Rule:** *consumed ≠ processed*. Commit only what has actually been processed, and make processing idempotent (dedupe key, upsert, or a processed-offsets table) because redelivery will happen on rebalances and failures.

**Commit load:** all members of a group commit to one broker (the group coordinator). Many consumers with short commit intervals concentrate write load on that broker.

### 6.6 Rebalance hygiene

- Migrate to `group.protocol=consumer` (KIP-848): incremental, broker-driven assignment removes stop-the-world rebalances.
- On classic groups, use static membership (`group.instance.id`) so pod restarts don't trigger rebalances, and the cooperative sticky assignor.
- If processing is slow: reduce `max.poll.records` before raising `max.poll.interval.ms`.
- Long GC pauses look like dead consumers — tune the JVM (G1/ZGC, right-sized heap).


## 7. Broker, topic and partition tuning

### 7.1 Choosing partition count

Partitions are the unit of parallelism for producers, brokers and consumers — and they're **effectively fixed at creation**: increasing them later changes key→partition mapping (breaking per-key ordering across the change); decreasing requires a new topic and migration.

**Sizing formula** (Confluent's classic guidance):

> partitions ≥ max( target throughput / measured per-partition produce throughput , target throughput / measured per-partition consume throughput )

then add headroom for 1–2 years of growth and peak multipliers.

**Practical defaults (Mark Teehan):** start simple — 1 partition if you don't need scale; 4 or 12 for moderate scaling; ~32 for Kubernetes services that must scale out hard at peaks. Rarely more than 32 per topic, because one partition can carry a lot of data.

**Don't overdo it.** More partitions per broker means:
- Less effective batching per producer.
- Heavier follower fetch requests → longer **commit time for every client on the cluster**. Confluent grew one topic from 108 to 7 200 partitions and the p99 end-to-end latency of an unrelated 9-partition topic rose linearly with it.
- Longer recovery: leader elections happen per partition and produce/consume pause until they complete.

Confluent's latency study suggests on the order of **~10 partitions per broker** is enough to drive a broker's full throughput from a pure throughput standpoint; you may need more for application reasons.

Design **keys for even distribution** — a hot key creates a hot partition that no amount of partitions fixes.

### 7.2 Broker throughput rules of thumb

From Mark Teehan (field experience, varies with hardware):

| Scenario | Produce per broker | 3-broker cluster |
|---|---|---|
| TLS-encrypted traffic | ~45 MB/s | ~135 MB/s |
| Plaintext | ~90 MB/s (roughly double) | ~270 MB/s |
| Consumption | 3–5× produce | ~400–600 MB/s (TLS case) |

TLS costs extra because it disables zero-copy `sendfile` for consumer fetches.

**Replication multiplies broker load.** With evenly spread load, each broker handles:

> writes ≈ RF × w  reads ≈ r + (RF − 1) × w

where *w* = client produce bandwidth per broker and *r* = client consume bandwidth per broker. Size disks and NICs on these numbers, not on client throughput.

### 7.3 Broker configs that matter

| Config | Default (4.x) | Guidance |
|---|---|---|
| `num.network.threads` | 3 | Raise if `NetworkProcessorAvgIdlePercent` is low / `ResponseQueueTimeMs` high |
| `num.io.threads` | 8 | Raise if `RequestHandlerAvgIdlePercent` is low / `RequestQueueTimeMs` high |
| `num.replica.fetchers` | 1 | Raise (2–4) if followers can't keep up (`UnderReplicatedPartitions`, high commit time) |
| `num.recovery.threads.per.data.dir` | 2 | Set to number of disks per data dir on RAID/JBOD — speeds startup log loading |
| `compression.type` | producer | Keep `producer` |
| `replica.selector.class` | — | `org.apache.kafka.common.replica.RackAwareReplicaSelector` enables consumer follower-fetching (cuts cross-AZ traffic; slight latency increase) |
| `log.flush.interval.*` | OS-controlled | Leave alone; rely on replication. Only for critical, extremely low-rate topics consider small values |
| Separate replication listener | — | Isolates inter-broker traffic from client traffic (KIP-103) |

**JVM:** brokers need modest heaps (commonly 4–8 GB) — the page cache does the heavy lifting, so leave most RAM to the OS. Use G1 (or ZGC on newer JDKs) and watch GC pauses: long pauses cause ISR shrinks and, for clients, spurious rebalances.


## 8. Durability and availability

### 8.1 The durable baseline

```text
Topic:     replication.factor=3, min.insync.replicas=2
Producer:  acks=all, enable.idempotence=true
Broker:    unclean.leader.election.enable=false, auto.create.topics.enable=false,
           default.replication.factor=3, broker.rack=<zone>
Internal:  offsets.topic.replication.factor=3,
           transaction.state.log.replication.factor=3, transaction.state.log.min.isr=2
Consumer:  enable.auto.commit=false, commit after processing,
           isolation.level=read_committed if using transactions
Streams:   replication.factor=3, processing.guarantee=exactly_once_v2
```

**Why RF=3 / min.insync=2 and not min.insync=3:** with 3 replicas and min ISR 3, *any single broker restart* makes the partition reject writes (`NotEnoughReplicas`). Min ISR 2 tolerates one broker down while still guaranteeing every acknowledged write exists on at least two machines. (Mark Teehan's demo used min ISR 3 on a 4-broker laptop cluster — fine for a stress test, harsh for production.)

**Rack/zone awareness:** set `broker.rack` (Strimzi does this for you from a node label) so replicas of one partition span zones — survives a whole zone loss.

**Kafka Streams internal topics** default to RF 1 — always override `replication.factor`.

### 8.2 Durability vs availability trade-offs

| Knob | Durability setting | Availability setting | Trade-off |
|---|---|---|---|
| `min.insync.replicas` | 2 (with RF 3) | 1 | Higher value rejects writes sooner when ISR shrinks |
| `unclean.leader.election.enable` | false | true | True lets an out-of-sync replica lead → faster recovery, **possible data loss** |
| Partition count | — | Fewer | More partitions = longer leader-election/recovery pauses |
| `num.recovery.threads.per.data.dir` | — | = disks | Faster broker restarts |
| Consumer session timeout | — | As low as safe | Faster failure detection vs false positives from GC/slow processing |
| Streams `num.standby.replicas` | — | ≥1 | Warm state copies → faster failover, more storage |

### 8.3 Operational durability

- Test broker failures under load: run a perf test, kill a broker, watch leader election, confirm the consumer receives **100 %** of what the producer sent. This doubles as your multi-site/DR smoke test.
- Disaster recovery across clusters: MirrorMaker 2 (Strimzi `KafkaMirrorMaker2`) — plan offset translation (`RemoteClusterUtils`; 4.3 adds batch translation) and failback procedure before you need them.


## 9. Monitoring: the metrics that matter

### 9.1 Broker load

| Metric (MBean) | Meaning |
|---|---|
| `kafka.server:type=BrokerTopicMetrics,name=BytesInPerSec` / `BytesOutPerSec` / `MessagesInPerSec` | Load in/out |
| `kafka.network:type=RequestMetrics,name=RequestsPerSec,request={Produce\|FetchConsumer\|FetchFollower}` | Request rates |
| `kafka.network:type=RequestMetrics,name=TotalTimeMs,request=...` | End-to-end request time (break it down below) |

### 9.2 Where request time goes (bottleneck finder)

| Metric | High value suggests |
|---|---|
| `RequestQueueTimeMs` | Too few I/O threads or CPU saturated |
| `LocalTimeMs` | Slow disk on the leader |
| `RemoteTimeMs` | Waiting on followers (acks=all) or, for fetches, simply not enough data yet |
| `ResponseQueueTimeMs` | Too few network threads |
| `ResponseSendTimeMs` | Network threads, CPU or network saturated |
| `kafka.network:type=RequestChannel,name=RequestQueueSize` | Should hover near 0; constant saturation = can't keep up |
| `kafka.network:type=RequestChannel,name=ResponseQueueSize` | Growing over time = send-side contention |
| `kafka.network:type=SocketServer,name=NetworkProcessorAvgIdlePercent` | Network thread headroom (alert below ~30 %) |
| `kafka.server:type=KafkaRequestHandlerPool,name=RequestHandlerAvgIdlePercent` | I/O thread headroom (alert below ~30 %) |
| `kafka.log:type=LogFlushStats,name=LogFlushRateAndTimeMs` | Slow flushes = poor storage |

### 9.3 Replication health

| Metric | Expectation |
|---|---|
| `kafka.server:type=ReplicaManager,name=UnderReplicatedPartitions` | **Always 0.** >0 = a follower can't keep up or a broker is down |
| `kafka.server:type=ReplicaManager,name=IsrShrinksPerSec` / `IsrExpandsPerSec` | Thrashing without planned restarts = soft-failing brokers or network issues |
| `UnderMinIsrPartitionCount`, `OfflinePartitionsCount` | 0 — these mean rejected writes / unavailable data |
| KRaft controller: `ActiveControllerCount` (exactly 1 cluster-wide), metadata lag metrics | Controller quorum health |
| 4.3: partition size-percentage metrics (KIP-1257) | How close each partition is to its retention limit |

### 9.4 Client metrics

| Client | Metric | Why |
|---|---|---|
| Producer | `record-queue-time-avg/max` | Time in accumulator — linger + backpressure |
| Producer | `request-latency-avg/max` | Broker round-trip |
| Producer | `batch-size-avg`, `records-per-request-avg`, `compression-rate-avg` | Is batching/compression actually working? |
| Producer | `record-error-rate`, `record-retry-rate` | Failures and retries |
| Producer | `buffer-available-bytes`, `bufferpool-wait-ratio` | Memory pressure / blocking `send()` |
| Producer | `io-ratio`, `io-wait-ratio` | If both are low, **your callbacks/user code** is starving the I/O thread |
| Consumer | `records-lag-max` | Rising over time = not keeping up |
| Consumer | `fetch-latency-avg`, `fetch-size-avg`, `commit-latency-avg` | Fetch/commit health |
| Consumer | Rebalance rate / time | Instability |

**Consumer lag** is the headline SLO for real-time consumers. On Strimzi, **Extra Metrics** (`spec.extraMetrics`, 1.4.0+) exposes lag per group/topic/partition to Prometheus, with the same metric names as the deprecated Kafka Exporter.

**Also monitor the OS:** CPU, memory, disk utilization, disk I/O, network I/O, open file handles.

**Alert per service goal:** a latency-critical topic gets tighter lag/latency alerts than a bulk-ingest topic.


## 10. Strimzi on Kubernetes

### 10.1 Version facts (December 2026)

| Item | State |
|---|---|
| Latest Strimzi | **1.4.0** (14 December 2026) |
| Supported Kafka in 1.4.0 | 4.3.0, 4.3.1, 4.3.2, 4.4.0 (default, metadata version `4.4-IV2`); Kubernetes 1.32+ |
| CRD API | **`kafka.strimzi.io/v1` only** since 1.0.0 (`v1beta2`, `v1beta1`, `v1alpha1` removed) |
| ZooKeeper | Unsupported since 0.46 (0.45.x was the last line with ZooKeeper and MirrorMaker 1) |
| Node pools | `KafkaNodePool` is how KRaft clusters are defined (separate controller and broker pools) |
| Upgrade path | 0.45 → (migrate to KRaft) → 0.46–0.51 → convert CRs to `v1` → 1.x. Direct 0.45 → 1.x is not supported |
| 1.4.0 highlights | Kafka 4.3.2 / 4.4.0; **`spec.extraMetrics`** replaces the deprecated `spec.kafkaExporter`; configurable RSA key sizes; Java 25 runtime (post-quantum hybrid key exchange); early-access auto-rebalance on Cruise Control goal violations (`autoRebalance` mode `imbalance`, not for production); JMX Exporter config now parsed as YAML 1.2 (use `true`/`false`, not `yes`/`no`) |
| Coming next | 1.5.0: PKCS12 keystores no longer generated by default (use PEM). 1.6.0: only TLS 1.3 between Kafka and clients by default |
| 1.3.0 highlights | Early-access configurable internal cluster security and cert-manager integration; Kafka 4.2.2; projected service-account tokens; Kubernetes 1.32+ only; PKCS12 deprecated |
| Ecosystem | Cruise Control joined the Linux Foundation (Nov 2026) |
| 1.2.0 highlights | Kafka 4.3.1 support, broker cordoning during auto-rebalance scale-down (Kafka 4.3+), install files default to the Restricted Pod Security Standard, `ServerSideApplyPhase1` GA |
| 1.1.0 highlights | Kafka 4.3.0 support, Gateway API `tlsroute` listener, per-`KafkaUser` mTLS validity/renewal, PEM files for Bridge/MM2 |

### 10.2 What maps where

| Concern | Strimzi resource / field |
|---|---|
| Broker & controller count, storage, CPU/memory, JVM heap | `KafkaNodePool` (`replicas`, `roles`, `storage`, `resources`, `jvmOptions`, `template`) |
| Broker configs (`min.insync.replicas`, threads…) | `Kafka.spec.kafka.config` |
| Listeners, TLS, authentication | `Kafka.spec.kafka.listeners` |
| Authorization / ACLs | `Kafka.spec.kafka.authorization` + `KafkaUser` |
| Rack/zone awareness | `Kafka.spec.kafka.rack` |
| Metrics | `Kafka.spec.kafka.metricsConfig` (Prometheus JMX Exporter) |
| Consumer lag metrics | `Kafka.spec.extraMetrics` (1.4.0+; `spec.kafkaExporter` is deprecated) |
| Rebalancing partitions | `Kafka.spec.cruiseControl` + `KafkaRebalance` (or auto-rebalance on scaling) |
| Topics as code | `KafkaTopic` (Topic Operator via `entityOperator`) |
| Users/credentials/quotas | `KafkaUser` (User Operator) |
| Safe node drains | Strimzi Drain Cleaner |
| DR replication | `KafkaMirrorMaker2` |
| HTTP clients | `KafkaBridge` |

Strimzi **manages some configs itself** (e.g. listeners, advertised listeners, node IDs, process roles, log dirs) and rejects or ignores them in `spec.kafka.config` — set those through the dedicated fields.

### 10.3 Production cluster template

> Replace names, sizes and storage classes. This is a starting point that encodes sections 5–8, not a sized design.

```yaml
# --- Controller pool (KRaft quorum) ---
apiVersion: kafka.strimzi.io/v1
kind: KafkaNodePool
metadata:
  name: controllers
  labels:
    strimzi.io/cluster: prod-kafka
spec:
  replicas: 3
  roles:
    - controller
  storage:
    type: jbod
    volumes:
      - id: 0
        type: persistent-claim
        size: 20Gi
        kraftMetadata: shared
        deleteClaim: false
  resources:
    requests: { memory: 4Gi, cpu: "1" }
    limits:   { memory: 4Gi }
  jvmOptions:
    -Xms: 2g
    -Xmx: 2g
# --- Broker pool ---
apiVersion: kafka.strimzi.io/v1
kind: KafkaNodePool
metadata:
  name: brokers
  labels:
    strimzi.io/cluster: prod-kafka
spec:
  replicas: 3
  roles:
    - broker
  storage:
    type: jbod
    volumes:
      - id: 0
        type: persistent-claim
        size: 500Gi
        class: fast-ssd            # your storage class
        deleteClaim: false
  resources:
    requests: { memory: 16Gi, cpu: "4" }
    limits:   { memory: 16Gi }     # heap + generous page cache headroom
  jvmOptions:
    -Xms: 6g
    -Xmx: 6g                       # keep heap modest; the rest is page cache
  template:
    pod:
      topologySpreadConstraints:
        - maxSkew: 1
          topologyKey: topology.kubernetes.io/zone
          whenUnsatisfiable: DoNotSchedule
          labelSelector:
            matchLabels:
              strimzi.io/pool-name: brokers
apiVersion: kafka.strimzi.io/v1
kind: Kafka
metadata:
  name: prod-kafka
spec:
  kafka:
    version: 4.4.0
    listeners:
      - name: tls
        port: 9093
        type: internal
        tls: true
        authentication:
          type: tls
    authorization:
      type: simple
    rack:
      topologyKey: topology.kubernetes.io/zone
    config:
      # Durability baseline (section 8)
      default.replication.factor: 3
      min.insync.replicas: 2
      offsets.topic.replication.factor: 3
      transaction.state.log.replication.factor: 3
      transaction.state.log.min.isr: 2
      unclean.leader.election.enable: false
      auto.create.topics.enable: false
      # Performance (section 7)
      compression.type: producer
      num.replica.fetchers: 2
      replica.selector.class: org.apache.kafka.common.replica.RackAwareReplicaSelector
    metricsConfig:
      type: jmxPrometheusExporter
      valueFrom:
        configMapKeyRef:
          name: kafka-metrics
          key: kafka-metrics-config.yml
  entityOperator:
    topicOperator: {}
    userOperator: {}
  cruiseControl:
    autoRebalance:                 # rebalance automatically when brokers are added/removed
      - mode: add-brokers
      - mode: remove-brokers
      # - mode: imbalance          # 1.4.0 early access: rebalance on goal violations (not for production yet)
  extraMetrics:                    # consumer lag (replaces the deprecated kafkaExporter)
    prometheusEndpoint: {}         # required
    topicRegex: ".*"               # must match the whole topic name
    groupRegex: ".*"
```

Notes:
- **Separate controller and broker pools** in production; combined-role pools are fine for dev.
- **Three zones** + rack awareness + topology spread = a zone loss costs one replica per partition, not availability.
- **Heap vs container memory:** Kafka depends on the OS page cache. A 16 Gi container with a 6 GB heap leaves ~10 Gi for cache. Don't set heap near the limit.
- **Storage:** Kafka is disk-throughput bound; choose SSD-class volumes with guaranteed IOPS/throughput, and sized for retention × RF × growth. Consider tiered storage for long retention.
- **Drain Cleaner** + PodDisruptionBudgets prevent node drains from taking out multiple replicas at once.
- **Cruise Control** keeps load even — the single most effective tail-latency fix after batching, because p99 follows the slowest broker.

### 10.4 Topics as code

```yaml
apiVersion: kafka.strimzi.io/v1
kind: KafkaTopic
metadata:
  name: ecommerce.events            # K8s name; use spec.topicName for names with '_' or uppercase
  labels:
    strimzi.io/cluster: prod-kafka
spec:
  partitions: 12                    # sized per section 7.1 — hard to change later
  replicas: 3
  config:
    min.insync.replicas: 2
    retention.ms: 604800000         # 7 days
    compression.type: producer
    max.message.bytes: 1048588
```

Put `KafkaTopic` and `KafkaUser` resources in Git with the application that owns them — this is the cheapest governance you'll ever buy (owner, retention, partitioning and ACLs reviewed in PRs).

### 10.5 Client configuration on Strimzi

- In-cluster bootstrap: `<cluster>-kafka-bootstrap.<namespace>.svc:9093` (TLS listener above).
- mTLS: mount the `KafkaUser` secret and the cluster CA secret; Strimzi-generated secrets include PEM (and optionally PKCS12 — 1.1 lets operators disable PKCS12 generation).
- Set `client.rack` from the pod's zone (downward API / node label) to benefit from follower fetching.
- Size consumer Deployments/HPA against **partition count** (one consumer per partition max per group) unless using share groups.

### 10.6 Running the benchmark inside the cluster

Run perf tests **where your clients run** — in the same Kubernetes cluster, same network path, same TLS settings.

```yaml
apiVersion: batch/v1
kind: Job
metadata:
  name: kafka-producer-perf
spec:
  backoffLimit: 0
  template:
    spec:
      restartPolicy: Never
      containers:
        - name: perf
          image: quay.io/strimzi/kafka:1.4.0-kafka-4.4.0   # match your cluster's versions
          command: ["/bin/bash", "-c"]
          args:
            - |
              # client.properties (from the Secret) holds bootstrap.servers + TLS/mTLS settings;
              # append the settings under test to a copy of it.
              cp /config/client.properties /tmp/run.properties
              cat >> /tmp/run.properties <<'EOF'
              acks=all
              linger.ms=10
              batch.size=131072
              compression.type=lz4
              EOF
              /opt/kafka/bin/kafka-producer-perf-test.sh \
                --topic perf.test.500b \
                --num-records 2000000 \
                --record-size 500 \
                --throughput -1 \
                --command-config /tmp/run.properties \
                --print-metrics
          volumeMounts:
            - { name: client-config, mountPath: /config }
      volumes:
        - name: client-config
          secret:
            secretName: perf-client-config   # bootstrap + TLS/mTLS settings
```

Create perf topics with a `KafkaTopic` and short retention (≈15 minutes) so benchmarks never fill disks.


## 11. Benchmarking kit

A benchmark is only useful if it answers a question you'd act on. This section gives you a plan of scenarios, the tools for each, scripts for throughput, latency and failure, and a way to read and record the results.

### 11.1 Principles

> [!WARNING]
> I checked every tool option in this section against the Kafka 4.4.0 source, and ran all three scripts end to end against stub Kafka tools that print Kafka 4.4's real output formats. Every Strimzi resource in this post validates against the Strimzi 1.4.0 schemas. **I haven't run this kit against a live cluster yet**, so there are no results of mine in this post; section 12 has published numbers with their sources. Start with a small run, and check each tool's `--help` on your version.

1. **Know the defaults first**, then change one thing at a time — and stick to the parameters in this playbook. Changing others without understanding their system-wide effect is how benchmarks produce misleading wins.
2. **Remove upstream bottlenecks:** generate data in the producer (perf tool or in-memory) so the source isn't what you're measuring.
3. **Use realistic payloads.** Synthetic tools generate random or zero-padded bytes: random data compresses far *worse* than real JSON; zero-padded data compresses unrealistically *better*. Use `--payload-file` with real (anonymised) messages for any compression decision.
4. **Local Docker results are smoke tests only.** Absolute numbers from a laptop don't transfer; run the same script against staging with production-like brokers, storage, network and TLS.
5. **Find per-process limits:** 1 producer on 1 host, then 2, 4… until throughput stops rising. Same for consumers. This feeds partition and replica sizing.
6. **Verify completeness:** consumer must receive 100 % of produced records — the benchmark is also a correctness smoke test.
7. **Benchmark failure, not just the happy path:** kill or roll a broker mid-run and measure the throughput dip, the latency spike, the time to recover and whether every record landed (section 11.6).
8. **Keep a baseline.** Re-run the same suite after upgrades, config changes and new-tenant onboarding, and whenever someone says "Kafka is slow today". New workloads are the most common cause of production performance change.
9. **Shortlist 2–3 configs, then validate with the real application** before rolling out. In regulated environments, allow for change-control lead time (One2N's rollout took ~3 months, partly to get a compression library approved).
10. **Warm up, run long enough, repeat.** Exclude the first seconds of every run (`--warmup-records`, Kafka 4.2+), run each step for minutes rather than seconds, and repeat each configuration at least 3 times. Report the median and the spread.
11. **Read throughput and latency from different runs.** An unthrottled run (`--throughput -1`) tells you the maximum rate; its latency numbers are mostly queueing. Measure latency at fixed rates below the maximum (section 11.5).

### 11.2 What to benchmark: the scenario plan

Run the scenarios roughly in this order. Each one answers a single question, so change one thing at a time and keep everything else fixed.

```mermaid
flowchart TB
  subgraph S1["1 · Baseline"]
    direction LR
    A[Defaults] --> B[Max throughput]
  end
  subgraph S2["2 · Producer"]
    direction LR
    C[Batching] --> D[Compression] --> E[acks and keys]
  end
  subgraph S3["3 · Scale"]
    direction LR
    F[Producers] --> G[Partitions] --> H[Consumers]
  end
  subgraph S4["4 · Latency and failure"]
    direction LR
    I[Latency curve] --> J[End to end] --> K[Broker loss]
  end
  S1 --> S2 --> S3 --> S4
  S4 --> R([Report and baseline])
  classDef build fill:#4f46e5,stroke:#a5b4fc,color:#fff
  classDef ship fill:#0f766e,stroke:#5eead4,color:#fff
  classDef sec fill:#b45309,stroke:#fcd34d,color:#fff
  classDef store fill:#334155,stroke:#94a3b8,color:#fff
  classDef good fill:#15803d,stroke:#86efac,color:#fff
  classDef bad fill:#b91c1c,stroke:#fca5a5,color:#fff
  class A,B store
  class C,D,E build
  class F,G,H ship
  class I,J sec
  class K bad
  class R good
```

| # | Scenario | Question it answers | Vary | Record | Tool |
|---|---|---|---|---|---|
| 1 | Baseline | What do the defaults give me on this hardware? | Nothing | MB/s, records/s, p50/p99 | Producer and consumer perf tests |
| 2 | Batching | How much does batching buy? | `linger.ms` × `batch.size` | MB/s, p99, records per request | `kafka-sweep.sh` |
| 3 | Compression | Which codec suits *my* data? | Codec (and level) | MB/s, CPU, bytes on disk | `kafka-sweep.sh` with `PAYLOAD_FILE` |
| 4 | Durability cost | What does `acks=all` cost? | `acks` 1 vs all | MB/s, p99 | `kafka-sweep.sh` |
| 5 | Record size | How does size change the picture? | Record size | records/s *and* MB/s | `kafka-sweep.sh` |
| 6 | Keys and skew | Does my key distribution hurt? | `--key-distribution`, key range | MB/s, per-partition bytes, p99 | Producer perf test (4.4) |
| 7 | Producer scaling | How many producer processes saturate the cluster? | 1, 2, 4… parallel producers | Aggregate MB/s, broker CPU | Parallel perf-test runs, OMB or Trogdor |
| 8 | Partitions | What partition count do I need? | Partition count | MB/s per partition, p99 | `kafka-sweep.sh` (`PARTITIONS`) |
| 9 | Consumers | Can consumers keep up? | Consumer count, `fetch.min.bytes` | MB/s, lag | Consumer perf test |
| 10 | Latency curve | What's p99 at 25–90 % of the maximum? | Target rate | p50, p99, p99.9 | `latency-curve.sh` |
| 11 | End to end | How long from `send()` to `poll()`? | `acks` | p50, p99, p99.9 | `kafka-e2e-latency.sh` |
| 12 | Failure | What happens when a broker dies mid-run? | Failure type | Dip, recovery time, worst latency, completeness | `failure-timeline.sh` |
| 13 | Security cost | What does TLS cost? | Listener (plaintext vs TLS) | MB/s, broker CPU | `kafka-sweep.sh` per listener |

### 11.3 Choosing the tool

| Tool | Ships with | Best for | Watch out for |
|---|---|---|---|
| `kafka-producer-perf-test.sh` | Kafka | Throughput sweeps, fixed-rate latency, keyed runs (4.4), warm-up (4.2+), transactions | One process is one producer. Latency at `--throughput -1` is mostly queueing. Payloads are random unless you pass `--payload-file` |
| `kafka-consumer-perf-test.sh` | Kafka | Raw consumer throughput | Measures fetching only, with no processing. Use `--show-detailed-stats` for per-interval numbers |
| `kafka-e2e-latency.sh` | Kafka | Send-to-poll latency, one record at a time | Sequential, so it measures unloaded latency, not latency under load |
| Trogdor | Kafka | Many clients across many hosts, coordinated runs, fault injection | JSON task specs and agents to deploy: more setup |
| [OpenMessaging Benchmark](https://github.com/openmessaging/benchmark) | Separate project | Vendor-neutral, multi-worker runs; workloads defined as YAML; drivers for Kafka and other systems | Driver defaults matter: Confluent's 2020 study changed several before trusting the numbers (section 12). Publish your driver file with your results |
| Your application | You | The only answer that counts | Needs produce timestamps in headers and latency histograms |

### 11.4 Throughput sweep script

Drop-in shell script for any Kafka 4.x environment (local, VM or a Strimzi pod). It covers scenarios 2–5 and 13 of the plan: it sweeps message size × acks × compression × batching, consumes everything back, checks completeness and writes one CSV row per combination.

```bash
#!/usr/bin/env bash
# kafka-sweep.sh — producer/consumer benchmark matrix for Kafka 4.x
# Usage: BOOTSTRAP=host:9092 CLIENT_CONFIG=client.properties ./kafka-sweep.sh
#        SIZES="500" CODECS="none lz4 zstd" NUM_RECORDS=500000 ./kafka-sweep.sh   # smaller matrix
# Uses the Kafka 4.2+ option names (KIP-1147). On Kafka 3.x/4.0/4.1 use --producer.config,
# --consumer.config and consumer --messages instead. Check --help on your version.
set -euo pipefail

KAFKA_BIN="${KAFKA_BIN:-/opt/kafka/bin}"
BOOTSTRAP="${BOOTSTRAP:-localhost:9092}"
CLIENT_CONFIG="${CLIENT_CONFIG:-/dev/null}"   # TLS/SASL settings; /dev/null for plaintext
NUM_RECORDS="${NUM_RECORDS:-2000000}"
PARTITIONS="${PARTITIONS:-12}"
RF="${RF:-3}"
THROUGHPUT="${THROUGHPUT:--1}"                # records/s cap per run; -1 = unthrottled. Cap it on shared clusters!
PAYLOAD_FILE="${PAYLOAD_FILE:-}"              # newline-delimited real messages (recommended)

# Test matrix — override any of these with environment variables (space-separated)
read -r -a SIZES    <<< "${SIZES:-100 500 1000}"
read -r -a ACKS     <<< "${ACKS:-1 all}"
read -r -a CODECS   <<< "${CODECS:-none lz4 zstd snappy gzip}"
read -r -a BATCHING <<< "${BATCHING:-5:16384 10:131072 50:262144}"   # linger.ms:batch.size
RUN_ID="$(date +%Y%m%d-%H%M%S)"
OUT="results-${RUN_ID}.csv"

echo "size,acks,codec,linger_ms,batch_size,prod_rec_s,prod_mb_s,avg_ms,p50_ms,p99_ms,p999_ms,cons_mb_s,cons_rec_s,consumed" > "$OUT"

# Fresh topic per run (topic deletion is asynchronous, so never reuse a name)
create_topic() {
  "$KAFKA_BIN/kafka-topics.sh" --bootstrap-server "$BOOTSTRAP" --command-config "$CLIENT_CONFIG" \
    --create --topic "$1" --partitions "$PARTITIONS" --replication-factor "$RF" \
    --config retention.ms=900000 --config min.insync.replicas=2
}
delete_topic() {
  "$KAFKA_BIN/kafka-topics.sh" --bootstrap-server "$BOOTSTRAP" --command-config "$CLIENT_CONFIG" \
    --delete --topic "$1" >/dev/null 2>&1 || true
}

for size in "${SIZES[@]}"; do
  for acks in "${ACKS[@]}"; do
    for codec in "${CODECS[@]}"; do
      for b in "${BATCHING[@]}"; do
        linger="${b%%:*}"; batch="${b##*:}"
        topic="bench.${RUN_ID}.${size}b.acks-${acks}.${codec}.l${linger}.b${batch}"
        create_topic "$topic"

        payload_args=(--record-size "$size")
        [[ -n "$PAYLOAD_FILE" ]] && payload_args=(--payload-file "$PAYLOAD_FILE")

        # Per-run producer config = shared client settings + the settings under test
        run_cfg="$(mktemp)"
        cat "$CLIENT_CONFIG" > "$run_cfg"
        printf 'acks=%s\ncompression.type=%s\nlinger.ms=%s\nbatch.size=%s\n' \
          "$acks" "$codec" "$linger" "$batch" >> "$run_cfg"

        prod_line=$("$KAFKA_BIN/kafka-producer-perf-test.sh" \
          --bootstrap-server "$BOOTSTRAP" \
          --topic "$topic" --num-records "$NUM_RECORDS" "${payload_args[@]}" \
          --throughput "$THROUGHPUT" \
          --command-config "$run_cfg" \
          | tail -n 1) || true   # one failed combination must not abort the whole sweep
        rm -f "$run_cfg"
        # Final line format:
        # N records sent, X records/sec (Y MB/sec), A ms avg latency, M ms max latency, P50 ms 50th, P95 ms 95th, P99 ms 99th, P999 ms 99.9th.
        read -r rec_s mb_s avg p50 p99 p999 < <(echo "$prod_line" | awk -F', ' '{
          split($2,a," "); split($2,m,"("); split(m[2],mm," ");
          split($3,c," "); split($5,d," "); split($7,e," "); split($8,f," ");
          print a[1], mm[1], c[1], d[1], e[1], f[1] }') || true

        cons_line=$("$KAFKA_BIN/kafka-consumer-perf-test.sh" \
          --bootstrap-server "$BOOTSTRAP" --command-config "$CLIENT_CONFIG" \
          --topic "$topic" --num-records "$NUM_RECORDS" --timeout 60000 \
          | tail -n 1) || true
        # CSV columns: start,end,MB,MB.sec,nMsg,nMsg.sec,rebalance.ms,fetch.ms,fetch.MB.sec,fetch.nMsg.sec
        cons_mb_s=$(echo "$cons_line" | awk -F', ' '{print $4}')
        consumed=$(echo "$cons_line" | awk -F', ' '{print $5}')
        cons_rec_s=$(echo "$cons_line" | awk -F', ' '{print $6}')

        echo "$size,$acks,$codec,$linger,$batch,$rec_s,$mb_s,$avg,$p50,$p99,$p999,$cons_mb_s,$cons_rec_s,$consumed" | tee -a "$OUT"
        if [[ "${consumed%.*}" -lt "$NUM_RECORDS" ]]; then
          echo "WARNING: consumer received $consumed of $NUM_RECORDS for $topic" >&2
        fi
        delete_topic "$topic"
      done
    done
  done
done
echo "Results written to $OUT"
```

**Also measure (Kafka 4.4 commands):**

- **End-to-end latency**, one record at a time from `send()` to `poll()`. This is *unloaded* latency, a floor rather than what you'll see under load:

  ```bash
  kafka-e2e-latency.sh --bootstrap-server "$BOOTSTRAP" --topic bench.e2e \
    --num-records 10000 --producer-acks all --record-size 500 --command-config client.properties
  # prints: Avg latency: … ms   and   Percentiles: 50th = …, 99th = …, 99.9th = …
  ```

  The positional form (`kafka-e2e-latency.sh broker topic num acks size`) still works but is deprecated and goes away in Kafka 5.0.
- **Keyed traffic** (Kafka 4.4, KIP-1299). Keyless runs use the sticky partitioner and batch better than most real keyed traffic:

  ```bash
  kafka-producer-perf-test.sh --bootstrap-server "$BOOTSTRAP" --topic bench.keys \
    --num-records 2000000 --record-size 500 --throughput -1 \
    --key-distribution random --record-key-range 10000 --random-seed 42 \
    --command-config run.properties
  ```

- **Consumer throughput over time**, per interval instead of one total:

  ```bash
  kafka-consumer-perf-test.sh --bootstrap-server "$BOOTSTRAP" --topic bench.keys \
    --num-records 2000000 --show-detailed-stats --reporting-interval 1000 --command-config client.properties
  ```

- **Transactions:** `--transactional-id bench-tx --transaction-duration-ms 100` on the producer perf test measures what exactly-once costs you.
- **Many-client and fault scenarios:** Kafka's built-in Trogdor framework (`ProduceBench`, `ConsumeBench`, fault injection), which is what Confluent used for the latency study in section 4.
- **Compression ratio:** compare topic size on disk (`kafka-log-dirs.sh --describe`) or producer `compression-rate-avg`.
- **Your application:** add timestamps in headers at produce time and compute `now - header` in the consumer; export as a histogram.

### 11.5 Measuring latency honestly: the latency curve

An unthrottled perf-test run pushes records as fast as the client can, so records queue in the accumulator and the latency it reports is mostly **waiting time**. That's why the maximum-throughput run and the latency run must be different runs:

1. Find the maximum rate with an unthrottled run (scenario 1, `kafka-sweep.sh`).
2. Re-run the same settings at **fixed rates**: 25 %, 50 %, 75 % and 90 % of that maximum.
3. Plot p50 and p99 against load. Expect latency to stay flat and then bend sharply as a resource saturates (the queueing effect from section 4.2). **Your operating point is below the bend**, and the distance to it is your headroom.

Rules for numbers you can trust:

- **Exclude warm-up** with `--warmup-records` (Kafka 4.2+). The last line printed is then the steady-state summary.
- **Collect enough samples** for the percentile you report: p99.9 from a few thousand records is noise. Aim for hundreds of thousands of records per step.
- **Check the achieved rate.** If a step couldn't hold its target, its latency belongs to a different load. The script flags those steps.
- **Same path as production:** same network zone, same TLS, same client library where you can.

<details>
<summary>latency-curve.sh: producer latency at fixed fractions of the maximum</summary>

```bash
#!/usr/bin/env bash
# latency-curve.sh — producer latency at fixed rates, as a fraction of the measured maximum.
# Latency from an unthrottled run (--throughput -1) is mostly queueing time, so measure
# throughput unthrottled (kafka-sweep.sh) and latency here, at rates below the maximum.
# Usage: BOOTSTRAP=host:9092 CLIENT_CONFIG=client.properties MAX_RATE=200000 ./latency-curve.sh
#        MAX_RATE = records/s from an unthrottled kafka-sweep.sh run with the same settings.
# Uses Kafka 4.2+ options (--warmup-records, --command-config). Check --help on your version.
set -euo pipefail

KAFKA_BIN="${KAFKA_BIN:-/opt/kafka/bin}"
BOOTSTRAP="${BOOTSTRAP:-localhost:9092}"
CLIENT_CONFIG="${CLIENT_CONFIG:-/dev/null}"
MAX_RATE="${MAX_RATE:?set MAX_RATE to the records/s an unthrottled run reached}"
read -r -a STEPS <<< "${STEPS:-25 50 75 90}"   # percent of MAX_RATE
DURATION_S="${DURATION_S:-60}"                 # measured seconds per step
WARMUP_S="${WARMUP_S:-10}"                     # extra seconds per step excluded from results
RECORD_SIZE="${RECORD_SIZE:-500}"
PARTITIONS="${PARTITIONS:-12}"
RF="${RF:-3}"
# Settings under test
ACKS="${ACKS:-all}"
LINGER_MS="${LINGER_MS:-10}"
BATCH_SIZE="${BATCH_SIZE:-131072}"
COMPRESSION="${COMPRESSION:-lz4}"

RUN_ID="$(date +%Y%m%d-%H%M%S)"
OUT="latency-curve-${RUN_ID}.csv"
echo "step_pct,target_rec_s,achieved_rec_s,mb_s,avg_ms,p50_ms,p95_ms,p99_ms,p999_ms,max_ms,sustained" > "$OUT"

topics() { "$KAFKA_BIN/kafka-topics.sh" --bootstrap-server "$BOOTSTRAP" --command-config "$CLIENT_CONFIG" "$@"; }

for pct in "${STEPS[@]}"; do
  rate=$(( MAX_RATE * pct / 100 ))
  warm=$(( rate * WARMUP_S ))
  num=$(( rate * (DURATION_S + WARMUP_S) ))
  topic="bench.${RUN_ID}.latency.p${pct}"
  topics --create --topic "$topic" --partitions "$PARTITIONS" --replication-factor "$RF" \
    --config retention.ms=900000 --config min.insync.replicas=2

  run_cfg="$(mktemp)"
  cat "$CLIENT_CONFIG" > "$run_cfg"
  printf 'acks=%s\nlinger.ms=%s\nbatch.size=%s\ncompression.type=%s\n' \
    "$ACKS" "$LINGER_MS" "$BATCH_SIZE" "$COMPRESSION" >> "$run_cfg"

  # With --warmup-records, the last line is the steady-state summary (warm-up excluded).
  line=$("$KAFKA_BIN/kafka-producer-perf-test.sh" --bootstrap-server "$BOOTSTRAP" \
    --topic "$topic" --num-records "$num" --warmup-records "$warm" \
    --record-size "$RECORD_SIZE" --throughput "$rate" --command-config "$run_cfg" \
    | tail -n 1) || true
  rm -f "$run_cfg"

  # N [steady state] records sent, X records/sec (Y MB/sec), A ms avg latency, M ms max latency,
  # P50 ms 50th, P95 ms 95th, P99 ms 99th, P999 ms 99.9th.
  row=$(echo "$line" | awk -F', ' -v pct="$pct" -v rate="$rate" '
    NF >= 8 {
      split($2,a," "); split($2,m,"("); split(m[2],mm," ")
      split($3,c," "); split($4,x," "); split($5,d," "); split($6,g," "); split($7,e," "); split($8,f," ")
      sustained = (a[1] >= 0.95 * rate) ? "yes" : "no"
      printf "%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s", pct, rate, a[1], mm[1], c[1], d[1], g[1], e[1], f[1], x[1], sustained
    }')
  if [[ -z "$row" ]]; then
    echo "WARNING: no result for ${pct}% (${rate} records/s)" >&2
    row="${pct},${rate},,,,,,,,,failed"
  fi
  echo "$row" | tee -a "$OUT"
  topics --delete --topic "$topic" >/dev/null 2>&1 || true
done
echo "Results written to $OUT (rows with sustained=no could not hold the target rate)"
```

</details>

### 11.6 Benchmarking failure: broker loss under load

Throughput numbers from a healthy cluster answer half the question. **The other half is what happens when a broker dies in the middle of the run**: how deep throughput dips, how high latency spikes, how long recovery takes, and whether every acknowledged record survived.

```mermaid
flowchart TB
  subgraph F1["Run"]
    direction LR
    A[Steady fixed-rate load] --> B[Inject failure]
  end
  subgraph F2["Observe"]
    direction LR
    C[Throughput dip] --> D[Latency spike] --> E[Recovery]
  end
  subgraph F3["Verify"]
    direction LR
    G[Records complete] --> H[ISR healthy again]
  end
  F1 --> F2 --> F3
  classDef build fill:#4f46e5,stroke:#a5b4fc,color:#fff
  classDef ship fill:#0f766e,stroke:#5eead4,color:#fff
  classDef sec fill:#b45309,stroke:#fcd34d,color:#fff
  classDef store fill:#334155,stroke:#94a3b8,color:#fff
  classDef good fill:#15803d,stroke:#86efac,color:#fff
  classDef bad fill:#b91c1c,stroke:#fca5a5,color:#fff
  class A build
  class B bad
  class C,D sec
  class E,G,H good
```

**Failure scenarios worth running:**

| Failure | How to inject it | What it tests |
|---|---|---|
| Broker crash | `docker kill`, `kill -9`, or deleting the pod | Leader election, producer retries, `acks=all` + `min.insync.replicas` |
| Graceful broker restart | `docker restart`, `systemctl restart`, Strimzi `strimzi.io/manual-rolling-update` annotation | What every rolling upgrade costs you |
| Active controller loss | Stop the active KRaft controller (find it with `kafka-metadata-quorum.sh describe --status`) | Metadata failover; data should keep flowing on existing leaders |
| Two brokers down (RF 3, `min.insync.replicas=2`) | Stop two brokers | `acks=all` writes should **fail** with not-enough-replicas, not silently succeed |
| Slow disk or network | Trogdor fault injection, or `tc netem` on one broker | Tail latency when one broker is slow but not dead |
| Consumer instance killed | Kill one consumer during a consumer perf test | Rebalance pause and lag drain (classic vs `group.protocol=consumer`) |

**What to record:** baseline throughput, the lowest throughput after the failure (dip %), the time until throughput is back to at least 95 % of baseline, the worst latency, producer errors, how long partitions stayed under-replicated, and whether the topic holds exactly the number of records requested.

**What good looks like** with RF 3, `min.insync.replicas=2`, `acks=all` and idempotence: one broker lost gives a short dip and a latency spike while leadership moves, then full recovery, with **no lost and no duplicated records**. Two brokers lost makes `acks=all` writes fail until a replica returns. That's the design working, not a bug.

`failure-timeline.sh` runs a fixed-rate producer with 1-second reporting, runs your failure command at a chosen second (and an optional recovery command later), then prints that summary and writes a per-second timeline you can chart. On Strimzi, the lab's `04-durability-check.sh` does the same broker-roll check from your workstation.

<details>
<summary>failure-timeline.sh: inject a failure during a fixed-rate run and measure the impact</summary>

```bash
#!/usr/bin/env bash
# failure-timeline.sh — benchmark a failure, not just the happy path.
# Runs a fixed-rate producer with 1-second reporting, runs FAIL_CMD at FAIL_AT_S seconds
# (and RECOVER_CMD at RECOVER_AT_S, if set), then writes a per-second timeline and a summary:
# throughput dip, time to recover, worst latency, and whether every record landed exactly once.
# Usage (examples of FAIL_CMD for different setups):
#   FAIL_CMD="docker stop kafka-2"                                   RECOVER_CMD="docker start kafka-2"
#   FAIL_CMD="ssh broker2 sudo systemctl stop kafka"                 RECOVER_CMD="ssh broker2 sudo systemctl start kafka"
#   FAIL_CMD="kubectl -n kafka annotate pod bench-dual-role-1 strimzi.io/manual-rolling-update=true"
#   BOOTSTRAP=host:9092 RATE=50000 DURATION_S=300 FAIL_AT_S=60 FAIL_CMD="..." ./failure-timeline.sh
# Uses Kafka 4.2+ options (--reporting-interval on the producer perf test). Run it from a host that
# can both reach the brokers and run FAIL_CMD.
set -euo pipefail

KAFKA_BIN="${KAFKA_BIN:-/opt/kafka/bin}"
BOOTSTRAP="${BOOTSTRAP:-localhost:9092}"
CLIENT_CONFIG="${CLIENT_CONFIG:-/dev/null}"
RATE="${RATE:?set RATE in records/s — about half of the measured maximum is a good start}"
DURATION_S="${DURATION_S:-300}"
FAIL_AT_S="${FAIL_AT_S:-60}"
FAIL_CMD="${FAIL_CMD:?set FAIL_CMD, the command that breaks something}"
RECOVER_AT_S="${RECOVER_AT_S:-}"
RECOVER_CMD="${RECOVER_CMD:-}"
RECORD_SIZE="${RECORD_SIZE:-500}"
PARTITIONS="${PARTITIONS:-12}"
RF="${RF:-3}"

RUN_ID="$(date +%Y%m%d-%H%M%S)"
TOPIC="bench.${RUN_ID}.failure"
RAW="failure-${RUN_ID}.log"
CSV="failure-${RUN_ID}.csv"
RECORDS=$(( RATE * DURATION_S ))

"$KAFKA_BIN/kafka-topics.sh" --bootstrap-server "$BOOTSTRAP" --command-config "$CLIENT_CONFIG" \
  --create --topic "$TOPIC" --partitions "$PARTITIONS" --replication-factor "$RF" \
  --config retention.ms=3600000 --config min.insync.replicas=2

run_cfg="$(mktemp)"
cat "$CLIENT_CONFIG" > "$run_cfg"
printf 'acks=all\nenable.idempotence=true\nlinger.ms=10\nbatch.size=131072\ncompression.type=lz4\n' >> "$run_cfg"

START=$(date +%s.%N)
# Timestamp every output line so the timeline doesn't depend on the reporting cadence.
( "$KAFKA_BIN/kafka-producer-perf-test.sh" --bootstrap-server "$BOOTSTRAP" --topic "$TOPIC" \
    --num-records "$RECORDS" --record-size "$RECORD_SIZE" --throughput "$RATE" \
    --reporting-interval 1000 --command-config "$run_cfg" 2>&1 || true ) \
  | while IFS= read -r l; do printf '%s\t%s\n' "$(date +%s.%N)" "$l"; done > "$RAW" &
PRODUCER=$!

sleep "$FAIL_AT_S"
FAIL_T=$(date +%s.%N)
echo ">> $(date -u +%H:%M:%S) running FAIL_CMD: $FAIL_CMD"
bash -c "$FAIL_CMD" || echo "WARNING: FAIL_CMD exited non-zero" >&2

if [[ -n "$RECOVER_CMD" && -n "$RECOVER_AT_S" ]]; then
  sleep $(( RECOVER_AT_S - FAIL_AT_S ))
  echo ">> $(date -u +%H:%M:%S) running RECOVER_CMD: $RECOVER_CMD"
  bash -c "$RECOVER_CMD" || echo "WARNING: RECOVER_CMD exited non-zero" >&2
fi

wait "$PRODUCER" || true
rm -f "$run_cfg"

# Per-interval lines: "N records sent, X records/sec (Y MB/sec), A ms avg latency, M ms max latency."
echo "t_s,rec_s,mb_s,avg_ms,max_ms" > "$CSV"
awk -F'\t' -v start="$START" '
  $2 ~ /records\/sec/ && $2 !~ /50th/ {
    n = split($2, p, ", ")
    split(p[2], a, " "); split(p[2], m, "("); split(m[2], mm, " ")
    split(p[3], c, " "); split(p[4], x, " ")
    printf "%.1f,%s,%s,%s,%s\n", $1 - start, a[1], mm[1], c[1], x[1]
  }' "$RAW" >> "$CSV"

FAIL_REL=$(awk -v s="$START" -v f="$FAIL_T" 'BEGIN { printf "%.1f", f - s }')
SUMMARY=$(awk -F, -v fail="$FAIL_REL" '
  NR == 1 { next }
  $1 < fail { base[++nb] = $2; next }
  {
    post[++np] = $2; t[np] = $1
    if ($5 + 0 > worst) worst = $5 + 0
    if ($2 + 0 < low || np == 1) low = $2 + 0
  }
  END {
    # median throughput before the failure
    for (i = 1; i <= nb; i++) for (j = i + 1; j <= nb; j++) if (base[j] < base[i]) { tmp = base[i]; base[i] = base[j]; base[j] = tmp }
    med = (nb ? base[int((nb + 1) / 2)] : 0)
    # recovered = first post-failure interval where 5 consecutive intervals are >= 95% of baseline
    rec = "never"
    for (i = 1; i + 4 <= np; i++) {
      ok = 1; for (k = 0; k < 5; k++) if (post[i + k] < 0.95 * med) ok = 0
      if (ok) { rec = sprintf("%.1f s", t[i] - fail); break }
    }
    dip = (med > 0 ? 100 * (1 - low / med) : 0)
    printf "Baseline (median before failure): %.0f records/s\n", med
    printf "Lowest after failure:             %.0f records/s (%.0f%% dip)\n", low, dip
    printf "Back to >=95%% of baseline after:  %s\n", rec
    printf "Worst interval max latency:       %.0f ms\n", worst
  }' "$CSV")

EXCEPTIONS=$(grep -c 'Exception' "$RAW" || true)
TOTAL=$("$KAFKA_BIN/kafka-get-offsets.sh" --bootstrap-server "$BOOTSTRAP" --command-config "$CLIENT_CONFIG" \
          --topic "$TOPIC" --time -1 2>/dev/null | awk -F: '{ s += $3 } END { print s + 0 }')

echo
echo "Failure injected at:              ${FAIL_REL} s"
echo "$SUMMARY"
echo "Exception lines in producer log:  $EXCEPTIONS"
echo "Records requested / in topic:     $RECORDS / $TOTAL"
if [[ "$TOTAL" -eq "$RECORDS" ]]; then
  echo "Completeness:                     PASS (every record landed exactly once)"
elif [[ "$TOTAL" -lt "$RECORDS" ]]; then
  echo "Completeness:                     $((RECORDS - TOTAL)) records missing (failed sends or loss)"
else
  echo "Completeness:                     $((TOTAL - RECORDS)) duplicates (is idempotence on?)"
fi
echo "Timeline: $CSV   Raw log: $RAW   Topic: $TOPIC (1 h retention)"
```

</details>

### 11.7 Reading results

- Pick configs on the **p99** within your latency budget, not on peak MB/s.
- If throughput plateaus while broker CPU is low → client-bound (add producer processes/partitions).
- If broker `RequestHandlerAvgIdlePercent` drops toward 0 → broker-bound (scale brokers, reduce request rate via batching).
- If `acks=all` is much slower than `acks=1` → check follower lag, `num.replica.fetchers`, cross-zone latency.
- Throughput often varies with message size partly because of **compression factor** — larger aggregated batches compress better.

| What you see | Likely cause | Check |
|---|---|---|
| Throughput flat while broker CPU is low | Client-bound | More producer processes; producer `io-wait-ratio` |
| Throughput flat, broker request handlers near 0 % idle | Broker CPU or threads | `RequestHandlerAvgIdlePercent`; more batching to cut request rate |
| p99 jumps between the 75 % and 90 % steps | Queueing near saturation | Operate below the bend in the latency curve |
| `acks=all` much slower than `acks=1` | Replication path | Follower lag, `num.replica.fetchers`, cross-zone round trip |
| Poor compression ratio | Random payloads | Re-run with `--payload-file` |
| Keyed run much slower than keyless | Partition skew or smaller batches | Per-partition bytes; key range |
| Consumer perf test is fast but the real app lags | Processing time | Concurrency (section 6.2) |
| Results vary by more than ~10 % between repeats | Noisy neighbours, cold page cache, short runs | Warm up, run longer, repeat |

### 11.8 Recording and sharing results

A benchmark nobody can reproduce is an anecdote. Record an environment card with every result set:

```text
Environment
  Kafka / Strimzi versions, client library and version
  Brokers: count, CPU, RAM, disk type, network; zones
  Topic: partitions, replication factor, min.insync.replicas
  Listener: plaintext or TLS; authentication
  Clients: where they ran, how many processes
  Payload: real (anonymised) or random; average size
Run
  Settings under test: acks, linger.ms, batch.size, compression
  Records, warm-up, duration per step
  Repeats, and which statistic is reported (median)
```

Three charts tell most of the story: **throughput per configuration** (bars), **the latency curve** (p50 and p99 against load) and **the failure timeline** (throughput and worst latency over time, with the failure marked). Keep the raw logs and CSVs next to the charts, and re-run the same suite after every upgrade so the baseline stays current.


## 12. Reference results from the source material

Different environments, different payloads — **the absolute numbers are not portable; the ratios and the method are.**

| Source | Setup | Before | After | Change |
|---|---|---|---|---|
| Producer tuning demo (video) | 1M click events, 3-broker Docker, 5 partitions | 32 s | 12 s (`batch.size` 64000, `linger.ms` 20, gzip) | ~2.5–3× |
| Producer tuning demo (written) | 5M events, local Docker, acks=1 | 119 s | 36 s (same configs) | ~3.3× |
| Producer tuning demo (written) | 1M events, real cluster | 184 s | 18 s | ~10× |
| One2N case study | Production system | — | `batch.size` 64 KB, `linger.ms` 10, lz4 | +245 % throughput, latency 25 → 2 ms, storage −89 % |
| Mark Teehan (laptop, 4 brokers, 300 B) | acks sweep | 27 MB/s (acks=0) | 17 (acks=1) → 6 (acks=all, min ISR 3) | Cost of durability |
| Confluent latency study | 9 brokers, 108 partitions, 90 producers @ 90 MB/s | linger 0: ~2 800 req/s | linger 5: ~1 100 req/s | Lower p50 and much lower p99 |
| Confluent latency study | Producers 90 → 900 at same 90 MB/s | — | p50 +60 %, p99 ×3, broker CPU ~100 % | Too many clients hurt |
| Confluent latency study | Partitions 108 → 7 200 on one topic | — | p99 of an unrelated topic rose linearly | Partitions tax everyone |
| Consumer scaling | 10k records × 20 ms, 5 partitions | 237 s (1 thread) | 47 s (5 consumers) → 2 s (100 threads) → 0.7 s (5 × 100) | Concurrency is the lever |

Note that the One2N result shows latency *dropping* while batching increased — consistent with Confluent's finding that fewer, larger requests reduce queueing.

**Two published benchmarks worth knowing.** Both are old and run on hardware unlike yours, so use them for their *method* rather than their numbers.

| Study | Setup | Headline numbers | Read it for |
|---|---|---|---|
| [LinkedIn, 2014 (Jay Kreps)](https://engineering.linkedin.com/kafka/benchmarking-apache-kafka-2-million-writes-second-three-cheap-machines) | 3 brokers, each a 6-core 2.5 GHz Xeon with six 7200 RPM SATA disks (JBOD), 32 GB RAM and 1 GbE; 100-byte records | Single producer: 821,557 records/s with no replication, 786,980 with 3× async replication, 421,823 with 3× sync replication. Three producers: 2,024,032 records/s. Single consumer: 940,521 records/s; three consumers: 2,615,968. Producer and consumer together: 795,064. End to end: 2 ms median, 3 ms p99, 14 ms p99.9 | The method: small records (the hard case), one variable at a time, and consumer and end-to-end runs alongside producer runs. "Async" and "sync" replication map roughly to today's `acks=1` and `acks=all` |
| [Confluent, 2020 (OpenMessaging Benchmark)](https://www.confluent.io/blog/kafka-fastest-messaging-system/) | Kafka 2.6 on 3 × i3en.2xlarge (8 vCPU, 64 GB, 2 × 2.5 TB NVMe, 25 Gbps); RF 3, `acks=all`, `min.insync.replicas=2`; 100 partitions, 4 producers, 4 consumers, 1 KB messages | 605 MB/s peak stable throughput; p99 of 5 ms at a 200 MB/s load | Its definition of **peak stable throughput** (the highest producer rate at which consumers keep up without a growing backlog) and the list of benchmark defaults it had to fix first: connection starvation in the driver, synchronous offset commits, auto-rate discovery replaced by explicit target rates |

Vendor benchmarks deserve scepticism in both directions: StreamNative published a rebuttal arguing that, with matching durability settings, Pulsar reached the same 605 MB/s. **Read the configuration, not the headline**, and trust your own runs over anyone's blog post, this one included.


## 13. Risk register: why Kafka projects fail

Adapted from Confluent / Ferraro Consulting's "Top 6 Reasons Kafka Projects Fail", with self-managed (Strimzi) mitigations instead of a managed-service pitch.

| # | Risk | Symptoms | Mitigation on Strimzi / self-managed |
|---|---|---|---|
| 1 | **Lack of expertise & resources** (install, dev, ops) | Under/over-provisioned hardware; developers unfamiliar with partitioning, replication, consistency; no unified monitoring | This playbook as team standard; training on sections 4–8; platform team owns cluster, app teams own `KafkaTopic`/`KafkaUser`; Prometheus + Grafana dashboards shipped with the cluster |
| 2 | **Dev → prod gap** | Tested without TLS, auth, RF 3, realistic load; configs differ between envs | Same Strimzi CRs across envs (Kustomize/Helm overlays for size only); staging benchmark gate (section 11); security enabled in dev too |
| 3 | **Unpredictable outages** | Replication errors, misconfigured timeouts (too low → spurious failures, too high → slow detection), config drift | Durable baseline (8.1); alerts on URP/UnderMinIsr/offline partitions; Drain Cleaner + PDBs; Cruise Control; config only via Git-reviewed CRs; chaos test broker restarts under load |
| 4 | **Security gaps** | Plaintext listeners, no authn/authz, weak key/cert management, no auditing | TLS listeners + mTLS or SCRAM/OAuth; `authorization: simple` with least-privilege `KafkaUser` ACLs; Strimzi-managed CA rotation; audit authorization logs; restricted Pod Security Standard (default in Strimzi 1.2 install files) |
| 5 | **Lack of governance** | Undocumented topics, unknown owners, no schemas, inconsistent data, no lineage | Topics-as-code with owner labels; schema registry with compatibility rules (e.g. Apicurio or Confluent Schema Registry); naming conventions (`domain.entity.event`); `auto.create.topics.enable=false`; data catalog entries per topic |
| 6 | **Difficulty scaling** | Hot brokers, disk/CPU/network bottlenecks, long retention eating storage, lagging consumers, break-fix toil | Partition sizing up front (7.1); Cruise Control auto-rebalance; tiered storage for long retention; compression everywhere; consumer lag SLOs; capacity reviews from baseline benchmarks; cordoning for decommissioning (4.3 / Strimzi 1.2); multi-region via `KafkaMirrorMaker2`; upgrades as Strimzi rolling updates rehearsed in staging |


## 14. Pre-production checklist

**Design**
- [ ] Service goal chosen per topic (throughput / latency / durability / availability) and written down
- [ ] Latency budget expressed as a percentile (e.g. p99 end-to-end ≤ 200 ms)
- [ ] Partition count sized from measured per-partition throughput + growth + peak
- [ ] Key design gives even distribution and the ordering scope the business needs
- [ ] Message size known; schemas registered (Avro/Protobuf/JSON Schema shrink payloads vs raw JSON/XML)
- [ ] Very large messages (MB+) avoided — use claim-check (store blob, send reference)

**Producer**
- [ ] `acks=all`, idempotence on (explicitly, especially on librdkafka clients)
- [ ] `linger.ms` / `batch.size` / codec chosen from benchmark on real payloads
- [ ] Callbacks lightweight; errors handled; `delivery.timeout.ms` set to business validity
- [ ] Loss window of unsent buffered records covered by outbox/reconciliation where needed

**Consumer**
- [ ] `group.protocol=consumer`
- [ ] Commit after processing; processing idempotent
- [ ] Concurrency sized with Little's law; backpressure in place
- [ ] Poison-message strategy (DLQ topic, or share-group reject/delivery count)
- [ ] `max.poll.records` tuned to processing time

**Cluster (Strimzi)**
- [ ] `v1` CRs; separate controller and broker node pools; 3 zones
- [ ] Durable baseline configs (8.1); unclean election off; auto-create off
- [ ] Rack awareness + topology spread; Drain Cleaner; PDBs
- [ ] Cruise Control enabled; Extra Metrics (consumer lag) enabled; JMX metrics scraped
- [ ] TLS + authn + authz; users and topics managed as code
- [ ] Storage class with guaranteed throughput; retention × RF × growth sized

**Validation**
- [ ] Benchmark suite run in staging; baseline stored
- [ ] Broker-kill test under load: no loss, recovery time measured
- [ ] Dashboards and alerts live before first production traffic
- [ ] Upgrade runbook (Kafka + Strimzi) tested


## 15. Appendix: config reference by goal

Defaults are for **Kafka 4.x** unless noted. "Old default" shows where the 2020 white paper differs.

### 15.1 Throughput

| Side | Config | Recommended | 4.x default | Old default |
|---|---|---|---|---|
| Producer | `batch.size` | 100 000–200 000 (up to ~256 KB) | 16384 | 16384 |
| Producer | `linger.ms` | 10–100 | **5** | 0 |
| Producer | `compression.type` | `lz4` / `zstd` | none | none |
| Producer | `acks` | `all` (keep; scale producers instead) | **all** | 1 |
| Producer | `buffer.memory` | Raise with many partitions | 33554432 | same |
| Consumer | `fetch.min.bytes` | ~100 000 | 1 | 1 |
| Broker | Partitions | Enough to use all brokers; not excessive | — | — |

### 15.2 Latency

| Side | Config | Recommended | 4.x default |
|---|---|---|---|
| Producer | `linger.ms` | 0–5 (or 5–10 if many low-rate producers — reduces tail latency) | 5 |
| Producer | `compression.type` | `none` or `lz4` (benchmark) | none |
| Producer | `acks` | `all` unless loss acceptable | all |
| Consumer | `fetch.min.bytes` | 1 | 1 |
| Broker | `num.replica.fetchers` | Raise if followers lag | 1 |
| Broker | Partitions per broker | Keep bounded | — |
| Streams | `topology.optimization` | `all` | none |
| Streams (design) | Local joins | Load reference tables into Kafka (e.g. via Kafka Connect) and join in Streams state stores instead of a remote DB call per record | — |

### 15.3 Durability

| Side | Config | Recommended | 4.x default | Old default |
|---|---|---|---|---|
| Topic | `replication.factor` | 3 | — | — |
| Producer | `acks` | all | **all** | 1 |
| Producer | `enable.idempotence` | true | **true** (Java) | false |
| Producer | `max.in.flight.requests.per.connection` | ≤5 with idempotence; 1 without | 5 | 5 |
| Consumer | `enable.auto.commit` | false | true | true |
| Consumer | `isolation.level` | read_committed (with transactions) | read_uncommitted | — |
| Streams | `replication.factor` | 3 | −1 (broker default) | 1 |
| Streams | `processing.guarantee` | `exactly_once_v2` | at_least_once | `exactly_once` (now removed) |
| Broker | `default.replication.factor` | 3 | 1 | 1 |
| Broker | `auto.create.topics.enable` | false | true | true |
| Broker | `min.insync.replicas` | 2 | 1 | 1 |
| Broker | `unclean.leader.election.enable` | false | false | false |
| Broker | `broker.rack` | zone | null | null |
| Broker | `log.flush.interval.*` | Only for extremely low-rate critical topics | OS | OS |

### 15.4 Availability

| Side | Config | Recommended | 4.x default | Old default |
|---|---|---|---|---|
| Consumer | Group session timeout | As low as safe (classic: `session.timeout.ms`; KIP-848: broker `group.consumer.session.timeout.ms`) | 45000 | 10000 |
| Streams | `num.standby.replicas` | ≥1 | 0 | 0 |
| Broker | `unclean.leader.election.enable` | true only where loss is acceptable | false | false |
| Broker | `min.insync.replicas` | 1 only where loss is acceptable | 1 | 1 |
| Broker | `num.recovery.threads.per.data.dir` | = disks | **2** | 1 |


## Wrapping up

<details>
<summary>TL;DR</summary>

- **Decide the goal per topic** (throughput, latency, durability or availability) before touching a config.
- **Keep durability on** (`acks=all`, idempotence, RF 3, `min.insync.replicas=2`) and tune inside it.
- **Batch and compress at the producer**: `linger.ms` 5–20, bigger `batch.size`, `lz4` or `zstd`, measured on real payloads.
- **Scale consumers with concurrency**, not just partitions, when per-record work is slow. Share groups now have a dead-letter queue in Kafka 4.4.
- **On Strimzi 1.4**, use `kafka.strimzi.io/v1`, node pools, Cruise Control, and `extraMetrics` for consumer lag.
- **Benchmark in your own cluster**: throughput unthrottled, latency at fixed rates below the maximum, and a broker failure mid-run. Keep the numbers as a baseline you re-run after every upgrade.

</details>

A lot of the Kafka tuning advice you'll find online was written for Kafka 2.x, and some of its defaults no longer exist. This playbook is my attempt to keep one up-to-date place to check before changing anything, and I'll keep re-validating section 2 as new versions land.

What's the one Kafka setting you've seen copied around without anyone knowing why? Tell me on [LinkedIn](https://www.linkedin.com/in/mohiadeen-ameer/).

## 16. Sources

**Provided material**
- *Kafka performance optimization for producers and consumers* — video transcript (producer batching/compression demo and consumer scaling demo)
- Mark Teehan (Confluent), *Benchmarking Apache Kafka* — Singapore Kafka meetup talk, [YouTube](https://www.youtube.com/watch?v=33kFeFkf3-I); scripts: `markteehan/benchmark_meetup` on GitHub
- Yeva Byzek, [Optimizing Your Apache Kafka Deployment](https://www.confluent.io/resources/white-paper/optimizing-your-apache-kafka-deployment/) (Confluent white paper, 2020, Kafka 2.5)
- John Santaferraro (Ferraro Consulting) for Confluent, *The Top 6 Reasons Kafka Projects Fail (and How to Overcome Them)*
- One2N (Kalpesh) producer-tuning case study — as summarised in the provided notes

**Researched for this edition**
- Anna Povzner & Scott Hendricks, [99th Percentile Latency at Scale with Apache Kafka](https://www.confluent.io/blog/configure-kafka-to-minimize-latency/) (Confluent, 2020)
- [Apache Kafka downloads & supported releases](https://kafka.apache.org/downloads/) · [4.3.0 release announcement](https://kafka.apache.org/blog/2026/05/22/apache-kafka-4.3.0-release-announcement/) · [4.2.0 release announcement](https://kafka.apache.org/blog/2026/02/17/apache-kafka-4.2.0-release-announcement/) · [4.2 upgrade notes](https://kafka.apache.org/42/getting-started/upgrade/)
- [KIP-1030: Change constraints and default values](https://cwiki.apache.org/confluence/display/KAFKA/KIP-1030:+Change+constraints+and+default+values+for+various+configurations) · [KAFKA-16368 linger.ms → 5](https://github.com/apache/kafka/pull/18080)
- [KIP-932: Queues for Kafka](https://cwiki.apache.org/confluence/display/KAFKA/KIP-932:+Queues+for+Kafka) · [Confluent: Queues for Kafka GA](https://www.confluent.io/blog/kafka-queue-semantics-share-consumer-ga/)
- [Strimzi releases](https://github.com/strimzi/strimzi-kafka-operator/releases) · [Strimzi 1.4.0 changelog](https://github.com/strimzi/strimzi-kafka-operator/blob/main/CHANGELOG.md) · [Strimzi configuring docs (1.4.0)](https://strimzi.io/docs/operators/latest/configuring.html) · [Strimzi deploying docs (1.4.0)](https://strimzi.io/docs/operators/latest/deploying) · [Strimzi downloads](https://strimzi.io/downloads/)
- [Apache Kafka 4.4.0 release announcement](https://kafka.apache.org/blog/2026/10/22/apache-kafka-4.4.0-release-announcement/) · [Red Hat Kafka Monthly Digest, Oct 2026](https://developers.redhat.com/blog/2026/11/02/kafka-monthly-digest-october-2026)
- Parallel-consumer maintenance status: [community fork tracker](https://github.com/astubbs/parallel-consumer/issues/195)
- [Red Hat Kafka Monthly Digest, Feb 2026](https://developers.redhat.com/blog/2026/03/03/kafka-monthly-digest-february-2026)


