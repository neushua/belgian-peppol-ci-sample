# Belgian Peppol CI sample

Five synthetic UBL 2.1 fixtures for ERP and billing teams testing Belgian Peppol BIS Billing 3.0.

Load the pinned validator bundle listed in `checksums.lock`, generate no live invoices, and run the sample: two documents should pass, and three should fail for a known rule ID. The runner reports a fixture mismatch separately from a broken validator setup. It runs locally and sends no files to an access point.

Start with `expectations.json` to see each failure and its expected rule.

## What is inside

| Fixture | Change from the baseline | Expected result (pinned 3.0.22) |
|---|---|---|
| `01-be-invoice-380-valid.xml` | Baseline invoice 380, 2 x EUR 50.00 + 21% VAT = EUR 121.00 | XSD pass, no fatal rules |
| `02-be-buyer-0208-bad-checksum.xml` | Buyer `EndpointID` (scheme 0208) keeps 10 digits, wrong mod-97 check digits | fatal `PEPPOL-COMMON-R043` |
| `03-be-no-buyer-or-order-ref.xml` | `BuyerReference` removed, no `OrderReference` | fatal `PEPPOL-EN16931-R003` |
| `04-be-line-total-one-cent-off.xml` | Document line total 100.01 vs line net 100.00 | fatal `BR-CO-10` (+ reviewed collateral `BR-CO-13`) |
| `05-be-credit-note-381-valid.xml` | Credit note 381 for fixture 01, 1 x EUR 50.00 + VAT = EUR 60.50 | XSD pass, no fatal rules |

Pinned rules: Peppol BIS Billing **3.0.22** (2026 October Hotfix, in force from 2026-12-14) + OASIS UBL 2.1 XSD, run with SchXslt 1.10.1 on SaxonC-HE 13.1.1. Exact URLs and SHA-256 hashes are in `checksums.lock`.

## Quickstart

```bash
python3 -m pip install -r runner/requirements.txt   # lxml + saxonche, pinned
bash runner/fetch-deps.sh                            # downloads to /tmp/peppol-validator and verifies SHA-256
python3 runner/run_fixtures.py                       # writes reports/results.json and reports/junit.xml
```

Set `PEPPOL_VALIDATOR_DIR` to keep the dependencies somewhere else. The included GitHub Actions workflow (`.github/workflows/fixtures.yml`) does the same three steps on every push.

| Exit code | Meaning |
|---|---|
| 0 | All five fixtures produced exactly the expected outcome |
| 1 | Expectation mismatch: a rule ID appeared, disappeared or changed (e.g. a new rule release) |
| 2 | Setup problem: missing dependency, checksum mismatch, malformed fixture/manifest, validator crash |

The runner parses XML with DTDs, external entities and network access disabled, refuses any fixture with a DOCTYPE, and never treats the validator's own process status as a business-rule result.

## Important

These are synthetic, illustrative test assets. They are not official Peppol or CEN examples, not production checks, and not evidence of regulatory compliance. All party names, addresses and identifiers are fictional test values; never send these files to an access point. Upstream rules and dependencies are not included in this repository and retain their own licences.

## Need more cases?

We are considering a fuller Belgian regression pack (more invoice and credit-note edge cases, VAT categories, richer CI output). If that would save your team time, or a case you need is missing, please open a GitHub Issue and tell us which scenario you would want covered.

Maintained by the Neushua Studio team. Licensed under MIT (see `LICENSE`).
