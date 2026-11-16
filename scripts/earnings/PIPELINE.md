# Earnings cron completion and synchronization

`earnings_cron.sh` holds an OS file lock for the full run. `BATCH` must be a
positive integer. `DRY_RUN=1` skips model calls, portfolio/calendar refresh,
marker deletion, and vault sync; it still queries SEC and logs the planned work.

## Completion

Before each batch, `verify_completion.py snapshot` records registry rows and
available note hashes. After the model exits, each ticker is verified separately:

- Registry ticker, quarter and actual release date match the note frontmatter.
- The note passes `lint_note_format.py` and all embedded wiki attachments exist
  beside it and contain data.
- Reaction dates cannot precede release dates or be on the release day for an
  after-close release. This is a consistency check, not an exchange calendar.
- A release may precede the SEC filing by up to seven calendar days. An unchanged
  older note cannot satisfy a later filing. Validated accession-to-note mappings
  are stored in `earnings_filings` to prevent the date difference causing retries.

Results are recorded in `state/TICKER_FILING.before.result.json` as `generated`,
`already_exists` or `failed`. A failed ticker's marker is released even when
another ticker in the same batch succeeded. Model exit errors and sync errors
produce a nonzero cron exit. A long textual explanation alone is never success.

Supplementary audited/reviewed statements are deduplicated only when an explicit
period matches an existing calendar-quarter note and its plausible release date.
Preliminary notes and unknown/fiscal periods remain eligible. The filing accession,
filing date, covered period, event type and skip reason persist in `earnings_filings`.
Legacy registry events remain unchanged; schema creation is additive on first use.

## Synchronization

Only the outer cron invokes `sync_staged.sh`. `safe_sync.py` preflights the entire
staging tree by SHA-256 before publishing anything. If an existing vault file
has different content, the entire sync stops, both versions remain, and conflicting
paths appear in the log and `state/sync_status.json`. It never chooses a winner.
Reports that fail lint/coverage or reference missing embedded attachments are also
blocked at sync, even if a caller bypassed the completion verifier. New files are published atomically without replacing an existing destination.
Staging is cleared only after destination and source hashes have been verified.
A separate OS lock prevents overlapping publisher processes.

Inspect without publishing:

```sh
python3 scripts/earnings/safe_sync.py --dry-run
```

For a conflict, compare both versions. Preserve the version to keep in the vault;
archive the other version outside `vault-staging` before retrying. Do not blindly
re-run `rsync -a` or delete the staging directory. Permission/deadlock errors are
reported as their actual OS errors. After sync, the reading list, mirror, and
extraction/financial maintenance run with failures propagated.

The prompt also requires explicit price timestamps and intraday/close labels,
percentage-point changes, distinct consensus/guidance/estimate sources, and an
explicit forecast/discount/terminal-value model for DCF. Those narrative rules
are not a complete automatic numerical audit or a rewrite of historical notes.

## Regression tests

```sh
python3 -m unittest discover -s tests -p test_earnings_pipeline.py -v
```

Tests use temporary databases, vaults and model stubs. No live model session or
production database is needed.

## Editorial synthesis profile

New reports follow `EDITORIAL.md` and declare `editorial: synthesis-v2` alongside
`format: analyst-v2`. Rule C2 requires substantive named sections for ten topics:
historical trends, growth/business model, profitability/scale, cash/funding,
outlook/catalysts, competition/execution, prior thesis review, valuation,
position decision, and future thesis tracking. `report_coverage.py` supplies
structural results that are also saved in each successful completion result.
A heading, pasted source excerpt, or reference checklist alone cannot pass.
This checks structure, not factual correctness or semantic completeness; the
author must still validate sources, calculations, uncertainty and conclusions.

The editorial target is generally 3,500–5,000 CJK characters, with flexibility
for complex companies. Length below 3,000 or over 6,500 and excessive density
produce R3 review warnings rather than hard failures. No three-table or 25-bullet
cap applies to v2; evidence that changes the thesis stays in the main report.
The six sections, official image, caption, long-paragraph and terminology checks
remain. Older synthesis-v1 reports retain their original R2 limits and other
legacy reports retain their original lint behavior. New cron output must use v2.

## Bullet-led presentation preference

New reports also declare `layout: bullet-led`. Use bold primary conclusions and
one level of evidence/interpretation sub-items, usually 3–6 primary items per
subsection. Full analysis, tables, calculations and source caveats stay intact.
R4 warns when explanatory text is mostly prose or list nesting exceeds two
levels. Density review counts primary bullets rather than penalizing evidence
sub-items; completeness C2 remains mandatory. Short prose is still useful for
introductions, captions and formula transitions.
