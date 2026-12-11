#!/bin/sh
# Creates a self-signed certificate for the XMPP domain on first start, then runs Prosody in the foreground.
# A hosted deployment mounts a real certificate at the same path instead (see docs/xmpp.md).
set -eu
domain="${XMPP_DOMAIN:?XMPP_DOMAIN must be set}"
certs=/var/lib/prosody/certs
if [ ! -f "$certs/$domain.crt" ]; then
    openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -subj "/CN=$domain" \
        -addext "subjectAltName=DNS:$domain" \
        -keyout "$certs/$domain.key" -out "$certs/$domain.crt" 2>/dev/null
    chmod 0600 "$certs/$domain.key"
fi
exec prosody -F
