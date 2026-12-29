I keep a notes file for every deep technical talk I study, and the benchmarking one outgrew the folder. It covers a Confluent meetup talk on benchmarking Apache Kafka, the two reference papers behind it, and my own checks against current Kafka and Strimzi versions. This post is that file, cleaned up: **everything I learned about how fast Kafka can go, and how to prove it.**

If I had to sum it up in one sentence: **decide what you are optimizing for, tune the clients first, and keep a benchmark you can re-run anytime.**

<div class="stat-strip">
  <div><b>4</b><span>tuning goals that trade off</span></div>
  <div><b>5</b><span>phases every record travels</span></div>
  <div><b>~45 MB/s</b><span>produce per broker, rule of thumb</span></div>
  <div><b>27 → 6 MB/s</b><span>cost of durability, demo numbers</span></div>
</div>

## The journey at a glance

```mermaid
flowchart TB
  subgraph S1["1 · Decide"]
    direction LR
    A([Pick one goal]) --> B[Durability first]
  end
  subgraph S2["2 · Tune clients"]
    direction LR
    C[Batch + compress] --> D[Price your acks]
  end
  subgraph S3["3 · Prove it"]
    direction LR
    E[Perf-test sweep] --> F[Baseline you keep]
  end
  S1 --> S2 --> S3 --> G[Re-run after every change]
  classDef build fill:#4f46e5,stroke:#a5b4fc,color:#fff
  classDef ship fill:#0f766e,stroke:#5eead4,color:#fff
  classDef sec fill:#b45309,stroke:#fcd34d,color:#fff
  classDef good fill:#15803d,stroke:#86efac,color:#fff
  class A,B build
  class C,D ship
  class E,F sec
  class G good
```

## Where these notes came from

The source material is a meetup talk by a Confluent principal solution engineer in Singapore (recorded around 2022, hosted by ByteDance), built on two references: a Confluent white paper, *Optimizing Your Apache Kafka Deployment*, and a long-form blog post, *Tail Latency at Scale with Apache Kafka*. Links are at the end. The talk is a few years old, so the last phase maps every recommendation to current Kafka 4.x and Strimzi 1.x and flags what changed. Numbers from the talk's laptop demo are labelled as demo numbers — the shape is what matters, not the exact megabytes.

## TL;DR: the 10 things to remember

1. **Decide what you are optimizing for before you benchmark:** throughput, latency, durability, availability. You cannot maximize all four.
2. **Client config matters more than cluster config.** Producer and consumer tuning moves the needle most.
3. **Producer throughput = batching + compression + partition parallelism.** Not thread or goroutine count.
4. **`acks=0 / 1 / all` is the speed-versus-durability dial.** Production default today: `acks=all` + `min.insync.replicas=2` + idempotent producer (defaults since Kafka 3.0).
5. **Always compress, and compress on the producer** — never the broker. Typical 2–8x reduction, transparent to consumers.
6. **Batching helps at three layers:** producer to broker, broker to broker, broker to consumer.
7. **Keep a benchmark you can run anytime.** `kafka-producer-perf-test` and `kafka-consumer-perf-test` ship in Kafka's `bin/`. Baseline first, compare after every change.
8. **Rules of thumb:** ~45 MB/s produce per broker with TLS; consumers run 3–5x faster than producers; partitions 1 → 4/12 → 32, rarely more.
9. **Consumers scale up to the partition count, never beyond.** Extra consumers sit idle.
10. **For payments and fraud:** durability first, then tune latency. Kafka gives no hard latency guarantees — aim for p99 targets, not single-digit-millisecond promises.

## Phase 1: Goals before benchmarks

Kafka came out of LinkedIn around 2010 because databases could not fan out a personalized feed to millions of concurrent users. That origin explains the design: a distributed log built for throughput and durability, now running payments, ride-hailing, banking and government systems. It also explains the first benchmarking lesson: **the business requirement comes before the benchmark.**

Non-performance objectives first — **durability, availability, ordering**. A payment system has zero tolerance for lost or duplicated data; that is decided before anyone measures anything. Then the performance trade-off: throughput (how much data, the big pipe) versus latency (per-producer response time).

```mermaid
flowchart TB
  subgraph G1["Business first"]
    direction LR
    A[Durability] --> B[Availability] --> C[Ordering]
  end
  subgraph G2["Then performance"]
    direction LR
    D[Throughput] --> E([Trade-off]) --> F[Latency]
  end
  G1 --> G2
  classDef build fill:#4f46e5,stroke:#a5b4fc,color:#fff
  classDef ship fill:#0f766e,stroke:#5eead4,color:#fff
  classDef sec fill:#b45309,stroke:#fcd34d,color:#fff
  class A,B,C build
  class D,F ship
  class E sec
```

