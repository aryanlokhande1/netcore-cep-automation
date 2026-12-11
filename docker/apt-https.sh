#!/bin/sh
# Build-time only: switch the Debian APT sources to HTTPS and refresh package metadata strictly.
# Plain HTTP to deb.debian.org times out on the EC2 host; HTTPS works (docs/BROWSER_VIEWER.md).
#   apt-https.sh          convert, validate, then apt-get update (fails on any index error)
#   apt-https.sh --check  convert and validate only
# NETCORE_APT_ETC overrides /etc/apt (tests only).
set -eu
etc=${NETCORE_APT_ETC:-/etc/apt}

files=
for f in "$etc/sources.list" "$etc"/sources.list.d/*.list "$etc"/sources.list.d/*.sources; do
    if [ -f "$f" ]; then files="$files $f"; fi
done
[ -n "$files" ] || { echo "netcore: no APT source files under $etc" >&2; exit 1; }

# shellcheck disable=SC2086  # $files is a list of paths without spaces
sed -i 's|http://deb.debian.org/|https://deb.debian.org/|g' $files

# Validate active repository URIs only: comments and "Enabled: no" deb822 stanzas are ignored.
# deb822 (*.sources): URIs fields, including continuation lines. One-line (*.list): deb/deb-src lines.
# shellcheck disable=SC2086
bad=$(awk '
    function flush() { if (enabled && pending != "") found = found " " pending; enabled = 1; pending = ""; in_uris = 0 }
    FNR == 1 { flush(); deb822 = (FILENAME ~ /\.sources$/) }
    /^[ \t]*#/ { next }
    deb822 && /^[ \t]*$/ { flush(); next }
    deb822 && /^[ \t]/ { if (in_uris) for (i = 1; i <= NF; i++) if ($i ~ /^http:/) pending = pending " " FILENAME ":" $i; next }
    deb822 { in_uris = (tolower($1) == "uris:") }
    deb822 && tolower($1) == "enabled:" { enabled = (tolower($2) != "no") }
    deb822 && in_uris { for (i = 2; i <= NF; i++) if ($i ~ /^http:/) pending = pending " " FILENAME ":" $i }
    !deb822 && ($1 == "deb" || $1 == "deb-src") { for (i = 2; i <= NF; i++) if ($i ~ /^http:/) found = found " " FILENAME ":" $i }
    END { flush(); print found }
' $files)
if [ -n "${bad# }" ]; then
    echo "netcore: active APT source still uses plain HTTP:$bad" >&2
    exit 1
fi
echo "netcore: active APT sources use HTTPS"
[ "${1:-}" = "--check" ] && exit 0

log=/tmp/apt-update.log
apt-get -o APT::Update::Error-Mode=any update >"$log" 2>&1 || { cat "$log" >&2; echo "netcore: apt-get update failed" >&2; exit 1; }
cat "$log"
if grep -qE '^(Err:|E:|W: (Failed to fetch|Some index files failed))' "$log"; then
    echo "netcore: APT package metadata retrieval failed" >&2
    exit 1
fi
rm -f "$log"
