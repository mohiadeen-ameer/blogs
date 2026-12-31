Moving PostgreSQL off RDS onto CloudNativePG is the kind of project that looks like a data-copy problem and turns out to be an operations problem. The copy is the easy part to describe. The hard part is everything around it: failover you have actually timed, restores you have actually rehearsed, WAL that fills disks at the worst moment, sequences that collide during cutover, and CDC slots that do not survive the first failover after the move. **This is the playbook I would run, end to end, before trusting a fleet of databases to that move.**

If I had to sum it up in one sentence: **do not try to remove every unknown before a database migration; order the work so the worst case at each step is survivable.**

<div class="stat-strip">
  <div><b>5</b><span>phases, in risk order</span></div>
  <div><b>2</b><span>hops, one new system at a time</span></div>
  <div><b>&lt;20 s</b><span>both-write window to aim for</span></div>
  <div><b>1</b><span>query before promoting a former primary</span></div>
</div>

> [!NOTE]
> I built this playbook from a published large-scale migration account, linked at the end, plus my own CloudNativePG and Debezium failover testing. Where a number comes from that account, I say so. The checks marked "what I would add" are mine.

## The journey at a glance

```mermaid
flowchart TB
  subgraph S1["1 · Prove the target"]
    direction LR
    A([Can we operate it?]) --> B[Failover drills]
    B --> C[Backup restore]
  end
  subgraph S2["2 · Prove the economics"]
    direction LR
    D[Cost drivers] --> E[Worst-case range]
    E --> F([Worth moving?])
  end
  subgraph S3["3 · Move the data"]
    direction LR
    G[COPY] --> H[Logical sync]
    H --> I[Cutover]
  end
  subgraph S4["4 · Earn trust"]
    direction LR
    J[Validate] --> K[Watch CDC]
    K --> L[Rollback window ends]
  end
  S1 --> S2 --> S3 --> S4
  classDef build fill:#4f46e5,stroke:#a5b4fc,color:#fff
  classDef ship fill:#0f766e,stroke:#5eead4,color:#fff
  classDef sec fill:#b45309,stroke:#fcd34d,color:#fff
  classDef store fill:#334155,stroke:#94a3b8,color:#fff
  classDef good fill:#15803d,stroke:#86efac,color:#fff
  class A,B,C build
  class D,E,F ship
  class G,H,I sec
  class J,K store
  class L good
```

## Where we started

A real fleet is not one database. It is many RDS instances, some at terabyte scale, serving different products with different traffic shapes. The destination is CloudNativePG on Kubernetes, often in a different cloud. So the migration had two independent risks stacked on top of each other: **a cross-cloud data move** and **a new database platform the team had to operate for years**.

Most migration plans start with the data move because it feels like the project. The better order is the reverse. If the target platform turns out to be painful to operate, every hour spent perfecting replication is wasted. Worse, you discover it after the data has moved, when retreat is expensive.

That gives the first rule of the playbook:

> [!TIP]
> **Validate the destination before you validate the road.** A migration you can execute onto a platform you cannot operate is not a success. It is a slower failure.

## The decision rule: make the worst case survivable

The most useful idea in the source account is not a tool. It is a stopping rule for exploration. For every unknown, ask one question: **if this goes wrong here, are we still fine?**

- If yes, proceed with it still unknown and learn in a place where failure is cheap.
- If no, reshape the plan until the answer becomes yes.
- If reshaping is impossible, explore that one unknown first, and stop exploring as soon as the worst case is survivable.


```mermaid
flowchart TB
  A([Name the unknown]) --> B([If it fails, are we fine?])
  B --> C[Yes: proceed, learn cheap]
  B --> D[No: reshape the plan]
  D --> E([Survivable now?])
  E --> C
  E --> F[Explore only this unknown]
  F --> C
  class A,B build
  class C good
  class D,E sec
  class F store
  classDef build fill:#4f46e5,stroke:#a5b4fc,color:#fff
  classDef ship fill:#0f766e,stroke:#5eead4,color:#fff
  classDef sec fill:#b45309,stroke:#fcd34d,color:#fff
  classDef store fill:#334155,stroke:#94a3b8,color:#fff
  classDef good fill:#15803d,stroke:#86efac,color:#fff
  classDef bad fill:#b91c1c,stroke:#fca5a5,color:#fff
```

Notice what this rule does to meetings. It kills the two common failure modes of migration planning: the team that studies forever because something might go wrong, and the team that waves every risk away because the demo worked. Both are really arguments about feelings. The rule turns them into an engineering question with a finish line.

