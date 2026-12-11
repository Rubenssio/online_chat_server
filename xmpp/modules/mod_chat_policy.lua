-- Web chat user bans apply over Jabber too (requirement 2.3.5, S02a, ADR 0006).
-- Before a stanza from a chat account's client reaches another chat account on this server, the backend is
-- asked (POST /internal/xmpp/may-contact). When either user has banned the other, messages and requests
-- are refused with service-unavailable (the same answer as for a user who does not take them; the sender
-- does not learn about the ban) and presence is dropped. When the backend cannot be asked, the stanza is
-- refused too: a ban must not leak during an outage. Stanzas to or from other servers are not checked
-- (their users are not chat accounts).
local async = require "util.async";
local http = require "net.http";
local json = require "util.json";
local jid_split = require "util.jid".split;
local st = require "util.stanza";

local base_url = module:get_option_string("chat_auth_url");
local secret = module:get_option_string("chat_internal_secret");
local host = module.host;

-- true / false from the backend, or nil when it cannot be asked.
local function may_contact(sender, recipient)
	if not async.ready() then
		-- Not inside a session thread, so we cannot wait for the answer.
		module:log("warn", "ban check outside an async context (%s -> %s); refused", sender, recipient);
		return nil;
	end
	local response, err = async.wait_for(http.request(base_url .. "/may-contact", {
		method = "POST";
		body = json.encode({ sender = sender; recipient = recipient });
		headers = {
			["Content-Type"] = "application/json";
			["X-Internal-Secret"] = secret;
		};
	}));
	if not response then
		module:log("error", "backend unreachable for the ban check: %s", tostring(err));
		return nil;
	end
	local body = response.code == 200 and json.decode(response.body or "") or nil;
	if type(body) ~= "table" or type(body.allowed) ~= "boolean" then
		module:log("error", "ban check failed with HTTP %s", tostring(response.code));
		return nil;
	end
	return body.allowed;
end

-- Stanzas that only end something or answer a request: never refused, so a relationship can always be
-- ended and no request is left hanging.
local function always_allowed(stanza)
	local name, kind = stanza.name, stanza.attr.type;
	if name == "presence" then
		return kind == "unavailable" or kind == "unsubscribe" or kind == "unsubscribed" or kind == "error";
	end
	if name == "iq" then
		return kind == "result" or kind == "error";
	end
	return kind == "error";
end

module:hook("pre-stanza", function(event)
	local origin, stanza = event.origin, event.stanza;
	-- Only a signed-in client of this server, writing to another user of this server.
	if origin.type ~= "c2s" or origin.host ~= host or not origin.username then return; end
	local to_node, to_host = jid_split(stanza.attr.to);
	if to_host ~= host or not to_node or to_node == origin.username then return; end
	if always_allowed(stanza) then return; end
	if may_contact(origin.username, to_node) then return; end
	if stanza.name ~= "presence" then
		origin.send(st.error_reply(stanza, "cancel", "service-unavailable"));
	end
	event.reason = "chat user ban";
	return true;
end, 1000);
