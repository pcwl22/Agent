# Complete numeric values and adjacent rule matches

This extends the 2026-10-01 candidate-matching work. The baseline is the saved
5.3 worktree, including its prior uncommitted changes, rather than Git HEAD.

## Behaviour

- Packaged patterns advance from `zero-iteration-5.3` to `5.4`; the 40 rule IDs,
  thresholds, contract-type filtering and scoring policy stay the same.
- The percentage alias consumes the number after `百分之`, including Chinese
  decimals and normalized fullwidth digits. A 20% or 30% total penalty is
  rejected by the existing strict threshold; 50% is medium and 150% is high.
  Explicit total-penalty caps reuse that same alias.
- Payment windows and generated proximity gaps prefer the nearest qualifying
  terms. Threshold rules also search overlapping starts, so an earlier safe or
  excluded candidate cannot consume the next obligation. Candidate spans are
  deduplicated across alternatives. Nonthreshold rules keep normal `finditer`.
- Payment exclusions use `none_of_scope: match`: check the actual positive
  span, rather than unrelated delivery deadlines in the same sentence. The
  existing clause-wide default and opt-in sentence-wide scope remain available.
- Payment durations recognize working/natural days with or without `个`, Arabic
  and Chinese decimals, and digit-by-digit Chinese numbers such as `一二〇`.
  Numeric boundaries prevent a decimal from being interpreted as its final
  digits. Calendar dates with whitespace after `月` remain excluded by the
  duration parser. The existing undetermined-date finding still requests review.
- Normalization stays length-preserving, so evidence offsets and fullwidth
  quotations continue to point into the original clause. At most one strongest
  finding is emitted for each rule and clause.

Working days are reported as the count written in the contract, with no calendar
conversion. This change does not assess holidays or create new legal thresholds.

## Verification on 2026-10-02

- 43 synthetic boundary regressions: 32 failed and 11 passed against frozen 5.3
  code **and** YAML; all 43 pass with 5.4. The combined boundary, candidate and
  existing matching regressions total 123 passing cases.
- Project Python 3.12.13: full offline backend run has 747 passed, 84 skipped.
  Skipped cases need isolated PostgreSQL/Milvus; no deployment database or
  external model was used.
- Public evaluation is unchanged: 70/70 labeled cases and 250/250 smoke cases
  pass. All labeled hit sets are identical; the existing partial-label review
  queue remains 138 entries. These results do not establish private accuracy.
- Seven-run synthetic 800-clause rule benchmark: median 36.19 ms before and
  60.67 ms after, emitting 2 versus 402 findings. The fixture deliberately
  repeats the previously missed patterns. This measures rule execution only;
  it demonstrates the cost of detecting more candidates, not a speed gain or
  end-to-end document processing performance.
- Repository Ruff checks, deterministic public-suite artifacts and whitespace
  validation pass. Public labels and private holdout/release gates are unchanged.

The running local deployment still uses its prior image and authoritative signed
rule snapshot. Applying 5.4 requires rebuilding the image and promoting the new
rule version through the existing governance flow. This task changes source and
tests; it does not deploy or replace tenant snapshots.
