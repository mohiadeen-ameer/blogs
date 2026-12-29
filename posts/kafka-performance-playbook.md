"How fast can Kafka go?" I used to answer that question the way most of us do: with a shrug and a config file. Then I watched a consumer group freeze for **30–60 seconds** during a routine pod scale-down, and I realized I had been tuning by folklore. This post is the benchmarking process I built out of that mess: how I measure Kafka now, what actually moves throughput and latency, and the answers I keep ready for interviews.

If I had to sum it up in one sentence: **benchmarking Kafka is a loop, not an event — pick a goal, measure a baseline, change one thing, measure again.**

<div class="stat-strip">
  <div><b>30–60s</b><span>consumer freeze that started this</span></div>
  <div><b>4</b><span>throughput levers, not one</span></div>
  <div><b>~45 MB/s</b><span>produce per broker, rule of thumb</span></div>
  <div><b>5</b><span>phases every record travels</span></div>
</div>

## The process at a glance

```mermaid
flowchart TB
  subgraph S1["1 · Decide"]
    direction LR
    A([Pick one goal]) --> B[Durability first]
  end
  subgraph S2["2 · Measure"]
    direction LR
    C[Baseline with defaults] --> D[Sweep one variable]
  end
  subgraph S3["3 · Learn"]
    direction LR
    E[Read the metrics] --> F[Tune clients first]
  end
  S1 --> S2 --> S3 --> G[Keep the baseline, re-run anytime]
  classDef build fill:#4f46e5,stroke:#a5b4fc,color:#fff
  classDef ship fill:#0f766e,stroke:#5eead4,color:#fff
  classDef sec fill:#b45309,stroke:#fcd34d,color:#fff
  classDef good fill:#15803d,stroke:#86efac,color:#fff
  class A,B build
  class C,D ship
  class E,F sec
  class G good
```

## Where I started

I run Kafka on Kubernetes with Strimzi, with Go producers and consumers around it. For a long time my "performance work" was copying config values from blog posts — a bigger `batch.size` here, a `linger.ms` there — and hoping. Two things exposed that:

1. **The freeze.** Every time our consumer pods scaled down, the whole consumer group stopped for 30–60 seconds. Partitions sat orphaned while work looked alive. (The full story is in Phase 5.)
2. **The interview question.** "How does your producer push 100k messages a second?" My honest answer was "about 800 goroutines." That is the concurrency knob. It is not a throughput strategy, and a good panel knows it.

Both times, the missing piece was the same: **I had never measured anything properly.** No baseline, no sweep, no numbers I could defend. So I went back to first principles and built the process below. Everything in this post is either something I run, something I measured, or clearly labelled as an illustrative example.

## Phase 1: Pick the goal before touching a config

Kafka has hundreds of configuration parameters. Tuning them without a goal is just rearranging deck chairs. There are four goals, and **you cannot maximize all four at once**:

| Goal | Typical workload | What you sacrifice |
|---|---|---|
| **Throughput** | Logging pipelines into S3 or search | Latency, some durability |
| **Latency** | "Next best offer" at point of sale | Throughput efficiency |
| **Durability** | Payments, anything financial | Speed |
| **Availability** | One cluster serving 150 apps | Some durability |

Before the performance goals come the **non-performance objectives**: durability, availability, ordering. If you are building a payment system, you have zero tolerance for lost or duplicated data. That decision comes first, and benchmarking happens inside it — never the other way around.

Two reality checks I now say out loud in design reviews:

- **Kafka is a general-purpose streaming engine, not a high-frequency-trading system.** A fast, durable producer lives in low double-digit milliseconds, roughly **20–30 ms**. Teens if you push hard. Sub-10 ms as a general promise is unreasonable, and "1 MB in 2 ms" needs specialized hardware.
- **Kafka gives no hard latency guarantees.** For payments, what matters is end-to-end processing time across the chain of services, not one producer's response time. State the goal as a percentile: "p99 end-to-end under 50 ms" is a sane target. Durability first, then tune latency.

**What that gave me:** every tuning conversation now starts with "which goal, and what are we trading away?" Half the config arguments die right there.

## Phase 2: Know the producer's five phases

A record travels from your code to the broker in five phases:

1. **Serialize** the record.
2. **Partition** it (key hash, or sticky batching for keyless records).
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

