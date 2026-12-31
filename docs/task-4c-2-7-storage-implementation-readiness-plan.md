# Task 4C.2.7 — Storage Implementation Readiness and Dependency Plan

## Purpose and evidence boundary

This plan sequences future media-storage work from the owner decisions in Task 4C.2.6. It is a planning document only; it does not authorize implementation, provider selection, infrastructure provisioning, production migration, or cleanup.

Repository documentation found for this review:

- `docs/task-4c-2-4-storage-policy-decision-register.md`
- `docs/task-4c-2-5-remaining-storage-policy-proposals.md`
- `docs/task-4c-2-6-storage-policy-owner-decisions.md`
- `docs/project-plan.md`

No Task 4C.2.3 report file is present under `docs/`. The Task 4C.2.4 register summarizes relevant Task 4C.2.3 recommendations, including the proposed operation-table, digest, and fingerprint design. Those earlier recommendations are not treated here as owner-approved decisions.

No original Task 4C.2.2 storage-contract document is present under `docs/` either. Its contract must be located and reviewed before Task 4C.2.9. If it cannot be recovered, a separately authorized reconstruction and owner review must occur first. Until one of those paths is complete, Task 4C.2.9 is blocked. Do not represent a reconstruction or another task's summary as the original Task 4C.2.2 report.

The plan also checked the current upload path in `backend/app/api/v1/uploads.py`, `backend/app/services/uploads.py`, `backend/app/models/media.py`, `backend/app/schemas/media.py`, `backend/app/main.py`, and upload tests. Current code writes locally, stores a `Media` row, serves `/uploads`, and returns `public_url`. In `upload_image`, any exception before the local `committed` flag becomes true triggers removal of the newly written file. A database exception can have an uncertain commit outcome, so future object lifecycle work must not treat that exception as proof that no row committed. The existing `Media` model has no `upload_status` field; the approved prohibition against automatically setting it to `missing` applies to future schema/reconciliation design.

## 1. Approved policy baseline

### Task 4C.2.4 — seven existing owner approvals

All seven remain **OWNER APPROVED**:

1. **Replay window:** 30 days.
2. **Tombstones:** retain idempotency-key digest tombstones after replay expiry to prevent key reuse.
3. **Key syntax:** 16–128 ASCII characters from `[A-Za-z0-9._~-]`.
4. **Header validation:** reject invalid, empty, whitespace-containing, control-character-containing, or repeated idempotency headers.
5. **Concurrent identical requests:** one operation runs; another waits up to five seconds, then receives HTTP 409 `upload_in_progress` with `Retry-After` if still pending.
6. **Pending-operation grace:** 24 hours before a pending operation is considered stale for reconciliation reporting.
7. **Missing-object reconciliation:** report-only; never automatically set `Media.upload_status` to `missing`.

### Task 4C.2.6 — seven new owner decisions

