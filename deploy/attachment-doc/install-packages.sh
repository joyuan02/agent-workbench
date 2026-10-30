#!/bin/sh
# Only public build dependencies enter this path. Documents never enter APT.
set -eu
export LC_ALL=C DEBIAN_FRONTEND=noninteractive
[ "$#" -eq 0 ] || { echo 'This build helper takes no arguments.' >&2; exit 1; }
grep -qx 'VERSION_CODENAME=trixie' /etc/os-release
set -- libreoffice-writer python3 python3-uno fonts-noto-cjk coreutils

work=$(mktemp -d /tmp/mac-apt.XXXXXXXX)
trap 'rm -rf "$work"' EXIT HUP INT TERM
mkdir -p /var/cache/apt/archives/partial /opt/mac-convert
apt-get --error-on=any update
apt-get -qq -o Acquire::ForceHash=SHA256 --print-uris --download-only \
    --no-install-recommends install "$@" > "$work/plan"

# APT 3 prints: quoted URI, destination basename, decimal size, HASH:hex.
# Validate the entire plan before starting any download; never evaluate its text.
awk -v manifest="$work/downloads.tsv" '
function fail(reason) {
    print "Rejected APT download plan at line " NR ": " reason > "/dev/stderr"
    bad = 1
    exit 1
}
function valid_percent(value) {
    gsub(/%[0-9A-Fa-f][0-9A-Fa-f]/, "", value)
    return index(value, "%") == 0
}
BEGIN { quote = sprintf("%c", 39) }
/^[[:space:]]*$/ { next }
{
    if (NF != 4 || substr($1, 1, 1) != quote || substr($1, length($1), 1) != quote)
        fail("expected four fields with a quoted URI")
    uri = substr($1, 2, length($1) - 2)
    if (uri !~ /^https?:\/\/deb[.]debian[.]org\/(debian|debian-security)\/pool\/[A-Za-z0-9+._~%:\/-]+[.]deb$/ ||
        !valid_percent(uri) || uri ~ /\/(\.|\.\.)(\/|$)/ ||
        uri ~ /%2[eEfF]|%5[cC]/)
        fail("URI is outside the permitted Debian pool")
    name = $2
    if (name !~ /^[A-Za-z0-9][A-Za-z0-9.+:~%_-]*[.]deb$/ || !valid_percent(name))
        fail("unsafe archive basename")
    if (seen[name]++) fail("duplicate archive basename")
    if ($3 !~ /^[1-9][0-9]*$/ || length($3) > 10 || $3 + 0 > 2147483647)
        fail("invalid archive size")
    split($4, hash, ":")
    if (!((hash[1] == "SHA256" && length(hash[2]) == 64) ||
          (hash[1] == "SHA512" && length(hash[2]) == 128)) ||
        $4 !~ /^SHA(256|512):[0-9A-Fa-f]+$/)
        fail("missing or unsupported strong hash")
    if (++count > 1024) fail("too many archives")
    printf "%s\t%s\t%s\t%s\n", name, $3, $4, uri > manifest
    printf "%s%c%s%c%s%c", uri, 0, "/var/cache/apt/archives/" name, 0, $4, 0
}
END {
    if (!bad && !count) { print "Rejected empty APT download plan" > "/dev/stderr"; exit 1 }
}
' "$work/plan" > "$work/arguments"

# xargs invokes apt-helper directly with three NUL-delimited arguments per file.
# apt-helper verifies the signed-index hash; the final install keeps APT checks.
xargs -0 -r -n 3 -P 8 /usr/lib/apt/apt-helper -o Acquire::Retries=2 \
    download-file < "$work/arguments"
while IFS="$(printf '\t')" read -r name expected_size expected_hash uri; do
    [ "$(stat -c %s "/var/cache/apt/archives/$name")" = "$expected_size" ] || {
        echo 'Downloaded archive size differs from the signed index.' >&2
        exit 1
    }
done < "$work/downloads.tsv"
apt-get -y --no-download --no-install-recommends \
    -o APT::Get::AllowUnauthenticated=false install "$@"
cp "$work/downloads.tsv" /opt/mac-convert/package-downloads.tsv
dpkg-query -W -f='${binary:Package}\t${Version}\t${Architecture}\n' \
    | sort > /opt/mac-convert/package-versions.tsv
apt-get clean
rm -rf /var/lib/apt/lists/*
