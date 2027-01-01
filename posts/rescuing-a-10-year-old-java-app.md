For three or four weeks, a 10-year-old Java application we looked after kept falling over. It took file uploads from external systems, wrote them to PostgreSQL and produced reports for business users. Somewhere between **5 and 30 people** logged in at once was enough to bring it down. Simple reports timed out. The batch job ran for seven hours and then got into fights with the morning crowd.

If I had to sum up the work in one sentence: **nothing was wrong with the servers, and six things were wrong with how we used them.**

<div class="stat-strip">
  <div><b>23+ → 0</b><span>incidents per month</span></div>
  <div><b>7 h → &lt;15 min</b><span>batch job</span></div>
  <div><b>5–30 → 500+</b><span>concurrent users</span></div>
  <div><b>Same</b><span>server size</span></div>
</div>

A system that is down every day doesn't give you time for a grand redesign. So we worked in three waves: first stop the outages, then fix what caused them, and only then modernize.

<figure><img src="posts/img/rescuing-a-10-year-old-java-app/waves.svg" alt="Timeline of three waves. Days 1 to 3: close connections, raise the pool from 10 to 150, add a 5-minute query timeout. Weeks 1 to 4: move the app next to the database, start the batch when the file lands, split the table into monthly chunks, add an 8-year retention rule. Months 1 to 6: parallel processing, Kafka uploads, modular monolith, CI/CD." loading="lazy"><figcaption>The order mattered as much as the fixes</figcaption></figure>

## Where we started

The center of the problem was one table, `batch_data`. It had grown by about 50,000 rows a month for more than four years and had reached **2.4 million rows**. That isn't a big number for PostgreSQL. But the table had no partitions and no cleanup, and its index had grown to around 5 GB, more than the database could keep in memory.

Around that table we found six problems:

| # | What we found | What it did |
|---|---|---|
| 1 | Code opened database connections and never closed them | Connections piled up until new requests hung |
| 2 | The app and the database were in different data centers | Every SQL call paid 80–120 ms |
| 3 | The connection pool was capped at 10 | The 11th request waited, then timed out |
| 4 | Reports ran against the whole table | Some took more than 20 minutes |
| 5 | Every insert updated that 5 GB index | The batch took 7 hours |
| 6 | The batch ran into working hours | Deadlocks in the morning |

None of these is exotic. You've probably met most of them. What made the app so fragile was the way each one fed the next.

<figure><img src="posts/img/rescuing-a-10-year-old-java-app/cascade.svg" alt="Chain of events: a user runs a report, the 5 GB index doesn't fit in memory, the query holds its connection for 20 minutes or more, other requests use up the pool of 10, waiting threads fill the heap, the app runs out of memory" loading="lazy"><figcaption>One report was enough to start the chain</figcaption></figure>

This is also why no single fix would have saved us. Take the network. 50,000 calls at 100 ms each is about 1.4 hours of waiting. That's a lot of wasted time, but the batch ran for seven. Move the database next door, change nothing else, and you still have a very slow batch.

## Wave 1: Stop the outages (days 1–3)

The rule for the first three days was simple: small changes only, nothing that needs a redesign.

### Close the connections

The old code borrowed a connection, used it and moved on. Nobody gave it back.

```java
// Before: nothing ever closes conn
Connection conn = dataSource.getConnection();
PreparedStatement ps = conn.prepareStatement(sql);
ResultSet rs = ps.executeQuery();

// After: all three close, even when an exception is thrown
try (Connection conn = dataSource.getConnection();
     PreparedStatement ps = conn.prepareStatement(sql);
     ResultSet rs = ps.executeQuery()) {
    // read the results
}
```

Java has had try-with-resources since version 7. It's the least impressive change in this post, and the rest of wave 1 depended on it.

### Then raise the pool

```yaml
spring.datasource.hikari.maximum-pool-size: 150   # was 10
spring.datasource.hikari.minimum-idle: 20
spring.datasource.hikari.connection-timeout: 30000
spring.datasource.hikari.idle-timeout: 600000
```

