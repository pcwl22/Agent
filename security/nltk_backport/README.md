# NLTK 3.10.3 model-path backport

This project retains LlamaIndex and the upstream NLTK version `3.10.3`. The
upstream advisory [GHSA-8mgp-746c-j5xp](https://github.com/advisories/GHSA-8mgp-746c-j5xp)
(`CVE-2026-81726`, `PYSEC-2026-3740`) still has no published fixed version as of
2026-09-30. This is a locally maintained source remediation, not an upstream
release and not an unconditional scanner exclusion.

## Installation and evidence

After **every** pip installation or dependency refresh:

```sh
python scripts/apply_nltk_patch.py
python scripts/apply_nltk_patch.py --check
python -m unittest security.nltk_backport.regression -q
python scripts/audit_dependencies.py --output-dir artifacts
```

CI and the backend/worker Docker image perform installation and regression
checks automatically. RAG entry points verify the installed source before
importing LlamaIndex. Installing requirements alone does not install the patch.
The installer accepts only exact before/after SHA-256 hashes, applies hunks
without fuzzy matching, clears affected bytecode and updates wheel RECORD.
Unknown versions, changed source files and a shadowing NLTK import are refused.
Install while application processes are stopped, then restart them; replacing
files cannot update code already imported into another process.

The audit command retains **all original vulnerabilities** in
`python-audit.json` and `python-sbom.cdx.json`. A separate
`python-remediation.json` links the lock/SBOM hashes, source hashes, patch identity
and passing regressions. Only the specific advisory above, on the verified
installed version, is accounted for. Other findings, skipped dependencies,
changed versions, missing patches or failing probes keep the gate red. A raw
third-party `pip-audit` scan will still report NLTK 3.10.3; provide the remediation
evidence alongside its SBOM.

## Provenance and scope

`manifest.json` pins the published sdist hash, each modified file before/after,
the consolidated patch hash and upstream commits. The principal fixes are:

- [`2a92b71827d754ae8920261e7ed0c4bb283ab2d7`](https://github.com/nltk/nltk/commit/2a92b71827d754ae8920261e7ed0c4bb283ab2d7): maxent/named-entity output paths and private defaults.
- [`a44a7af69bca87e92d9c4a701fcbbe4512e8d450`](https://github.com/nltk/nltk/commit/a44a7af69bca87e92d9c4a701fcbbe4512e8d450): transition parser read/write sinks and exact pickle globals.
- [`cbc98458b43de5f792f0382583c16df39e5c5117`](https://github.com/nltk/nltk/commit/cbc98458b43de5f792f0382583c16df39e5c5117): perceptron/CRF/Hunpos/Stanford paths and staging.

The consolidated patch also carries required staging and path/tool helper
backports listed in the manifest. These are selected portions of upstream
changes, not a complete upgrade to the develop branch. Unrelated ZIP changes
from the pathsec commit are deliberately excluded. `picklesec` includes the
upstream denylist prerequisites. NLTK's Apache license is included.

Local adaptations freeze validated native-tool paths before use, check the
Stanford model before allocating a temporary file or building argv, keep parser
training scratch files inside the sandbox, refuse special files and defer file
truncation until hardlink checks succeed (including the pinned perceptron
writer). The non-POSIX open fallback rejects existing hardlinks/symlinks. Native
extensions/external programs still reopen paths themselves, and Windows lacks
the POSIX descriptor protections; data roots and native tool files must remain
under a trusted OS owner/ACL. This patch does not claim protection against an
attacker who can replace the interpreter, installed code or trusted roots.

## Verification and maintenance

`regression.py` exercises all six advisory APIs with outside-root paths, pairs
each with the guarded `pathsec.open` control, and verifies benign model
round-trips, private staging, filename traversal, URL-shaped paths, hardlink
preservation, pickle globals and native/external handoffs. POSIX additionally
tests symlink/FIFO rejection. The transition parser's ML computation is stubbed
to reach its real public file read/write methods without installing scikit-learn;
other model serialization tests use actual NLTK implementations.

On 2026-09-30 the six advisory tests failed as expected against the **unmodified
published 3.10.3 source** (six missing security rejections, no harness errors),
and all six passed after this patch. To reproduce this negative control, verify
the downloaded `nltk-3.10.3.tar.gz` against `source_sha256`, extract into a fresh
scratch directory, prepend that directory to `sys.path` in a fresh interpreter,
and run the `test_advisory_*` methods from `ModelPathSecurity`. Never do this in
an application process or disable the production guard to perform the probe.

For a patch revision, obtain a clean hash-verified baseline, apply
`backport.patch` with `git apply`, make the reviewed changes, and regenerate the
unified diff plus before/after hashes with LF newlines. Bump `patch_id`. Re-run
the negative control, Windows and Linux regressions, RAG integration, Docker
build and the audit. Do not regenerate hashes merely to silence a mismatch.
To retire the backport, confirm the upstream advisory names a fixed release,
upgrade all three universal hashed locks, run the same regressions, then remove
the installer/runtime guard and local audit accounting together. Dependabot
changes that invalidate the pinned version require this review.
