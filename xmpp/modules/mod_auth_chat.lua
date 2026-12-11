-- Authentication provider: XMPP accounts are the web chat accounts (ADR 0006).
-- Sign-in checks the username and password with the backend's internal endpoint; Prosody stores no
-- passwords. Accounts are created, renamed (never) and deleted only in the web chat.
local async = require "util.async";
local http = require "net.http";
local json = require "util.json";
local new_sasl = require "util.sasl".new;

local base_url = module:get_option_string("chat_auth_url");
local secret = module:get_option_string("chat_internal_secret");

local provider = {};

-- POST to the backend and wait for the answer. Returns the HTTP status code, or nil when unreachable.
local function call(path, payload)
	if not async.ready() then
		-- Not inside a stanza or connection handler, so we cannot wait. Prosody only asks from those.
		module:log("warn", "auth check outside an async context: %s", path);
		return nil;
	end
	local response, err = async.wait_for(http.request(base_url .. path, {
		method = "POST";
		body = json.encode(payload);
		headers = {
			["Content-Type"] = "application/json";
			["X-Internal-Secret"] = secret;
		};
	}));
	if not response then
		module:log("error", "backend unreachable for %s: %s", path, tostring(err));
		return nil;
	end
	return response.code;
end

function provider.test_password(username, password)
	local code = call("/auth", { username = username; password = password });
	if code == 200 then
		return true;
	end
	if code == nil or code >= 500 then
		return nil, "internal-server-error";
	end
	return nil, "not-authorized";
end

function provider.user_exists(username)
	return call("/user-exists", { username = username }) == 200;
end

local managed = "Accounts are managed in the web chat";
function provider.set_password() return nil, managed; end
function provider.create_user() return nil, managed; end
function provider.delete_user() return nil, managed; end
function provider.users() return function() return nil; end; end

function provider.get_sasl_handler()
	return new_sasl(module.host, {
		plain_test = function(_, username, password)
			return provider.test_password(username, password), true;
		end;
	});
end

module:provides("auth", provider);
