# Publication audit failures (run 332)

Keep the full audit blocking publication. In frontend_publication_validation.py
give test:audit a private temporary directory on the checkout filesystem,
clean it on exit and classify audit failures before matching content strings.
In target_repo_publication.py surface the first actual audit error without
terminal colors. Preserve raw artifacts and real lint taxonomy handling.

Verify with the frontend validation coverage tests, make lint/type/test,
test-boundaries, quality-gate and a real audit against the staged article.
Do not publish or modify article identity.

For PR 505 unblock the dependency gate by refreshing parse5 only in the
editorial evaluation lockfile. Verify both npm audits and make quality.
