# Task 4C.2.5 — Remaining Storage Policy Proposals

## Executive summary

This document proposes resolutions for the seven policy areas still open in the Task 4C.2.4 decision register. Every proposal here is **RECOMMENDED, NOT OWNER APPROVED**. The production provider remains undecided. No provider guarantees, prices, credentials, or deployment configuration are assumed.

The recommendations preserve the seven policies already approved in Task 4C.2.4:

1. Idempotency replay window: 30 days.
2. Retain idempotency-key digest tombstones after replay expiry to prevent reuse.
3. Key syntax: 16–128 ASCII characters from `A-Z`, `a-z`, `0-9`, `.`, `_`, `~`, and `-`.
4. Reject invalid, empty, whitespace/control-containing, or repeated idempotency headers.
5. For concurrent identical requests, one operation runs; another waits at most five seconds, then receives 409 `upload_in_progress` and `Retry-After` if still pending.
6. Pending-operation grace period: 24 hours.
7. Missing-object reconciliation remains read-only and must not automatically set `Media.upload_status` to `missing`.

Current repository evidence remains the same: local filesystem writes, `Media.storage_path` and `public_url`, URL strings on content models, no storage abstraction or provider SDK, local Compose volume, and no Render persistent media configuration. Existing upload code writes a file before committing its metadata, so failures with uncertain commit outcomes must not trigger object deletion. No standalone Task 4C.2.5 design document was found in the repository; the current task request and Task 4C.2.4 register provide the design scope.

## Policy-by-policy proposals

### 1. Account deletion and tombstone retention

**Problem and unresolved decision**

The approved rule retains key-digest tombstones after the 30-day replay window. It does not say what happens when the owning account is deleted. Keeping a direct `owner_user_id` foreign key could block user deletion or retain a direct association. Deleting the operation row could allow the same key to be accepted again if that principal can later be represented again.

**Technical recommendation — not approved**

Keep the tombstone but remove direct account linkage after account deletion. Store a non-reversible, purpose-specific principal-scope digest alongside the idempotency-key digest and endpoint scope. Use an explicitly managed HMAC key distinct from JWT signing material, or an immutable random principal scope that is not reused. After the 30-day response-replay window, remove request content fingerprints and any response snapshot; retain only fields necessary to reject key reuse. Do not retain the raw idempotency key.

Do not delete tombstones automatically on user deletion. Account deletion should create an anonymization task, with audit evidence that the operation was anonymized and not reused.

**Alternatives and trade-offs**

- Retain `owner_user_id`: simplest uniqueness and lookup; strongest direct link to a deleted account and may conflict with deletion/privacy policy.
- Delete tombstones with the account: strongest erasure; weakens the owner-approved no-reuse rule and may allow a later duplicate operation.
- Retain a pseudonymous principal scope: preserves uniqueness while reducing direct association; remains pseudonymous data and requires key lifecycle/retention governance.

**Failure and security implications**

Loss or rotation of the HMAC key could prevent matching historical scopes. Retaining key hashes and principal digests has residual privacy impact. A pseudonym is not automatically anonymous. Operations must never be looked up by key digest alone; the owner scope and endpoint scope remain required.

**Dependencies and blockers**

Requires a decision on account-erasure policy, principal-scope representation, secret/key lifecycle, the unique index design, and who can run account deletion. It blocks final operation-table constraints.

**Exact owner approval required**

Approve whether account deletion pseudonymizes and retains minimal tombstones, deletes them with an explicit exception to key non-reuse, or follows another documented erasure policy; approve the principal-scope method and its retention period.

### 2. `Retry-After` after the approved five-second wait

**Problem and unresolved decision**

The concurrent request waits up to five seconds and then receives 409 if the first operation is still pending. The header format/value and repeat behavior are not yet specified.

**Technical recommendation — not approved**

Return `Retry-After: 5` as an integer number of seconds on `409 upload_in_progress`. Keep the 409 response free of operation IDs. A retry must use the same idempotency key and the same content. The server again waits at most five seconds. If the operation has completed, return the original 201 response; if still pending, return the same 409 and header. Do not return 202 or change the approved status code.

For database/provider unavailability (503), use a separate, bounded retry instruction only after the retry policy is approved; do not imply that the operation is safe to retry with a new key.

**Alternatives and trade-offs**

- `Retry-After: 1`: quicker completion but can cause frequent polling during a slow upload.
- `Retry-After: 5`: aligns with the approved server wait and reduces polling pressure, though it may add latency after a fast completion.
- Dynamic value based on lease expiry: potentially more precise, but couples public behavior to an unapproved lease policy and may reveal internal timing.

