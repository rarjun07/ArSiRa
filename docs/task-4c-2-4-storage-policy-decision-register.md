# Task 4C.2.4 — Consolidated Storage Policy Decision Register

## Executive summary

ArSiRa's current media path writes images to a local filesystem and stores media metadata and public URLs in PostgreSQL. The proposed production direction is provider-neutral S3-compatible object storage, while local filesystem storage remains supported. No provider is selected.

This register consolidates Tasks 4C.2.1–4C.2.3 and the explicit approvals in Task 4C.2.4. It does not authorize implementation or destructive cleanup. Seven policies are now owner-approved. Provider choice, delivery, recovery, leases, retries, and cleanup remain open. The design remains blocked from provider-specific implementation until provider and non-production test environment decisions are made.

## Approved decisions

The following are **OWNER APPROVED** by Task 4C.2.4:

| Policy | Approved decision |
|---|---|
| Idempotency replay window | 30 days. |
| Key tombstones | Retain idempotency-key digest tombstones after replay expiry so a key cannot be reused. This does not approve retention across account deletion; that remains open. |
| Key syntax | 16–128 ASCII characters from `A-Z`, `a-z`, `0-9`, `.`, `_`, `~`, and `-`. |
| Invalid headers | Reject invalid, empty, whitespace-containing, control-character-containing, and repeated idempotency headers. |
| Concurrent identical requests | One operation runs. Another waits up to 5 seconds; if still pending, return `409 Conflict`, code `upload_in_progress`, and `Retry-After`. |
| Pending-operation grace period | 24 hours before an operation is treated as stale for reconciliation reporting. |
| Missing-object reconciliation | Reconciliation is read-only for missing objects. It can report them but must not automatically change `Media.upload_status` to `missing`. |

Key validation applies only when the optional header is supplied. Requests without it remain valid and receive server-generated operation identifiers; no cross-request idempotency is promised for those requests.

## Unresolved and deferred decisions

These are **not approved**. Earlier reports may contain recommendations; those recommendations are not decisions.

| Decision | Preserved proposal | Still required |
|---|---|---|
| Provider | Task 4C.2.1 recommended S3 as a conservative option and discussed R2 as a cost-oriented alternative. Tasks 4C.2.2–4C.2.3 kept selection open. | Select no provider until owner approval. Compare cost, region, API behavior, recovery, and account requirements for the intended workload. |
| Public URL/CDN | Use a stable public base URL, preferably with a CDN, while keeping write credentials private. | Decide domain, public-read mechanism, caching/invalidation behavior, and whether all uploads are intentionally public. |
| Backup and recovery | Retain old local files during migration and use provider recovery features if selected. | Set backup scope and approve RPO/RTO, restoration drills, retention, and recovery ownership. |
| Lease duration and renewal | A 60-second lease was proposed, but not approved. | Decide lease length, renewal, stale-lease takeover conditions, and bounds on concurrent recovery. |
| Safe retry/backoff | Retry the same operation/key, inspect state after uncertain acknowledgements, and use bounded backoff. | Specify retry limits, backoff/jitter, timeout budget, and which errors are retriable. |
| Tombstones after account deletion | Retain digest tombstones after replay expiry. | Decide whether user deletion retains, anonymizes, or deletes owner-linked operation records and how uniqueness remains enforceable. |
| Object/media deletion | No automatic deletion is authorized. | Define reference checks, retention, audit, recovery window, and separate authorization for any destructive cleanup. |
| Operation table vs. Media-only metadata | Task 4C.2.3 recommended a separate `UploadOperation` table to retain idempotency records and failures independently. | Confirm schema design, including operation-to-media relationship, ownership retention, indexes, and retention behavior. |
| Idempotency digest | Task 4C.2.3 proposed storing a SHA-256 digest instead of the raw key. | Confirm digest algorithm, domain/scope construction, and whether a keyed digest is needed. Raw keys should not be stored unless separately justified. |
| Request fingerprint | Earlier design proposed hashing validated bytes plus canonical image format, excluding filename. | Confirm whether accepted media metadata beyond bytes and detected format participates in equality. |
| Replay after expiry | Earlier design proposed `410 Gone` while retaining an expired digest tombstone. | Confirm response code and whether the tombstone keeps only owner/scope/key digest or retains additional metadata. |
| Pending duplicate response | The approved wait is exactly 5 seconds, then 409 with `Retry-After`; the duration/value of the retry header remains unspecified. | Set `Retry-After` value and clarify wait timing under service/database failure. |
| Failed-operation retry | Earlier design allowed safe retry for some transient failures using the same key and fingerprint. | Define terminal vs. resumable failure categories and whether a failed key can ever be restarted. |
| Provider test environment | Provider-specific testing requires a non-production bucket/account. | Approve who provisions it, its region, credential scope, budget, cleanup, and CI access. |

