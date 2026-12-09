#!/bin/sh
# Shared by Make and pre-commit. Swift tooling is deliberately not installed on Linux.
set -eu
sources=$(find ios-app -type f -name '*.swift' -print -quit)
if [ -z "$sources" ]; then
    printf '%s\n' 'Swift checks not run: ios-app contains no Swift source.'
    exit 0
fi
if [ "$(uname -s)" != Darwin ]; then
    printf '%s\n' 'ERROR: Swift source exists. Add the macOS CI job and run Swift checks on macOS. See docs/DEVELOPMENT.md.' >&2
    exit 2
fi
command -v swiftformat >/dev/null
case "${1:-lint}" in
    lint)
        command -v swiftlint >/dev/null
        swiftformat --lint ios-app --config .swiftformat
        swiftlint lint --strict --config .swiftlint.yml
        ;;
    format) swiftformat ios-app --config .swiftformat ;;
    *) printf '%s\n' 'ERROR: expected lint or format' >&2; exit 2 ;;
esac
