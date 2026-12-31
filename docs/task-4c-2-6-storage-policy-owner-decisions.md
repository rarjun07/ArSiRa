# Task 4C.2.6 — Storage Policy Owner Decision Register

## Executive summary

This register records the owner's explicit approval of the seven remaining storage-policy recommendations from Task 4C.2.5. It preserves the seven policies already approved in Task 4C.2.4. Approval is subject to the safeguards and implementation conditions stated below; it does not authorize implementation, provider selection, infrastructure provisioning, or destructive cleanup.

The account-deletion decision requires pseudonymization and data minimization, not indefinite retention of directly identifying personal data. The retry policy is provisionally approved with safeguards and must be aligned with timeouts, lease renewal, provider semantics, and any background-worker behavior before implementation. Report-only reconciliation is approved; object deletion and quarantine remain unauthorized/deferred. Backup objectives are targets, not verified capabilities or guarantees. A stable owner-controlled media hostname backed by a CDN or equivalent is the preferred direction, while domain, provider, and delivery configuration remain undecided.

## Decision status and scope

- **Previously owner-approved:** the seven Task 4C.2.4 policies listed in the next section. They remain in force and are not changed by this register.
- **Newly owner-approved:** the seven Task 4C.2.5 recommendations, as qualified in the decision table and detailed entries below.
- **Still deferred or open:** the specific decisions identified under each policy, the provider selection, and infrastructure configuration.
- **Not authorized:** source-code or schema implementation, provider/account/bucket/domain/CDN provisioning, automatic object deletion, quarantine implementation, and production changes.

This document records policy decisions only. It does not establish that any capability has been implemented, tested, or verified.

## Previously approved Task 4C.2.4 policies — preserved

The following seven policies remain **OWNER APPROVED**:

1. **Idempotency replay window:** 30 days.
2. **Key tombstones:** retain idempotency-key digest tombstones after replay expiry to prevent reuse.
3. **Key syntax:** 16–128 ASCII characters using `A-Z`, `a-z`, `0-9`, `.`, `_`, `~`, and `-`.
4. **Invalid headers:** reject invalid, empty, whitespace-containing, control-character-containing, or repeated idempotency headers.
5. **Concurrent identical requests:** one operation runs; another waits up to five seconds, then receives HTTP `409 Conflict` with code `upload_in_progress` and `Retry-After` if still pending.
6. **Pending-operation grace period:** 24 hours.
7. **Missing-object reconciliation:** report missing objects only; do not automatically change `Media.upload_status` to `missing`.

The Task 4C.2.6 decisions refine these policies where stated. In particular, the new decision sets the `Retry-After` value to five seconds, and the account-deletion decision adds safeguards to the approved tombstone rule without authorizing indefinite retention of directly identifying data.

## Newly owner-approved decisions from Task 4C.2.5

### 1. Account deletion and idempotency tombstones

**Owner decision: APPROVED WITH SAFEGUARDS.**

- On account deletion, pseudonymize the principal scope instead of retaining a direct account linkage indefinitely.
- Retain only the minimum tombstone information needed to prevent idempotency-key reuse after the replay window.
- Remove request fingerprints and response snapshots after their approved replay-retention period.
- Treat a purpose-specific principal-scope digest as pseudonymous data, not automatically anonymous data.
- Establish a documented retention and erasure policy.
- Before implementation, define the pseudonymization method, HMAC-key lifecycle or immutable random principal-scope approach, and the relevant database uniqueness constraints.
- This approval does not authorize indefinite retention of personal data.

**Remaining blocker:** implementation must wait for the representation, key lifecycle (if applicable), retention/erasure procedure, and uniqueness constraints to be specified consistently. The underlying tombstone-retention rule remains subject to applicable privacy and erasure requirements.

### 2. `Retry-After` for concurrent uploads

**Owner decision: APPROVED.**

- A concurrent identical request waits for at most five seconds.
- If the operation is still pending, return HTTP `409 Conflict`, code `upload_in_progress`, and `Retry-After: 5` (integer seconds).
- A retry using the same idempotency key and same content may receive the original successful response after the operation completes.
- Do not disclose internal operation identifiers, digests, storage paths, or object keys.