> [!WARNING]
> Fix the leak before you touch the pool size. A bigger pool on top of a leak fails in exactly the same way. It just takes longer, and then it takes the database with it.

### Put a limit on slow queries

A report that has been running for five minutes isn't going to make anyone happy at minute twenty. We set the limit in the code and again in the database, in case some query didn't go through that code:

```java
ps.setQueryTimeout(300); // seconds
```

```sql
ALTER ROLE app_user SET statement_timeout = '5min';
```

One thing to watch if you copy this: the role setting applies to **every** statement that role runs, not only `SELECT`. If your batch job logs in as the same user, give it a role of its own.

What that gave us:

- **The outages stopped within 72 hours.** The reports were still slow, but a slow report no longer took everyone else down with it.
- **Room to think.** The next set of changes needed planning and a maintenance window, and you can't plan either in the middle of an outage.

## Wave 2: Fix the causes (weeks 1–4)

### Move the app next to its database

The app ran in one data center and its database in another. For a page that makes two queries, you'd hardly notice. For a batch making 50,000 calls one after another, it looks like this:

<figure><img src="posts/img/rescuing-a-10-year-old-java-app/wan.svg" alt="Bar chart: 50,000 sequential calls spend about 1.4 hours waiting on a 100 ms WAN and 50 seconds on a 1 ms LAN" loading="lazy"><figcaption>No database work in these numbers, only waiting</figcaption></figure>

We moved the app into the database's data center, and the round trip dropped below a millisecond. For the same problem in reverse, where a cloud migration added a network hop that hadn't been there, see [Journey to Cloud](post.html?p=journey-to-cloud).

### Start the batch when the file arrives

The batch started at 11 PM because that's what the schedule said. On a good night it finished at 6 AM, two hours before people logged in. With a few failures and retries it ran until 9 or 10, writing to the same table everyone was reading.

We replaced the clock with an event. The file arrives around 4 PM PST, at the end of the business day, and its arrival triggers an **Azure Function** that starts the work. If there's no file, nothing runs.

<figure><img src="posts/img/rescuing-a-10-year-old-java-app/schedule.svg" alt="Timeline from 4 PM to noon. Before: the batch runs 11 PM to 6 AM and on bad nights until 9 or 10 AM, overlapping users who start at 8 AM. After: it starts at 4 PM, takes under 15 minutes and has a window until 4 AM." loading="lazy"><figcaption>The small green bar is the whole job after the fixes</figcaption></figure>

Even before the job got faster, this gave it seven more hours before anyone logged in.

### Cut the big table into months

This was the change that made the biggest difference to the numbers. Look at how `batch_data` was used:

- Every row has a date, and rows are added but never updated.
- Reports always ask for a date range.
- Recent rows are read all the time, old ones hardly ever.
- Past a certain age, rows should go away.

That's time-series data, even if nobody had ever called it that. So we added the **TimescaleDB** extension to the PostgreSQL we already had and turned the table into a *hypertable*. To the application it's still one table. Underneath, each month is its own small table, called a chunk, with its own small index.

<figure><img src="posts/img/rescuing-a-10-year-old-java-app/chunks.svg" alt="Before: inserts, reports and deletes all hit one table of 2.4 million rows. After: inserts go to the current month, a report reads only the three months it needs, and retention drops the oldest month. Chunks older than three months are compressed." loading="lazy"><figcaption>Same rows, same SQL, far less to touch</figcaption></figure>

Inserts now update one small index that fits in memory. A quarterly report opens three chunks and skips the rest.

<details>
<summary>Step by step: the SQL we ran</summary>

**1. Convert the table**, existing rows included. We did this in a maintenance window:

```sql
CREATE EXTENSION IF NOT EXISTS timescaledb;

SELECT create_hypertable('batch_data', 'created_date',
    chunk_time_interval => INTERVAL '1 month',
    migrate_data        => TRUE);
```

