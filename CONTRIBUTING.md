# Contributing

Contributions are Apache-2.0 and must be in English. Start with the capability matrix
or an issue describing a reproducible failure. Useful first tasks include controller
endpoint grouping, BLE protocol fixtures with secrets removed, hardware transport
proof and standard-mapping research. Do not claim real-valve support from simulator tests.

Use [Conventional Commits 1.0.0](https://www.conventionalcommits.org/en/v1.0.0/) for new work.
Write `type(scope): description` with an optional scope. Use `feat` for features,
`fix` for fixes, or `build`, `chore`, `ci`, `docs`, `perf`, `refactor`, `revert`,
`style` or `test`. For an incompatible change add `!` before the colon or a
`BREAKING CHANGE:` footer and explain the migration. For example:

```sh
git commit -s -m "fix(manager): refresh enrolled TRVs after a restart"
```

Use `git commit -s` to add a `Signed-off-by` trailer to **each** commit, certifying
[Developer Certificate of Origin 1.1](https://developercertificate.org/). Use your own
identity. Do not sign off on behalf of another person. CI checks the commits introduced by pushes to `main` and pull requests.
Git-generated merge subjects are exempt. Each PR commit still needs its author's
sign-off. Before 1.0 the maintainer may push directly to `main`; contributors open PRs.
From 1.0 all changes to `main` go through PRs. [Release and branch policy](docs/releases.md)

Run the README host tests, `python3 -m unittest discover -s tests -p 'test_*.py'`,
`python3 tools/check_repository.py`, and formatting with
`./tools/dev.sh bash tools/format.sh --check`. For firmware changes run the pinned
cross-build and configuration check. Add behavioral tests for command/state changes;
avoid tests that only restate implementation. Document measurements and exact versions
for hardware claims using the validation template. Retain requested/reported semantics,
per-valve isolation, persistent identities and the standard-clusters-only boundary.

Do not submit keys, PINs, Thread datasets, BLE bonds, full private logs, installation
backups or vendor firmware images. Keep sensitive findings private as in [SECURITY](SECURITY.md).
Maintainers review changes and dependency notices before merge. Breaking endpoint or
persistence changes require a migration proposal and explicit experimental release notes.