The four tuning goals, with the workload that usually owns each:

| Goal | Example workload |
|---|---|
| **Throughput** | Logging pipelines into S3 or search |
| **Durability** | Payments, anything financial-services |
| **Latency** | "Next best offer" at point of sale |
| **Availability** | One 30-broker cluster serving 150 apps |

And the reality check: **Kafka is a general-purpose streaming engine, not a high-frequency-trading system.** A fast durable producer lives around **20–30 ms**; teens if you push hard; sub-10 ms is an unreasonable general goal. When someone asks for 1 MB in 2 ms, the right response is "what does the business actually need — 20, 100, 150 ms?"

**What that gave me:** a benchmark without a stated goal is just a number looking for an argument.

## Phase 2: The producer's five phases

A producer is the streaming publisher — the `INSERT` for database people. Every record travels five phases:

1. **Serialize** the record.
2. **Partition** it.
3. **Accumulate** it into a batch for that partition.
4. **Compress** the finished batch (optional, and so often overlooked).
5. **Send** it via the sender thread.

```mermaid
flowchart TB
  subgraph P1["Inside the producer"]
    direction LR
    A[Serialize] --> B[Partition] --> C[Batch]
  end
  subgraph P2["On the wire"]
    direction LR
    D[Compress] --> E[Send] --> F[(Broker log)]
  end
  P1 --> P2
  classDef build fill:#4f46e5,stroke:#a5b4fc,color:#fff
  classDef ship fill:#0f766e,stroke:#5eead4,color:#fff
  classDef store fill:#334155,stroke:#94a3b8,color:#fff
  class A,B,C build
  class D,E ship
  class F store
```

**Batching is the biggest lever.** Tuning batch size to the shape of your data — 256 KB versus 2 MB at a time — produces dramatic jumps. A bursty microservice sending small frequent messages is not a CSV dump sending big wads; `batch.size` and `linger.ms` must match the arrival pattern.

**Compression is the overlooked lever.** Flip `compression.type` on the producer and broker storage can collapse like magic. It is fully transparent: consumers auto-detect and decompress, the consumer application never knows, zero recode or redeploy.

The beautiful part is that both help at **three layers at once**:

```mermaid
flowchart TB
  subgraph L1["Layer 1"]
    direction LR
    A[Producer] --> B[Broker leader]
  end
  subgraph L2["Layer 2"]
    direction LR
    C[Leader] --> D[Follower replicas]
  end
  subgraph L3["Layer 3"]
    direction LR
    E[Broker] --> F[Consumer fetch]
  end
  L1 --> L2 --> L3
  classDef build fill:#4f46e5,stroke:#a5b4fc,color:#fff
  classDef ship fill:#0f766e,stroke:#5eead4,color:#fff
  classDef sec fill:#b45309,stroke:#fcd34d,color:#fff
  class A,B build
  class C,D ship
  class E,F sec
```

Fewer, fuller, smaller batches mean less work on the produce path, the replication path, and the fetch path. One config change, three wins.

> [!WARNING]
> Compress on the **producer**, never the broker — broker CPU should organize and stream data. Keep the topic codec equal to the producer codec, or the broker decompresses and recompresses every batch. And benchmark all four codecs (gzip, Snappy, lz4, zstd) per topic: texty data and numeric data crown different winners.

**What that gave me:** producer tuning in one line — batch, compress, parallelize across partitions, in that order.

## Phase 3: The live demo — pricing durability

The talk's demo ran Kafka on Docker from a laptop: **4 brokers**, a proxy scraping JMX metrics up to a hosted dashboard, and the built-in perf-test tools doing the work. Docker is a genuinely good way to test a distributed system locally — multiple brokers, real replication, real leader elections.

```mermaid
flowchart TB
  subgraph C["Clients"]
    direction LR
    A[Producer perf-test] --> B[Consumer perf-test]
  end
  subgraph K["Docker cluster"]
    direction LR
    K1[Broker 1] --> K2[Broker 2] --> K3[Broker 3] --> K4[Broker 4]
  end
  subgraph M["Metrics"]
    direction LR
    J[JMX] --> P[Proxy] --> D[Dashboard]
  end
  C --> K --> M
  classDef build fill:#4f46e5,stroke:#a5b4fc,color:#fff
  classDef ship fill:#0f766e,stroke:#5eead4,color:#fff
  classDef sec fill:#b45309,stroke:#fcd34d,color:#fff
  class A,B build
  class K1,K2,K3,K4 ship
  class J,P,D sec
```