**Failure and security implications**

The header is guidance, not a guarantee that the operation completes in five seconds. Repeated polling can still create load. Never include owner, key digest, object key, storage path, or internal operation identifiers in the response.

**Dependencies and blockers**

Depends on the concurrency/lease design and client handling. The current CMS does not send an idempotency key; adoption of cross-request retry requires a separate frontend change after this design is approved.

**Exact owner approval required**

Approve integer `Retry-After: 5` for 409 `upload_in_progress`, the bounded-wait behavior on each same-key retry, and whether the same header should ever be used on 503 responses.

### 3. Upload-operation lease duration, renewal, and takeover

**Problem and unresolved decision**

Concurrent identical requests need one active operation. A process can crash while it owns that operation, and a lease that is too short can permit takeover while a slow upload is still active. A 60-second lease was proposed previously but was not approved.

**Technical recommendation — not approved**

Use a **60-second initial lease**, renewed every **20 seconds** while the request is actively making progress. These are proposed values only. Store a random lease-owner token and monotonically increasing lease generation. Claim/renew/takeover must use short PostgreSQL transactions and compare the current generation and expiry. Never hold a database transaction open during image validation or storage network calls.

After expiry, a contender may atomically take over by incrementing the generation. The previous worker must not finalize the operation unless its generation still matches. Since both workers may have issued the same storage write, the key must be deterministic per operation and the bytes must have the same fingerprint; `head` and checksum verification precede readiness. An old worker must not delete an object after losing its lease.

**Alternatives and trade-offs**

- Fixed longer lease, such as 2–5 minutes: fewer takeovers but slower recovery after a crash.
- No lease, only database row locks: simple for short DB work but unsafe to hold across remote storage calls and can block requests.
- Heartbeat lease with fencing generation: better recovery and stale-worker rejection, with more database updates and design complexity.

**Failure and security implications**

Database pauses can prevent renewal and create competing workers. Fencing protects database finalization but cannot make an arbitrary provider write transactional. Same-key/same-content writes must remain safe; conflicting content must never overwrite. A lease token is internal and must not be exposed.

**Dependencies and blockers**

Requires operation-table design, database clock/lease semantics, worker timeout limits, and adapter idempotency behavior. The provider-neutral interface must not rely on provider-specific conditional writes.

**Exact owner approval required**

Approve the proposed 60-second lease, 20-second renewal interval, generation/fencing behavior, takeover eligibility, and handling when renewal cannot be confirmed.

### 4. Safe retry classification, limits, and exponential backoff

**Problem and unresolved decision**

The design requires safe same-operation retries but does not define retryable failures, attempt limits, or backoff. Retrying an uncertain database commit without checking state or retrying a conflicting write can duplicate records or corrupt content.

**Technical recommendation — not approved**

Classify failures before retrying:

- **Never retry automatically:** invalid image/header, authorization failure, idempotency conflict, checksum mismatch, and provider integrity errors.
- **Retry only after state lookup:** uncertain database insert/ready commit; first query by operation identity and proceed only from confirmed state.
- **Potentially retryable:** connection reset/timeouts, provider 429/5xx, and transient database connectivity/deadlock failures, always using the same operation ID, key, and fingerprint.

Proposed server-side policy: at most **three attempts total per operation step** (one initial attempt plus two retries), with full-jitter exponential delays based on 250 ms and capped at 2 seconds, and an overall **10-second internal retry budget**. These limits exclude the approved five-second concurrent waiter, which should be budgeted separately. If the budget ends, return a generic 503 with no destructive cleanup; client retries must reuse the same key.

**Alternatives and trade-offs**

- No automatic retry: simplest and most conservative, but exposes transient provider/DB errors more often.
- More attempts or a longer budget: may improve completion during short outages but ties up request workers and increases duplicate contention.
- Queue-based asynchronous retry: stronger decoupling, but adds infrastructure and changes response/lifecycle complexity.

**Failure and security implications**

Unbounded retries can exhaust workers and amplify outages. Different-key retries can produce duplicate Media rows. Retrying integrity errors can hide corruption. Provider responses and credentials must not be logged or returned.

**Dependencies and blockers**

Depends on lease policy, provider timeout semantics, database exception classification, API timeout limits, and whether background workers are allowed. Provider-specific error mappings cannot be finalized before provider selection.

**Exact owner approval required**

