#include "builtin_tools.hpp"

#include "builtin_utils.hpp"

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <exception>
#include <string>
#include <utility>
#include <vector>

namespace qwan {
namespace reasoning {
namespace tools {

namespace {

constexpr std::size_t kMaxHeaders = 64;
constexpr std::size_t kMaxHeaderNameLength = 256;
constexpr std::size_t kMaxHeaderValueLength = 8192;
constexpr std::size_t kMaxBodyBytes = 4ull * 1024ull * 1024ull;

std::string ascii_lower(std::string value) {
    for (char& c : value) {
        if (c >= 'A' && c <= 'Z') c = static_cast<char>(c - 'A' + 'a');
    }
    return value;
}

std::string ascii_upper(std::string value) {
    for (char& c : value) {
        if (c >= 'a' && c <= 'z') c = static_cast<char>(c - 'a' + 'A');
    }
    return value;
}

bool has_forbidden_header_char(const std::string& value) {
    return value.find('\0') != std::string::npos ||
           value.find('\r') != std::string::npos ||
           value.find('\n') != std::string::npos;
}

bool parse_port(const std::string& text, std::string& error) {
    if (text.empty()) {
        error = "URL has an empty port";
        return false;
    }
    std::uint64_t port = 0;
    for (char c : text) {
        if (c < '0' || c > '9') {
            error = "URL port must be numeric";
            return false;
        }
        port = port * 10 + static_cast<std::uint64_t>(c - '0');
        if (port > 65535) {
            error = "URL port is out of range";
            return false;
        }
    }
    if (port == 0) {
        error = "URL port must be positive";
        return false;
    }
    return true;
}

// Parses an http/https URL and extracts its lowercase host. Kept consistent
// with PermissionPolicy::check_network so both layers agree on the host.
bool parse_http_url(const std::string& url, std::string& scheme,
                    std::string& host, std::string& error) {
    if (url.empty()) {
        error = "url must not be empty";
        return false;
    }
    if (url.size() > 8192) {
        error = "url is too long";
        return false;
    }
    if (url.find('\0') != std::string::npos ||
        url.find(' ') != std::string::npos ||
        url.find('\r') != std::string::npos ||
        url.find('\n') != std::string::npos ||
        url.find('\t') != std::string::npos) {
        error = "url contains invalid characters";
        return false;
    }
    const std::size_t scheme_end = url.find("://");
    if (scheme_end == std::string::npos) {
        error = "url is missing a scheme";
        return false;
    }
    scheme = ascii_lower(url.substr(0, scheme_end));
    if (scheme != "http" && scheme != "https") {
        error = "only http and https URLs are allowed";
        return false;
    }
    const std::size_t authority_start = scheme_end + 3;
    if (authority_start >= url.size()) {
        error = "url is missing a host";
        return false;
    }
    std::size_t authority_end = url.find_first_of("/?#", authority_start);
    if (authority_end == std::string::npos) authority_end = url.size();
    const std::string authority =
        url.substr(authority_start, authority_end - authority_start);
    if (authority.empty()) {
        error = "url is missing a host";
        return false;
    }
    if (authority.find('@') != std::string::npos) {
        error = "url userinfo is not allowed";
        return false;
    }
    if (authority[0] == '[') {
        const std::size_t close = authority.find(']');
        if (close == std::string::npos) {
            error = "invalid IPv6 host in url";
            return false;
        }
        host = authority.substr(1, close - 1);
        if (close + 1 < authority.size()) {
            if (authority[close + 1] != ':') {
                error = "unexpected characters after IPv6 host";
                return false;
            }
            if (!parse_port(authority.substr(close + 2), error)) return false;
        }
    } else {
        const std::size_t colon = authority.find(':');
        if (colon == std::string::npos) {
            host = authority;
        } else {
            if (authority.find(':', colon + 1) != std::string::npos) {
                error = "invalid host in url";
                return false;
            }
            host = authority.substr(0, colon);
            if (!parse_port(authority.substr(colon + 1), error)) return false;
        }
    }
    host = ascii_lower(host);
    if (host.empty()) {
        error = "url is missing a host";
        return false;
    }
    return true;
}

bool method_allowed(const std::vector<std::string>& allowed,
                    const std::string& method) {
    for (const auto& item : allowed) {
        if (item == method) return true;
    }
    return false;
}

std::string join_methods(const std::vector<std::string>& methods) {
    std::string out;
    for (std::size_t i = 0; i < methods.size(); ++i) {
        if (i > 0) out += ", ";
        out += methods[i];
    }
    return out;
}

std::uint64_t clamp_positive(std::uint64_t value, std::uint64_t fallback) {
    return value == 0 ? fallback : value;
}

}  // namespace

HttpFetchTool::HttpFetchTool(HttpTransport* transport,
                             HttpFetchConfig config)
    : transport_(transport), config_(std::move(config)) {
    if (config_.hard_max_bytes == 0) config_.hard_max_bytes = 1;
    config_.default_max_bytes = clamp_positive(config_.default_max_bytes,
                                               config_.hard_max_bytes);
    if (config_.default_max_bytes > config_.hard_max_bytes) {
        config_.default_max_bytes = config_.hard_max_bytes;
    }
    if (config_.max_timeout_ms == 0) config_.max_timeout_ms = 1;
    config_.default_timeout_ms = clamp_positive(config_.default_timeout_ms,
                                                config_.max_timeout_ms);
    if (config_.default_timeout_ms > config_.max_timeout_ms) {
        config_.default_timeout_ms = config_.max_timeout_ms;
    }
    std::vector<std::string> normalized;
    for (const auto& method : config_.allowed_methods) {
        const std::string upper = ascii_upper(detail::trim_string(method));
        if (upper.empty()) continue;
        if (!method_allowed(normalized, upper)) normalized.push_back(upper);
    }
    if (normalized.empty()) normalized.push_back("GET");
    config_.allowed_methods = std::move(normalized);
}

ToolSpec HttpFetchTool::spec() const {
    ToolSpec spec;
    spec.name = "http_fetch";
    spec.description =
        "Fetch an http/https URL through a host-provided transport. Enforces "
        "network policy and host allowlists, bounds request headers/body and "
        "response size, and returns status, headers, and body (truncated when "
        "over max_bytes). Non-2xx responses are returned as completed results "
        "with their status_code.";
    spec.category = "network";
    spec.read_only = true;
    spec.mutating = false;
    spec.network_access = true;
    spec.idempotent = true;
    Schema params = detail::make_object("http_fetch arguments");
    detail::add_property(params, "url",
                         detail::make_string("http or https URL to fetch", 1,
                                             8192),
                         true);
    Schema method =
        detail::make_enum("HTTP method", config_.allowed_methods, true,
                          method_allowed(config_.allowed_methods, "GET")
                              ? "GET"
                              : config_.allowed_methods.front());
    detail::add_property(params, "method", std::move(method), false);
    Schema header_item = detail::make_object("HTTP header");
    detail::add_property(header_item, "name",
                         detail::make_string("Header name", 1,
                                             kMaxHeaderNameLength),
                         true);
    detail::add_property(header_item, "value",
                         detail::make_string("Header value", 0,
                                             kMaxHeaderValueLength),
                         true);
    detail::add_property(
        params, "headers",
        detail::make_array(std::move(header_item), "Request headers", 0,
                           kMaxHeaders),
        false);
    Schema body = detail::make_string("Request body", 0,
                                      static_cast<std::size_t>(kMaxBodyBytes));
    detail::add_property(params, "body", std::move(body), false);
    Schema timeout = detail::make_integer(
        "Request timeout in milliseconds", true, 1.0, true,
        static_cast<double>(config_.max_timeout_ms));
    timeout.has_default = true;
    timeout.default_value =
        Json::number(static_cast<double>(config_.default_timeout_ms));
    detail::add_property(params, "timeout_ms", std::move(timeout), false);
    Schema max_bytes = detail::make_integer(
        "Maximum response body bytes to return", true, 1.0, true,
        static_cast<double>(config_.hard_max_bytes));
    max_bytes.has_default = true;
    max_bytes.default_value =
        Json::number(static_cast<double>(config_.default_max_bytes));
    detail::add_property(params, "max_bytes", std::move(max_bytes), false);
    spec.parameters = std::move(params);
    return spec;
}

void HttpFetchTool::describe_sandbox_request(const Json& arguments,
                                             SandboxRequest& request) const {
    const Json* url_value = arguments.find("url");
    if (url_value == nullptr || !url_value->is_string()) return;
    const std::string& url = url_value->as_string();
    request.url = url;
    std::string scheme;
    std::string host;
    std::string error;
    if (parse_http_url(url, scheme, host, error)) {
        request.host = host;
    }
    request.network = true;
}

ToolResult HttpFetchTool::invoke(const Json& arguments, ToolContext& context) {
    if (context.is_cancelled()) {
        return ToolResult::failure("cancelled", "http_fetch cancelled", false);
    }
    const Json* url_value = arguments.find("url");
    if (url_value == nullptr || !url_value->is_string()) {
        return ToolResult::failure("invalid_arguments",
                                   "url must be a string", false);
    }
    const std::string url = url_value->as_string();
    std::string scheme;
    std::string host;
    std::string url_error;
    if (!parse_http_url(url, scheme, host, url_error)) {
        return ToolResult::failure("invalid_arguments", url_error, false);
    }

    std::string method =
        method_allowed(config_.allowed_methods, "GET")
            ? std::string("GET")
            : config_.allowed_methods.front();
    if (const Json* method_value = arguments.find("method")) {
        if (!method_value->is_string()) {
            return ToolResult::failure("invalid_arguments",
                                       "method must be a string", false);
        }
        method = ascii_upper(method_value->as_string());
    }
    if (!method_allowed(config_.allowed_methods, method)) {
        return ToolResult::failure(
            "invalid_arguments",
            "method '" + method + "' is not allowed; allowed methods: " +
                join_methods(config_.allowed_methods),
            false);
    }

    std::vector<std::pair<std::string, std::string>> headers;
    if (const Json* headers_value = arguments.find("headers")) {
        if (!headers_value->is_array()) {
            return ToolResult::failure("invalid_arguments",
                                       "headers must be an array", false);
        }
        if (headers_value->as_array().size() > kMaxHeaders) {
            return ToolResult::failure(
                "limit_exceeded",
                "headers exceed maximum count " +
                    std::to_string(kMaxHeaders),
                false);
        }
        for (const auto& item : headers_value->as_array()) {
            if (!item.is_object()) {
                return ToolResult::failure(
                    "invalid_arguments", "each header must be an object",
                    false);
            }
            const Json* name_value = item.find("name");
            const Json* value_value = item.find("value");
            if (name_value == nullptr || !name_value->is_string() ||
                value_value == nullptr || !value_value->is_string()) {
                return ToolResult::failure(
                    "invalid_arguments",
                    "each header requires string name and value fields",
                    false);
            }
            const std::string& name = name_value->as_string();
            const std::string& value = value_value->as_string();
            if (name.empty() || name.size() > kMaxHeaderNameLength) {
                return ToolResult::failure(
                    "invalid_arguments",
                    "header name must be 1.." +
                        std::to_string(kMaxHeaderNameLength) + " bytes",
                    false);
            }
            if (value.size() > kMaxHeaderValueLength) {
                return ToolResult::failure(
                    "invalid_arguments",
                    "header value exceeds " +
                        std::to_string(kMaxHeaderValueLength) + " bytes",
                    false);
            }
            if (has_forbidden_header_char(name) ||
                has_forbidden_header_char(value)) {
                return ToolResult::failure(
                    "invalid_arguments",
                    "header names and values must not contain CR, LF, or NUL",
                    false);
            }
            headers.emplace_back(name, value);
        }
    }

    std::string body;
    if (const Json* body_value = arguments.find("body")) {
        if (!body_value->is_string()) {
            return ToolResult::failure("invalid_arguments",
                                       "body must be a string", false);
        }
        body = body_value->as_string();
    }
    if (body.size() > kMaxBodyBytes) {
        return ToolResult::failure(
            "limit_exceeded",
            "request body exceeds " + std::to_string(kMaxBodyBytes) +
                " bytes",
            false);
    }

    std::uint32_t timeout_ms = config_.default_timeout_ms;
    if (const Json* timeout_value = arguments.find("timeout_ms")) {
        std::uint64_t parsed = 0;
        if (!detail::parse_nonnegative_int(*timeout_value, parsed) ||
            parsed == 0 || parsed > config_.max_timeout_ms) {
            return ToolResult::failure(
                "invalid_arguments",
                "timeout_ms must be in [1, " +
                    std::to_string(config_.max_timeout_ms) + "]",
                false);
        }
        timeout_ms = static_cast<std::uint32_t>(parsed);
    }

    std::uint64_t max_bytes = config_.default_max_bytes;
    if (const Json* max_bytes_value = arguments.find("max_bytes")) {
        std::uint64_t parsed = 0;
        if (!detail::parse_nonnegative_int(*max_bytes_value, parsed) ||
            parsed == 0) {
            return ToolResult::failure(
                "invalid_arguments",
                "max_bytes must be a positive integer", false);
        }
        if (parsed > config_.hard_max_bytes) {
            return ToolResult::failure(
                "limit_exceeded",
                "max_bytes " + std::to_string(parsed) +
                    " exceeds limit " +
                    std::to_string(config_.hard_max_bytes),
                false);
        }
        max_bytes = parsed;
    }

    // Network permission: the policy's check_network is authoritative when a
    // policy is present. Without one, deny unless the host explicitly opted in.
    PolicyDecision decision = PolicyDecision::deny(
        "network access requires a configured permission policy",
        "network.no_policy");
    if (context.policy != nullptr) {
        decision = context.policy->check_network(url, host);
    } else if (config_.allow_without_policy) {
        PermissionPolicy local;
        local.allow_network_tools = true;
        local.network_allowlist_hosts.push_back("*");
        decision = local.check_network(url, host);
    }
    if (context.trace != nullptr) {
        context.trace->record_permission(
            "http_fetch", context.call_id,
            permission_decision_name(decision.decision), decision.reason,
            decision.rule);
    }
    if (!decision.allowed()) return detail::denied_result(decision);

    if (transport_ == nullptr) {
        return ToolResult::failure(
            "not_configured",
            "HTTP transport is not configured; host must inject an "
            "HttpTransport implementation",
            false);
    }
    if (context.is_cancelled()) {
        return ToolResult::failure("cancelled", "http_fetch cancelled", false);
    }

    HttpRequest request;
    request.url = url;
    request.method = method;
    request.headers = headers;
    request.body = std::move(body);
    request.timeout_ms = timeout_ms;
    request.max_response_bytes = max_bytes;

    HttpResponse response;
    try {
        response = transport_->fetch(request, context.cancelled);
    } catch (const std::exception& e) {
        return ToolResult::failure(
            "transport_error",
            std::string("HTTP transport threw an exception: ") + e.what(),
            false);
    } catch (...) {
        return ToolResult::failure(
            "transport_error", "HTTP transport threw an unknown exception",
            false);
    }
    if (context.is_cancelled()) {
        return ToolResult::failure("cancelled", "http_fetch cancelled", false);
    }
    if (!response.ok) {
        ToolResult failure = ToolResult::failure(
            "transport_error",
            response.error.empty() ? "HTTP transport failed"
                                   : response.error,
            response.retryable);
        failure.metadata = Json::object();
        failure.metadata.set("url", Json::string(url));
        failure.metadata.set("host", Json::string(host));
        failure.metadata.set("method", Json::string(method));
        return failure;
    }

    const bool truncated =
        response.body.size() > static_cast<std::size_t>(max_bytes);
    std::string response_body = response.body;
    if (truncated) {
        response_body.resize(static_cast<std::size_t>(max_bytes));
    }
    Json result_headers = Json::array();
    const std::size_t header_count =
        std::min<std::size_t>(response.headers.size(), kMaxHeaders * 4);
    for (std::size_t i = 0; i < header_count; ++i) {
        const auto& header = response.headers[i];
        Json item = Json::object();
        item.set("name", Json::string(header.first.substr(0, 4096)));
        item.set("value", Json::string(header.second.substr(0, 16384)));
        result_headers.push_back(std::move(item));
    }

    Json payload = Json::object();
    payload.set("url", Json::string(url));
    payload.set("method", Json::string(method));
    payload.set("status_code",
                Json::number(static_cast<double>(response.status_code)));
    payload.set("headers", std::move(result_headers));
    payload.set("body", Json::string(response_body));
    payload.set("bytes",
                Json::number(static_cast<double>(response_body.size())));
    payload.set("truncated", Json::boolean(truncated));

    ToolResult ok = ToolResult::success(std::move(payload));
    ok.metadata = Json::object();
    ok.metadata.set("url", Json::string(url));
    ok.metadata.set("host", Json::string(host));
    ok.metadata.set("method", Json::string(method));
    ok.metadata.set("status_code",
                    Json::number(static_cast<double>(response.status_code)));
    ok.metadata.set("truncated", Json::boolean(truncated));
    return ok;
}

}  // namespace tools
}  // namespace reasoning
}  // namespace qwan
