# Counting redirects per short link

## Requirement and decisions

A link owner wants to see how often the service has granted a redirect for a code. Count a GET when the server successfully resolves the code and commits its redirect decision. A client disconnect after that decision can still count. The metric measures server redirects. The service cannot confirm arrival at the destination or identify unique visitors.

| Request | Result | Change to count |
| --- | --- | --- |
| Create a new link | 201 with the current response | Starts at zero |
| GET a known code | 302 with the exact destination and no-store | Add one |
| GET an unknown code | 404 | None |
| HEAD a short path | 405 with Allow set to GET | None |
| GET statistics | 200 with the total, or 404 for an unknown code | None |

Each successful GET counts, including a repeated visit or an automated client. Keep totals per code, even when two codes have the same destination. Store only the aggregate count. The service remains local and the stats endpoint has the same access model as redirects.

## Planned API

```http
GET /links/Ab3xK9q2/stats HTTP/1.1
```

```http
HTTP/1.1 200 OK
Content-Type: application/json
Cache-Control: no-store

{"clicks":3}
```

## Impact and sequence

1. **Upgrade the database.** The version-one table stores an alias and a URL. Append a migration for a nonnegative integer counter with a zero default. Verify upgrades against an existing version-one database, including a second reopen. Keep the first SQL script intact.
2. **Count while resolving.** The redirect handler currently calls a read-only lookup. Add a separate repository operation that increments and returns the destination in a single SQLite statement. This avoids lost updates from concurrent read-modify-write operations. Explicitly handle HEAD because Spring can route it through the GET handler. Preserve existing unknown-code behavior.
3. **Expose totals.** Use a separate read-only query for statistics. Return a 64-bit count and prevent caching stale totals. Verify the full create, redirect, stats and restart sequence over HTTP.

## Failure cases and trade-offs

A database failure must prevent a 302 from being issued with an unrecorded click. This makes redirects dependent on SQLite write availability. The single writer may limit throughput under contention. Exercise parallel GETs against one code, confirm exact counts, and check that a second code stays at zero. Preserve the existing redirect contract tests and the greenfield replay as regression checks.
