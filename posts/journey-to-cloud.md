"Modernize or perish" isn't just a slogan. At some companies it's a Monday standup topic. This is the story of how we took **60+ legacy Java applications** from hand-built WAR files on WebSphere to a proper pipeline, containers and **Azure Kubernetes Service (AKS)**, with security checks built in along the way.

If I had to sum up the work in one sentence: **we Googled a lot of YAML errors.**

<div class="stat-strip">
  <div><b>60+</b><span>legacy apps modernized</span></div>
  <div><b>Java 8 → 21</b><span>by way of 17</span></div>
  <div><b>~$800</b><span>per month in DB licensing saved</span></div>
  <div><b>5</b><span>automated checks before a release</span></div>
</div>

Moving to the cloud sounds like one job. It was really seven, and the cloud part came late:

<figure><img src="posts/img/journey-to-cloud/route.svg" alt="What moved, layer by layer. Build: scripts and JARs to Maven and Git. Release: manual deployments to Jenkins with security gates. App server: WebSphere to Open Liberty. Java: 8 to 17, then 21. Runtime: on-prem servers to Docker on AKS. Database: SQL Server to PostgreSQL. Files: NAS share to Azure Data Lake Storage." loading="lazy"><figcaption>Each row is covered in one of the phases below</figcaption></figure>

## Where we started

Many of our critical applications were more than a decade old. They had to be available around the clock, and they had **no build tool, no CI/CD, no automated tests and no code scanning**. Deployments failed because a component, a config file or sometimes the source code itself was missing.

Then came the big security scares: the Equifax breach, then Log4j 1.x. Upgrading one dependency across dozens of apps with no build system was slow and painful. That pain is what started the whole journey.

## Phase 1: A build we could trust

Every great journey starts with a single `pom.xml`.

Our builds could charitably be called "artisanal": custom scripts, JARs dropped into `/lib` by hand, and knowledge that lived in exactly one senior developer's head. We moved every app to **Maven** and put it in **Git**.

What that gave us:

- **One project layout** everywhere, so no more "where's the source folder?" archaeology.
- **Managed dependencies.** Patching a vulnerable library became a one-line change and a rebuild.
- **Repeatable builds** that didn't depend on whose laptop they ran on.

It wasn't glamorous, but nothing else could happen until it was done.

## Phase 2: One pipeline, with security inside it

Next we built **one reusable Jenkins pipeline** that any app could plug into. This is where DevOps became DevSecOps. Security stopped being an audit at the end and became a set of stages every build had to pass.

<figure><img src="posts/img/journey-to-cloud/pipeline.svg" alt="Pipeline from commit to production: Git checkout, Maven build and JUnit tests, then five gates: OWASP check, Nexus IQ, SonarQube, WhiteHat and image scan. Then a person approves with a change number, the artifact goes to Artifactory, and production can roll back to the last good version." loading="lazy"><figcaption>Each gate answers one question</figcaption></figure>

The checks overlap a little, but they look at different things. **OWASP Dependency-Check** and **Nexus IQ** look at code other people wrote. **SonarQube** and **WhiteHat** look at ours. The image scan, added once we had containers, looks at everything underneath.

After the checks, a person still approves the release and enters a change number. That number goes into Artifactory with the build, so for any version in production we could say what it was and which change it belonged to. It also gave us something we'd never had: a real **rollback**.

<details>
<summary>What the gates look like in a Jenkinsfile</summary>

A shortened version. Server names and credentials live in Jenkins, not in the file.

```groovy
pipeline {
  agent any
  tools { maven 'maven3' }
  stages {
    stage('Build and test') {
      steps { sh 'mvn clean verify' }
    }
    stage('OWASP check') {
      steps {
        dependencyCheck additionalArguments: '--scan ./', odcInstallation: 'DP'
        dependencyCheckPublisher pattern: '**/dependency-check-report.xml'
      }
    }
    stage('Nexus IQ') {
      steps {
        nexusPolicyEvaluation iqApplication: 'my-app', iqStage: 'build',
          iqScanPatterns: [[scanPattern: '**/*.war']]
      }
    }
    stage('SonarQube') {
      steps {
        withSonarQubeEnv('sonarqube') { sh 'mvn sonar:sonar' }
        timeout(time: 10, unit: 'MINUTES') {
          waitForQualityGate abortPipeline: true
        }
      }
    }
    stage('Approval') {
      steps {
        input message: 'Publish to Artifactory?',
          parameters: [string(name: 'changeNo', description: 'Change number')]
      }
    }
  }
}
```

</details>

