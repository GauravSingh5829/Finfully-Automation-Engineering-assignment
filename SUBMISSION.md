# Submission

**Name:** Gaurav Kumar Singh
**Time spent:** ~60 minutes

## 1. Which defect would have caused the most damage in production, and what
## would the damage have been?

The missing idempotency key handling during network timeouts and retries would have caused the most financial and operational damage. When a network timeout occurred (`ghost_timeout`), the accounting system actually recorded the invoice, but the pipeline treated it as a failure and posted it a second time without an `Idempotency-Key`. This led to duplicate financial documents posted in the accounting ledger, artificially inflating sales totals and forcing accounting teams to manually issue credit notes and reversal entries.

## 2. What did you notice and deliberately not fix?

I noticed that the mock API does not support multi-process file locking on the journal/ledger files. I deliberately left file locking out of scope because the CLI contract specifies a single-process nightly batch job where concurrent executions are not intended. Additionally, non-retryable 422 errors (e.g. closed accounting periods) were left un-retried per specification.

## 3. Anything you would do with more time

* Add structured JSON logging with error codes to assist operational debugging.
* Implement exponential backoff with jitter for transient HTTP 5xx retries.
* Introduce strict pydantic / dataclass type validation for raw CSV line inputs.
* Add mock network partition unit tests for edge-case idempotency keys.

## 4. How you worked

Used Antigravity AI assistant for static code analysis, identifying edge cases in currency regex formatting and line deduplication, drafting specification-compliant unit tests, and verifying reconciliation identities against the test dataset.
