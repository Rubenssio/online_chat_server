-- Status and federation traffic for the web chat's admin screens (ADR 0006).
-- GET http://<server>:5280/chat_admin/status with header X-Internal-Secret returns JSON:
-- client connections, server-to-server connections and per-domain traffic counters since start.
-- The HTTP port is internal to the compose network; the secret is a second lock.
module:depends("http");

local filters = require "util.filters";
local hashes = require "util.hashes";
local json = require "util.json";
local jid_split = require "util.jid".split;
local nodeprep = require "util.encodings".stringprep.nodeprep;
local rostermanager = require "core.rostermanager";
local storagemanager = require "core.storagemanager";

local secret = module:get_option_string("chat_internal_secret");
local host = module.host;
local started = os.time();

-- remote domain -> counters. Kept for the lifetime of the process (reset on restart).
local traffic = {};

local function counters(remote)
	local c = traffic[remote];
	if not c then
		c = {
			stanzas_in = 0; stanzas_out = 0;
			messages_in = 0; messages_out = 0;
			bytes_in = 0; bytes_out = 0;
			connections_in = 0; connections_out = 0;
			last_activity = json.null;
		};
		traffic[remote] = c;
	end
	return c;
end

local function remote_of(session)
	if session.direction == "incoming" or session.type == "s2sin" then
		return session.from_host;
	end
	return session.to_host;
end

local function count_stanza(direction)
	return function(stanza, session)
		local remote = remote_of(session);
		if remote and stanza.name then
			local c = counters(remote);
			c["stanzas_" .. direction] = c["stanzas_" .. direction] + 1;
			if stanza.name == "message" then
				c["messages_" .. direction] = c["messages_" .. direction] + 1;
			end
			c.last_activity = os.time();
		end
		return stanza;
	end
end

local function count_bytes(direction)
	return function(data, session)
		local remote = remote_of(session);
		if remote and data then
			local c = counters(remote);
			c["bytes_" .. direction] = c["bytes_" .. direction] + #data;
		end
		return data;
	end
end

local stanzas_in, stanzas_out = count_stanza("in"), count_stanza("out");
local bytes_in, bytes_out = count_bytes("in"), count_bytes("out");

local function watch(direction)
	return function(event)
		local session = event.session;
		if session.chat_admin_since then return; end
		session.chat_admin_since = os.time();
		local remote = remote_of(session);
		if remote then
			local c = counters(remote);
			c["connections_" .. direction] = c["connections_" .. direction] + 1;
		end
		filters.add_filter(session, "stanzas/in", stanzas_in);
		filters.add_filter(session, "stanzas/out", stanzas_out);
		filters.add_filter(session, "bytes/in", bytes_in);
		filters.add_filter(session, "bytes/out", bytes_out);
	end
end

module:hook("s2sin-established", watch("in"));
module:hook("s2sout-established", watch("out"));

-- Prosody keeps no connect time on sessions; note when a client resource is bound.
module:hook("resource-bind", function(event)
	event.session.chat_admin_since = os.time();
end);

local function iso(t)
	if not t then return json.null; end
	return os.date("!%Y-%m-%dT%H:%M:%SZ", math.floor(t));
end

local function client_connections()
	local list = {};
	for full_jid, session in pairs(prosody.full_sessions) do
		local _, session_host = jid_split(full_jid);
		if session_host == host then
			list[#list + 1] = {
				jid = full_jid;
				ip = session.ip or json.null;
				secure = session.secure and true or false;
				connected_at = iso(session.chat_admin_since);
				idle = session.state == "inactive"; -- client state indication (XEP-0352)
			};
		end
	end
	table.sort(list, function(a, b) return a.jid < b.jid; end);
	return list;
end

local function server_connections()
	local list = {};
	for session in pairs(prosody.incoming_s2s) do
		if session.to_host == host and session.from_host then
			list[#list + 1] = {
				direction = "in";
				remote = session.from_host;
				secure = session.secure and true or false;
				authenticated = session.type == "s2sin";
				connected_at = iso(session.chat_admin_since);
			};
		end
	end
	for remote, session in pairs(prosody.hosts[host].s2sout or {}) do
		list[#list + 1] = {
			direction = "out";
			remote = remote;
			secure = session.secure and true or false;
			authenticated = session.type == "s2sout";
			connected_at = iso(session.chat_admin_since);
		};
	end
	table.sort(list, function(a, b)
		if a.remote == b.remote then return a.direction < b.direction; end
		return a.remote < b.remote;
	end);
	return list;
