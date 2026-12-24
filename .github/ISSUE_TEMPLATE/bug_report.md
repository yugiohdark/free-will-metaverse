---
name: Bug report
about: Report a reproducible, non-sensitive problem with the harness
---

<!-- For vulnerabilities, follow SECURITY.md instead of posting details here.
Never include real tokens, credentials, cookies, stream keys, private memory,
account identifiers, or unredacted logs and screenshots. Use synthetic fixtures. -->

## Summary

Describe the problem and its impact.

## Environment

- Harness revision or version:
- Operating system and Python version:
- uv version:
- Agent framework / SDK / provider, if relevant (any framework is welcome):
- Mode: local demo / external agent / built-in Bedrock / other:
- Browser or Roblox Studio version, if relevant:

## Minimal reproduction

1.
2.
3.

Provide a small, sanitized configuration or fixture when useful. Do not require
maintainers to supply production credentials, spend money, publish, or go live.

## Expected behavior

## Actual behavior

## Checks and evidence

Include commands run, actual results, and sanitized errors. State which behavior
was tested locally, mocked, skipped, or verified live; fixtures are not proof of
live Roblox rendering, paid provider access, or a running public broadcast.

## Safety checklist

- [ ] I checked SECURITY.md and this report is safe to discuss publicly.
- [ ] I removed secrets and personal or private data from all attachments.
- [ ] I identified any external services needed to reproduce the issue.
- [ ] For budget issues, I distinguished the built-in Bedrock ledger from external
      agent spend, which the harness cannot independently verify.
