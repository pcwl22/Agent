# External evaluation datasets

## CUAD v1

CUAD is admitted only as an isolated English extractive-QA / clause-span
benchmark. It is not a source of truth for the platform's Chinese contract
rules, is not passed into the production Agent, and does not participate in the
enterprise release gate. This boundary avoids pretending that CUAD's 41 English
transaction-review categories are equivalent to the internal Chinese taxonomy.

The official Atticus Project page states that CUAD contains 510 commercial
contracts, 13,000+ labels and 41 clause types, manually labeled under the
supervision of experienced lawyers. It also states the license as CC BY 4.0.
The official GitHub repository does not contain a standalone `LICENSE` file.

Tracked provenance and attribution are in
`data/external/cuad/manifest.json` and `data/external/cuad/SOURCE.md`. Large
dataset artifacts remain ignored by Git. The manifest pins byte sizes and
SHA-256 hashes; benchmark execution fails closed when an artifact is absent or
changed.

To obtain the official archive when it is absent:

```powershell
curl.exe -L --fail --output data\external\cuad\data.zip `
  https://raw.githubusercontent.com/TheAtticusProject/cuad/main/data.zip
```

Extract `CUADv1.json`, `test.json`, and `train_separate_questions.json` from
that archive without renaming them, then validate all pinned artifacts:

```powershell
C:\Users\14659\anaconda3\python.exe -c `
  "from pathlib import Path; from eval.cuad_benchmark import validate_manifest; validate_manifest(Path('data/external/cuad/manifest.json')); print('CUAD manifest OK')"
```

Predictions use a JSON object mapping original CUAD question IDs to extracted
text. Run the independent benchmark with:

```powershell
C:\Users\14659\anaconda3\python.exe -m eval.cuad_benchmark `
  --predictions path\to\predictions.json
```

The report contains coverage (`answered`/`missing`), SQuAD-style normalized
exact match, and token F1. Missing predictions score zero, including
unanswerable questions, so partial submissions cannot inflate the score.