This is the concrete header value for the previously approved five-second wait. It is not an approval to use the same header on `503` responses.

### 3. Upload-operation lease and fencing

**Owner decision: APPROVED WITH IMPLEMENTATION CONDITIONS.**

- Initial lease duration: 60 seconds.
- Renewal interval: every 20 seconds while meaningful operation progress continues.
- Use a lease-owner token and monotonically increasing lease generation.
- A takeover after lease expiry must increment the generation.
- A worker that loses its lease must not finalize the operation or perform destructive cleanup.
- Generation fencing must protect database state transitions.
- Because database fencing alone cannot prevent stale workers from writing to object storage, immutable operation keys and same-content verification remain required.
- Stale-worker and concurrency safety tests are required before acceptance.

**Remaining blocker:** define and test renewal failure handling and takeover behavior in the operation state machine. Do not hold a database transaction open across storage I/O merely because a lease is used.

### 4. Transient retries

**Owner decision: APPROVED PROVISIONALLY WITH SAFEGUARDS.**

Record this policy for implementation planning:

- Maximum three attempts per operation step: one initial attempt plus two retries.
- Full-jitter exponential backoff, with a 250-millisecond initial base and a two-second cap.
- Internal retry budget: 10 seconds.
- Retry only eligible transient failures.
- Do not automatically retry validation failures, authentication failures, idempotency conflicts, checksum mismatches, or provider integrity errors.
- For uncertain database outcomes, query the operation identity before attempting another write.
- Reuse the same operation identity, idempotency key, and request fingerprint.

The 10-second internal retry budget is separate from the approved five-second concurrent-request wait. Before implementation, align retry behavior with API timeouts, lease renewal, provider timeout semantics, and background-worker behavior. Provider-specific error mapping remains pending provider selection.

**Remaining blocker:** define the exact transient failure mapping and how the independent retry and waiter budgets fit request and worker timeouts. Provisional approval does not settle provider-specific classification.

### 5. Object deletion and cleanup

**Owner decision: APPROVE REPORT-ONLY RECONCILIATION; DEFER DESTRUCTIVE CLEANUP.**

- Initial reconciliation remains report-only.
- No automatic object deletion is authorized.
- Quarantine implementation is deferred.
- The proposed 30-day quarantine and a second scan at least seven days later do not authorize deletion or implementation of quarantine.
- Permanent deletion requires separate, explicit owner approval.
- Any future deletion process must use an exact object-key allowlist, recheck references, verify backend/provider identity, write audit records, and have verified recovery arrangements.
- Never delete based only on a failed database operation, a missing reference in one scan, or a duplicate checksum.
- The approved 24-hour pending-operation grace period is not a deletion grace period.

**Remaining blocker:** a separate policy and authorization are required before any quarantine or destructive cleanup is designed for implementation. Missing-object reporting remains read-only as required by Task 4C.2.4.

### 6. Backup and recovery objectives

**Owner decision: APPROVED AS TARGET OBJECTIVES, NOT GUARANTEES.**

Record these targets:

- Recovery Point Objective (**RPO**): 24 hours.
- Recovery Time Objective (**RTO**): 24 hours.
- Proposed daily coordinated database and media backups.
- Proposed 30-day retention.
- Proposed restore exercise twice per year.
- Integrity manifests should record object key, size, checksum, and timestamp.

These are objectives, not verified capabilities, service levels, or provider guarantees. Do not claim that they are achieved until successful restore testing demonstrates that they can be met. Provider capabilities, backup isolation, cost, credentials, and operational ownership remain to be established.

**Remaining blocker:** select and assess a provider and recovery design, assign operational ownership, establish budget and credential boundaries, and demonstrate restoration before claiming either objective is achieved.

### 7. Public media URL and CDN architecture

**Owner decision: APPROVED AS THE PREFERRED ARCHITECTURE DIRECTION; CONFIGURATION DEFERRED.**

- Prefer a stable, owner-controlled media hostname backed by a CDN or equivalent delivery layer.
- Keep storage writes private to the backend.
- Permit public reads only for media intended to be public.
- Use immutable random object keys and avoid overwriting existing objects.
- Store stable public URLs in `Media.public_url`; do not expose provider-specific endpoint URLs in content records.
- Preserve existing `/uploads/...` URLs during migration until their references are verified.