Approve the retryable/non-retryable classes, three-attempt cap, 250 ms base/full jitter/2-second cap, 10-second internal budget, and whether the same limits apply to database and storage operations.

### 5. Object deletion and cleanup safeguards

**Problem and unresolved decision**

There is no media-delete API, and content fields store URLs as strings without foreign-key relationships. A Media row can be referenced by multiple content records, and replacing/deleting content does not reveal whether an object is safe to remove. Automatic deletion is not authorized.

**Technical recommendation — not approved**

Initial reconciliation is report-only. For future cleanup, distinguish:

1. Object with no operation or Media record.
2. Media record not referenced by any current content URL.
3. Duplicate checksum under different keys.

Do not treat these categories as equivalent. Propose a **30-day quarantine** from first orphan detection, then a second dry-run at least seven days later. Any permanent delete requires explicit operator approval, an exact key allowlist, confirmed provider/backend identity, reference recheck, audit record, and verified backup/recovery path. Never delete based solely on a failed DB call, absent URL reference, duplicate checksum, or a single scan. No automatic delete job should be enabled in the first implementation.

**Alternatives and trade-offs**

- Never delete objects: safest against data loss but storage grows indefinitely.
- Immediate delete after reference removal: saves storage but risks shared references, stale caches, and rollback loss.
- Quarantine then approved delete: balances storage management with recovery time but requires inventory, ownership, and audit work.

**Failure and security implications**

Storage API delete behavior differs by provider and versioning setup. A delete can be permanent or create a marker; do not assume recovery. Stale or compromised cleanup credentials could cause broad data loss, so deletion credentials should be absent from the upload path and scoped separately if cleanup is ever approved.

**Dependencies and blockers**

Requires content-reference inventory or normalized relationships, provider deletion semantics, backup decision, operator authorization, and audit/retention policy. The approved 24-hour pending grace period is not a deletion grace period.

**Exact owner approval required**

Approve whether any cleanup may ever delete objects, the proposed 30-day quarantine and seven-day second-scan interval, the reference definition, operator authorization, and recovery prerequisites. Until then, no deletion is permitted.

### 6. Backup and recovery, including proposed RPO/RTO

**Problem and unresolved decision**

Object durability alone does not define recoverability from accidental deletion, credential compromise, account loss, or a provider/region outage. Media metadata and object bytes must be restored consistently. No current production backup or recovery policy was verified.

**Technical recommendation — not approved**

Proposed initial objectives, not a service guarantee:

- **RPO: 24 hours** for media bytes and corresponding Media metadata.
- **RTO: 24 hours** to restore a usable media service after an incident.

Back up PostgreSQL metadata and media objects on a coordinated schedule at least daily, using integrity manifests with key, size, checksum, and timestamp. Keep a separate recovery copy in a distinct failure domain where the selected provider/account allows it. Proposed retention is 30 daily restore points, pending budget and privacy review. Do a restore exercise at least twice per year. Preserve local source files throughout migration and until a verified restore and rollback window pass.

Do not count versioning alone as a full backup: it may not cover provider/account loss or credentials that can delete all versions. Do not claim cross-region or independent-account recovery without provider-specific verification.

**Alternatives and trade-offs**

- Provider versioning only: simpler, but same-account control-plane or account loss may remain a common failure domain.
- Daily independent copy: stronger separation and clear RPO, with storage/transfer cost and restore orchestration.
- Replication: faster recovery potential but provider-specific, possibly asynchronous, and not equivalent to an independent backup.
- No backup beyond provider durability: lowest setup burden but weakest recovery from operator or account incidents.

**Failure and security implications**

Backup credentials must be separate and least-privileged. Backup manifests and checksums must not leak personal data. Restoration must preserve the 30-day idempotency window and tombstones, not just image files. Any inability to meet objectives must be reported rather than hidden by stale URLs.

**Dependencies and blockers**

Requires provider/account selection, expected data volume and budget, account-deletion/privacy policy, database backup capability, and a restore operator/runbook. Cost and exact capability cannot be established provider-neutrally.

**Exact owner approval required**

Approve or replace RPO 24 hours, RTO 24 hours, daily backup cadence, 30-day retention, independent failure-domain copy, restore-test frequency, and accountable owner.

### 7. Public URL and CDN approach

**Problem and unresolved decision**

The current `public_url` is persisted and content tables also contain URL strings. Changing provider hostnames could strand records or force bulk content edits. Uploaded images are publicly served today, but a final public-access and domain policy has not been approved.

**Technical recommendation — not approved**

