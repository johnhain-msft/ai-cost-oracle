# PR #5 absorption into PR #7

Compared `origin/main...origin/sdlc/weekly-audit-2026-12-08` (344b60a)
with `origin/main...origin/sdlc/weekly-audit-2026-12-22` (56049e4).
PR #7 is retained; no published rate was changed in this work.

## Ported

- `tests/test_pricing.py`: the missing Haiku 5.5 base-rate assertions, the
  exact 100,000/100,001-token boundary and mixed cache/write example, Sonnet 5
  plain-token cost, and #5's combined model-specific cache-read/write examples.
  Added the missing dotted Opus 5.5 and explicit Fable 5/5.2 id assertions.
- `tests/test_estimator.py`: both review reproductions now have regression
  cases built from real transcript scans. #5's p75 estimate changes from
  $0.033 to $0.0066 at the short tier; #7's changes from $0.0355 to $0.0071.
  The observed requests cost $0.0046–$0.0064 and $0.0011–$0.0065 respectively;
  the estimates still use the existing independent token-category marginals
  for amounts, but use observed joint prompt lengths to select the tier.
- `tests/test_corpus.py`: coverage for per-model and all-model joint prompt
  summaries, including both cache-write durations and excluding output.

## Already present or deliberately not ported

- All #5 model ids and published rates are already in #7, including Fable and
  Mythos 5.1/5.2, Opus/Sonnet 5.5, the legacy Opus 4 ids and Sonnet 4.
  #7 additionally retains Opus/Sonnet 5.6. The longer-before-prefix table order
  is already present and protected by #7's no-shadowed-id test.
- #5 printed Haiku's long-prompt rates inline in parentheses; #7 prints them
  on a second line. Both expose the threshold and long input/output rates.
  Kept #7's output and its CLI assertion rather than duplicating or replacing it.
- #5's per-model cache-read multiplier and optional long tier are already
  present. Kept #7's tier-field validation and explicit rate selection rather
  than #5's `or` fallback for absent rates; kept #7's 2026-12-22 confirmation
  date rather than rolling it back to 2026-12-08.
- #5's README suggestions to update the test-count badge/layout were not in
  its diff. The badge is explicitly off-limits; the layout count was also left
  alone to avoid unrelated README count changes. The README changes here are
  for prompt-length training and the legacy fallback.
- Fast mode, Batch discounts, and the US-only inference surcharge remain
  unmodeled (the inputs are not in the histories); `claude-mythos-preview`
  remains absent because #5 reported no published rate, and the Copilot
  nano-AIU conversion remains unchanged. These were not rate-table changes.
- #5's bug was not copied: the estimator now selects tiers from observed
  prompt-length percentiles. Version-2 corpora still load and conservatively
  select base rates when the prompt summary is absent; retraining collects it.

## Verification

- On 56049e4, both reproductions failed with
  `python -m pytest tests/test_estimator.py -q -k haiku_tier_uses_joint`:
  $0.033 and $0.0355 rather than $0.0066 and $0.0071.
- After the fix, temporarily reverting only the estimator's prompt-length
  override caused the same two failures; restoring it made them pass again.
- `python -m pytest tests/ -v`: 118 passed on Python 3.13. The mechanical
  gate passed changed-file lint and the full suite.