Throughput comes from four levers, and this is the sentence I keep ready:

> **Concurrency sets the ceiling; batching and compression decide how efficiently we hit it. Partition parallelism raises the ceiling itself.**

- **Concurrency** (goroutines, threads) sets how many produce paths run in parallel. 800 goroutines sending 800 tiny requests is fast but wasteful.
- **Batching** is the biggest efficiency win. `batch.size` (default 16 KB; 100–200 KB is a sane throughput range) plus `linger.ms` (default 0; 10–100 for throughput) means fewer, fuller requests. The right size depends on the shape of your data: a bursty microservice sending small frequent messages is not a CSV dump sending big wads.
- **Compression** — set `compression.type` on the producer and broker storage can collapse. Expect **2–8x reduction**. It is fully transparent: consumers auto-detect and decompress, your consumer code never knows. No recode, no redeploy.
- **Partition parallelism** — partitions are the unit of parallelism for producers, brokers and consumers alike.

The beautiful part: **batching and compression each help at three layers at once** — producer to broker, broker to broker during replication, and broker to consumer on fetch. One config change, three wins.

> [!WARNING]
> Compress on the **producer**, never the broker. Broker CPU should organize and stream data, not compress it. And keep the topic's codec the same as the producer's — a mismatch forces the broker to decompress and recompress every batch.

Which codec? There is no universal winner; it changes topic by topic with data shape. Texty data loves Snappy, numeric data often does better with zstd, lz4 is the speed pick, gzip is a CPU hog. **Benchmark all four per topic.** For a high-throughput topic, compression choice can be the single most important decision you make.

**What that gave me:** producer tuning stopped being guesswork. Batch, compress, parallelize — then prove it with the benchmark in Phase 4.

## Phase 3: Price your durability honestly

`acks` is the speed-versus-durability dial:

- **`acks=0`** — fire and forget. The producer never waits, never learns about loss. Fine for clickstream you can replay; silent data loss for anything else.
- **`acks=1`** — the leader writes locally and acknowledges. Faster, but a leader crash before replication loses the write.
- **`acks=all`** — the leader waits for all in-sync replicas. Strongest guarantee while at least one in-sync replica survives.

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

Here is the cost, from an illustrative laptop benchmark I studied (4 brokers, 300-byte messages, `min.insync.replicas=3`) — your hardware will differ, the shape will not:

| acks | Produce rate |
|---|---|
| 0 | 27 MB/s |
| 1 | 17 MB/s |
| all | 6 MB/s |

Full durability cost roughly **three quarters of the fire-and-forget throughput** in that run. That is not an argument against durability. It is an argument for choosing it deliberately, per topic, based on what the data is worth. Payments: pay the price. Clickstream: maybe don't.

The production recipe I use: **replication factor 3, `min.insync.replicas=2`, `acks=all`, idempotent producer on.** It survives two broker losses without losing committed data, and writes fail loudly instead of silently when a majority cannot acknowledge. Two related rules:

- **`min.insync.replicas` = RF − 1.** RF=3 means 2. Setting it to 3 means every broker bounce fails writes.
- **Since Kafka 3.0, the producer is durable by default** — idempotence on, `acks=all`. Idempotence means the broker dedupes retried batches by producer ID and sequence number: no duplicates, order preserved, even with up to 5 requests in flight. If you are on an older client, set it explicitly. And note the coupling: `acks=1` with idempotence on throws a config error at startup.

Under the hood this is the **ISR and high-watermark** contract: the in-sync replica set is who has caught up with the leader; the high watermark is the offset every ISR member has, and consumers only see data below it. `unclean.leader.election.enable=false` (the durability choice) means a new leader must come from the ISR — you trade availability for never resurrecting a leader that is missing committed data. Flip it to `true` only when uptime matters more than the last few messages.

```quiz
{"q": "RF=3, min.insync.replicas=2, acks=all. Two brokers die. What happens to writes?", "options": ["Writes continue to the surviving broker", "Every acks=all write fails until a second replica rejoins the ISR", "Writes succeed but are silently dropped"], "answer": 1, "why": "Only 1 replica is in sync, below the minimum of 2, so the leader rejects acks=all writes with not-enough-replicas. Reads still work where the survivor holds leadership. That loud failure is the durability contract working as designed."}
```

