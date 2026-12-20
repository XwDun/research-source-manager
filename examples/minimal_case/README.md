# Minimal synthetic example (EXAMPLE ONLY)

This folder is a self-contained synthetic fixture created for the `research-source-manager` skill.
It contains 9 small text documents (one of them only in `trash/`), a metadata catalog with one
intentional year conflict, administrative version notes, a broken index and an empty directory.

It is **not** an official challenge case and contains no real research data.

Run it with:

```bash
python3 ../../scripts/rsm.py autoplan --case case.json --work /tmp/rsm-demo/work --out /tmp/rsm-demo/output
python3 ../../scripts/rsm.py run --case case.json --work /tmp/rsm-demo/work --out /tmp/rsm-demo/output
python3 ../../scripts/rsm.py verify --case case.json --work /tmp/rsm-demo/work --out /tmp/rsm-demo/output
```

The expected end state is described in `EXAMPLE_OUTPUT.md` (illustrative example output, not an
official result).