| Decision | Status and limits |
|---|---|
| Account deletion and tombstones | **Approved with safeguards.** Pseudonymize principal scope; retain only minimum tombstone data; remove request fingerprints and response snapshots after replay retention; treat a purpose-specific digest as pseudonymous, not automatically anonymous; document retention and erasure; define pseudonymization/key lifecycle or immutable random scope and uniqueness constraints before implementation. No indefinite retention of personal data is approved. |
| Concurrent-upload retry guidance | **Approved.** If still pending after a wait of at most five seconds, return 409 `upload_in_progress` with `Retry-After: 5`. Same-key, same-content retry may replay the original success. Do not expose internal identifiers or storage details. |
| Lease and fencing | **Approved with implementation conditions.** Initial lease 60 seconds, renew every 20 seconds while meaningful progress continues, owner token and monotonically increasing generation, generation increment on takeover, stale worker cannot finalize or do destructive cleanup, database state transitions fenced, immutable operation keys and same-content verification required, and stale-worker/concurrency tests required. |
| Transient retries | **Provisionally approved with safeguards.** At most three attempts per operation step; full-jitter exponential backoff, 250 ms initial base, 2 s cap, 10 s internal retry budget. Do not retry validation/authentication/idempotency/integrity failures. Resolve uncertain database outcomes by querying operation identity before another write. Reuse operation identity, key, and fingerprint. Align with timeouts, leases, provider semantics, and background work; provider-specific mapping remains open. |
| Deletion and cleanup | **Report-only reconciliation approved; destructive cleanup deferred.** No automatic object deletion; quarantine is deferred. A proposed 30-day quarantine and later second scan are not authority to implement quarantine or deletion. Permanent deletion needs separate explicit approval and safeguards. The 24-hour pending grace is not a deletion grace period. |
| Backup and recovery | **Approved as targets, not guarantees.** RPO 24 hours and RTO 24 hours; proposed daily coordinated backups, 30-day retention, twice-yearly restore exercises, and integrity manifests. Do not claim achievement before successful restore testing. Provider capability, isolation, cost, credentials, and ownership remain open. |
| Public URL/CDN direction | **Preferred direction approved; configuration deferred.** Prefer a stable owner-controlled media hostname backed by a CDN or equivalent; private writes; public reads only for intentionally public media; immutable random object keys; stable URLs in `Media.public_url`; retain `/uploads/...` compatibility until references are verified. Provider, domain, CDN, DNS, CORS, caching, and media classification remain undecided. |

### Explicitly deferred or unauthorized

- No storage provider is selected. S3, R2, B2, or another provider must not be inferred from prior recommendations.
- No provider account, bucket, credentials, domain, CDN, DNS, or other infrastructure is authorized.
- Quarantine, automatic cleanup, and permanent deletion are not authorized.
- The final operation-table schema, uniqueness/index definitions, digest construction, request-fingerprint semantics, expired-key response, and failed-operation restart behavior are not fully specified by the seven approvals.
- No production media migration is authorized. It requires demonstrated backup/recovery and separate authorization.
- The approved 10-second internal retry budget is distinct from the approved five-second concurrent waiter. It is not a public `Retry-After` rule for 503 responses.

## 2. Remaining blockers

| Blocker | Why it matters | Required resolution before implementation |
|---|---|---|
| Principal pseudonymization and key lifecycle | A retained tombstone must continue preventing key reuse without retaining direct account linkage indefinitely. HMAC-key loss/rotation could break scope matching; a digest is still pseudonymous data. | Specify scope construction, HMAC key lifecycle or immutable random scope, uniqueness behavior, access controls, retention, and account-erasure procedure. Obtain owner review of the resulting design before schema work. |
| Operation-table and uniqueness design | Idempotency, replay, lease/fencing, pending recovery, and Media readiness need transactionally consistent identities. Earlier separate-table advice is not approved merely because it appears in the Task 4C.2.4 summary. | Decide whether to use a separate operation table or another design; define owner/endpoint/key uniqueness, digest and fingerprint representation, state transitions, response replay storage, retention, and foreign-key behavior. Record any new owner decision needed. |
| Lease semantics and stale workers | A lease can expire during slow work or when renewal is uncertain. Database fencing cannot prevent all stale object writes. | Define database-clock/expiry semantics, renew/takeover compare-and-set behavior, generation checks, immutable-key behavior, and what a worker does when renewal acknowledgement is uncertain. Test stale workers against separate PostgreSQL connections. |
| Retry and timeout coordination | The per-step 10-second retry budget and five-second waiter can exceed a request deadline or overlap lease expiry. Provider status codes cannot yet be classified. | Map retries to API, proxy, provider, and worker timeouts; define cancellation and lease-renewal behavior; preserve same operation identity; defer provider-specific mapping until selection. |
| Provider and test environment | No adapter or actual provider behavior can be verified without a selected provider and isolated non-production environment. | Owner selects a provider and approves a disposable test account/bucket, region, budget, credential scope, CI access, and cleanup. Do not use production credentials or data. |
| Backup isolation and recovery evidence | Object durability is not a restore plan. Database metadata and object bytes must be recoverable together. | Define ownership, failure-domain separation, least-privilege backup credentials, manifests, runbook, retention, and restore procedure; demonstrate restoration before asserting 24-hour RPO/RTO. |
| URL migration and compatibility | Existing content stores plain URLs, and the portfolio resolves and renders those values. Changing origins can break public images. | Inventory existing URLs/files; specify compatibility routing/hosting and stable URL policy; verify all references before ending compatibility. Keep old files and URLs during migration. |
| Reference inventory and reconciliation | Content image fields are URL strings, not normalized foreign keys, so “unreferenced” is difficult to establish reliably. | Define a read-only inventory that scans all relevant content fields and reports uncertainty. Do not mutate missing status or delete based on one scan. |
| Quarantine and permanent deletion | Deletion can remove live or recoverable media; duplicate checksums do not establish that a key is unused. | Keep reconciliation report-only. Any future quarantine/deletion requires a separate owner-approved task, exact allowlists, reference rechecks, audit evidence, and verified recovery. |
| Existing uncertain-commit cleanup | The current local upload route removes a file after any pre-commit-flag exception, including an ambiguous commit acknowledgement. | Change only under a separately scoped implementation task: uncertain database outcomes must be reconciled by operation identity; do not delete an object/file merely because the database call raised. Add failure-injection tests. |