**What that gave me:** durability stopped being a vibe. It is a priced, per-topic decision with a known failure behavior.

## Phase 4: Benchmark like you mean it

Kafka ships its own benchmark tools in `bin/` — `kafka-producer-perf-test` and `kafka-consumer-perf-test`. They are rarely used and genuinely powerful. No JMeter, no custom harness. The producer pushes exactly the size, shape and rate you specify; the consumer verifies **100% of what was sent actually arrived**. It is a speed test and a smoke test in one: run it, kill a broker mid-run, watch leader elections pause some threads, then resume.

My process:

1. **Baseline with defaults first.** Know what the defaults are before you change them.
2. **Representative load.** Real message size (hundreds of bytes to low KBs is normal; schema-registry formats like Avro/Protobuf shrink messages a lot versus raw JSON). Clients where they normally run — not everything on a laptop if production is in the cloud. Mock data that looks like production: if you test compression with zero-padded payloads, you will measure a fantasy.
3. **Sweep one variable at a time.** Message size, then `acks`, then codec, then batch settings, then partition count. Record **messages/sec, MB/sec, and p50/p99 latency** per configuration.
4. **Measure latency at fixed rates below the maximum.** Latency from an unthrottled run is mostly queueing time. Find max throughput unthrottled, then measure latency at fractions of it.
5. **Benchmark the failure modes, not just the happy path.** Kill a broker under load. How deep is the throughput dip? How long to recover? What is the worst p99? Did every record land exactly once?
6. **Keep the benchmark.** Short retention (15 minutes is plenty), re-runnable anytime. Re-run it before upgrades and when a new team onboards producers — new workload you cannot isolate is the most common way production performance quietly dies. This is how you answer "is it slow today, or is this normal?" with a number instead of an opinion.

```terminal
$ kafka-producer-perf-test.sh --topic benchmark-512b --num-records 2000000 --record-size 512 --throughput -1 --producer-props bootstrap.servers=<brokers> acks=all linger.ms=5 batch.size=131072 compression.type=lz4 --print-metrics
$ kafka-consumer-perf-test.sh --bootstrap-server <brokers> --topic benchmark-512b --messages 2000000 --threads 1 --print-metrics
```

<details><summary>Step by step: the sweep loop I run</summary>

One fresh topic per run (topic deletion is asynchronous, so never reuse a name), one variable changed per iteration:

```bash
#!/usr/bin/env bash
# kafka-sweep.sh — producer/consumer benchmark matrix
# Usage: BOOTSTRAP=host:9092 ./kafka-sweep.sh
set -euo pipefail
SIZES=${SIZES:-"100 300 500"}
ACKS=${ACKS:-"0 1 all"}
CODECS=${CODECS:-"none lz4 zstd"}
NUM_RECORDS=${NUM_RECORDS:-2000000}

for size in $SIZES; do
  for acks in $ACKS; do
    for codec in $CODECS; do
      topic="bench-${size}b-acks${acks}-${codec}-$(date +%s)"
      kafka-topics.sh --bootstrap-server "$BOOTSTRAP" --create \
        --topic "$topic" --partitions 12 --replication-factor 3 \
        --config retention.ms=900000 --config min.insync.replicas=2
      echo "== size=${size}B acks=${acks} codec=${codec} =="
      kafka-producer-perf-test.sh --topic "$topic" \
        --num-records "$NUM_RECORDS" --record-size "$size" --throughput -1 \
        --producer-props bootstrap.servers="$BOOTSTRAP" \
          acks="$acks" compression.type="$codec" linger.ms=5 batch.size=131072
      kafka-consumer-perf-test.sh --bootstrap-server "$BOOTSTRAP" \
        --topic "$topic" --messages "$NUM_RECORDS" --threads 1
    done
  done
done
```

Record one line per run: size, acks, codec, MB/s produced, MB/s consumed, p99. That table is your baseline. Everything else in this post is commentary on it.

</details>

Rules of thumb to sanity-check your results against (TLS on, modest hardware — treat as a floor, not a ceiling):

- **~45 MB/s produce per broker.** Three brokers, roughly 135 MB/s. Double it without TLS.
- **Consumers run 3–5x faster than producers.** If produce redlines at 135 MB/s, expect 400–600 MB/s of consume capacity.

