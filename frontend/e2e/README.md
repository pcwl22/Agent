# Frontend end-to-end tests

## Suites

| Command | Scope |
| --- | --- |
| `npm run test:e2e` | Portable suite: navigation, contracts and rules workspace. This is what the Linux CI job runs. |
| `npm run test:visual` | Screenshot regression against the committed baselines. Runs in the `visual-regression` CI job on `windows-latest`. |

## Visual regression baselines

`visual-regression.spec.ts` renders six routes at 1440×900 and 390×844
(workbench, rules library, rule candidates, real samples, iterations, settings)
with a deterministic fixture API: fixed clock, `zh-CN` locale,
`Asia/Shanghai` timezone, reduced motion and a frozen rule/sample/iteration
dataset. The images live in `e2e/__screenshots__/visual-regression.spec.ts/`
and are named per platform (`-win32` today).

Baselines are intentionally platform-specific: font rasterization differs
between Windows, macOS and Linux. The default `npm run test:e2e` suite ignores
the visual spec; a dedicated `visual-regression` job runs it on a
`windows-latest` runner, matching the `-win32` baselines.

After an intentional UI change:

```powershell
cd frontend
npm run test:visual -- --update-snapshots
```

Review the new images before committing them. Any change to the fixture data
(rule fields, sample text, dates) also requires regenerating the baselines,
because the screenshots encode that data.

## Rules workspace behaviour

`rules-workspace.spec.ts` pins the interactions that the component split moved:
saving a rule version, enabling/disabling a rule, deleting a rule, registering
a real sample, verifying a provisional label and the read-only identity view.
It shares the same fixture server as the visual spec, so a failed mutation is
reported both against the UI and the recorded API calls.