Use an application-owned, provider-neutral media hostname (for example, `media.<owner-controlled-domain>`) as the stable URL base, backed by a CDN or equivalent delivery layer. Keep object writes private to the backend. Public reads should expose only intended media objects; bucket listing and write access stay disabled. Use immutable, random object keys and long-lived cache headers only when keys are never overwritten. Store this stable URL in `Media.public_url`; do not store provider endpoint URLs in content records. Preserve old `/uploads/...` URLs during migration, with old files or an explicit compatibility route retained until all references are verified.

If the owner does not want an app-owned media domain, the alternative is a provider URL. That is simpler but couples persisted URLs and content to a provider and may require a bulk rewrite or redirect during migration. CDN caching, invalidation, CORS, and TLS behavior must be tested after provider selection.

**Alternatives and trade-offs**

- Stable owned hostname + CDN: best portability and cache control, but adds domain/CDN configuration and possible cost.
- Direct provider public URL: fewer components but creates provider lock-in and weaker URL migration options.
- Backend proxy: centralizes access control and hides origin, but consumes backend bandwidth and compute and can become a bottleneck.
- Signed URLs: useful for private media, but conflicts with the current public portfolio’s stable URLs and requires expiry/refresh behavior.

**Failure and security implications**

Public URLs are bearer-readable and should be treated as public disclosure. A private bucket plus CDN origin restriction is preferable to public write access. Cache invalidation cannot reliably retract already downloaded/public content; immutable keys avoid replacement ambiguity. Do not configure browser writes or expose storage credentials.

**Dependencies and blockers**

Requires domain ownership/control, provider/CDN compatibility, caching and CORS requirements, decision on whether all uploaded images are public, and legacy URL migration/redirect strategy. Provider is still undecided.

**Exact owner approval required**

Approve stable owner-controlled hostname plus CDN, private write/public read policy, cache behavior, old URL compatibility period, and whether any media must be private. Approve an alternative explicitly if provider URLs or proxy delivery are preferred.

## Decision table

Every entry below remains **RECOMMENDED, NOT OWNER APPROVED**.

| Policy | Recommended proposal | Main trade-off | Blocking dependency |
|---|---|---|---|
| Account deletion | Pseudonymize owner scope; retain minimal key-digest tombstone; remove request fingerprint after expiry. | Privacy minimization vs. permanent uniqueness metadata. | Erasure policy and digest/key management. |
| Pending 409 header | `Retry-After: 5`; same-key retries repeat the bounded wait. | Lower polling vs. possible extra completion delay. | Client behavior and 503 retry policy. |
| Lease | 60-second lease, renew every 20 seconds, generation fencing, takeover after expiry. | Recovery speed vs. renewal/load and false takeover. | DB semantics and provider-neutral idempotent writes. |
| Retries | Three attempts total per step; 250 ms full-jitter exponential base, cap 2 seconds; 10-second internal budget. | Short recovery window vs. bounded worker occupancy. | Provider error mapping, timeout and lease policy. |
| Deletion | Report-only first; later 30-day quarantine, second scan after seven days, explicit audited approval. | Data safety vs. storage growth. | Reference model, provider semantics, recovery policy. |
| Backup/recovery | Proposed RPO 24h, RTO 24h, daily copy, 30-day retention, twice-yearly restore exercise. | Recovery assurance vs. cost/operations. | Provider, budget, owner and account separation. |
| URL/CDN | Stable owner-controlled hostname, CDN, private writes, public reads only for intended media, immutable keys. | Portability/cache control vs. extra domain/CDN work. | Domain, provider, privacy and caching decisions. |

## Implementation blockers

1. No recommendation in this document is owner-approved yet. Approval is required before implementing the corresponding behavior.
2. Provider-specific code remains blocked until a provider and non-production test environment are approved.
3. Schema work remains blocked until the operation-table design and account-deletion/tombstone policy are settled.
4. Idempotent concurrency implementation depends on approval of leases, retry budgets, and pending response timing.
5. Migration and cleanup remain blocked on backup/RPO/RTO, reference detection, and legacy URL strategy.
6. Automatic object deletion remains unauthorized even if the proposed quarantine interval is approved; a separate implementation authorization is still required.

## Recommended next task

**Task 4C.2.6 — Owner decision review for the seven proposals.** Approve, reject, or amend each row in the decision table. Record any approved policy in a new decision register without changing the seven existing approvals. Do not implement code, select a provider by implication, provision resources, or perform cleanup in that task.