<figure><img src="posts/img/kafka-performance-playbook/capacity.svg" alt="Bar chart: about 135 MB/s produce versus 400 to 600 MB/s consume for a 3-broker cluster" loading="lazy"><figcaption>The rule of thumb as a picture: consume capacity is 3–5x produce</figcaption></figure>

**What that gave me:** numbers I can defend in a design review, and a baseline that turns "Kafka feels slow" into a five-minute check.

## Phase 5: Consumers, partitions, and the freeze

A consumer fetches **batches**, never one event at a time — efficient batching on the produce side pays off again here. It processes, commits the offset, asks for the next batch. Two rules govern scaling:

- **Partitions are a design-time decision.** Once a topic exists, changing partition count is painful, and you can never reduce it. Start small: **1 partition** for simple topics, **4 or 12** when you need scale, **32** for heavy elastic bursts like month-end payday. Rarely more — a single partition already moves a lot of data.
- **Consumers scale up to the partition count, never beyond.** Extra consumers poll forever with nothing assigned. On Kubernetes I run fewer consumers than partitions normally, then scale toward one-per-partition for bursts.

Consumer tuning mirrors the producer: `fetch.min.bytes` (default 1, latency-friendly; raise toward ~100 KB for throughput) and `fetch.max.wait.ms` bound the fetch. Commit offsets **after** processing, never before — commit-then-crash is how data silently disappears. And handle the poison pill: one malformed record must go to a dead-letter topic, not wedge the partition forever.

### The plot twist: my consumer group froze for a minute

Here is the incident from the top of the post. Memory pressure in our Go consumers meant a pod either OOMKilled or slowed past `max.poll.interval.ms`. Either way it missed heartbeats, the group coordinator declared it dead, and a rebalance fired. Our client library used the **eager** rebalance protocol: every consumer revoked all partitions and went through JoinGroup/SyncGroup — a **30–60 second stop-the-world** where partitions sat orphaned and job lock-heartbeats masked the damage, so dead work looked alive.

Three fixes, in order of impact:

1. **Cooperative rebalancing.** We migrated the Go client (Sarama to franz-go) so only partitions that actually move pause; everyone else keeps consuming.
2. **Graceful scale-down.** `terminationGracePeriodSeconds` plus a `preStop` hook gives a pod about **5 minutes** to finish its batch and commit offsets before SIGKILL. Scale-down must drain, never be instantaneous — and an HPA that scales consumers down aggressively will break exactly this.
3. **Static `group.instance.id`.** The coordinator holds a member's partitions for `session.timeout.ms`; the same member rejoining gets them back with **no rebalance at all**. Rolling restarts stop being group-wide events.

```mermaid
flowchart TB
  subgraph B["Before: eager rebalance"]
    direction LR
    A[Pod dies] --> B1[All consumers stop] --> C[30-60s freeze]
  end
  subgraph A2["After: cooperative + static IDs"]
    direction LR
    D[Pod restarts] --> E[Only moving partitions pause] --> F[Group keeps consuming]
  end
  B --> A2
  classDef bad fill:#b91c1c,stroke:#fca5a5,color:#fff
  classDef sec fill:#b45309,stroke:#fcd34d,color:#fff
  classDef store fill:#334155,stroke:#94a3b8,color:#fff
  classDef good fill:#15803d,stroke:#86efac,color:#fff
  class A,B1,C bad
  class D store
  class E sec
  class F good
```

Correlating traces and logs cut our mean time to recovery from **30+ minutes to under 5**. The lesson underneath all three: **rebalancing is a performance feature.** If you do not tune it, Kubernetes will tune it for you, at the worst moment.

```quiz
{"q": "Your topic has 12 partitions and 20 consumers in the group. What are 8 of them doing?", "options": ["Sharing partitions to double throughput", "Nothing — a partition goes to exactly one consumer, so they sit idle", "Acting as hot standbys that share the fetch load"], "answer": 1, "why": "In a classic consumer group a partition is assigned to exactly one member. Consumers beyond the partition count get no assignment and only help as warm standbys during failover. Scale partitions first, then consumers."}
```

**What that gave me:** consumer scaling became arithmetic (partitions first), and rebalances became something I design instead of something that happens to me.

## Phase 6: Tail latency, or why p99 is the real boss

End-to-end latency — `send()` to `poll()` — has five components:

1. **Produce time** — batching inside the producer.
2. **Publish time** — network, broker queueing, log append. Under load, **queueing dominates**.
3. **Commit time** — replication to the slowest in-sync follower.
4. **Catch-up time** — the consumer draining messages it was behind. Aim for zero: if consumers chronically lag, end-to-end latency is unbounded. Watch `records-lag-max`; rising lag is your earliest warning.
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

Three findings from published tail-latency experiments that changed how I tune (illustrative, but the direction is reliable):

- **`linger.ms` 0 → 5 ms cut producer requests from ~2,800 to ~1,100 and dramatically improved p99.** A tiny artificial delay buys far better batching. Latency tuning is not always "send sooner."
- **Going from 90 to 900 producers raised median latency ~60% and tripled p99.** More producers meant worse per-producer batching, request bursts, and brokers at ~100% CPU. Fixes: better batching per producer, a fan-in proxy, or more brokers. More clients is not more throughput.
- **All consumers in a group send offset commits and heartbeats to one coordinator broker.** More consumers plus a short commit interval quietly loads that one broker.

Also watch for **head-of-line blocking** (one huge request stalls everything behind it — remember the 80 MB messages some insurance system once pushed through Kafka; it worked, and it dragged everything) and **micro-bursting** (many low-rate clients coincidentally firing together).

**What that gave me:** a mental model for "p99 spiked" that points at a specific component instead of a shrug.

## Phase 7: The unglamorous parts — metrics, Strimzi, operations

You cannot benchmark what you cannot see. My shortlist:

- **Load:** `BytesInPerSec`, `BytesOutPerSec`, `MessagesInPerSec`, and request rate/time per type (Produce, FetchConsumer, FetchFollower).
- **Where request time goes:** `RequestQueueTimeMs` up means too few I/O threads or CPU-bound; `LocalTimeMs` up means slow disk; `RemoteTimeMs` up means slow network or fetch starvation; idle-percent metrics tell you how saturated the network and I/O threads are.
- **Replication health:** `UnderReplicatedPartitions` must be **0**. `IsrShrinksPerSec` thrashing outside a planned bounce means brokers are soft-failing.
- **Clients:** producer `io-ratio` / `io-wait-ratio` (both low means your own callbacks are the bottleneck), consumer `records-lag-max` per group.

On **Strimzi**, this maps cleanly: broker configs like `min.insync.replicas` and `auto.create.topics.enable=false` go in the `Kafka` custom resource; per-topic replication and partitions live in `KafkaTopic` resources; rack awareness spreads replicas across availability zones; the Prometheus JMX exporter gives you every metric above for Grafana. Run the benchmark clients **inside the cluster**, where your real clients run — representative location is part of representative load. And guard the platform: quotas so one noisy team cannot starve the cluster, ACLs per service principal, schema registered with compatibility enforced, dashboards and alerts from day one. The safe path should be the easy path: topic, user and ACLs as code.

Operational rules I keep taped to the wall:

- **Rolling upgrades:** one broker at a time, **zero under-replicated partitions between brokers** (URP is expected *while* a broker is down; the check that matters is after it rejoins the ISR). Pin the protocol, roll binaries, bump inter-broker protocol, message format last — that one is the point of no return.
- **KRaft quorum:** majority of controllers (2 of 3). Lose it and metadata decisions stop — no new topics, no leader elections — even though data keeps flowing on existing leaders. Dev clusters can combine controller+broker roles; production gets dedicated controllers so a broker incident never kills the metadata quorum.
- **Long retention:** tiered storage to S3 makes a topic effectively infinite and transparent to consumers — but price in S3 read latency for old data, KMS encryption, and ACLs before promising seven years.
- **Exactly-once boundary:** exactly-once holds *inside* Kafka. The moment you write to an outside system, that system needs its own idempotency.

## If this comes up in an interview

These are the questions I have actually been asked, with the shape of answer that works. Short, plain, concrete — say the mechanism, then the number.

**"How does your producer push 100k messages a second?"**
Four levers: concurrency sets the ceiling, batching (`batch.size` + `linger.ms`) and compression decide how efficiently we hit it, partition parallelism raises the ceiling. Goroutines alone would be 800 tiny requests — fast but wasteful.