end

local function federation_traffic()
	local list = {};
	for remote, c in pairs(traffic) do
		local row = { remote = remote };
		for k, v in pairs(c) do row[k] = v; end
		row.last_activity = c.last_activity ~= json.null and iso(c.last_activity) or json.null;
		list[#list + 1] = row;
	end
	table.sort(list, function(a, b) return a.remote < b.remote; end);
	return list;
end

local function authorized(request)
	local given = request.headers.x_internal_secret;
	return secret ~= nil and type(given) == "string" and hashes.equals(given, secret);
end

local function status(event)
	local request, response = event.request, event.response;
	if not authorized(request) then
		return 403;
	end
	response.headers.content_type = "application/json";
	response.headers.cache_control = "no-store";
	return json.encode({
		domain = host;
		started_at = iso(started);
		now = iso(os.time());
		clients = client_connections();
		servers = server_connections();
		traffic = federation_traffic();
	});
end

-- POST /chat_admin/end-user {"username": str, "purge": bool}: the backend calls it when a chat account is
-- deleted (purge) or its password was reset (sessions only). Closes the user's Jabber sessions; with purge
-- also deletes the user's stored Jabber data.
local function end_user(event)
	local request = event.request;
	if not authorized(request) then
		return 403;
	end
	local body = json.decode(request.body or "");
	local username = type(body) == "table" and type(body.username) == "string" and nodeprep(body.username) or nil;
	if not username then
		return 400;
	end
	local user = prosody.bare_sessions[username .. "@" .. host];
	if user then
		local sessions = {};
		for _, session in pairs(user.sessions) do sessions[#sessions + 1] = session; end
		for _, session in ipairs(sessions) do
			session:close({ condition = "not-authorized"; text = "Your chat account changed; sign in again" });
		end
	end
	if body.purge == true then
		storagemanager.purge(username, host);
		-- Mark the name as owned by no account: the closed sessions may still flush unacknowledged stanzas
		-- into offline storage after this purge, so the next sign-in under this name purges again
		-- (mod_auth_chat compares this record with the signing-in account's id).
		module:open_store("chat_account"):set(username, { user_id = false });
	end
	module:log("info", "ended Jabber sessions of %s@%s%s", username, host, body.purge == true and " and deleted its data" or "");
	return 204;
end

-- Remove `contact` from `username`'s contact list, including a pending subscription request from them.
local function drop_contact(username, contact)
	local roster = rostermanager.load_roster(username, host);
	if not roster then return; end
	local jid = contact .. "@" .. host;
	local metadata = roster[false];
	local pending = metadata and metadata.pending and metadata.pending[jid];
	if not roster[jid] and not pending then return; end
	roster[jid] = nil;
	if pending then metadata.pending[jid] = nil; end
	rostermanager.save_roster(username, host, roster, jid);
	rostermanager.roster_push(username, host, jid);
end

-- POST /chat_admin/ban {"a": str, "b": str}: the backend calls it after a web chat user ban (S02a). The ban
-- ends the friendship (2.3.5), so each user is removed from the other's Jabber contact list. Stanzas between
-- the two are refused by mod_chat_policy from then on, whatever the contact lists say.
local function ban(event)
	local request = event.request;
	if not authorized(request) then
		return 403;
	end
	local body = json.decode(request.body or "");
	local a = type(body) == "table" and type(body.a) == "string" and nodeprep(body.a) or nil;
	local b = type(body) == "table" and type(body.b) == "string" and nodeprep(body.b) or nil;
	if not a or not b or a == b then
		return 400;
	end
	drop_contact(a, b);
	drop_contact(b, a);
	module:log("info", "removed %s@%s and %s@%s from each other's contacts after a chat ban", a, host, b, host);
	return 204;
end

module:provides("http", {
	default_path = "/chat_admin";
	route = {
		["GET /status"] = status;
		["POST /end-user"] = end_user;
		["POST /ban"] = ban;
	};
});
