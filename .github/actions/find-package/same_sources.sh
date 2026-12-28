#!/usr/bin/env bash
# Prints the id of the newest release.yml run whose Linux package is made of the
# same sources as HEAD (the paths in package-sources.txt), or nothing. Needs a
# checkout with its history, and GH_TOKEN.
set -euo pipefail
paths="$(dirname "$0")/package-sources.txt"
key() {
    local p
    while read -r p; do git rev-parse -q --verify "$1:$p" || echo none; done < "$paths"
}
mine="$(key HEAD)"
runs="$(gh run list --workflow release.yml --status success --limit 30 \
          --json databaseId,headSha --jq '.[] | [.databaseId, .headSha] | @tsv')"
while read -r id sha; do
    [ -n "$sha" ] || continue
    # A run on a branch since deleted: its commit can still be fetched.
    git cat-file -e "$sha^{commit}" 2>/dev/null || git fetch -q origin "$sha" 2>/dev/null || continue
    [ "$(key "$sha")" = "$mine" ] || continue
    built="$(gh api "repos/$GITHUB_REPOSITORY/actions/runs/$id/artifacts?per_page=100" \
               --jq '[.artifacts[] | select(.name == "CDJ-Emulator-linux-x86_64" and .expired == false)] | length')"
    [ "$built" != 0 ] || continue
    echo "$id"
    break
done <<< "$runs"