**"How did you benchmark Kafka?"**
Built-in perf-test tools, production-like conditions, a sweep matrix over `acks`, batch size, codec and partition count, recording messages/sec, MB/sec and p50/p99 per configuration. Then the same run with a broker killed mid-flight, because happy-path numbers are only half the story.

**"min.insync.replicas=3, two brokers die — what happens?"**
First, spot the config smell: minISR should be RF − 1, so RF=3 means 2; minISR=3 fails writes on every bounce. With the sane RF=3/minISR=2 and two brokers dead, only one replica is in sync, so every `acks=all` write fails loudly while reads continue where the survivor leads. Reasoning from the numbers beats reciting.

**"Consumer lag is spiking. Diagnosis order?"**
Is lag growing or just noisy? Are consumers alive and rebalancing? Is one partition hot (key skew)? Did produce rate jump, or did processing slow (downstream dependency)? Is `max.poll.interval.ms` being breached by long processing? Lag is a symptom; find which of the five latency components grew.

**"How do you size partition count?"**
From target throughput divided by per-partition throughput, bounded by consumer parallelism you actually plan to run — and remembering it is a one-way door: you can add partitions, never remove them, and key-based ordering breaks across the change. Start small (1, 4, 12), grow deliberately.

One-liners worth memorizing:

- **"Concurrency sets the ceiling; batching and compression decide how efficiently we hit it."**
- **"Compress on the producer, never the broker. Consumers never know."**
- **"Durability first, then tune latency. Never the other way."**
- **"Consumers scale to the partition count and no further."**
- **"A benchmark you cannot re-run is an anecdote."**

## If I did it again today

The process above was learned across Kafka versions, so here is what current Kafka (4.x) and Strimzi (1.x) change — and what they do not:

- **ZooKeeper is gone.** Kafka 4.0 removed it; KRaft is the only mode, and Strimzi is KRaft-only too. The rolling ZooKeeper-to-KRaft migration is history for new clusters.
- **Durable producer defaults** (since 3.0) mean the `acks` sweep is now an opt-*out* of safety, not an opt-in.
- **zstd** is my default codec to test first; the sticky partitioner (default since 2.4) already batches keyless records better than the old round-robin.
- **Next-gen consumer group protocol** (GA in 4.0) rebalances faster and more stably, and **share groups** (production-ready in 4.2) finally decouple consumer parallelism from partition count for queue-like workloads.
- **Unchanged:** goals before configs, batching's three-layer win, the cost of durability, partitions as a design-time decision, and the baseline discipline. The tools got better; the process is the same.

## Lessons learned

- **Measure before you tune.** Every config copied without a baseline is folklore with a YAML accent.
- **Client config beats cluster config.** Producer and consumer tuning moves the needle more than broker tuning, almost every time.
- **Durability is a priced decision.** Know what `acks=all` costs on your hardware, choose per topic, and let writes fail loudly.
- **Rebalancing is a performance feature.** Cooperative protocol, graceful drain, static membership — or Kubernetes decides for you.
- **Benchmark the failure, not just the happy path.** A broker dying under load is a scenario, not a surprise.
- **Keep the baseline.** The benchmark you can re-run anytime is how "slow today?" gets a factual answer.

<details><summary>TL;DR</summary>

Pick one goal per topic (throughput, latency, durability, availability) with durability decided first. Producer throughput comes from concurrency, batching, compression and partition parallelism — batch and compress at the producer, where one change helps three layers. Price `acks=all` on your own hardware; RF=3 + `min.insync.replicas=2` + idempotent producer is the production recipe. Partitions are a design-time, one-way decision; consumers scale to the partition count. Benchmark with the built-in perf-test tools: baseline with defaults, representative load, sweep one variable, record msgs/sec, MB/sec and p99, then kill a broker and measure again. Keep that benchmark re-runnable forever. Watch `UnderReplicatedPartitions` (must be 0) and `records-lag-max`. On current Kafka you get KRaft-only, durable defaults, zstd, and better rebalancing — but the process has not changed.

</details>

That freeze taught me more than any config reference: Kafka performance is not a set of magic numbers, it is a measurement habit. If you run Kafka on Kubernetes — or you are preparing to talk about it in an interview — I would love to compare notes. What does your benchmark loop look like? Find me on [LinkedIn](https://www.linkedin.com/in/mohiadeen-ameer/) and tell me where your p99 actually goes.