**2. Compress anything older than three months.** Reports filter by department, so rows are grouped that way inside each chunk:

```sql
ALTER TABLE batch_data SET (
    timescaledb.compress,
    timescaledb.compress_segmentby = 'department',
    timescaledb.compress_orderby   = 'created_date DESC'
);

SELECT add_compression_policy('batch_data',
    compress_after => INTERVAL '3 months');
```

**3. Drop data past the retention limit:**

```sql
SELECT add_retention_policy('batch_data',
    drop_after => INTERVAL '8 years');
```

**4. Keep the monthly totals ready**, so reports don't add up raw rows every time:

```sql
CREATE MATERIALIZED VIEW monthly_batch_summary
WITH (timescaledb.continuous) AS
SELECT time_bucket('1 month', created_date) AS month,
       department,
       sum(amount)              AS total_amount,
       count(*)                 AS record_count,
       count(DISTINCT batch_id) AS batch_count
FROM batch_data
GROUP BY month, department;

SELECT add_continuous_aggregate_policy('monthly_batch_summary',
    start_offset      => INTERVAL '3 months',
    end_offset        => INTERVAL '1 month',
    schedule_interval => INTERVAL '1 day');
```

</details>

> [!NOTE]
> Two things to check before you try this on your own table. `create_hypertable` with `migrate_data` locks the table while it copies, so plan a window. And any primary key or unique index has to include the date column, or the conversion stops with an error.

What that gave us:

- **Reports** went from more than 20 minutes to under 2 seconds.
- **Storage** for the table went from about 7 GB to about 700 MB.
- **Cleanup became someone else's job**, and that someone is a nightly policy.

### Agree on when data can go

The retention policy is one line of SQL. Choosing the number isn't an engineering decision, though. We sat down with the business and agreed on **eight years**. Once that was settled, the database could enforce it, and nobody has to write a giant `DELETE` at the weekend.

```quiz
{
  "q": "Why is dropping an old monthly chunk so much cheaper than deleting the same rows from one big table?",
  "options": ["TimescaleDB deletes rows in parallel", "The chunk is its own table, so it's removed whole instead of row by row", "Compressed rows don't need indexes"],
  "answer": 1,
  "why": "A DELETE has to find each row, log it and leave dead rows for vacuum to clean up. Dropping a chunk removes the whole table and its index in one step."
}
```

## Wave 3: Stop it coming back (months 1–6)

By now the app was stable and quick. The third wave was about the next ten years.

### Process records in parallel

The batch handled one record, then the next, then the next. We moved it to `CompletableFuture` on Java 21 virtual threads:

```java
try (var executor = Executors.newVirtualThreadPerTaskExecutor()) {
    List<CompletableFuture<Void>> futures = records.stream()
        .map(r -> CompletableFuture.runAsync(() -> processRecord(r), executor))
        .toList();

    CompletableFuture.allOf(futures.toArray(new CompletableFuture[0])).join();
}
```

With this, the shorter trip to the database and the smaller indexes, the job went from **seven hours to under 15 minutes**.

> [!TIP]
> Virtual threads are nearly free. Database connections aren't. You can start 50,000 threads, but with 150 connections the other 49,850 wait in line, and some will hit the pool's 30-second timeout. Put a `Semaphore` around the database work and set it below the pool size.

### Take uploads off the request

Uploads used to be processed while the user waited. A large file would time out, the user would try again, and now the app was processing the same file twice.

Now the upload puts a message on a **Kafka** topic and returns `202 Accepted`. A consumer does the work and the user is told when it's finished. If something fails, the consumer retries and the user doesn't have to.

<figure><img src="posts/img/rescuing-a-10-year-old-java-app/upload.svg" alt="Before: the user waits for the whole file, times out, retries, and the file is processed twice. After: the user gets 202 Accepted at once, Kafka holds the event, a consumer processes the file and the user is notified." loading="lazy"><figcaption>The work takes as long as it takes, but nobody is stuck waiting for it</figcaption></figure>