## 3. Dependency-ordered future task plan

Task identifiers below are proposed planning labels, not authorization to start work. File lists are expected areas, not exact mandated diffs.

### Task 4C.2.8 — Finalize provider-neutral upload operation and schema design

- **Objective:** Resolve operation state, schema, uniqueness, principal scope, digest/fingerprint, replay storage, failed-operation behavior, lease uncertainty, and transaction boundaries in a reviewable design.
- **Prerequisites:** Task 4C.2.4 and 4C.2.6 policy registers; confirm the missing Task 4C.2.3 report is not required to establish an approval.
- **Allowed scope:** Documentation and technical design only. Compare separate `UploadOperation` table versus alternatives; specify lifecycle and failure matrix without choosing a provider.
- **Explicit exclusions:** No model, migration, adapter, endpoint, credential, or infrastructure changes; no provider selection; no deletion.
- **Expected areas:** New Task 4C.2.8 design document; references to `Media`, `upload_image`, and current upload tests.
- **Tests/acceptance:** Review state-transition table against duplicate, replay, conflict, concurrent request, stale worker, uncertain commit, and account deletion scenarios; show that existing seven plus new seven approvals are preserved; identify decisions that require owner approval.
- **Dependencies:** Blocks schema and operation implementation. Provider selection is not needed for the provider-neutral state model.
- **Owner approval:** **Yes** for any new decision on operation schema/uniqueness, retention, expiry response, failed-key restart, or pseudonymization details beyond Task 4C.2.6.

### Task 4C.2.9 — Define and extract the storage contract with local filesystem compatibility

- **Objective:** Establish provider-neutral `put`, `head`, `delete` capability boundaries and public URL construction, then implement a local filesystem adapter while preserving existing local development behavior.
- **Prerequisites:** The original Task 4C.2.2 contract is located and reviewed, or a separately authorized reconstruction has received owner review; and Task 4C.2.8 lifecycle/schema design is reviewed. Until the contract-source requirement is satisfied, this task is blocked. Confirm delete is not invoked by automatic cleanup.
- **Allowed scope:** Backend storage service and local adapter; configuration needed for local paths/URL construction; focused tests. Keep existing upload route response contract unless a separately reviewed migration requires change.
- **Explicit exclusions:** No cloud SDK, provider choice, production configuration, automatic deletion, or media migration.
- **Expected areas:** `backend/app/services/uploads.py` or a new storage service/module, `backend/app/core/config.py`, `backend/app/api/v1/uploads.py`, `backend/app/main.py`, and `backend/app/tests/test_upload_security.py`; potentially backend documentation.
- **Tests/acceptance:** Local put/head checksum and size/type metadata; idempotent same-key behavior; conflict behavior for different bytes; missing-object reporting; failure injection for partial writes; preserve `POST /upload/image`, response fields, and `/uploads/...` serving; prove uncertain DB errors do not trigger cleanup of possibly committed objects.
- **Dependencies:** Uses operation lifecycle decisions but can remain provider-neutral. Schema migration should not be bundled unless Task 4C.2.8 demonstrates it is necessary for a safe local contract.
- **Owner approval:** **No new provider approval.** Any API contract or public/private visibility change requires owner review before scope expansion.

