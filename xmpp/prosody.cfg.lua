-- Prosody configuration (ADR 0006). Every setting comes from an env var with a dev default.
local getenv = Lua.os.getenv
local domain = getenv("XMPP_DOMAIN") or "chat-a.test"
local auth = getenv("XMPP_AUTH") or "chat" -- "chat": web chat accounts; "internal": own accounts
local secret = getenv("XMPP_INTERNAL_SECRET") or "dev-xmpp-secret"

plugin_paths = { "/usr/local/lib/prosody-chat" }
data_path = "/var/lib/prosody"
pidfile = "/tmp/prosody.pid"
log = { { levels = { min = getenv("XMPP_LOG_LEVEL") or "info" }, to = "console" } }

-- Built in a local first: Prosody's config scope does not read back values assigned to settings.
local modules = {
	-- Core protocol
	"roster"; "saslauth"; "tls"; "dialback"; "disco"; "ping"; "time"; "version"; "uptime";
	-- Client conveniences: multi-device copies, offline messages, blocking, profiles, mobile clients
	"limits"; "carbons"; "offline"; "blocklist"; "vcard_legacy"; "private"; "pep"; "csi_simple"; "smacks";
	-- Status and traffic counters for the admin screens (our module, internal HTTP port only)
	"http"; "chat_admin";
}
local registration = auth == "internal" and getenv("XMPP_REGISTRATION") == "true"
if registration then
	modules[#modules + 1] = "register"
end
if auth ~= "internal" then
	-- Web chat user bans apply over Jabber between chat accounts (our module mod_chat_policy, S02a).
	modules[#modules + 1] = "chat_policy"
end
modules_enabled = modules
modules_disabled = { "s2s_bidi" }

if auth == "internal" then
	authentication = "internal_hashed"
	-- The peer server has its own accounts. In-band registration (XEP-0077) is how tests create them;
	-- the peer's client port is not published, so only containers on the compose network can register.
	allow_registration = registration
	min_seconds_between_registrations = 0
else
	-- Sign in with the web chat username and password (our module mod_auth_chat).
	authentication = "chat"
	chat_auth_url = getenv("XMPP_AUTH_URL") or "http://backend:8000/internal/xmpp"
end
chat_internal_secret = secret

storage = "internal"
certificates = "/var/lib/prosody/certs"

-- Clients must use TLS. Servers must use TLS too, but self-signed certificates are accepted and the
-- peer is then verified with dialback (XEP-0220). A deployment with real certificates sets
-- XMPP_S2S_SECURE_AUTH=true.
c2s_require_encryption = true
s2s_require_encryption = true
s2s_secure_auth = getenv("XMPP_S2S_SECURE_AUTH") == "true"

-- Internal HTTP for the admin status endpoint. Port 5280 is never published.
http_ports = { 5280 }
http_interfaces = { "*" }
https_ports = {}
http_default_host = domain

limits = {
	c2s = { rate = "10kb/s"; burst = "2s" };
	s2sin = { rate = "100kb/s"; burst = "2s" };
}

VirtualHost(domain)
