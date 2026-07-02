# CUAD Rule Coverage

The current rule system uses two layers for CUAD:

- Existing business-risk rules such as `R-PATTERN-*` and `R-PRESENCE-*`.
- CUAD label coverage rules such as `R-CUAD-*`, stored in `rules/general_commercial/cuad_patterns.yaml`.

Latest local check:

```powershell
python -m eval.cuad_eval data\external\cuad\CUADv1.json
```

Result:

- documents: 510
- qas: 20,910
- answers: 13,823
- categories: 41
- mapped categories: 41
- unmapped categories: 0

This means every official CUAD category now has at least one mapped rule id.

The evaluator now also reports answer-positive coverage, using only contracts
where CUAD provides at least one answer span for the category. This is a more
useful deterministic-rule proxy for recall than dividing every category by all
510 contracts.

Corpus-sampled regex expansion has been applied for recurring CUAD phrasings:

- affiliate sublicenses and licensor affiliate grants
- most-favored / no-less-favorable terms
- anti-assignment consent restrictions
- covenant-not-to-sue / challenge / contest clauses
- minimum commitments, annual minimum guarantees, and MOQ clauses
- volume caps and not-to-exceed usage restrictions
- price increase / fee cap restrictions
- royalty, net-sales fee, and revenue-sharing formulations
- post-termination delivery, return, repurchase, transition, and survival clauses
- source-code escrow agent / release-condition language
- termination without cause / at-any-time / notice-based termination
- liability cap carve-outs and uncapped liability exceptions

Selected answer-positive coverage after expansion:

- Anti Assignment: 248/374, 66.3%
- Competitive Restriction Exception: 32/76, 42.1%
- Covenant Not To Sue: 62/100, 62.0%
- No Solicit Of Customers: 22/34, 64.7%
- Post Termination Services: 146/182, 80.2%
- Price Restrictions: 6/15, 40.0%
- Revenue/Profit Sharing: 113/166, 68.1%
- Source Code Escrow: 13/13, 100.0%
- Termination For Convenience: 134/183, 73.2%
- Uncapped Liability: 54/111, 48.6%
- Unlimited/All You Can Eat License: 12/17, 70.6%
- Volume Restriction: 41/82, 50.0%

Remaining lower-recall categories should be handled with either another
corpus-driven regex pass or a model-based span extractor. The model path is
especially useful for categories whose answer spans are semantically broad or
heavily redacted, such as Non Compete, Most Favored Nation, and Price
Restrictions.

## Model Span Extraction

Model-based span extraction is implemented in `app/cuad_span_extractor.py`.
It uses the existing OpenAI-compatible DeepSeek configuration and returns a
CUAD-style structured prediction:

- category
- has_answer
- spans
- span text
- answer_start / answer_end
- confidence
- rationale

The extractor is defensive:

- model output must be valid JSON
- span text must map back to the original contract context
- whitespace-normalized model quotes are mapped back to original CUAD offsets
- hallucinated spans that cannot be located in the source text are dropped
- model/network failures degrade to an empty extraction instead of crashing

Sample command:

```powershell
python -m eval.cuad_span_eval data\external\cuad\CUADv1.json --category "Most Favored Nation" --limit 1
```

Smoke checks with the configured DeepSeek endpoint:

- `Termination For Convenience`: model span exactly matched the CUAD gold span
  and offset.
- `Most Favored Nation`: model extracted the no-more-than-third-party-fees
  sentence fragment after adding category guidance.
- `Price Restrictions`: model extracted relevant price-change language; the
  local whitespace-tolerant mapper aligned it back to CUAD's original offset.