### Task 4C.2.10 — Implement provider-neutral operation records and atomic upload lifecycle

- **Objective:** Implement approved idempotency, pending/ready state, leases/fencing, replay, and safe DB/storage coordination using the local adapter first.
- **Prerequisites:** Task 4C.2.8 owner-reviewed schema/state design and Task 4C.2.9 local storage contract.
- **Allowed scope:** Additive SQLAlchemy model/migration, backend operation service and upload route integration, focused tests. Keep local storage as the only implementation in this task.
- **Explicit exclusions:** No cloud adapter, provider selection, production migration, account deletion implementation beyond specified pseudonymization contract, automatic cleanup, or frontend redesign.
- **Expected areas:** New/updated backend model and Alembic migration, `backend/app/api/v1/uploads.py`, upload/storage services, schemas/config as required, and backend tests.
- **Tests/acceptance:** PostgreSQL 16.14 for transaction, uniqueness, locking and concurrency behavior; canonical header validation; 30-day replay and retained tombstone behavior; 409 after a maximum five-second wait with `Retry-After: 5`; same-key/same-content replay; different-content conflict; lease generation takeover and stale-worker fencing; transaction rollback; ambiguous commit lookup; no allow/success response before confirmed ready state and content integrity; no destructive cleanup after uncertainty.
- **Dependencies:** Requires resolved schema decisions. Provider-independent but must not encode assumptions about provider conditional writes.
- **Owner approval:** **Yes** for any schema/retention behavior not already covered by an explicit decision; otherwise implementation review against approved policy is required.

### Task 4C.2.11 — Select provider and approve isolated non-production verification

- **Objective:** Make an explicit provider and test-environment decision based on project requirements and actual capability/cost/region evidence.
- **Prerequisites:** Provider-neutral interface, media visibility requirements, expected usage and recovery requirements available for comparison.
- **Allowed scope:** Decision record only; compare candidates and establish non-production test requirements.
- **Explicit exclusions:** No account, bucket, credentials, DNS, CDN, or infrastructure provisioning in the decision task.
- **Expected areas:** Provider decision document and proposed secret/configuration names; no application changes.
- **Tests/acceptance:** Evidence matrix covers required API operations, checksum/head semantics, idempotent writes, deletion/versioning semantics, regions/latency, costs, privacy, recovery, and testability; decision explicitly names provider or keeps the choice open.
- **Dependencies:** Blocks provider adapter and provider-backed restore/migration rehearsal.
- **Owner approval:** **Yes, required.** Provider and any non-production account/budget/region/credential boundary must be explicit.

### Task 4C.2.12 — Implement and verify the selected object-storage adapter

- **Objective:** Add the selected provider implementation behind the approved storage contract without changing public URL semantics unexpectedly.
- **Prerequisites:** Task 4C.2.11 approval, authorized non-production environment, provider-specific capability review, and Task 4C.2.9 contract.
- **Allowed scope:** Backend provider adapter and non-production configuration/secrets mechanism; adapter integration tests; no production credentials.
- **Explicit exclusions:** No production cutover, destructive cleanup, or source-embedded credentials.
- **Expected areas:** A provider adapter module, dependency manifest/lock file if the necessary SDK is approved, config validation, tests, and operator docs. Exact names depend on the provider decision.
- **Tests/acceptance:** Real non-production put/head/checksum/delete capability tests only where authorized; unit failure injection; no credential logging; fail-safe missing/mismatched checksum handling; same-key write behavior tested; no public write access; private-write/public-read policy tested for only classified public objects.
- **Dependencies:** Provider selection and test resources. CI must not delete test objects unless separate explicit owner approval covers destructive cleanup and identifies the isolated test environment and exact namespace. CI must never touch production media, production buckets, or any namespace outside that approval.
- **Owner approval:** **Yes** for provider, credentials/account, cost-bearing resources, public access configuration, and any destructive CI test-object cleanup. Report-only reconciliation approval does not authorize deletion of test objects.

