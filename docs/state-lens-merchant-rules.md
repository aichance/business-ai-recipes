# A saved category rule, tested on the next CSV import

A category correction should survive reload **and apply to a different transaction**.
We checked both on the public [クレカのつかいみち / Meisai Lens](https://meisai-lens.vercel.app/)
using its fictional demo and one authored fictional CSV row. This is an
**operator-run example with the common State Lens0.7**, not the app author's execution report.

## What happened

The app supplied48 fictional transactions. We selected `カフェ こもれび`, then
imported another transaction for that merchant: a different date, `1,731` yen.
The original record, new record, transaction counts and category values were
checked independently of the report.

| Fresh browser scenario | Plain Playwright | Same checks + common State Lens0.7 |
| --- | --- | --- |
| Keep the default classifier | New row: `dining` / 飲食店; survives reload | Same result |
| Change the original row to その他 first | Saved rule: `other`; new row: `other`; both survive reload | Same result |

All four runs passed. Each started in a separate temporary BrowserContext,
loaded the app's48-row fictional demo, and finished with49 local rows.
No real financial data, accounts, server mutations or application source changes were used.
The checks permitted only GET/HEAD requests to the public app origin.
[Versions, asset hashes and per-run results](state-lens-merchant-rules-measurements.json).

**Default classifier, new fictional transaction after reload:**

![The filtered fictional transactions include the new 1,731-yen cafe row classified as 飲食店.](state-lens-merchant-rules-default.png)

**User override, the same new fictional transaction after reload:**

![After saving a rule, the new 1,731-yen cafe row is classified as その他 and remains so after reload.](state-lens-merchant-rules-override.png)

## Inspect the selected state beside the UI

[Open the default-classifier HTML](https://aichance.github.io/business-ai-recipes/state-lens-merchant-rules-default.html) ·
[Open the user-override HTML](https://aichance.github.io/business-ai-recipes/state-lens-merchant-rules-override.html)

Each common-library HTML contains five selected-state checkpoints and screenshots:
fictional demo, category decision, original reload, new CSV import, imported-row reload.
It observes two known JSON paths under `localStorage['meisai-lens:data:v1']`:
`/merchantRules` and `/transactions/0`.

The first array position changes identity when the new CSV record is inserted.
The test asserts the old head's ID before import, the new record's ID/date/merchant/amount
after import, and finds the original transaction by its ID throughout.
This is a record insertion, not an edit to the old first transaction.
Array positions alone do not establish identity.

The saved-rule snapshot shows that the correction persisted. Separate assertions
check that the new CSV row actually uses it. At each checkpoint, explicit native
`storageState` and page reads agree; the common helper's selected fields match those
native values. Plain Playwright and State Lens runs have the same semantic outcomes.
Keep those assertions and Trace. The helper supplies an aligned report, not a
new correctness verdict, a defect finding or measured time savings.

## Reproduce this dated example

[Runnable case](state-lens-merchant-rules-case.mjs).
Use a checked-out copy of this repository with Node20.19+ and the existing
`tools/playwright-state-lens` Playwright installation/browser. If those local
prerequisites are absent, prepare them explicitly from that directory:

```text
cd tools/playwright-state-lens
npm ci --ignore-scripts
npx playwright install chromium
cd ../..
node docs/state-lens-merchant-rules-case.mjs
```

The case opens fresh temporary browsers, prints a new local output directory,
and preserves native traces and both HTMLs. It never reuses your everyday browser
profile or existing app data. An optional output-directory argument must name a
new directory. The common0.7 file is imported unchanged and SHA256-checked.

Measured on macOS, Node22.23.4, Playwright1.64.0 and Chromium156.0.8078.4.
This particular live-app case has not been verified on Windows or other browsers.
Two live JS asset hashes identify the inspected build; the upstream deployment's
source commit is unknown. The script stops when those hashes change, so review
this dated example before applying its conclusions to a later deployment.
Observations/screenshots are sequential, not atomic or server-commit-time proof.

To use State Lens on **your own** save/reload task, start with the
[one-file integration](state-lens-install.md) or
[manual checkpoint entry](state-lens-manual.md). Select fields known from your
own app and keep reports local until their values/screenshots have been reviewed.
[Source and updates on GitHub](https://github.com/aichance/business-ai-recipes).