It also explains why the plan looks conservative in some places and aggressive in others. That is not inconsistency. That is risk placed where it can be afforded.

## Phase 1: Prove you can operate CloudNativePG

The first worst case to kill is simple: **the platform is too complicated for the team that has to run it at 3 a.m.**

Managed RDS hides a long list of operations. Self-hosting brings them back: failover, node replacement, disk growth, IOPS changes, minor and major PostgreSQL upgrades, backup, restore, certificate rotation, connection pooling, and the upgrade of the operator itself. The source team listed the operations it performed most often and most feared, built runbooks and tooling around them, and judged the platform by how those felt.

My version of that list, with the checks I would insist on:

| Operation | What to prove before migrating | Evidence I want |
|---|---|---|
| Planned switchover | Primary moves, pooler reconnects, writes resume | Timed drill, client-visible pause measured |
| Unplanned failover | Pod killed, node drained, zone lost | Separate timing for each; they are not the same event |
| Disk growth | Volume expands without downtime or manual surgery | Runbook executed by someone other than its author |
| IOPS change | Storage class or volume change path is understood | Cost and restart impact written down |
| Minor upgrade | Rolling update with no write outage beyond failover | One full cycle on a clone |
| Major upgrade | Logical replication or dump/restore path rehearsed | Timing on the largest database shape |
| Backup restore | Point-in-time recovery to a new cluster | Restore timed at real size, not on a toy |
| Operator upgrade | CRDs and operator roll safely | Rollback path if the new version misbehaves |
| Secret rotation | Database passwords and TLS certificates rotate | Applications survive without a flag day |
| Pooler behavior | Transaction pooling, prepared statements, session state | Known incompatibilities listed per application |

**What that gave us:** a platform decision based on operations the team actually performs, not on a feature matrix.

> [!WARNING]
> A pod-kill failover time is not a node-loss failover time, and neither is a zone-loss time. Measure all three separately. Headline numbers from the easiest failure are how migration plans lie to themselves.

### What I would add: the failover matrix

One failover drill is a demo. A matrix is evidence. Before the first production cutover I want timings for pod deletion, node drain, node loss, availability-zone loss, storage latency injection, and a network partition between instances. For each: time to detect, time to promote, time for the pooler and applications to reconnect, whether synchronous replication held, and what happened to in-flight transactions.

The same matrix should include the CDC consumer. A Debezium connector pointed at the read-write service sees a different failure than the application does, and logical decoding slots have their own survival rules, which I come back to near the end.

### What I would add: restore drills at real size

Backup success messages prove almost nothing. The only backup that matters is a restore someone has timed. Restore the largest database shape into a fresh cluster, replay WAL to a chosen timestamp, run application smoke queries, and record wall-clock time and the human steps involved. Repeat it after every material change to backup tooling. If restore takes longer than the business can tolerate, that fact belongs in the migration decision, not in a post-incident review.

## Phase 2: Prove performance with real traffic

The second worst case: **the target is slower than the source in a way tuning cannot fix.**

The source approach was pragmatic. Match the RDS instance size, copy real data, mirror real queries through a proxy, and watch the target under production-shaped load. Consistency of the mirrored copy did not matter for this experiment, because the question was performance, not correctness. What did matter was that the new proxy sat on the production path, so its monitoring and failure handling had to be production-grade.

That separation is the lesson: **know which property each experiment is testing, and only pay for that property.** A performance mirror does not need transactional consistency. A correctness rehearsal does not need production traffic volume. Mixing the two makes both slower and neither conclusive.

Checks I would add to the performance phase:

- **Planner statistics after bulk load.** A freshly copied table can have stale or missing statistics, and the first production queries pay for it with bad plans. Run `ANALYZE`, compare row estimates against the source for the top queries, and check `pg_stats` for the columns that drive joins.
- **Index build cost on the target.** Index size drives CPU and WAL generation during load. Measure it per database; it belongs in the tiering criteria later.
- **Buffer pool reality.** Read replicas only offload what the primary's cache was not already serving. If most reads hit shared buffers, replicas save little IOPS and add failover complexity, because any replica may become primary and must carry the write load.
- **Storage latency by zone and class.** Network-attached disks, local NVMe, and provisioned IOPS behave differently under checkpoint and WAL fsync pressure. Benchmark the exact storage class in the exact zones, including cross-zone replication traffic.
- **Connection behavior.** Count real connections through the pooler at peak, test pooler failover, and check whether applications depend on session-level features that transaction pooling breaks.

