---
name: security-review
description: Application security review - secrets, injection, authn/authz, dependencies, configuration hardening.
keywords: [security, vulnerability, vulnerabilities, owasp, secrets, injection, xss, csrf, authentication, authorization, jwt, cve, hardening]
allowed_tools: []
---

# Security review

- Look for: hard-coded secrets/keys, SQL/command/template injection, XSS, CSRF, insecure deserialization, path traversal, SSRF.
- Check authn/authz on every entry point; JWT validation (signature, expiry, audience); password hashing (bcrypt/argon2).
- Review dependencies for known CVEs (`npm audit`, `mvn dependency-check`, `pip-audit`) and unsafe configuration (CORS `*`, debug on, verbose errors).
- When you find a secret, report its location only; never print or reuse the value.
- Rank findings by impact and exploitability and propose concrete fixes.