### Task 4C.2.13 — Prove backup and restore objectives in a non-production environment

- **Objective:** Verify whether coordinated database and media recovery can meet the approved 24-hour RPO/RTO targets.
- **Prerequisites:** Selected provider and isolated test environment; backup ownership, separate failure-domain plan, and restore runbook.
- **Allowed scope:** Design and execute non-production backup/restore drills with synthetic/test media and database data.
- **Explicit exclusions:** No production backup changes or claims of objective achievement without measured restore evidence; no deletion of source media.
- **Expected areas:** Backup/restore scripts or procedures, integrity manifest format, restricted secret configuration, runbook and test evidence.
- **Tests/acceptance:** Restore database metadata and matching media together; verify key, size, checksum and URL resolution; measure recovery point and elapsed restore time; exercise credential separation and failure handling; retain evidence and gaps. Each restore record must include timestamps, backup identity, integrity results, restored database/media consistency, measured RPO and RTO, and issues found. A one-time successful restore is evidence for that exercise only and must not be described as proof of recurring compliance. The approved proposed operating target is a restore exercise twice per year, and the process cannot be accepted until named operational ownership is assigned. RPO 24 hours and RTO 24 hours remain targets, not guarantees, until demonstrated.
- **Dependencies:** Provider and account capabilities, operational ownership, budget, and a restorable test dataset.
- **Owner approval:** **Yes** for backup scope, isolation, cost, retention realization, and operational ownership. Objectives are not provider guarantees.

### Task 4C.2.14 — Decide public media URL, domain, and delivery policy

- **Objective:** Record the remaining owner decisions needed to use the approved stable owner-controlled media-hostname direction without configuring or provisioning infrastructure.
- **Prerequisites:** Task 4C.2.6 URL/CDN direction; provider choice may remain open, but any provider-dependent compatibility question must be recorded as unresolved rather than assumed.
- **Allowed scope:** Decision record and technical comparison only. Resolve domain ownership/control, CDN or equivalent delivery architecture, cache policy and the immutable-object-key assumption, CORS requirements, public/private media classification, legacy `/uploads/...` compatibility, and URL migration/rollback requirements.
- **Explicit exclusions:** Do not select a provider by implication; do not invent a domain; do not configure DNS, CORS, cache, CDN, buckets, credentials, or deployment; do not rewrite URLs or media records.
- **Expected areas:** New URL/delivery decision document and compatibility inventory requirements; no application changes.
- **Tests/acceptance:** Record each decision or explicitly mark it open; identify owner approval for domain, public/private classification, cache/CORS and compatibility; define measurable migration and rollback gates; show how old URLs remain available until references are verified.
- **Dependencies:** Must be completed before Task 4C.2.15 migration rehearsal. Provider-specific aspects can remain open only if the rehearsal does not depend on them; any such dependency blocks that rehearsal. Task 4C.2.16 production cutover remains separately authorized.
- **Owner approval:** **Yes** for domain ownership/use, public/private classification, cache/CORS policy, compatibility period and any change from the approved preferred direction. This task records approvals only and does not configure anything.

### Task 4C.2.15 — Inventory and rehearse legacy media migration without cutover

- **Objective:** Build a complete inventory and perform a non-production copy/checksum/URL compatibility rehearsal before any production migration.
- **Prerequisites:** Provider adapter; completed Task 4C.2.14 URL/domain/delivery decisions relevant to the rehearsal; verified backup/restore procedure; and access to a safe source copy. If any required URL/domain decision remains unresolved, this rehearsal cannot begin.
- **Allowed scope:** Read-only production inventory only if separately authorized; otherwise use a sanitized copy. Copy test data to non-production, verify checksums and references, and rehearse rollback.
- **Explicit exclusions:** No production object writes, record updates, old-file deletion, URL rewrite, or cutover without separate authorization.
- **Expected areas:** Migration tooling, read-only inventory/report tooling, tests, and runbook. Content field inventory must cover plain URL fields used by portfolio/CMS content, not only Media rows.
- **Tests/acceptance:** Every copied object matches source checksum/size; existing `/uploads/...` remains available in rehearsal; public URLs resolve; missing/duplicate/reference ambiguity is reported; rollback restores old path/URL service; no cleanup is run.
- **Dependencies:** Task 4C.2.14 decision outcomes, provider, backups, and reference inventory.
- **Owner approval:** **Yes** for any production inventory access or production object copy. The task itself does not authorize cutover.

