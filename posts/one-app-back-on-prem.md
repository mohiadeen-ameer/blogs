We moved a large set of old Java applications to **Azure Kubernetes Service (AKS)**, and almost all of them are still there. One isn't. It went to the cloud, its users noticed straight away, and we brought it back to **Red Hat OpenShift** in our own data center.

If I had to sum it up in one sentence: **we modernized the app beautifully and then lost to the speed of light.**

<figure><img src="posts/img/one-app-back-on-prem/hops.svg" alt="Three stages. On-prem: users, app and data in one network. On AKS: users reach the app over the WAN on every click, and the app reaches on-prem data over the WAN on every query. On OpenShift: users, app and data are back in one network." loading="lazy"><figcaption>The app barely changed. Its distance from everything else did</figcaption></figure>

This is a follow-up to [Journey to Cloud](post.html?p=journey-to-cloud), which covers how the apps got there.

## Where we started

The app was built for **intranet** users: people on the corporate network, in it all day, working with on-prem data. In the data center it was fast and nobody complained.

It went through the same steps as the others: Maven, Liberty, a container, then AKS.

## The plot twist: nothing was broken

After the move, pages that used to feel instant now lagged. There was no outage and no error to chase. The app was doing what it had always done, only from further away.

Every click now went from the corporate network to Azure and back. When someone uses an app dozens of times a day, a small delay each time adds up to a miserable experience.

It's worse for old apps because they're **chatty**. One page can make dozens of database calls, one after another, and each call pays for the trip again.

<figure><img src="posts/img/one-app-back-on-prem/chatty.svg" alt="Bar chart: with 20 ms added per database round trip, 1 call adds 20 ms, 10 calls add 200 ms and 40 calls add 800 ms" loading="lazy"><figcaption>The same 20 ms, paid once per call</figcaption></figure>

```quiz
{
  "q": "A page makes 40 database calls, one after another. The move adds 20 ms to each round trip. Roughly how much slower does the page get?",
  "options": ["About 20 ms", "About 200 ms", "About 800 ms"],
  "answer": 2,
  "why": "Each call waits for the one before it, so the delay is paid 40 times: 40 × 20 ms ≈ 800 ms."
}
```

Faster code doesn't fix this. Neither does a bigger pod. You can make fewer trips, or you can make the trip shorter.

## The pivot: bring that one app home

Making fewer trips meant rewriting how a decade-old app talked to its database. Making the trip shorter meant moving it. We moved it, **and only it**, to **OpenShift on internal infrastructure**. Everything else stayed on AKS.

OpenShift is built on Kubernetes, and that's what made this a move instead of a rewrite:

| Piece | What happened to it |
|---|---|
| Container image | Came along |
| Kubernetes manifests and Helm charts | Few changes |
| Pipeline | Few changes, new target |
| Certificates | Simpler: cert-manager from OperatorHub, with a Venafi issuer, renews them |
| The network trip | Gone |

Red Hat's support also mattered. It gave leadership the confidence to approve a step that, from the outside, looked like going backwards.

> [!NOTE]
> If you're planning the same move, check file permissions first. By default OpenShift runs your container as a random user ID in group 0, whatever `USER` says in the Dockerfile. Files the app needs to write must belong to group 0 and be group-writable. Copying with `--chown=1001:0`, as our Liberty images did, takes care of the group.

## How to spot an app like this early

We found out after the move. These questions would have told us before it:

- **Where are the users?** If they're all on the corporate network, every click crosses the WAN.
- **Where is the data, and is it moving too?** An app in one place with its data in another is the worst of both.
- **How many calls does one page make?** Count them in the logs. Multiply by the extra round trip.
- **How often do people use it?** A slow page once a week is an annoyance. Fifty times a day, it's the job.

If the multiplication comes out at a few milliseconds, go ahead. If it comes out near a second, you've just saved yourself a migration.

## If I did it again today

1. **Run a proof of concept over the real network**, with a real user at a real desk. It's the one change that would have caught this early.
2. **Measure the busiest page before and after**, and agree on what "too slow" means before anyone starts moving.
3. **Use GitOps with both clusters as targets**, so "which cluster?" is a setting and not a project.

## Lessons learned

- **Saving money and being fast are different goals.** Users don't care about the license savings if the app feels slow.
- **Kubernetes was the portable part, not the cloud.** We could move one app because we'd invested in Kubernetes rather than in services only one provider has.
- **One size doesn't fit all.** The cloud was right for almost every app. Don't let an "everything goes" rule force a bad fit.
- **Changing your mind is allowed.** It felt uncomfortable at first. Looking back, it was one of the best technical decisions we made.

<details>
<summary>The short version (TL;DR)</summary>

An intranet app moved to AKS and got slow, because its users and data were still on-prem and it made many small calls. We moved that one app to OpenShift in our own data center. The manifests, Helm charts and pipeline needed few changes because OpenShift is Kubernetes. The other apps stayed in the cloud. Next time: test over the real network before you move.

</details>

---

**The plan is a starting point, not a contract.** Moving one app back didn't undo the migration. It was the migration working as it should, with each app ending up where it runs best.

*Have you had to bring a workload home, or fought a latency problem like this? I'd love to hear about it. Find me on [LinkedIn](https://www.linkedin.com/in/mohiadeen-ameer/).*