> [!WARNING]
> A scan that can't fail the build is a report, not a gate. Check what your pipeline does when a scanner finds something, or when the scanner itself is down. If the answer is "logs it and carries on", nobody will read that log.

Across the 60+ applications, this cut build and deployment time and sharply reduced failures after a release.

```quiz
{
  "q": "Your app's own code is spotless, but it ships with an old Log4j. Which checks are built to catch that?",
  "options": ["SonarQube and WhiteHat static scans", "OWASP Dependency-Check and Nexus IQ", "JUnit tests"],
  "answer": 1,
  "why": "Dependency-Check and Nexus IQ compare your libraries with known vulnerabilities. Code scanners mostly look at the code you wrote yourself."
}
```

## Phase 3: WebSphere to Open Liberty

With Maven in place, we could finally leave traditional **WebSphere Application Server (WAS)**. There were three reasons:

1. **Java 8 was the ceiling.** At the time, traditional WAS went no further. Liberty did.
2. **WAS doesn't fit Kubernetes.** On Azure, traditional WAS runs on virtual machines, not on AKS, so it blocked everything we wanted to do next.
3. **Liberty is lighter.** It starts in seconds, loads only the features you list, and doesn't need a separate Deployment Manager server.

The steps are the same for every app: get it building with Maven, test it on the old server, add the Liberty plugin, write a `server.xml`, then run it and test again.

<details>
<summary>Step by step: the Maven plugin, server.xml and run commands</summary>

**1. Add the Liberty Maven plugin** to `pom.xml`:

```xml
<plugin>
  <groupId>io.openliberty.tools</groupId>
  <artifactId>liberty-maven-plugin</artifactId>
  <version>3.5.1</version>
  <configuration>
    <serverName>${serverName}</serverName>
    <configFile>${basedir}/src/main/liberty/config/server.xml</configFile>
    <bootstrapProperties>
      <default.http.port>${testServerHttpPort}</default.http.port>
      <default.https.port>${testServerHttpsPort}</default.https.port>
    </bootstrapProperties>
    <include>${packaging.type}</include>
  </configuration>
</plugin>
```

```xml
<properties>
  <app.name>${project.name}</app.name>
  <testServerHttpPort>8091</testServerHttpPort>
  <testServerHttpsPort>9445</testServerHttpsPort>
  <packaging.type>usr</packaging.type>
  <serverName>${app.name}Server</serverName>
</properties>
```

**2. Create `src/main/liberty/config/server.xml`.** Enable only the features the app uses. This version connects to SQL Server and reads credentials from environment variables instead of hard-coding them (more on that in Phase 6):

```xml
<server description="appName">
  <featureManager>
    <feature>servlet-3.1</feature>
    <feature>jsp-2.3</feature>
    <feature>jndi-1.0</feature>
    <feature>jdbc-4.0</feature>
  </featureManager>

  <httpEndpoint id="defaultHttpEndpoint" host="*"
      httpPort="${default.http.port}" httpsPort="${default.https.port}" />

  <library id="jdbcLib">
    <file name="/lib/mssql-jdbc.jar" />
  </library>

  <dataSource id="appDS" jndiName="jdbc/app_db">
    <jdbcDriver libraryRef="jdbcLib" />
    <properties.microsoft.sqlserver
        serverName="${env.DB_HOST}" portNumber="${env.DB_PORT}"
        databaseName="${env.DB_NAME}"
        user="${env.DB_USER}" password="${env.DB_PASSWORD}" />
  </dataSource>

  <webApplication id="app" location="app.war" contextRoot="/app" />
</server>
```

For a Spring Boot app with no datasource, the feature list can be just `servlet`, `jsp` and `jndi`.

**3. Run and test locally:**

```terminal
$ mvn clean install liberty:run
$ mvn liberty:stop
```

</details>

> [!TIP]
> Test the Maven build end to end on the *old* server before you touch Liberty. Then if something breaks, you know whether the build or the server caused it. There's more in my [guide to migrating from WAS to Liberty](https://medium.com/@mohiadeen-ameer/guide-to-migrate-java-applications-from-was-to-liberty-129cfff9d31d).

## Phase 4: Java 8 to 17, then 21

Leaving WebSphere meant we could finally leave Java 8. We went to **17** first and then to **21**.

The case for 21 came from one app that kept setting off CPU and memory alerts in Dynatrace. Before changing any code, I ran its integration tests on Java 8, 17 and 21 and watched each run in JConsole. **The code was the same every time. Only the Java version changed.**