The tools deserve their reputation: `kafka-producer-perf-test` pushes exactly the size, shape and rate you specify; `kafka-consumer-perf-test` verifies **100% of what was sent arrived**. Speed test and smoke test in one — run it, kill a broker, watch leader elections pause some threads, then resume. No JMeter, no custom harness.

The script swept **message sizes 100 / 300 / 500 bytes** against **`acks` 0 / 1 / all**, 2M messages each, 15-minute topic retention, one result line per run. The headline result (demo numbers, laptop hardware):

| Message size | acks | Produce | Consume |
|---|---|---|---|
| 300 B | 0 | 27 MB/s | — |
| 300 B | 1 | 17 MB/s | 52 MB/s |
| 300 B | all | 6 MB/s | — |
| 500 B | all | 13 MB/s | — |

<figure><img src="posts/img/inside-a-kafka-benchmark/durability.svg" alt="Bar chart: producer throughput falls from 27 MB/s with acks=0 to 17 MB/s with acks=1 and 6 MB/s with acks=all" loading="lazy"><figcaption>Same messages, three acks settings: full durability ran at about a quarter of the speed</figcaption></figure>

```mermaid
flowchart TB
  subgraph W["Write path"]
    direction LR
    P[Producer] --> L[Leader]
  end
  subgraph R["Replication"]
    direction LR
    F1[Follower 1]
    F2[Follower 2]
  end
  L --> F1
  L --> F2
  L -. acks=1 .-> ACK([Ack returns])
  F2 -. acks=all: full ISR .-> ACK
  classDef build fill:#4f46e5,stroke:#a5b4fc,color:#fff
  classDef ship fill:#0f766e,stroke:#5eead4,color:#fff
  classDef store fill:#334155,stroke:#94a3b8,color:#fff
  classDef good fill:#15803d,stroke:#86efac,color:#fff
  class P build
  class L ship
  class F1,F2 store
  class ACK good
```

**That drop, 27 → 17 → 6 MB/s, is the cost of durability.** Full durability ran at roughly a quarter of fire-and-forget throughput. Not an argument against durability — an argument for choosing it per topic, based on what the data is worth. Payments pay the price; clickstream you can replay maybe does not.

Message-size notes worth keeping: hundreds of bytes to low KBs is normal; schema-registry formats (Avro, Protobuf, JSON Schema) shrink messages a lot versus raw JSON or XML; and the largest messages in the wild — 80 MB at one insurance company — work, but drag the whole system. Compression ratio also improves with batch fullness: 500-byte messages in ~1000-record batches compressed better than smaller ones.

The operational recommendation: **keep a benchmark app you can fire at your cluster anytime**, retain data 15 minutes, keep the metrics, compare over time. Essential before upgrades and when onboarding new producers — new workload you cannot isolate is the most common way production performance quietly dies.

**What that gave me:** durability as a priced decision, and a benchmark habit instead of a benchmark event.

## Phase 4: Consumers and partitions

A consumer is the subscriber. It **fetches batches**, never one event at a time, processes them, **commits the offset**, and asks for the next batch:

```mermaid
flowchart TB
  subgraph F["Fetch loop"]
    direction LR
    A[Fetch batch] --> B[Process] --> C[Commit offset]
  end
  C --> D([Next batch])
  classDef build fill:#4f46e5,stroke:#a5b4fc,color:#fff
  classDef good fill:#15803d,stroke:#86efac,color:#fff
  class A,B,C build
  class D good
```

**Partitions are the unit of scalability — and a design-time decision.** Once a topic is created, changing partition count is painful and reducing it is impossible. The guidance: start with **1 partition**, then **4 or 12**, then **32** for heavy elastic scale like month-end payday on Kubernetes. Rarely more — a single partition already moves a lot of data.

**Consumers scale up to the partition count, never beyond:**

```mermaid
flowchart TB
  subgraph T["Topic: 4 partitions"]
    direction LR
    P1[P1] --> P2[P2] --> P3[P3] --> P4[P4]
  end
  subgraph G["Consumer group"]
    direction LR
    C1[Consumer A] --> C2[Consumer B]
  end
  T --> G
  G --> X([Scale to 4 at burst])
  classDef ship fill:#0f766e,stroke:#5eead4,color:#fff
  classDef build fill:#4f46e5,stroke:#a5b4fc,color:#fff
  classDef good fill:#15803d,stroke:#86efac,color:#fff
  class P1,P2,P3,P4 ship
  class C1,C2 build
  class X good
```