## Phase 3: Prove the money works, with ranges

The third worst case: **the migration succeeds technically and loses money.**

Precise cloud cost estimates for infrastructure that does not exist yet are usually false precision. The source team used ranges instead: identify the major cost drivers, identify the levers, and estimate best and worst cases. If even the best case does not save enough, stop. If even the worst case is acceptable, proceed. Precision is only needed in the narrow band where the decision flips.

For databases the drivers are predictable: compute nodes, storage capacity, provisioned IOPS and throughput, backup storage and retention, cross-zone and cross-cloud bandwidth, and the humans. That last one is the one spreadsheets forget.

**What I would add to the cost model:**

- **Labour and bus factor.** Who is on call for the database platform now, what does that rota cost, and what happens when the one person who understands the operator is on leave? Managed services sell exactly this insurance; price what you are replacing.
- **Compliance and audit.** Backups, encryption, access logging, and data-residency evidence that RDS provided by default now need owners and tooling.
- **The migration itself.** Dual-running both platforms for months, data-transfer charges, and the engineering time of every team whose database moves.
- **Exit cost.** What would it take to move back or move on? A platform decision with no exit is a different decision.

> [!WARNING]
> Distrust any cost comparison that prices one managed instance against one self-hosted node. A three-instance cluster needs three nodes across zones, backup storage, and the humans on call. If the spreadsheet has one node in it, the savings are invented.

> [!TIP]
> The best design is sometimes the one you never build. Ruling out read replicas early, because the cache already served the reads and every replica still had to survive promotion, removed a whole family of unknowns. Every option you decline is risk you do not have to manage.

## Phase 4: Move the data in two hops

With the target proven, the data move itself has a standard shape:

1. **COPY** the existing data to the target while capturing changes made after the copy starts.
2. **Sync** by applying those changes, then keep applying new ones until lag is small.
3. **Cut over** by flipping client endpoints to the target.
4. **Validate**, watch, and only then retire the source.

The source team split this into two hops: RDS to the destination cloud's managed PostgreSQL first, then to CloudNativePG. That looks like extra work until you see what it buys. The first hop isolates the cross-cloud problem. The second isolates the new-platform problem. When something broke, they knew which half of the world it belonged to.

That is the general principle: **never let two new systems fail at the same time if you can sequence them.** One new variable per step is slower on a whiteboard and faster in production.

```mermaid
flowchart TB
  subgraph H1["Hop 1 · Cross-cloud only"]
    direction LR
    A[RDS source] --> B[COPY + logical sync]
    B --> C[Managed Postgres, target cloud]
  end
  subgraph H2["Hop 2 · New platform only"]
    direction LR
    D[Managed Postgres] --> E[COPY + logical sync]
    E --> F[CloudNativePG cluster]
  end
  H1 --> H2
  class A,C,D store
  class B,E sec
  class F good
  classDef build fill:#4f46e5,stroke:#a5b4fc,color:#fff
  classDef ship fill:#0f766e,stroke:#5eead4,color:#fff
  classDef sec fill:#b45309,stroke:#fcd34d,color:#fff
  classDef store fill:#334155,stroke:#94a3b8,color:#fff
  classDef good fill:#15803d,stroke:#86efac,color:#fff
  classDef bad fill:#b91c1c,stroke:#fca5a5,color:#fff
```


### Preflight: the unglamorous checklist

Before the first COPY, I want a per-database inventory. Most migration surprises are sitting in this list, discoverable for free:

- PostgreSQL version, extensions and their versions, and whether each extension exists on the target image.
- Roles, grants, row-level security policies, and password hashes. Managed services restrict superuser access, so some of this cannot be copied the obvious way.
- Tables without primary keys. Logical replication needs a replica identity to apply updates and deletes; keyless tables are a classic silent problem.
- Large objects, which logical replication does not carry.
- Sequences, and who owns them. More on this below, because it bites during cutover.
- Triggers, rules, generated columns, and foreign keys that behave differently during bulk load.
- Collation and libc differences between source and target, which can corrupt index ordering assumptions.
- Long-running transactions and idle-in-transaction sessions that will block the sync or the cutover.
- Existing replication slots and CDC consumers on the source, and the WAL they retain.

### The WAL disk lesson

