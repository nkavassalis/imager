#!/bin/sh
# Build + sign the "Imager Motion Still" iOS Shortcut. RUN ON A MAC
# (macOS 12+, signed in to iCloud; no Apple developer account needed).
#
#   scripts/sign-shortcut.sh                 # -> build/Imager Motion Still.shortcut
#   scripts/sign-shortcut.sh user@box:imager # ...and copy it into that checkout's
#                                            #    imager/static/shortcut/ (scp)
#
# Needs only this script + make_shortcut.py next to it (stdlib python3).
# `--mode anyone` has Apple's servers sign it, so any iPhone can import it.
# The signed file is checked in (imager/static/shortcut/). Anyone-mode
# signatures carry only an opaque Apple-issued id — inspect before committing
# a re-sign (openssl x509 on the AEA1 SigningCertificateChain); NEVER commit a
# people-who-know-me signature, which embeds contact identity.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
name="Imager Motion Still"
out="$here/../build"
mkdir -p "$out"

command -v shortcuts >/dev/null 2>&1 || {
    echo "sign-shortcut: 'shortcuts' CLI not found — run this on macOS 12+" >&2; exit 1; }

python3 "$here/make_shortcut.py" --out "$out/$name.unsigned.shortcut" >/dev/null
shortcuts sign --mode anyone --input "$out/$name.unsigned.shortcut" --output "$out/$name.shortcut"
rm -f "$out/$name.unsigned.shortcut"
echo "signed: $out/$name.shortcut"
echo "check it: open it in Shortcuts on this Mac (it should show the import question"
echo "          and ~12 actions), or AirDrop it to the iPhone."

if [ $# -ge 1 ]; then
    dest="$1"
    host=${dest%%:*}
    dir=${dest#*:}
    ssh "$host" "mkdir -p '$dir/imager/static/shortcut'"
    scp "$out/$name.shortcut" "$host:$dir/imager/static/shortcut/"
    echo "uploaded: the Motion tab now offers the Shortcut (reload the app)"
fi