Run fewer consumers than partitions normally; scale toward one-per-partition for bursts. Extra consumers beyond the partition count poll forever with nothing assigned — warm standbys at best.

Rules of thumb from the talk, TLS on, modest hardware — treat as a floor, not a ceiling:

- **~45 MB/s produce per broker.** Three brokers, roughly 135 MB/s. Double without TLS.
- **Consumers run 3–5x faster than producers.** 135 MB/s produce implies roughly 400–600 MB/s consume capacity.

Consumer JMX is overwhelming — over a hundred broker metrics, instrumented to death. The key ones: **fetch latency, fetch size, commit latency**, watched for outliers against the trend. And `records-lag-max` per group: rising lag means consumers are not keeping up, which is where tail latency is born.

**What that gave me:** partition count as arithmetic done once, carefully, at design time — not a knob to twist later.

## Phase 5: Tail latency at scale

The second reference goes deep on the 99th percentile: the occasional slow consumer after everything is tuned. End-to-end latency — `send()` to `poll()` — has five components:

1. **Produce time** — batching inside the producer.
2. **Publish time** — network, broker queueing, log append. Under load, **queueing dominates**.
3. **Commit time** — replication to the slowest in-sync follower.
4. **Catch-up time** — the consumer draining messages it was behind. Aim for zero; chronic lag makes latency unbounded.
5. **Fetch time** — the consumer's fetch round trip.

```mermaid
flowchart TB
  subgraph P["Producer side"]
    direction LR
    A[1 Produce] --> B[2 Publish] --> C[3 Commit]
  end
  subgraph C2["Consumer side"]
    direction LR
    D[4 Catch-up] --> E[5 Fetch] --> F([poll returns])
  end
  P --> C2
  classDef build fill:#4f46e5,stroke:#a5b4fc,color:#fff
  classDef ship fill:#0f766e,stroke:#5eead4,color:#fff
  classDef sec fill:#b45309,stroke:#fcd34d,color:#fff
  classDef good fill:#15803d,stroke:#86efac,color:#fff
  class A,B,C build
  class D sec
  class E ship
  class F good
```

Three experimental findings (9 brokers, replication factor 3, three availability zones, TLS, `acks=all`) that changed how I tune:

- **`linger.ms` 0 → 5 ms cut producer requests from ~2,800 to ~1,100 and dramatically improved p99.** A tiny artificial delay buys far better batching. Latency tuning is not always "send sooner."
- **90 → 900 producers: median latency +60%, p99 tripled.** More producers meant worse per-producer batching, request bursts, brokers at ~100% CPU. Fixes: better batching per producer, a fan-in proxy, or more brokers.
- **All consumers in a group send offset commits and heartbeats to one coordinator broker.** More consumers plus a short commit interval quietly loads that one broker.

<div class="fig-pair">
<figure><img src="posts/img/inside-a-kafka-benchmark/linger.svg" alt="Bar chart: linger.ms 5 cut producer requests from about 2,800 to about 1,100" loading="lazy"><figcaption>Waiting 5 ms more than halved the request count</figcaption></figure>
<figure><img src="posts/img/inside-a-kafka-benchmark/producers.svg" alt="Bar chart: going from 90 to 900 producers raised median latency 1.6 times and p99 latency 3 times" loading="lazy"><figcaption>Ten times the producers, three times the p99</figcaption></figure>
</div>

```mermaid
flowchart TB
  subgraph B["90 producers"]
    direction LR
    A[Full batches] --> B1[Calm brokers]
  end
  subgraph A2["900 producers"]
    direction LR
    C[Tiny batches] --> D[Request bursts] --> E[p99 triples]
  end
  B --> A2
  classDef good fill:#15803d,stroke:#86efac,color:#fff
  classDef bad fill:#b91c1c,stroke:#fca5a5,color:#fff
  class A,B1 good
  class C,D,E bad
```

Also watch **head-of-line blocking** (one huge request stalls everything behind it) and **micro-bursting** (many low-rate clients coincidentally firing together). Hard latency guarantees are impossible; design for p95–p99 targets.

**What that gave me:** when p99 spikes, I now ask "which of the five components grew?" instead of reaching for a config.

## Phase 6: The white paper's config playbook

