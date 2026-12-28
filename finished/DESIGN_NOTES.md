# Design reasoning

## Q175 — What must be atomic for a retry to return an existing issue reliably?

The complete create operation must be atomic within the idempotency scope **(user, project, key)**. First, authenticate the caller, verify project membership, validate the request, and normalize the payload so equivalent requests produce the same canonical representation. Then, inside one critical section or database transaction, look up that scoped key and compare the stored payload fingerprint. If it matches, return the current issue; if it differs, return a conflict. If no record exists, allocate the ID, insert the issue, and publish the key-to-issue mapping before committing.

This prevents two concurrent retries from creating duplicate issues or observing a key mapping without its issue. In production, use a database unique constraint on `(user_id, project_id, idempotency_key)` and write the issue and idempotency record in the same transaction. The in-memory lock only coordinates threads sharing one service instance; it does not protect multiple processes or hosts.

## Q235 — How would you expire idempotency keys without breaking clients?

I would publish a guaranteed retry horizon, such as replay being supported for at least 24 hours, and retain each idempotency record for at least that period. The exact duration should match client retry behavior and the cost of accidental duplicate operations. Cleanup can delete expired records in batches, coordinated with key lookup so a request cannot race with deletion.

After the horizon, deleting the record means a late retry may create a second issue. I would document that trade-off clearly. If late duplicates are too costly, I would retain a smaller tombstone after removing the full response; it can reject a late retry, although it can no longer replay the original result. I would not silently extend the guarantee or use a sliding expiration unless the API contract explicitly promises it.

## Q368 — Compare optimistic version checks with database row locking.

Optimistic concurrency control (OCC) lets concurrent requests proceed, but updates only when the caller's expected version still matches the stored version—for example, with an `UPDATE ... WHERE id = :id AND version = :expected_version`. If no row is updated, return a conflict. The caller must fetch the latest state, reconcile the change, and decide whether to retry; blindly resending the stale version will fail again. OCC works well when conflicts are uncommon and avoids holding locks while application code runs.

A row lock, such as `SELECT ... FOR UPDATE`, makes competing transactions wait while one transaction reads and updates the locked row. This can simplify multi-step updates under contention, but increases waiting and transaction resource usage. When locking multiple rows, acquire them in a consistent order (for example, ascending ID) to reduce deadlocks; still handle deadlock or serialization failures. Neither approach is automatically more consistent: correctness depends on transaction boundaries and conflict handling.
