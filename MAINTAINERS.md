# Maintainers and governance

The repository belongs to the [Andrea-Cuiuli organization](https://github.com/Andrea-Cuiuli).
The initial code owner is [@acuiuli](https://github.com/acuiuli).
Contributors retain copyright in their work. The maintainer reviews design boundaries,
DCO checks, tests, dependency changes, reports, releases and security coordination.
During 0.x the maintainer may push directly to `main`. External contributors use
pull requests with maintainer review. As a release gate for v1.0.0, protect
`main` and require pull requests and passing CI for everyone, including admins.
With a single maintainer, requiring an independent approval would prevent the
owner from merging their own PR. Enable required code-owner approval when a
second active reviewer can approve maintainer changes. [Branch protection at 1.0](docs/releases.md#protect-main-at-100)

The owner maintains private vulnerability reporting, the conduct reporting links,
and the required checks on the default branch. Review source history and release
contents for installation data before publishing artifacts. The original Italian draft
is kept locally under ignored `.private/`; it must never be staged, archived or pushed.
The initial tracked history contained only LICENSE. Do not use `git add -f` to override
private-file exclusions. Public visibility and GitHub repository settings are separate
hosting actions; the local foundation does not change those settings automatically.

Keep experimental status until every parity row and validation gate passes. Publish
unsupported findings openly. Never publish a complete-replacement claim based on a
partial mapping or gateway OTA alone. Handle maintainer succession through a documented
GitHub PR and update CODEOWNERS and private security access together.