The first reference is a tuning white paper organized by the four goals. Its defaults date from the Kafka 2.5 era — Phase 7 flags what changed — but the structure is still the cleanest I know. Condensed:

<details><summary>Step by step: configs by goal</summary>

**Throughput**
- Producer: `batch.size` 100,000–200,000 (default 16,384), `linger.ms` 10–100 (default 0), `compression.type=lz4`, `acks=1`, raise `buffer.memory` when partitions are many.
- Consumer: `fetch.min.bytes` ~100,000 (default 1); multiple consumers per group, up to partition count.
- Partitions: enough to use every broker; even key distribution so no partition is hot.

**Latency**
- Producer: `linger.ms=0`, `compression.type=none` (saves CPU; a good codec can still win via less network), `acks=1`.
- Consumer: `fetch.min.bytes=1` with `fetch.max.wait.ms` bounding the wait.
- Broker: raise `num.replica.fetchers` (default 1) if followers cannot keep up — many partitions slow replication, which slows commits, which raises end-to-end latency.
- Streams: local state stores and topology optimization beat per-record remote lookups.

**Durability**
- Topic `replication.factor=3`; `auto.create.topics.enable=false` so you control every topic; internal topics (`__consumer_offsets`, Streams changelogs, transaction log) replicated too.
- Producer: `acks=all`, `enable.idempotence=true`, `delivery.timeout.ms` set to how long a message stays valid.
- Broker: `min.insync.replicas=2`, `unclean.leader.election.enable=false`, `broker.rack` for rack/AZ awareness; leave flush settings to the OS page cache except for ultra-low-throughput critical topics.
- Consumer: `enable.auto.commit=false`, commit after processing; `isolation.level=read_committed` for exactly-once.

**Availability**
- `min.insync.replicas=1` and `unclean.leader.election.enable=true` trade durability for faster recovery — choose consciously.
- More partitions means longer leader-election recovery; factor that into partition counts.
- Consumer: lower `session.timeout.ms` to detect failures faster, balanced against soft failures from slow processing or GC pauses (`max.poll.interval.ms`, `max.poll.records`).
- Streams: `num.standby.replicas` ≥ 1 so state restores from a checkpoint, not a full replay.

**Benchmarking method:** baseline with defaults; mock data that looks like production (never zero-padded if testing compression); scale one producer per server upward, same for consumers; change one config group at a time; monitor load (`BytesInPerSec`, `BytesOutPerSec`, request time by type), bottleneck drill-down (`RequestQueueTimeMs` = CPU/threads, `LocalTimeMs` = disk, `RemoteTimeMs` = network), replication health (`UnderReplicatedPartitions` must be 0), and consumer lag.

</details>

**What that gave me:** a checklist organized by goal instead of an alphabetical config dump.

## Phase 7: What changed since the talk — Kafka 4.x and Strimzi 1.x

The talk predicted ZooKeeper's removal "by end of this year." It landed, and then some:

```mermaid
flowchart TB
  subgraph T1["2022: the talk"]
    direction LR
    A[ZooKeeper demo] --> B[KRaft promised]
  end
  subgraph T2["Since then"]
    direction LR
    C[Kafka 3.3: KRaft ready] --> D[Kafka 4.0: ZooKeeper gone]
  end
  T1 --> T2 --> E([Today: Kafka 4.x, Strimzi 1.x])
  classDef sec fill:#b45309,stroke:#fcd34d,color:#fff
  classDef ship fill:#0f766e,stroke:#5eead4,color:#fff
  classDef good fill:#15803d,stroke:#86efac,color:#fff
  class A,B sec
  class C,D ship
  class E good
```

- **ZooKeeper is gone.** Kafka 3.3 (late 2022) shipped production-ready KRaft; Kafka 4.0 removed ZooKeeper entirely. Strimzi is KRaft-only since 0.46, and the 1.x line uses the `v1` API. The demo's ZooKeeper container is a historical artifact.
- **Producers are durable by default** since Kafka 3.0: idempotence on, `acks=all`. The demo's `acks` sweep is now an opt-*out* of safety. Idempotent producers keep ordering with up to 5 requests in flight.
- **zstd** — the fourth codec the talk could not name — is now the best general default to test first; lz4 still wins pure speed.
- **Sticky partitioner** (default since 2.4) batches keyless records far better than old round-robin, directly helping the many-producers case.
- **Next-gen consumer group protocol** (GA in 4.0) rebalances faster; **share groups** (production-ready in 4.2) decouple consumer parallelism from partition count for queue-like workloads.
- **Still verbatim:** five producer phases, batching's three-layer win, transparent compression, `min.insync.replicas=2` + RF=3 + `acks=all`, the metrics drill-down, the benchmark method. The 45 MB/s rule is a 2022-era floor — modern NVMe hardware clears it; measure your own.
- **On Strimzi:** broker configs in the `Kafka` custom resource, per-topic settings in `KafkaTopic` resources, rack awareness across AZs, Prometheus JMX exporter for the dashboard, and benchmark clients run inside the cluster where real clients live.

