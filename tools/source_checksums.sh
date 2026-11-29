#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Print SHA256SUMS for the files people extract from the tagged source archive.
set -euo pipefail
tag=${1:?Usage: bash tools/source_checksums.sh vX.Y.Z}
number='(0|[1-9][0-9]*)'
if [[ ! $tag =~ ^v${number}\.${number}\.${number}(-rc\.${number})?$ ]]; then
    echo "Expected a vX.Y.Z or vX.Y.Z-rc.N release tag" >&2
    exit 1
fi
ref="refs/tags/$tag"
commit=$(git rev-parse --verify "$ref^{commit}")
version=$(git show "$commit:custom_components/blu_trv_bridge/manifest.json" |
    python3 -c 'import json, sys; print(json.load(sys.stdin)["version"])')
if [[ $tag != "v$version" ]]; then
    echo "Tag $tag differs from manager manifest version $version" >&2
    exit 1
fi
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
git archive "$commit" | tar -x -C "$scratch"
(
    cd "$scratch"
    find . -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum
)
