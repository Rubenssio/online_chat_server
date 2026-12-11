-- Authentication provider: XMPP accounts are the web chat accounts (ADR 0006).
-- Sign-in checks the username and password with the backend's internal endpoint; Prosody stores no
-- passwords. Accounts are created and deleted only in the web chat.
local async = require "util.async";
local http = require "net.http";
local json = require "util.json";
local new_sasl = require "util.sasl".new;
local promise = require "util.promise";
local timer = require "util.timer";
local storagemanager = require "core.storagemanager";

local base_url = module:get_option_string("chat_auth_url");
local secret = module:get_option_string("chat_internal_secret");
local timeout = module:get_option_number("chat_auth_timeout", 10);
local host = module.host;

-- username -> { user_id = <chat account id> }: which chat account this name's Jabber data belongs to.
local accounts = module:open_store("chat_account");

local provider = {};

-- POST to the backend and wait for the answer. Returns status code and parsed body, or nil when the
-- backend cannot be asked (unreachable, or not inside an async context).
local function call(path, payload)
	if not async.ready() then
		-- Not inside a session thread, so we cannot wait. Prosody asks from those for sign-in.
		module:log("warn", "backend check outside an async context: %s", path);
		return nil;
	end
	local request = http.request(base_url .. path, {
		method = "POST";
		body = json.encode(payload);
		headers = {
			["Content-Type"] = "application/json";
			["X-Internal-Secret"] = secret;
		};
	});
	-- net.http has no timeout of its own; a hung backend must not stall the session for ever.
	local deadline = promise.new(function(_, reject)
		timer.add_task(timeout, function() reject("timeout"); end);
	end);
	local response, err = async.wait_for(promise.race({ request, deadline }));
	if not response then
		module:log("error", "backend unreachable for %s: %s", path, tostring(err));
		return nil;
	end
	if response.code == 403 then
		module:log("error", "backend refused %s: XMPP_INTERNAL_SECRET differs between Prosody and backend", path);
	end
	return response.code, json.decode(response.body or "");
end

-- A username freed by a deleted chat account can be registered again by someone else. When the account
-- behind a name changes, the old account's Jabber data (roster, offline messages, vCard ...) goes first.
local function claim(username, user_id)
	if type(user_id) ~= "number" then return; end
	local known = accounts:get(username);
	if known and known.user_id == user_id then return; end
	if known then
		module:log("info", "Jabber data of %s@%s belonged to an older chat account; deleting it", username, host);
		storagemanager.purge(username, host);
	end
	accounts:set(username, { user_id = user_id });
end

local function test_password(username, password, ip)
	local code, body = call("/auth", { username = username; password = password; ip = ip });
	if code == 200 then
		claim(username, type(body) == "table" and body.user_id or nil);
		return true;
	end
	if code == 429 then
		module:log("info", "sign-in for %s rate limited (ip %s)", username, tostring(ip));
	end
	if code == nil or code >= 500 or code == 403 then
		return nil, "internal-server-error";
	end
	return nil, "not-authorized";
end

function provider.test_password(username, password)
	return test_password(username, password, nil);
end

function provider.user_exists(username)
	local code = call("/user-exists", { username = username });
	if code == nil then
		-- Cannot ask right now: assume it exists, so a message goes to offline storage, not into a bounce.
		return true;
	end
	return code == 200;
end

local managed = "Accounts are managed in the web chat";
function provider.set_password() return nil, managed; end
function provider.create_user() return nil, managed; end
function provider.delete_user() return nil, managed; end
function provider.users() return function() return nil; end; end

function provider.get_sasl_handler(session)
	local ip = session and session.ip or nil;
	return new_sasl(host, {
		plain_test = function(_, username, password)
			return test_password(username, password, ip), true;
		end;
	});
end

module:provides("auth", provider);