## Run it yourself

```terminal
$ kafka-producer-perf-test.sh --topic benchmark-512b --num-records 2000000 --record-size 512 --throughput -1 --producer-props bootstrap.servers=<brokers> acks=all linger.ms=5 batch.size=131072 compression.type=lz4 --print-metrics
$ kafka-consumer-perf-test.sh --bootstrap-server <brokers> --topic benchmark-512b --messages 2000000 --threads 1 --print-metrics
```

Vary one thing at a time — message size, `acks`, codec — and record MB/s produced, MB/s consumed, and p99 per run. That table is your baseline. Re-run it after upgrades and new-client onboarding.

## If this comes up in an interview

- **"Producer throughput comes from batching, compression, and partition parallelism — not thread count."**
- **"Bigger batches help three times: producer to broker, broker to broker, broker to consumer."**
- **"`linger.ms` trades a few milliseconds for much fuller batches — 0 to 5 ms more than halved request count and dramatically improved p99 in published tests."**
- **"Compression is free for consumers. Always compress, on the producer, never the broker. Expect 2–8x smaller."**
- **"`acks` is the speed-versus-durability dial. Production standard: `acks=all`, RF=3, `min.insync.replicas=2` — survives two broker losses, fails loudly otherwise."**
- **"Partitions are decided at topic creation and are painful to change. Start 1, then 4 or 12, 32 for big elastic scale."**
- **"Consumers scale to the partition count and no further."**
- **"End-to-end latency has five parts: produce, publish, commit, catch-up, fetch. Rising consumer lag means catch-up is growing without bound."**
- **"Kafka gives no hard latency guarantees. Durability first, then tune for p99."**
- **"Benchmark before and after: baseline with defaults, change one thing, re-measure. A benchmark you cannot re-run is an anecdote."**

## Lessons learned

- **Goals before configs.** Every tuning argument is really a goal argument.
- **Tune clients first.** Batching and compression beat broker heroics.
- **Price durability.** Know what `acks=all` costs on your hardware; choose per topic.
- **Partitions are forever.** Size them at design time, grow deliberately.
- **More clients is not more throughput.** Batching quality beats producer count.
- **Keep the baseline.** It turns "slow today?" into a five-minute check.

<details><summary>TL;DR</summary>

Decide the goal first (throughput, latency, durability, availability — durability decided before benchmarking). Producer throughput comes from batching, compression and partition parallelism; both batching and compression help at three layers, and compression belongs on the producer. `acks` prices durability: full durability cost roughly three quarters of fire-and-forget throughput in the demo, and RF=3 + `min.insync.replicas=2` + `acks=all` is the production recipe. Partitions are a design-time, one-way decision; consumers scale to the partition count. End-to-end latency has five components; small `linger.ms` improves p99, too many producers destroys it. Benchmark with the built-in perf-test tools, sweep one variable, keep the baseline re-runnable. Current Kafka is KRaft-only with durable producer defaults, zstd, and better rebalancing — the process has not changed.

</details>

## References

- The talk: [Benchmarking Apache Kafka](https://www.youtube.com/watch?v=33kFeFkf3-I) (meetup recording, ~2022, with a companion demo repo on GitHub)
- White paper: *Optimizing Your Apache Kafka Deployment* — <https://www.confluent.io/resources/white-paper/optimizing-your-apache-kafka-deployment/>
- Blog: *Tail Latency at Scale with Apache Kafka* — <https://www.confluent.io/blog/configure-kafka-to-minimize-latency/>
- Book: *Kafka: The Definitive Guide* (the talk's recommended compression reference)
- Companion post: [Benchmarking Kafka: The Process Behind Tuning Producers, Consumers and Durability](post.html?p=kafka-performance-playbook)

These notes started as study material and turned into the process I actually run. If you benchmark Kafka — or you are preparing to talk about it in an interview — I would love to compare numbers. What does your baseline look like? Find me on [LinkedIn](https://www.linkedin.com/in/mohiadeen-ameer/) and tell me where your p99 goes.