<div class="fig-pair">
<figure><img src="posts/img/journey-to-cloud/java-heap.svg" alt="Heap in use at the end of the test run: Java 8 1.7 GB, Java 17 749 MB, Java 21 614 MB" loading="lazy"><figcaption>Less than half the heap after leaving Java 8</figcaption></figure>
<figure><img src="posts/img/journey-to-cloud/java-cpu.svg" alt="Last CPU reading of the test run: Java 8 6.9 percent, Java 17 9.5 percent, Java 21 1.8 percent" loading="lazy"><figcaption>Java 17 read higher than 8, and 21 much lower</figcaption></figure>
</div>

The heap result was the convincing one. At the end of the run the app was using **1.7 GB on Java 8 and 614 MB on Java 21**, and the JVM had set aside 1.4 GB instead of 2.4 GB. The CPU numbers are single readings taken at the end of each run, so I wouldn't promise anyone the same drop. The number of threads hardly changed.

It was a small experiment on one app, but it was enough to make the case, and the other projects picked up the upgrade after that.

## Phase 5: Docker enters the chat

Next we put everything in containers. The same image now ran in dev, staging and production. (Fewer surprises. Not *zero*. Let's be honest.)

```dockerfile
FROM open-liberty:kernel-slim-java17
COPY --chown=1001:0 server.xml /config/
RUN features.sh
COPY --chown=1001:0 target/*.war /config/apps/
RUN configure.sh
```

What we had to get right:

- **The base image**: full or `kernel-slim` Liberty, app by app. It also fixes the Java version, so a Java upgrade ships like any other change.
- **Layer order**, to get the most out of the build cache. `features.sh` installs the Liberty features, so it runs before the WAR is copied and isn't repeated for every code change.
- **Image scanning** in the pipeline, so known vulnerabilities were caught before production.
- **Developer buy-in.** Learning Docker is an investment, not a tax.

> [!TIP]
> Your first `docker build` will fail. So will your second. By the fifteenth you'll be a pro.

## Phase 6: Kubernetes on AKS

Docker gives you containers. Kubernetes lets you run hundreds of them without losing your mind. We picked **AKS** for scaling, for pods that restart themselves, and for config we could keep in Git.

<figure><img src="posts/img/journey-to-cloud/platform.svg" alt="One app on AKS: users reach a Service that spreads traffic over three Liberty pods. ConfigMaps and Secrets arrive as environment variables. The pipeline deploys with Helm. The app uses PostgreSQL for data and ADLS for files, and sends metrics and logs to Grafana." loading="lazy"><figcaption>A simplified view of one app on the cluster</figcaption></figure>

<details>
<summary>The Deployment manifest (example values)</summary>

```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: my-legacy-app-thats-now-cool
spec:
  replicas: 3
  strategy:
    rollingUpdate: { maxSurge: 1, maxUnavailable: 0 }
  selector:
    matchLabels: { app: legacy-but-modern }
  template:
    metadata:
      labels: { app: legacy-but-modern }
    spec:
      containers:
      - name: app
        image: myregistry.azurecr.io/my-app:1.4.2
        ports: [{ containerPort: 9080 }]
        resources:
          requests: { memory: "256Mi", cpu: "250m" }
          limits:   { memory: "512Mi", cpu: "500m" }
        readinessProbe:
          httpGet: { path: /health/ready, port: 9080 }
          initialDelaySeconds: 10
        livenessProbe:
          httpGet: { path: /health/live, port: 9080 }
          initialDelaySeconds: 30
```

</details>

Three settings in that manifest earned their place:

- **`resources`** limits stop one pod from eating a whole node (ask me how we learned that).
- **Readiness and liveness probes** tell Kubernetes the difference between "ready" and "stuck contemplating a `ClassNotFoundException`".
- **`maxSurge: 1, maxUnavailable: 0`** replaces pods one at a time, so users don't see an error because you changed a setting.

**Helm** let dev, staging and production share one chart instead of three copies of the YAML.

### Getting secrets out of the WAR file

Before Kubernetes, database passwords and service URLs lived in property files inside the app. Changing one meant a rebuild and a new deployment. With **ConfigMaps** and **Secrets** passed in as environment variables, a config change no longer needed a build, and access rules controlled who could read production credentials.

> [!WARNING]
> Base64 is **not** encryption. A security audit politely showed us that decoding our "encrypted" Kubernetes Secrets took exactly one terminal command. Back them with a real secrets manager, such as Azure Key Vault or HashiCorp Vault, and turn on encryption at rest for etcd.

## Phase 7: Moving the data

Apps are the easy part to move, because you can always deploy them again. Data needs more care.

### SQL Server to PostgreSQL

At the time, SQL Server Standard was costing us about **$800 a month** in licensing. PostgreSQL has no license fee. You still pay for compute, storage and backups on a managed service, but the licensing layer goes away.

> [!NOTE]
> Your number will depend on how many cores you license. As of January 2027, the US list price for SQL Server 2025 Standard is **$73 per core per month** on pay-as-you-go, with a four-core minimum, so it starts at about $292 a month. Buying it outright is $3,945 for every two cores. Check Microsoft's current price list before you build a business case on it.

| From (T-SQL) | To (PostgreSQL) |
|---|---|
| `SELECT TOP 10 …` | `… LIMIT 10` |
| `ISNULL(a, b)` | `COALESCE(a, b)` |
| `GETDATE()` | `now()` |
| Stored procedures in T-SQL | PL/pgSQL (mostly easy, sometimes painful) |

We moved the data with checksum validation, then ran `EXPLAIN ANALYZE` until our eyes glazed over, because PostgreSQL plans queries differently from SQL Server.

### NAS files to Azure Data Lake Storage

Databases get all the attention, but old apps keep a lot on file shares too. Ours sat on **NAS** storage, and we moved them to **Azure Data Lake Storage (ADLS)** with **AzCopy**, run from a Linux server that could see the share:

```terminal
$ wget -O azcopy.tar.gz https://aka.ms/downloadazcopy-v10-linux
$ tar xvf azcopy.tar.gz --strip-components=1
$ ./azcopy copy "/mnt/nas/reports" "https://<account>.blob.core.windows.net/<container>?<SAS-token>" --recursive --put-md5
```

> [!TIP]
> Copy early, then run `azcopy sync` just before the switch. The first copy takes as long as it takes while the apps keep running. The second only moves what changed. And treat the SAS token like a password: short-lived, and never in a script you commit.

## The unglamorous parts: watching it and locking it down

### Observability

- **Metrics:** Prometheus collected them from Liberty and Grafana showed them: heap, error rates, and how slow the slowest requests were.
- **Logs:** Promtail sent them to Loki. No more `kubectl logs` across 30 pods to find one stack trace.
- **Alerts:** if it wakes someone at 3 AM, it had better be worth waking up for.

### Security in the cluster

The pipeline checks what goes in. These controls limit what it can do once it's running:

- **Access:** developers could read production, and only the pipeline could change it.
- **Network policies:** pods couldn't talk to each other unless we allowed it. This caught several "wait, why is Service A calling Service C?" moments.
- **Pod security:** no root, no privilege escalation, read-only file systems where possible.
- **Images:** only scanned images from our own registry. No `random-image:latest` from Docker Hub in production.

## If I did it again today

1. **Prove it with one app first.** Take it all the way, with real users and real data, before choosing the platform for the rest.
2. **GitOps from day one**, with Argo CD or Flux. Git says what should be running, and the cluster follows.
3. **Sign what you build.** Generate a software bill of materials, sign the image with Sigstore, and let the cluster refuse anything unsigned.
4. **External Secrets Operator**, so Key Vault is the source of truth and nobody handles base64 by hand.
5. **OpenTelemetry** for metrics, logs and traces, instead of one agent per tool. Promtail reached end of life in March 2026, so for logs I'd use Grafana Alloy now.
6. **Go straight to the newest long-term Java release** the app server supports, rather than stopping at 17 on the way.

## Lessons learned

- **Fix the build before the platform.** Maven and a pipeline made every later step possible.
- **Put security in the pipeline.** A finding on the day you write the code is a small fix. The same finding in a yearly audit is a project.
- **Measure before you argue.** A few JConsole runs did more for the Java 21 upgrade than any slide could.
- **Don't forget the files.** Plan for file shares as early as you plan for the database.
- **Watch it from day one**, not after the first outage.

<details>
<summary>The whole journey on one screen (TL;DR)</summary>

Legacy WAR files → Maven and Git → one Jenkins pipeline with OWASP, Nexus IQ, SonarQube, WhiteHat and image scans, approval and rollback → WebSphere to Open Liberty → Java 8 to 17 to 21 → Docker → AKS with Helm, ConfigMaps and Secrets → SQL Server to PostgreSQL (about $800 a month saved) → NAS files to ADLS with AzCopy → Prometheus, Loki and Grafana → access rules, network policies and pod security.

</details>

---

Most of this journey happened before anything reached the cloud. By the time we got to Kubernetes, the apps built cleanly, tested themselves and ran on a server that fit in a container. That's what made the last step possible.

*Are you moving old Java apps to the cloud? I'd love to hear which part is hurting. Find me on [LinkedIn](https://www.linkedin.com/in/mohiadeen-ameer/).*