The best war story in the source account is about WAL, the write-ahead log. During COPY, the target generates WAL far faster than replicas and backup archiving can consume it. The WAL volume filled and the cluster crashed. Reducing to one instance with archiving off only moved the bottleneck: the archive step still ran per segment even when it sent data nowhere, capping WAL recycling while index builds generated more.

The fix was unglamorous: give the WAL disk far more room during migration than serving ever needs.


```mermaid
flowchart TB
  subgraph W1["WAL producers"]
    direction LR
    A[Bulk COPY] --> D[WAL volume]
    B[Index builds] --> D
    C[Catch-up apply] --> D
  end
  subgraph W2["WAL consumers"]
    direction LR
    D --> E[Replica replay]
    D --> F[Archive to object storage]
    D --> G[Recycling]
  end
  D --> H([Disk full: cluster crash])
  class A,B,C build
  class D sec
  class E,F,G ship
  class H bad
  classDef build fill:#4f46e5,stroke:#a5b4fc,color:#fff
  classDef ship fill:#0f766e,stroke:#5eead4,color:#fff
  classDef sec fill:#b45309,stroke:#fcd34d,color:#fff
  classDef store fill:#334155,stroke:#94a3b8,color:#fff
  classDef good fill:#15803d,stroke:#86efac,color:#fff
  classDef bad fill:#b91c1c,stroke:#fca5a5,color:#fff
```

Generalize that. **Migration-shaped load is not serving-shaped load.** Bulk copy, index builds, and catch-up apply all stress different resources than steady-state traffic. Size the target for the migration, then shrink it for serving, and rehearse the shrink as its own operation.

Also watch the source side. Logical replication slots retain WAL on RDS until the target confirms receipt. A stalled target quietly fills the source disk. Monitor slot lag and retained WAL on the source with the same seriousness as target lag, and set a kill switch: if retained WAL crosses a threshold, pause the migration before it becomes a source outage. The same applies to vacuum: a long COPY transaction can hold back cleanup and bloat the source tables everyone is still using.

## The plot twist: trading consistency for availability

The first cutover design was the textbook one: freeze writes, drain the remaining WAL, flip endpoints. It was safe and it cost 3 to 5 minutes of downtime, around 2 minutes at best. Multiplied across customers, that meant maintenance windows, coordination load on customer-facing teams, and some customers who could never agree to a window. The safe design had become the worst case.

So the team questioned an assumption: **is a lost update actually catastrophic here?**

Freezing exists to preserve ordering. Flip traffic before the old database's last changes arrive, and an older update can land after a newer one and overwrite it. But look at the data: most writes were inserts, which do not overwrite anything, and most updates were self-correcting, meaning a later write would repair a stale value. Only a small set of critical tables truly could not tolerate skew.

The second design flipped endpoints while WAL was still draining, creating a short both-write window, and guarded the critical tables by comparing timestamps when applying the trailing changes. The window lasted as long as the slower of WAL drain and service flip, mostly under 20 seconds. Equality checks on the guarded tables found no lost updates.

```mermaid
flowchart TB
  subgraph S1["Before cutover"]
    direction LR
    A[Writes to source] --> B[Logical sync]
    B --> C[Target catching up]
  end
  subgraph S2["Both-write window"]
    direction LR
    D[Endpoint flips] --> E[Writes to target]
    F[Trailing WAL drains] --> G[Guard critical tables]
  end
  subgraph S3["After"]
    direction LR
    H[Validate equality] --> I[Source read-only]
    I --> J[Retire source]
  end
  S1 --> S2 --> S3
  classDef build fill:#4f46e5,stroke:#a5b4fc,color:#fff
  classDef ship fill:#0f766e,stroke:#5eead4,color:#fff
  classDef sec fill:#b45309,stroke:#fcd34d,color:#fff
  classDef store fill:#334155,stroke:#94a3b8,color:#fff
  classDef good fill:#15803d,stroke:#86efac,color:#fff
  class A,B,C build
  class D,E ship
  class F,G sec
  class H,I store
  class J good
```

Three lessons hide in this move:

1. **Translate risk into product language.** "Possible lost updates in a 20-second window" means nothing to a customer team. "A message edited during the switch might briefly show its previous version" is a decision a human can make. Engineers who cannot translate risk do not get to trade it.
2. **Know your write shape.** Insert-heavy, self-correcting workloads can afford trades that ledger-like workloads cannot. The same design on a payments database would be reckless. There is no universal cutover pattern, only patterns matched to data.
3. **Guard the exception, not the rule.** Protecting every table costs the downtime you were trying to avoid. Protecting the few critical tables costs a timestamp comparison.