### Task 4C.2.16 — Production media cutover (separate authorization required)

- **Objective:** Migrate production objects and metadata only after rehearsal and recovery evidence meet acceptance criteria.
- **Prerequisites:** Explicit owner authorization, provider and URL configuration approval, verified backup restore, complete inventory, successful rehearsal, rollback window, and operational monitoring.
- **Allowed scope:** A separately approved, auditable copy-verify-update sequence with old files/URLs retained throughout the approved rollback period.
- **Explicit exclusions:** No deletion of source files or objects, no automatic quarantine/deletion, and no cutover based on an uncertain write or commit.
- **Expected areas:** Migration runbook/tool, controlled metadata update, metrics/audit logs, and deployment configuration after approval.
- **Tests/acceptance:** Copy then verify checksum/head before metadata becomes ready; update metadata only after verification; preserve public URLs or verified compatibility; reconcile counts and references; test rollback; ensure no secrets in code/logs; record operator and outcome.
- **Dependencies:** All preceding provider, backup, and rehearsal tasks.
- **Owner approval:** **Yes, explicit production authorization required.**

### Task 4C.2.17 — Report-only reconciliation and operational readiness

- **Objective:** Report stale pending operations, missing ready objects, unreferenced candidates, and duplicate checksums without mutating or deleting data.
- **Prerequisites:** Final operation schema, reference inventory, storage adapters, and tested database/object observations.
- **Allowed scope:** Dry-run/report-only tooling, metrics, and operator runbook.
- **Explicit exclusions:** No setting `Media.upload_status` to `missing`; no quarantine or delete; no automatic state repair.
- **Expected areas:** Reconciliation command/service, tests, structured reports and runbook.
- **Tests/acceptance:** Deterministic fixtures for each anomaly; 24-hour pending grace honored; missing objects reported without DB mutation; ambiguous references reported as uncertain; repeated runs do not mutate data; access to reports is restricted if they contain sensitive identifiers.
- **Dependencies:** Operation records and provider-neutral `head`; provider-dependent observations require selected adapter.
- **Owner approval:** **No new decision** for read-only reporting within the approved policy. Any repair, quarantine, or deletion requires separate approval.

## 4. Safety and migration invariants

Every future implementation task must preserve these requirements:

1. Existing media URLs continue working during migration. Existing `/uploads/...` paths and content URL strings must not be abandoned until references are inventoried and verified.
2. Initial migration and reconciliation perform no destructive cleanup. No object is deleted because a database operation returned an uncertain error.
3. Verify stored object existence and content integrity (including the agreed checksum and size) before marking media ready or returning success.
4. Reconciliation starts and remains report-only unless a later, separate owner authorization says otherwise. Never automatically set `Media.upload_status` to `missing`.
5. Preserve the 30-day replay window, post-expiry tombstone uniqueness, accepted key syntax, invalid/repeated-header rejection, five-second wait with `Retry-After: 5`, and 24-hour pending grace.
6. Do not run production migrations or media cutover until backup and recovery requirements have been demonstrated through restore testing and separate production authorization.
7. Provider credentials and production configuration must not be embedded in source code, logs, fixtures, or committed files.
8. An ambiguous database commit is not proof of rollback. Reconcile operation identity before retrying; do not delete possibly referenced content.
9. Do not infer that a provider supports conditional writes, version recovery, checksum semantics, or deletion recovery. Verify each capability for the selected provider.

## 5. Acceptance and verification strategy