### One application, clearer walls

We didn't split it into microservices. Batch, reports and users became separate modules with defined boundaries, in one application with one database. If a module ever needs to be deployed on its own, the line to cut along is already there.

### The unglamorous parts

- **Jenkins** builds and deploys, with Maven and Artifactory behind it.
- **JUnit** tests and **SonarQube** checks run before anything ships.
- **Nexus IQ** and **WhiteHat** scan the libraries and the running app for known problems.

None of it made a page load faster. It's there so the next connection leak has a chance of being caught before users find it.

## The system, before and after

<figure><img src="posts/img/rescuing-a-10-year-old-java-app/architecture.svg" alt="Before: users and files both go through a Java app in the West data center, which calls PostgreSQL in the East over a WAN at 80 to 120 ms. After: app and database are both in the East with under 1 ms between them, and files go through an Azure Function, Kafka and a consumer." loading="lazy"><figcaption>Green marks what changed</figcaption></figure>

| | Before | After |
|---|---|---|
| Incidents per month | 23+ | 0 |
| Concurrent users | 5–30 | 500+ |
| Page load | ~2 minutes | under 2 seconds |
| Report query | 20+ minutes | under 2 seconds |
| Batch job | 7 hours | under 15 minutes |
| `batch_data` storage | ~7 GB | ~700 MB |
| Server size | baseline | the same |

The last row is my favorite. It would have been easy to ask for bigger servers in week one. We'd have paid more every month to run the same leak.

## If I did it again today

1. **Work out the pool size instead of picking it.** 150 got us through, but today I'd start from the request rate and how long each connection is held, then check the total against the database's limit. I wrote that up in [Pool Sizing](post.html?p=connection-pool-sizing).
2. **Turn on HikariCP's `leakDetectionThreshold` on day one.** It logs the stack trace of any code that holds a connection too long, which beats reading ten years of code to find it.
3. **Batch the inserts.** Sending rows in groups with JDBC batching cuts the number of round trips, whichever data center you're in.
4. **Make the consumer idempotent from the start.** Kafka can deliver a message twice. A unique key per file and row means the second delivery does no harm.
5. **Use the newer TimescaleDB calls.** Since version 2.18, `add_columnstore_policy` replaces `add_compression_policy`. The old one is deprecated.

## Lessons learned

- **Stop the bleeding first.** Three small changes in three days bought us the time for everything else.
- **Look for the chain, not the culprit.** Six ordinary problems added up to one fragile system.
- **Do the multiplication.** 50,000 × 100 ms told us how much the network could explain, and how much it couldn't.
- **Look at how a table is used, not only how big it is.** 2.4 million rows was never the problem. Treating them all the same was.
- **Ask about retention early.** It's a short conversation, and it gets harder every year you put it off.

<details>
<summary>The whole rescue on one screen (TL;DR)</summary>

A 10-year-old Java app was going down 23+ times a month with 5–30 users. **Days 1–3:** close leaked connections, raise the pool from 10 to 150, cap queries at 5 minutes. **Weeks 1–4:** put the app in the same data center as the database, start the batch when the file arrives instead of at 11 PM, turn the 2.4-million-row table into a TimescaleDB hypertable with compression and 8-year retention. **Months 1–6:** parallel processing on virtual threads, Kafka for uploads, a modular monolith, CI/CD and scanning. **Result:** zero incidents, 500+ users, a 15-minute batch, same servers.

</details>

---

Old applications get a bad name, and some of them earn it. This one mostly needed someone to close its connections, move it closer to its data and stop asking it to read four years of history for a three-month report.

The full technical notes are on [GitHub](https://github.com/mohiadeen-ameer/Performance-Improvement-10years-Old-App).

*Have you rescued an old system without rewriting it? I'd like to hear what the first fix was. Find me on [LinkedIn](https://www.linkedin.com/in/mohiadeen-ameer/).*
