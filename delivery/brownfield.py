"""Reconstruct analytics on top of the original redirect API."""
from .greenfield import replay


DESIGN = {
    "intent": "Update the SQLite redirect path atomically and expose a separate read-only stats query.",
    "acceptance_criteria": [
        "Migrate version-one links with zero counts and preserve their destinations.",
        "Count 32 concurrent redirects exactly once each and isolate totals by alias.",
        "HEAD, unknown aliases and statistics reads must never increment the counter.",
        "GET /links/{code}/stats reports the total after a process restart.",
    ],
    "impacted_files": [
        "src/main/java/io/github/sriped/shortlink/ShortLinkController.java",
        "src/main/java/io/github/sriped/shortlink/ShortLinkRepository.java",
        "src/test/java/io/github/sriped/shortlink/ShortLinkRepositoryTest.java",
        "src/test/java/io/github/sriped/shortlink/ShortLinkRedirectTest.java",
    ],
    "open_questions": [],
}


if __name__ == "__main__":
    replay("core-v1", "86785a0", "Count successful redirects per link and expose click totals.", DESIGN)
