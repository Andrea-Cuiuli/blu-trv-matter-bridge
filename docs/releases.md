# Release conventions

## Versions users install

Publish each Home Assistant manager release as a GitHub Release with an annotated
`vMAJOR.MINOR.PATCH` tag. Its version without the `v` must match the tagged
[manager manifest](../custom_components/blu_trv_bridge/manifest.json). Marketplace
uses published GitHub Releases for custom repositories. A normal 0.x release is
available on its default update channel. Label the project **experimental** and
list missing capabilities in every 0.x release. For opt-in testing, use a
`vX.Y.Z-rc.N` tag and mark the GitHub Release as a pre-release.
[Home Assistant Marketplace](https://www.home-assistant.io/integrations/marketplace/#keeping-installations-up-to-date)

Use patch increments for compatible fixes and minor increments for features. During
0.x, an incompatible public interface change also increments the minor version and
requires migration notes. From 1.0 an incompatible change increments the major version.
Public interfaces include the HA manager, Matter endpoints, and persisted identity.
Never move a published tag. [Semantic Versioning](https://semver.org/)

Each tag identifies the whole source tree. Name the included S3 version and H2
revision separately in release notes. Increment the Matter software version number
for each new S3 image. Never reuse a Matter software version number for different
bytes. Releasing a manager fix requires no S3 rebuild or flash.

The December 2 hardware test used Matter version 8 for the private
`0.4.1-recovery.1` candidate. The next distinct S3 image must use 9 or higher.
[Recovery test](validation/results.md#interrupted-wireless-update-on-december-2)

## Publish a source release

1. Prepare release notes under `docs/releases/vX.Y.Z.md` and set the manager
   manifest version. Include installation or migration steps, supported hardware,
   what was tested and known limitations. Link the pinned toolchain, validation
   results and recovery instructions. Commit with a Conventional Commit and sign-off.
2. Push the changes and wait for **Repository checks and host tests** to pass on
   the exact revision. Inspect the source tree, dependency inventory, notices and
   release notes. Only a maintainer publishes. Firmware compilation stays manual.
3. From the clean, reviewed checkout on `main`, run the following in Bash. Set
   `tag` to the intended version. The checksum tool checks the manifest in the
   tag and hashes files from its Git archive. Keep the notes and tag together.

```bash
set -euo pipefail
tag=v0.2.1
git fetch origin main --tags
test -z "$(git status --porcelain)"
revision=$(git rev-parse HEAD)
test "$revision" = "$(git rev-parse origin/main)"
git tag -a "$tag" "$revision" -m "BLU TRV Bridge Manager $tag"
mkdir -p build/release
bash tools/source_checksums.sh "$tag" > build/release/SHA256SUMS
git push origin "refs/tags/$tag"
gh release create "$tag" build/release/SHA256SUMS --verify-tag \
  --title "BLU TRV Bridge Manager $tag (experimental)" \
  --notes-file "docs/releases/$tag.md" --latest
gh release view "$tag" --json tagName,url,isDraft,isPrerelease
```

For a candidate, replace `--latest` with `--prerelease --latest=false`. If
publication is interrupted after pushing the tag, verify its target and resume
at the release step. From the extracted GitHub source archive, verify the
downloaded asset with `sha256sum -c /path/to/SHA256SUMS`. The archive contains
the project's license, notices and [dependency inventory](dependencies.json).

## Protect main at 1.0.0

The first v1.0.0 requires every full-parity and pilot gate to pass. Before tagging
it, the owner activates a GitHub branch ruleset for `main`. Require a pull
request and the **Repository checks and host tests** status check, block force
pushes and deletion, and apply the rules to administrators. Require linear
history and use rebase merging with signed-off commits. While there is one
maintainer, allow zero required approvals and review external PRs as code owner.
When a second active code owner can review maintainer PRs, require one code-owner
approval. Verify the active rules and complete the 1.0 release PR under them
before publishing. [GitHub branch protection](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches)

## Firmware distribution

Include source revision, toolchain digest, S3 and H2 revisions, supported hardware,
validation reports, known limitations and recovery instructions. Binary bundles need
LICENSE, THIRD_PARTY_NOTICES, the actual dependency inventory (including transitive
components and linked binary archives), applicable license/NOTICE texts, image metadata
and SHA256SUMS. Vendor TRV images require separate permission and are not bundled.

`tools/dependency_inventory.py` collects actual SDK submodules, resolved registry locks,
license/NOTICE texts and binary-library hashes from the build. It deliberately marks
license review incomplete until a maintainer checks the link map against the inventory
and records obligations for redistributed binary libraries. Do not treat the collector
as a legal determination. A compile artifact may be inspected privately; it is not an
automatically approved public binary release. Do not publish binary bundles while
notice/license review or required recovery tests remain incomplete.

Before publishing, follow the [maintainer checklist](../MAINTAINERS.md).
Use a source allowlist or `git archive` to exclude local backups and build outputs.

After review, a local bundle can be prepared with `tools/package_release.py`. Supply
an inventory directory, a private review JSON, a Matter `.ota` wrapper and a new output
directory. The review JSON must bind `inventory_sha256` and `ota_image_sha256`, identify
`reviewer`, and confirm `license_review_complete: true` and `ota_metadata_verified: true`.
The script verifies the S3/RCP hashes, includes notices/licenses/inventory, and computes
bundle checksums. It does not validate conformance or publish a release; a review flag
is a human assertion and must be backed by the actual review. No reviewed wrapper or
review approval exists for this foundation, so no binary bundle has been produced.
