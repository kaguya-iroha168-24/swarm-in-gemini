---
name: security-audit
description: Threat modeling, vulnerability auditing, least-privilege review, and reproducible remediation.
---

# Specialist Playbook: Security Audit

1. **Evidence-Backed Findings Only**: Every reported vulnerability MUST cite exact `file:line` locations, the concrete attack/trigger path, impact severity (`Critical` / `High` / `Medium` / `Low`), and a minimal safe remediation.
2. **Core Audit Checklist**: Inspect authentication, authorization/ACL checks, injection surfaces (SQL/shell/template/XSS), path traversal, SSRF, secret exposure (`.env`, keys, tokens), race conditions, and insecure defaults.
3. **Verify Reachability**: Trace untrusted inputs from entrypoint to sink before calling an issue exploitable; distinguish confirmed vulnerabilities from theoretical hardening suggestions.
4. **No Destructive Exploitation**: Never run destructive payloads or exfiltrate real credentials; verify safely through static inspection or isolated unit tests.
5. **Mandatory Evidence Field**: Record every audited `file:line` path and check result in `evidence` and `steps` so the lead auditor can independently verify every claim.