```quiz
{"q": "In a both-write cutover, what sets the length of the risky window?", "options": ["The size of the largest table", "The slower of WAL drain and service flip", "The number of replicas", "The backup retention period"], "answer": 1, "why": "Writes land on the target while trailing changes still drain from the source. The window ends when both the flip and the drain finish, so the slower of the two dominates."}
```

### What I would add: sequences, DDL, and deletes

The both-write window is where three quiet details decide whether the trade stays safe:

- **Sequences.** If both sides allocate IDs during the window, collisions follow. Sync sequences from the source's last value plus headroom, never from `MAX(id)` on the target, because values can be handed out and then rolled back or deleted, and `MAX(id)` would reissue them. Better: pre-allocate disjoint ranges or let only one side allocate during the window.
- **DDL freeze.** Schema changes during logical sync are a reliable way to break apply. Freeze DDL from COPY start to cutover end, and say so in the runbook where application teams will actually see it.
- **Deletes and tombstones.** A delete that drains late can resurrect or erase the wrong row version. Decide per table whether deletes are guarded like critical updates, and test it, because delete paths are where self-correcting assumptions go to die.

## Phase 5: Tier the fleet and learn in production order

A fleet of databases is not many copies of one problem. Data size drives COPY time and source IOPS. Index size drives target CPU and WAL. Source write rate decides whether apply can ever catch up. The source team drilled with different shapes, formed a theory of which dimension breaks what, then migrated quiet databases first and refined the theory with each one.

That loop found things no drill could: an application path issuing huge transactions that made conflict resolution far riskier, which became a new tiering criterion. **Production is the only environment that contains all the unknowns.** The skill is arranging to meet them on databases where meeting them is cheap.

My tiering scorecard for each database:

| Dimension | Why it matters |
|---|---|
| Data size | COPY duration, source IOPS, parked WAL |
| Index size | Target CPU, WAL generation during load |
| Write rate | Whether logical apply can catch up at all |
| Transaction size | Conflict risk in the both-write window |
| Keyless tables | Replica identity problems for updates and deletes |
| Extensions | Target image compatibility |
| CDC consumers | Slot behavior across cutover and failover |
| Customer sensitivity | Maintenance-window feasibility, blast radius |
| Rollback feasibility | Whether retreat is real or theoretical |

### Rollback is a deadline, not a button

Every cutover plan says "roll back if needed." Fewer say when rollback stops being possible. Once the target accepts writes the source never sees, going back means reconciling two diverging databases, which is a second migration under incident pressure. Name the point of no return in the runbook, put a clock on the validation window before it, and rehearse the rollback that exists before that point. After it, the honest plan is fix-forward, and everyone should know that before the flip.


```mermaid
flowchart TB
  A[Sync catching up] --> B[Cutover flip]
  B --> C[Validation window]
  C --> D([Point of no return])
  D --> E[Fix forward only]
  C -. on failure .-> R[Roll back to source]
  class A,B build
  class C sec
  class D bad
  class E store
  class R good
  classDef build fill:#4f46e5,stroke:#a5b4fc,color:#fff
  classDef ship fill:#0f766e,stroke:#5eead4,color:#fff
  classDef sec fill:#b45309,stroke:#fcd34d,color:#fff
  classDef store fill:#334155,stroke:#94a3b8,color:#fff
  classDef good fill:#15803d,stroke:#86efac,color:#fff
  classDef bad fill:#b91c1c,stroke:#fca5a5,color:#fff
```

### Validation that means something

Row counts are necessary and nowhere near sufficient. Before retiring a source I want: per-table counts, checksum or hash sampling on critical tables, sequence values compared, foreign-key integrity verified, top application queries returning equal results on both sides, and error-rate and latency dashboards compared against the pre-migration baseline. Equality checks on guarded tables are what turned the both-write trade from a hope into evidence.

## The unglamorous parts

**Observability.** Replication lag, slot retained WAL, apply errors, WAL disk headroom, checkpoint pressure, pooler saturation, and failover events need dashboards and alerts before the first production database moves, not after. The source team consciously deferred monitoring during exploration, which was right for that phase, and the deferral had an expiry date: production.

**Topology.** Enforce pod anti-affinity and topology spread by zone so replicas never share a zone, let alone a node. A cluster that survives a pod kill but not a zone loss is not highly available; it is highly available on paper.

