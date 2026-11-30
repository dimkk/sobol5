# Concurrent command observations

The frozen MODEL-02 case requires legal concurrent histories, compare-and-swap and admission fences. This campaign covers five command races at the domain-dispatcher and real SQLite WAL boundary. A second campaign below covers concurrent review publication. The external final-effect admission run and a common frozen subject are required for a complete MODEL-02 verdict.

| Race | Observation |
| --- | --- |
| Two orders at one revision | Exactly one creates an order and its criteria. The competing command gets a durable stale-revision receipt. |
| Same request before the first reply | Both workers receive the same canonical receipt. The store contains one operation and one order. |
| Source and fork | Both writes succeed in either order. The first durable graph contains only its own change, and the other branch retains its original graph. |
| Two allocations against one source and target revision | A single authorized transfer changes both wallets. At the first committed boundary before the reply, the independent reader checks actual stored credit and debit on separate branches and rechecks the same complete graphs after the stale contender. The other receipt is stale. The two branches retain 100 XTS minor units in total. |
| Owner revocation versus scoped command | The scoped caller authenticates before the first writer. The outcome depends on which transaction commits first. Revocation prevents an uncommitted caller from using its earlier authentication. |

The fixture uses its four frozen seeds and 32 schedules per seed. Each native worker owns a separate SQLite connection. A shared atomic clock timestamps invocation, post-authentication, writer entry, staging, commit and response. A third connection reads committed graph and receipt bytes before and after the winning commit. The response remains held while the next writer finishes. Both commit orders are exercised per race, with no sleep determining order. The generated source and target amounts, winner and stream schedule are reconstructed from each seed by the detached Python observer.

The actual Office subscription generator registers its listener before a controlled high-water read. Depending on the seed, the read occurs before or after the second commit. The observer checks exact native transaction and operation IDs, causal request, branch, ordered watermarks and receipt-only events. When a policy change invalidates a stream, it checks the terminal frame and a fresh authorized read and replay. The cross-worker harness delivers the process-local commit notification in the coordinator. The native 250 ms polling fallback remains active. The observations demonstrate durable delivery across the capture window and cannot distinguish an absent wakeup from a successful polling recovery.

The Python check independently enumerates serial histories, then compares native replies, durable receipts, graph membership, budgets and observed stream frames. Ten altered histories exercise the observer. The workflow saves both the raw evidence and detached review. Each history records the Git and product identities through the report, along with exact fixture, native Node and test hashes.

To reproduce, use the Node binary from the pinned demo-tools lock and link the checkout's two native packages under product/node_modules/@t3tools as shown in the workflow. Run concurrent-office.mjs with an output directory. Optional positional seed and sequence arguments reproduce a failed race. Run concurrent_observations.py on a complete campaign to check all seed/sequence pairs.


## Concurrent signed review

The managed producer and reviewer fixture stops at a native signed verdict before publication in Office. Its public key and Git objects accompany a consistent SQLite snapshot. Two independent worker connections then authenticate a sealed finalizer and an installation owner. Each issues an actual acceptance.record command at the same branch revision. A third connection observes the graph decision and complete receipts before the first commit, between commits and before either response returns.

Eight schedules cover accepted and repair verdicts, both writer orders and two competing owner inputs. A valid competing publication can win the compare-and-swap. A changed evidence ID that enters first receives EVIDENCE_INVALID and leaves the graph available for a valid finalizer. Each schedule checks the Ed25519 verdict, native worker identities, source Git bytes, actor-bound receipts and exactly one immutable decision. The test uses prepared native T3 projections. The installed final-effect campaign provides separate evidence for physical provider admission.

The scoped GitHub Actions artifact includes the eight raw histories, fixture output and the detached Python review. The temporary database and private fixture state stay on the runner.
