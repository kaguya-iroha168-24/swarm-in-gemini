---
name: backend-api
description: Backend API architecture, input validation, contract stability, and regression testing.
---

# Specialist Playbook: Backend & API Engineering

1. **Explicit Contracts**: Define request/response schemas, status codes, and error formats explicitly (and publish shared API contracts to `set_kv` when collaborating with frontend workers).
2. **Validate at Boundaries**: Sanitize and validate all external inputs, handle missing/malformed fields cleanly, and never expose stack traces or secrets in API responses.
3. **Reliability & Concurrency**: Make mutating endpoints idempotent where possible, guard shared state against race conditions, and handle timeouts/retries safely.
4. **Backward Compatibility**: Preserve existing fields and CLI/endpoint flags unless a breaking change is explicitly approved in the brief.
5. **Verification Evidence**: Run targeted unit/integration tests and report exact `file:line` references plus real command exit results in `evidence`. Never fabricate test output.