## Policy risks and dependencies

### Data retention and privacy

- Retained key digests prevent reuse, but remain linkable to owner and endpoint scope. Keep tombstones minimal: owner/scope, digest, expiry/expired state, and only data required to enforce uniqueness. Do not retain raw keys.
- A content fingerprint can reveal that two operations contain the same image. Retain it only as long as needed for replay and recovery policy.
- Retaining tombstones beyond the 30-day replay window is approved. Retaining them through account deletion is not approved and needs a privacy/retention decision.
- Completed operation rows linked to Media may remain for the lifetime of the Media record under the earlier proposal. That lifetime and deletion policy are not yet approved.

### Consistency checks

- **Idempotency and concurrency:** the approved key is scoped by owner and endpoint; the 5-second wait applies only to identical requests. A different fingerprint for the same scoped key conflicts and must not mutate the first operation.
- **Operation and Media state:** an operation may be pending while its Media row is pending. Only verified content plus confirmed ready-state commit allows a successful response. A media row's transition to `missing` cannot happen automatically in reconciliation under the approved policy; report the discrepancy without changing that column.
- **Expired keys:** expiry ends replay of the stored result but does not free the key for reuse. The retained digest tombstone must continue blocking a new operation with that key. Expiry cannot mean deletion of the uniqueness evidence.
- **Uncertain commits:** a database exception never proves rollback. Do not delete objects after insert or ready-commit exceptions. Query by operation identity when possible; otherwise return an error and leave reconciliation evidence.
- **Storage retries:** reuse the same operation and object key. Verify checksum before accepting an existing object. No provider adapter may assume AWS-only conditional-write, versioning, or checksum behavior.
- **Read-only reconciliation:** stale pending operations can be reported after 24 hours. Missing objects can be reported, not converted automatically to `missing`. No object or media deletion is authorized.

### Current repository dependencies

The current code has a local upload implementation, a `Media` model with `storage_path` and `public_url`, local static-file serving, and a Compose volume. It has no object-storage SDK or provider abstraction. The Render configuration does not currently declare persistent media storage. Existing content records use plain URL strings, so URL continuity and local file retention are migration requirements.

Provider implementation depends on an approved provider, public URL/CDN design, provider-specific capability tests, and an approved non-production account/bucket. Schema implementation depends on resolving the operation-table design, key-hash strategy, and account-deletion retention. Retry orchestration depends on lease and backoff decisions.

## Implementation blockers

1. **Provider-specific implementation is blocked** until the owner selects a provider and approves its non-production test environment.
2. **Database schema is not final** until the operation-table vs. Media-only decision, constraints, and account-deletion retention are resolved.
3. **Retry/lease behavior is incomplete** until the lease duration, renewal/takeover rules, retry limits, and backoff are approved.
4. **Public delivery is incomplete** until URL/CDN and public-access policy are selected.
5. **Migration execution is blocked** until legacy file inventory, checksumming, rollback, and backup/recovery expectations are approved.
6. **Destructive cleanup is prohibited** absent a separate task and explicit approval.

## Recommended next task

**Task 4C.2.5 — Resolve remaining provider-neutral schema, retry, and retention decisions.** Finalize the operation table, digest/fingerprint representation, account-deletion behavior, lease/backoff rules, and 409 `Retry-After` value. Do not select a provider or implement storage until those design decisions are reviewed. Provider selection and non-production account approval remain a separate owner decision.

## Review inconsistencies found

1. Task 4C.2.1 included a recommendation for Amazon S3, while later design reports explicitly kept provider selection undecided. This is not an owner approval; the register preserves provider selection as unresolved.
2. Earlier proposals used different levels of specificity for idempotency retention: the 30-day replay window plus retained tombstone is now the controlling approved policy. Expiration must not purge the uniqueness digest.
3. Earlier reports proposed a separate operation table, SHA-256 key digest, request fingerprint, and safe transient retries, but these details were not listed as owner-approved in Task 4C.2.4. They remain proposals pending confirmation.
4. Earlier reconciliation designs discussed changing a ready record to `missing`; Task 4C.2.4 explicitly prohibits that automatic state mutation. The controlling policy is report-only for missing objects.
5. Earlier reports suggested a bounded wait for concurrent duplicates without a fixed value. The approved value is now 5 seconds, followed by 409 `upload_in_progress` and `Retry-After`; the header value remains unresolved.

No test, provider capability, migration, or production behavior is claimed as verified by this decision register.
