---
name: testing
description: Writing and fixing tests - unit, integration and end-to-end across JUnit, pytest, Jest/Vitest, Cypress/Playwright.
keywords: [test, tests, testing, unit, integration, e2e, junit, pytest, jest, vitest, cypress, playwright, mock, coverage, mockito]
allowed_tools: []
---

# Testing

- Run the existing test command first to get a baseline; fix failures one at a time from the first error.
- Test behaviour, not implementation: arrange/act/assert, one reason to fail per test, descriptive names.
- Mock only boundaries (network, DB, clock); prefer real objects inside the unit under test.
- Add a regression test for every bug fixed; keep tests deterministic (no sleeps, fixed clocks, isolated data).
- Report which tests were run and their actual result; do not claim success without running them.