| Verification type | Can be done provider-free/local | Requires PostgreSQL or provider infrastructure |
|---|---|---|
| Unit tests | Key/header validation, fingerprint canonicalization, state transition rules, URL construction, adapter contract, retry classification and deterministic backoff, error redaction. | None for pure logic. |
| Local filesystem integration | Put/head/checksum, exclusive immutable-key behavior, partial write cleanup before DB reference, missing file, path traversal protection, URL compatibility. | None beyond local filesystem. |
| Database integration | Basic migration/model checks can use a disposable local database where supported. | PostgreSQL 16.14 is required for actual transaction, uniqueness, lock ordering, separate-connection concurrency, lease takeover, uncertain-commit recovery, migration and rollback assertions. Never substitute SQLite for these properties. |
| Concurrency and stale-worker tests | Deterministic fakes can test service decisions. | PostgreSQL tests with independent connections/barriers for duplicate operation claims, generation fencing, lease renewal/takeover and rollback. Object-store races also require adapter/provider testing. |
| Failure injection | Injected local/DB failures can test service branches and no-cleanup rules. | Provider timeout/429/5xx, ambiguous write result, checksum mismatch, and `head` failures require a real compatible non-production provider/test service to verify actual error mapping. Mock tests do not prove provider semantics. |
| Migration and rollback | Offline review and disposable-schema checks before remote provider data exists. | Execute upgrade/downgrade or documented forward-recovery plan against disposable PostgreSQL; test upgrade from supported revisions and verify constraints/model agreement. Production migration remains separately authorized. |
| Backup restoration | Synthetic local backup/restore tests can validate manifest logic. | RPO/RTO evidence requires the selected provider/account and isolated backup/restore environment; measure actual restore results. |
| Browser/CMS | Automated frontend API tests and manual local CMS/portfolio checks can verify unchanged response use and image display. | Public URL, CDN caching/CORS, domain and browser delivery behavior require the approved non-production deployment environment. |
| Production verification | Not local. | Only after separate authorization, with approved access, monitoring, rollback, and no destructive cleanup. No production verification is authorized by this plan. |

For every future task, report exact commands and actual test counts/results. Distinguish code review, unit tests, PostgreSQL integration, real-provider tests, browser checks, restore drills, and production verification. A mock or workflow definition does not establish a real PostgreSQL/provider result.

## 6. Readiness summary and recommended order

**Ready as policy constraints:** existing URL continuity; the seven Task 4C.2.4 idempotency/reconciliation rules; Task 4C.2.6 lease values and fencing requirements; provisional retry parameters and exclusions; report-only reconciliation; backup target objectives; stable owner-controlled URL direction.

**Ready for design, not direct implementation:** operation schema/state machine, principal pseudonymization, transaction boundaries, retry/timeout coordination, detailed failure handling, media-reference inventory, and backup runbook.

**Blocked on owner decision or infrastructure approval:** provider selection and non-production account, provider/domain/CDN configuration, any unresolved operation schema/retention behavior, provider-specific error mapping, production copy/cutover, quarantine, and deletion.

The dependency order is: **Task 4C.2.8 design/decision closure → 4C.2.9 local contract (blocked on reviewed/reconstructed Task 4C.2.2 contract) → 4C.2.10 provider-neutral operation lifecycle → 4C.2.11 provider decision → 4C.2.12 provider adapter → 4C.2.13 restore evidence and assigned ownership → 4C.2.14 URL/domain/delivery decisions → 4C.2.15 migration rehearsal → 4C.2.16 separately authorized production cutover → 4C.2.17 report-only reconciliation operations.** Reconciliation design can be prepared earlier, but production observations or mutations require their own authorization; destructive actions remain excluded. Any provider, URL, backup, or compatibility prerequisite unresolved at a gate blocks the dependent task. Reconciliation remains report-only and never implies permission for deletion.

**Recommended next task:** Task 4C.2.8, a provider-neutral operation-schema and failure-state design review that closes unresolved technical decisions and identifies any additional owner approvals. Do not begin implementation or provider provisioning until that design is reviewed.
