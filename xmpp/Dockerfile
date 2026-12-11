# syntax=docker/dockerfile:1
# XMPP (Jabber) server: Prosody 13 from Debian, plus our own modules (ADR 0006).
# One image for both servers in compose: `xmpp` (accounts from the web chat) and `xmpp-peer` (a second,
# federated server with its own accounts). Settings come from env vars; see prosody.cfg.lua.
FROM debian:trixie-slim
# No lua-unbound on purpose: it validates DNSSEC and rejects Docker's answers for the made-up `.test`
# domains of the two servers. Prosody's built-in resolver asks the compose DNS plainly.
RUN apt-get update \
    && apt-get install -y --no-install-recommends prosody lua-cjson openssl ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY prosody.cfg.lua /etc/prosody/prosody.cfg.lua
COPY modules/ /usr/local/lib/prosody-chat/
COPY entrypoint.sh /usr/local/bin/xmpp-entrypoint
RUN chmod 0755 /usr/local/bin/xmpp-entrypoint \
    && mkdir -p /var/lib/prosody/certs \
    && chown -R prosody:prosody /var/lib/prosody
USER prosody
# 5222 clients (c2s), 5269 servers (s2s), 5280 internal HTTP (admin status; never publish it).
EXPOSE 5222 5269 5280
ENTRYPOINT ["/usr/local/bin/xmpp-entrypoint"]
