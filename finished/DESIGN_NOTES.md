# Design notes: retries, expiration, and concurrent updates

These notes document the production reasoning behind the in-memory practice implementation. The process-local `RLock` is sufficient only for threads sharing one `IssueService` instance. A multi-process or multi-host deployment needs database transactions and database-enforced uniqueness.

## Idempotent create: the complete atomic sequence

The idempotency scope is **(user, project, key)**. The same key can therefore be reused by another user or in another project without colliding.

For a create request, the logical sequence is:

1. Authenticate the caller and verify project membership.
2. Validate the request and normalize its canonical business payload. Here, the title is stripped and the description is preserved exactly.
3. Compute a deterministic fingerprint from the canonical payload. Object-key ordering must not affect the fingerprint.
4. Enter the critical section (or database transaction).
5. Look up the idempotency record using the complete scope: `(user, project, key)`.
6. If a record exists, compare fingerprints. Return the current stored issue for a matching payload; return a conflict for a different payload.
7. If no record exists, allocate the ID, insert the issue, and publish the idempotency mapping as one atomic operation.
8. Commit before reporting success.

The key invariant is that another request must never observe an idempotency mapping without its issue, or an issue created for that key without the mapping. In a database, use a unique constraint on `(user_id, project_id, idempotency_key)` and write the issue plus key record in the same transaction. Handle a uniqueness race by loading and comparing the winning record.

The practice validates membership and canonicalizes the payload before acquiring its in-process lock because its membership configuration is treated as stable. If membership can change concurrently, authorization must be checked against a consistent transactional view (or rechecked inside the transaction).

## Idempotency-key expiration

Expiration is an API contract, not merely a cleanup task.

- Publish a retry horizon, such as “the server guarantees replay for at least N hours after the first successful request.” Choose N based on client retry behavior and business risk; do not silently pick a short TTL.
- Keep the full idempotency record for at least that horizon. A cleanup worker may delete expired records in bounded batches. In a single-process implementation, coordinate lookup and deletion under the same lock.
- After deletion, a late retry may create a second issue. That is the storage-saving trade-off and must be documented to clients.
- If late duplicates are unacceptable, retain a compact tombstone for the key after discarding the full response. A tombstone can reject a late retry, but cannot replay the original response. Tombstones still require a retention policy and storage.
- Do not extend the guaranteed retry horizon merely because a key was read unless the API explicitly promises a sliding window; otherwise clients cannot know when their guarantee ends.

For durable systems, store an expiry timestamp and make cleanup safe against concurrent requests. The unique constraint remains the final protection against two workers creating the same scoped key.

## Optimistic concurrency control versus row locks

This service uses an optimistic version check: the caller supplies the version it read, and the update succeeds only if the stored version still matches. In a database, express this as a conditional update, for example:

```sql
UPDATE issues
SET status = :new_status, version = version + 1
WHERE id = :issue_id AND version = :expected_version;
```

If the affected-row count is zero, return a conflict. The client should fetch the latest state, reconcile the user's intent, and decide whether to submit a new update. It should not blindly retry the same stale write. This adds conflict-handling work for callers, but avoids holding a row lock while application code decides what to do.

A row lock (for example, `SELECT ... FOR UPDATE`) serializes writers while a transaction holds the row. It can simplify multi-step decisions that must inspect and then update the row, but waiting transactions consume database resources and can increase latency.

When a transaction locks multiple rows, acquire them in a consistent global order (for example, ascending primary key). Inconsistent lock order can create a deadlock: transaction A holds row 1 and waits for row 2 while transaction B holds row 2 and waits for row 1. Keep transactions short and still handle database deadlock or serialization failures safely.

Neither strategy is universally “maximum consistency.” Both can be correct when used transactionally. Choose based on contention, the number of rows involved, and whether callers can reasonably handle version conflicts.
