# Risk detection across multiple matches

## Problem

A single clause may contain several payment schedules, liability provisions or
party-specific rights. The old engine checked only the first regex match. A
30-day payment could hide a subsequent 120-day payment; a 35% penalty could hide
a subsequent 150% penalty. Party-impact detection also included unrelated
sentences in the same clause, so an unrelated obligation could turn a right
granted to the reviewing party into an unfavorable finding.

## Behaviour

- Stream all nonempty matches from every compiled alternative, respecting the
  existing clause-wide or sentence-wide exclusions and contract-type scopes.
- Apply the role heuristic to the sentence containing each match. When a rule
  explicitly matches across sentences, use the entire matched sentence span.
  Ambiguous ownership remains visible for review.
- Check each candidate's numeric threshold. A rejected candidate does not stop
  evaluation of later matches or other regex alternatives.
- Daily-rate regexes consume the complete fractional rate, so a match cannot
  end at `万分之` and mistakenly reuse an earlier total penalty percentage.
  The packaged pattern rules advance from zero-iteration-5.2 to 5.3 with the
  same 40 rule IDs and thresholds.
- Accumulate Chinese decimal digits as integers before division, preventing
  `零点零五` from becoming `0.05000000000000001` and falsely exceeding 0.05.
- Produce at most one finding per rule and clause. Prefer higher severity,
  then a determined threshold, then greater distance past the threshold, then
  an earlier occurrence. This prevents repeated provisions from inflating the
  report attention score while preserving the strongest evidence.
- Store `match_start` and `match_end` as zero-based, end-exclusive offsets into
  the original clause text, including fullwidth characters. The displayed quote
  remains the existing whitespace-normalized, length-limited excerpt.
- Preserve immutable rule snapshots, existing risk thresholds, source identity,
  optional-model switches and private holdout release requirements.

## Verification

`tests/test_risk_detection_candidates.py` uses explicitly synthetic clauses to
cover safe-before-risk payment schedules, alternate regexes, penalty severity,
daily rates, both party perspectives, unrelated obligations, safe boundaries
and original fullwidth evidence. These tests establish software behaviour;
they do not establish independent human labels or real-contract accuracy.

The local Docker candidate remains on its existing image and signed rule
snapshot. Applying this source change to that environment requires a new image
and the normal governed rule-version promotion; editing packaged YAML does not
replace a tenant's authoritative signed snapshot.

### Validation on 2026-10-01

- Python 3.12.13 project environment: `pytest --allow-missing-postgres`
  completed with 704 passed and 84 skipped. The skipped tests require separate
  PostgreSQL/Milvus infrastructure; no deployment database was used.
- All 16 synthetic candidate regressions passed. In the initial set of 12,
  10 failed against the original engine before the fix.
- Existing public evaluation: all 70 labeled cases and 250 smoke cases passed
  both before and after. An additional daily-rate hit in a partial-label case
  (`ent-v1-reg-real-r-pattern-repurchase-valuation`, 0.1%/day) remains in the
  review queue; its expected labels were not changed.
- Five-run synthetic 800-clause rule-only benchmark: median 39.24 ms before,
  43.26 ms after, with 100 additional detected payment findings. This measures
  rule execution only and is not an end-to-end PDF or model benchmark.
- Repository Ruff checks, deterministic evaluation-artifact checks and
  `git diff --check` passed. No private holdout or release gate was relaxed.

### Browser user simulation

- Eight scenarios passed against a separate production-configured Docker stack
  using the current optimized backend files and a newly signed rule snapshot.
  Source SHA-256 checks prove the tested image contains the optimization.
- Seven desktop scenarios cover mixed payment schedules, penalty severity,
  safe boundaries, both party perspectives, daily rates and alternate regexes.
- User clicks confirmed a payment finding; its persisted status and the content
  of downloaded Markdown, DOCX and PDF reports were verified. Logout revoked
  browser access to the report.
- A 390-pixel mobile scenario used the actual worker, refreshed a task deep link,
  recovered four completed Agent states and opened the risk report. No document
  horizontal overflow or page runtime errors were observed.
- All 20 default mock-API browser regressions passed. The new real-backend suite
  is excluded from default runs and requires explicit simulation credentials.
- The test harness respects Nginx's login rate limit and uses Chromium's own
  fetch for Secure-cookie authentication over loopback HTTP. It does not relax
  the application's rate limit or session-cookie policy.
- Fixtures and user confirmation actions are automated and synthetic. No human
  holdout, actual data authorization or formal release evidence was created.