The actual domain, provider, CDN, DNS, CORS, cache policy, and public/private media classification remain undecided. This decision does not authorize configuration or provisioning.

**Remaining blocker:** resolve the provider and domain, classify media visibility, define delivery/cache/CORS behavior, and establish the compatibility and reference-verification plan before configuration or implementation.

## Consolidated decision table

| Policy | Owner decision | Conditions and safeguards | Remaining blockers |
|---|---|---|---|
| Account deletion and tombstones | Approved with safeguards | Pseudonymize principal scope; retain minimum tombstone data; remove fingerprints and response snapshots after replay retention; treat digest as pseudonymous; document erasure policy. | Define pseudonymization and key lifecycle or immutable random scope, retention, and uniqueness constraints. No indefinite directly identifying retention. |
| Concurrent-upload `Retry-After` | Approved | Five-second maximum wait; pending response is `409 upload_in_progress` with `Retry-After: 5`; same key and content can replay original success. | Client implementation and consistent handling of completion/races; no extension of this header decision to 503. |
| Lease and fencing | Approved with implementation conditions | 60-second lease, 20-second renewal during meaningful progress, owner token, monotonic generation, generation-incrementing takeover, stale-worker protections, immutable keys, same-content verification, required safety tests. | Specify renewal uncertainty and takeover state transitions; test stale workers and concurrency. |
| Transient retries | Provisionally approved with safeguards | Three attempts per step; full jitter, 250 ms base, 2 s cap; 10 s internal budget; specified non-retryable classes; state lookup after uncertain DB outcome; reuse operation identity/key/fingerprint. | Align timeouts, lease renewal, background work, and provider-specific error mapping. |
| Deletion and cleanup | Report-only reconciliation approved; destructive cleanup deferred | No automatic delete; quarantine deferred; proposed 30 days plus later second scan is not authorization; future deletion needs separate approval and specified safeguards. | Separate owner approval and recovery/reference/audit design before quarantine or deletion implementation. |
| Backup and recovery | Approved as target objectives, not guarantees | RPO 24 h, RTO 24 h, proposed daily coordinated backups, proposed 30-day retention, twice-yearly restore exercises, integrity manifests. | Provider capability, isolation, costs, credentials, ownership, and successful restore evidence. |
| Public URL/CDN | Preferred direction approved; configuration deferred | Stable owner-controlled hostname, CDN/equivalent, private writes, public reads only for intended media, immutable random keys, stable `Media.public_url`, preserve `/uploads/...` through verified migration. | Provider, domain, CDN, DNS, CORS, cache policy, and media privacy classification remain open. |

## Provider, infrastructure, and explicitly unauthorized actions

No storage provider has been selected or approved. Approval of a provider-neutral architecture direction does not select Amazon S3, Cloudflare R2, Backblaze B2, or another provider.

This register does not authorize:

- Provider account, bucket, domain, CDN, DNS, credential, or infrastructure provisioning.
- Application, model, migration, adapter, lease, retry, or reconciliation implementation.
- Quarantine or object deletion.
- Production configuration or data changes, deployment, or push.
- Claims that backup objectives or provider capabilities have been verified.

## Implementation blockers and recommended sequencing

1. Specify account-deletion pseudonymization, key lifecycle or immutable scope, tombstone uniqueness, and retention/erasure handling.
2. Define operation state and database constraints around the approved lease owner/generation, renewal, takeover, and uncertain outcomes.
3. Define retry error mapping and budgets against API/worker timeouts; keep provider-dependent mappings explicitly open.
4. Keep reconciliation report-only. Obtain separate approval before designing quarantine or deletion execution.
5. Select a provider and approve a non-production verification environment before provider-specific implementation or capability claims.
6. Resolve domain, media visibility, CDN, cache, CORS, and legacy URL compatibility before delivery configuration.
7. Establish backup ownership, isolation, credentials, and a restore runbook, then verify restoration before asserting RPO/RTO achievement.

**Recommended next task:** prepare a provider-neutral implementation specification for the approved operation, lease, retry, privacy, and report-only reconciliation behavior, explicitly marking provider-dependent work as blocked. Do not begin provider provisioning, destructive cleanup, or production changes without separate authorization.