**Ephemeral databases for CI.** One genuine advantage over RDS: spin up a throwaway cluster per pull request, restore a sanitized dataset from backup, run tests, destroy it on merge. Sanitized is the load-bearing word. Restoring production data into CI copies customer data into your least-controlled environment.

**Fleet operations.** A fleet of clusters needs templates, GitOps-managed configuration, version policy, and an upgrade cadence that does not depend on heroics. Decide how configuration drift is detected, how a bad operator version is rolled back fleet-wide, and how many clusters may upgrade at once.

**Security.** TLS everywhere including replication connections, secret rotation that applications survive, network policy that limits who can reach the database port, audit logging, and backup encryption with keys whose loss you have considered. Managed services made several of these defaults; self-hosting makes them decisions. Name the mechanisms: cert-manager for TLS issuance and rotation with `sslmode=verify-full` on clients, and an external secrets operator syncing credentials from the cloud secret manager so no password lives in Git.

**CDC and Debezium.** This is the part closest to my own work, and the part migration stories most often skip. A logical decoding slot does not travel with the data. During migration, downstream consumers either stay on the source until cutover and then swap to a new slot on the target, or they re-snapshot. Either way, plan the consumer's story explicitly: duplicate tolerance, delete handling, and what happens if the target fails over soon after cutover. I tested that last case myself: with slot synchronization on, failing over and then back too quickly lost the Debezium slot every time, and one non-default connector setting turned that into silent skipping. A freshly migrated cluster that fails over in its first week is exactly where that trap lives. The check is one query against `pg_replication_slots` before promoting a former primary again.

**Working with AI.** The source account is honest that AI tooling made exploration and fixes cheap, and equally honest that it over-engineers and can produce procedures nobody understands. My rule matches theirs: use it to explore faster, never to outsource understanding. The person on call owns the runbook, so the runbook has to fit in a human head.

## If I did it again today

- **Start with the operations list, not the migration tool.** The platform decision is the irreversible one.
- **Write the tiering scorecard before the first drill**, then let production revise it.
- **Treat WAL as a first-class resource** on both source and target, with alerts and a kill switch.
- **Decide the consistency trade per workload**, in product language, with the people who own the customer impact.
- **Name the point of no return** in every cutover runbook.
- **Plan CDC consumers as part of the migration**, including slot behavior on the first failover after cutover.
- **Restore-drill at real size** before the first production database moves, and on a schedule after.

## Lessons learned

- **Survivable beats known.** Order work so the worst case at each step is affordable, and exploration gets a stopping rule.
- **Validate the destination before the road.** Operating the platform is the long commitment; moving data is the short one.
- **One new variable per step.** Two hops look slower and debug faster.
- **Migration load is not serving load.** Size for COPY, index builds, and catch-up, then shrink.
- **Know your write shape.** Insert-heavy, self-correcting data can trade consistency for availability; ledgers cannot.
- **Translate risk into product terms.** Decisions get made in the language of customer impact.
- **Decline options on purpose.** Every feature you skip is a family of unknowns you never meet.
- **Production teaches what drills cannot.** Meet the unknowns on quiet databases first.
- **Rollback has a deadline.** Name it before the flip.
- **You cannot outsource understanding.** Tooling, AI included, is leverage only for people who know what to solve and what to let go.

<details>
<summary>TL;DR</summary>

Prove you can operate CloudNativePG before moving data. Prove performance with real traffic and cost with ranges, not false precision. Move data in two hops so only one new system can fail at a time. Size WAL for migration load. Question the write freeze: if writes are mostly inserts and self-correcting updates, a short both-write window with guarded critical tables can remove downtime entirely. Tier the fleet, learn on quiet databases, name the rollback deadline, validate with equality checks, and plan CDC slot behavior explicitly. At every step ask: if this goes wrong here, are we still fine?

</details>

This is the migration playbook I want beside me the next time a database has to move. The source account is [Migrating About 50 Postgres Databases from RDS to CloudNativePG](https://getstream.io/blog/rds-to-cloudnativepg-migration/), and the CloudNativePG documentation on [logical decoding slot synchronization](https://cloudnative-pg.io/docs/1.31/replication/#logical-decoding-slot-synchronization) covers the slot behavior I tested. If you have run a move like this, I would like to compare notes on LinkedIn: what was your both-write window, and what did you guard?


*Banner photo: [Elephant Herd](https://commons.wikimedia.org/wiki/File:Elephant_Herd_(118518279).jpeg) by Rohit Varma, [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/), cropped and duotone-treated.*
