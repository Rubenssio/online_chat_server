-- Web chat user bans apply over Jabber too (requirement 2.3.5, S02a, ADR 0006).
-- Before a stanza from a chat account's client reaches another chat account on this server, the backend is
-- asked (POST /internal/xmpp/may-contact). When either user has banned the other:
-- - an "ending" presence (unavailable, unsubscribe, unsubscribed) still goes, but as a bare copy without
--   any text or payload, so a sign-out or the end of a subscription is not lost;
-- - errors and iq results are dropped (they can only answer something sent before the ban);
-- - other messages and iqs are answered with service-unavailable, other presence is dropped.
-- When the backend cannot be asked in time, the stanza is treated as refused: a ban must not leak during an
-- outage. Stanzas to or from other servers are not checked (their users are not chat accounts).
-- Not covered: PEP notifications (Prosody sends them without these events; the ban removes the contacts, so
-- presence-based nodes stop) and offline messages stored before the ban.
local async = require "util.async";
local http = require "net.http";
local json = require "util.json";
local jid_split = require "util.jid".split;
local promise = require "util.promise";
local st = require "util.stanza";
local timer = require "util.timer";

local base_url = module:get_option_string("chat_auth_url");
local secret = module:get_option_string("chat_internal_secret");
local timeout = module:get_option_number("chat_policy_timeout", 5);
local host = module.host;
local core_post_stanza = prosody.core_post_stanza;

-- true / false from the backend, or nil when it cannot be asked (in time).
local function may_contact(sender, recipient)
	if not async.ready() then
		-- Not inside a session thread, so we cannot wait for the answer.
		module:log("debug", "ban check outside an async context (%s -> %s); refused", sender, recipient);
		return nil;
	end
	local request = http.request(base_url .. "/may-contact", {
		method = "POST";
		body = json.encode({ sender = sender; recipient = recipient });
		headers = {
			["Content-Type"] = "application/json";
			["X-Internal-Secret"] = secret;
		};
	});
	-- net.http has no timeout of its own; a hung backend must not stall the sender's session.
	local deadline = promise.new(function(_, reject)
		timer.add_task(timeout, function() reject("timeout"); end);
	end);
	local response, err = async.wait_for(promise.race({ request, deadline }));
	if not response then
		module:log("error", "ban check failed: %s", tostring(err));
		return nil;
	end
	local body = response.code == 200 and json.decode(response.body or "") or nil;
	if type(body) ~= "table" or type(body.allowed) ~= "boolean" then
		module:log("error", "ban check failed with HTTP %s", tostring(response.code));
		return nil;
	end
	return body.allowed;
end

local ending = { unavailable = true; unsubscribe = true; unsubscribed = true };

module:hook("pre-stanza", function(event)
	local origin, stanza = event.origin, event.stanza;
	-- Only a signed-in client of this server, writing to another user of this server.
	if origin.type ~= "c2s" or origin.host ~= host or not origin.username then return; end
	local to_node, to_host = jid_split(stanza.attr.to);
	if to_host ~= host or not to_node or to_node == origin.username then return; end
	if may_contact(origin.username, to_node) then return; end

	event.reason = "chat user ban";
	local name, kind = stanza.name, stanza.attr.type;
	if name == "presence" and ending[kind] then
		-- Without preevents, so this hook does not see the copy again.
		core_post_stanza(origin, st.presence({
			from = stanza.attr.from or origin.full_jid; to = stanza.attr.to; type = kind;
		}));
	elseif name ~= "presence" and kind ~= "error" and kind ~= "result" then
		origin.send(st.error_reply(stanza, "cancel", "service-unavailable"));
	end
	return true;
end, 1000);
