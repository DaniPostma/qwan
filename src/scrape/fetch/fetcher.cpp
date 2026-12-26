#include "fetcher.hpp"

#include "../parse/deflate.hpp"

#include <algorithm>
#include <cctype>
#include <chrono>
#include <cstdlib>
#include <limits>
#include <string>
#include <utility>

namespace qwan::scrape::fetch {
namespace {

std::string lower_str(const std::string& s) {
    std::string out = s;
    for (char& c : out) {
        if (c >= 'A' && c <= 'Z') c = static_cast<char>(c - 'A' + 'a');
    }
    return out;
}
std::string trim(const std::string& s) {
    std::size_t a = 0;
    std::size_t b = s.size();
    while (a < b && (s[a] == ' ' || s[a] == '\t' || s[a] == '\r' || s[a] == '\n')) ++a;
    while (b > a && (s[b - 1] == ' ' || s[b - 1] == '\t' || s[b - 1] == '\r' ||
                     s[b - 1] == '\n')) {
        --b;
    }
    return s.substr(a, b - a);
}

void set_fetch_error(FetchResult& result, FetchErrorCode code,
                     const std::string& message, bool retryable,
                     int retry_after = -1) {
    result.ok = false;
    result.error.code = code;
    result.error.message = message;
    result.error.retryable = retryable;
    result.error.retry_after_seconds = retry_after;
    if (result.status_code > 0) result.error.http_status = result.status_code;
}

bool map_transport_error(const TransportError& terr, FetchErrorCode& code,
                         bool& retryable) {
    switch (terr.code) {
        case TransportError::Code::None:
            return false;
        case TransportError::Code::Dns:
            code = FetchErrorCode::Dns;
            retryable = true;
            break;
        case TransportError::Code::Connect:
            code = FetchErrorCode::Connect;
            retryable = terr.retryable;
            break;
        case TransportError::Code::Timeout:
            code = FetchErrorCode::Timeout;
            retryable = true;
            break;
        case TransportError::Code::Closed:
            code = FetchErrorCode::Protocol;
            retryable = true;
            break;
        case TransportError::Code::Io:
            code = FetchErrorCode::Io;
            retryable = terr.retryable;
            break;
        case TransportError::Code::Tls:
            code = FetchErrorCode::Tls;
            retryable = terr.retryable;
            break;
        case TransportError::Code::Unsupported:
            code = FetchErrorCode::Io;
            retryable = false;
            break;
        case TransportError::Code::Cancelled:
            code = FetchErrorCode::Cancelled;
            retryable = false;
            break;
    }
    return true;
}

bool is_retryable_status(int status) {
    return status == 408 || status == 425 || status == 429 || status == 500 ||
           status == 502 || status == 503 || status == 504;
}

int parse_retry_after(const std::string& value) {
    std::string v = trim(value);
    if (v.empty()) return -1;
    for (char c : v) {
        if (c < '0' || c > '9') return -1;  // HTTP-date form not parsed here
    }
    if (v.size() > 9) return 86400;
    long long seconds = std::strtoll(v.c_str(), nullptr, 10);
    if (seconds < 0) return -1;
    if (seconds > 86400) seconds = 86400;
    return static_cast<int>(seconds);
}

int remaining_ms(std::chrono::steady_clock::time_point deadline, bool has_deadline) {
    if (!has_deadline) return -1;
    auto now = std::chrono::steady_clock::now();
    if (now >= deadline) return 0;
    auto ms = std::chrono::duration_cast<std::chrono::milliseconds>(deadline - now).count();
    if (ms > std::numeric_limits<int>::max()) return std::numeric_limits<int>::max();
    return static_cast<int>(ms);
}

}  // namespace

std::string FetchResult::retry_hint() const {
    if (ok) return std::string();
    if (!error.retryable) return "non-retryable: " + error.message;
    std::string hint = "retryable: " + error.message;
    if (error.retry_after_seconds >= 0) {
        hint += " (retry-after " + std::to_string(error.retry_after_seconds) + "s)";
    }
    return hint;
}

Fetcher::Fetcher(FetchOptions options, TlsBackend* tls_backend)
    : options_(std::move(options)), tls_backend_(tls_backend) {}

FetchResult Fetcher::fetch(const std::string& url) const {
    FetchResult result;
    result.requested_url = url;
    auto started = std::chrono::steady_clock::now();
    const bool has_total =
        options_.total_timeout_ms > 0;
    const auto deadline = has_total
                              ? started + std::chrono::milliseconds(options_.total_timeout_ms)
                              : started;

    std::string current = url;
    result.redirect_chain.push_back(url);

    for (;;) {
        Url parsed;
        std::string url_error;
        if (!normalize_url(current, parsed, &url_error)) {
            if (!result.redirect_chain.empty() && result.redirect_count > 0) {
                set_fetch_error(result, FetchErrorCode::InvalidUrl,
                                "invalid redirect URL '" + current + "': " + url_error, false);
            } else {
                set_fetch_error(result, FetchErrorCode::InvalidUrl, url_error, false);
            }
            break;
        }
        if (!parsed.is_http_scheme() ||
            (parsed.is_http() && !options_.allow_http) ||
            (parsed.is_https() && !options_.allow_https)) {
            set_fetch_error(result, FetchErrorCode::UnsupportedScheme,
                            "scheme not allowed: " + parsed.scheme, false);
            break;
        }

        // Build the HTTP request.
        HttpRequest req;
        req.method = "GET";
        req.target = parsed.path;
        if (!parsed.query.empty()) req.target += "?" + parsed.query;
        req.host = parsed.host_header();
        req.headers.push_back({"User-Agent", options_.user_agent});
        req.headers.push_back({"Accept", options_.accept});
        req.headers.push_back({"Accept-Language", options_.accept_language});
        if (options_.decompress_content_encoding) {
            req.headers.push_back({"Accept-Encoding", "gzip, deflate"});
        } else {
            req.headers.push_back({"Accept-Encoding", "identity"});
        }
        for (const auto& h : options_.extra_headers) {
            req.headers.push_back({h.first, h.second});
        }
        std::string wire;
        std::string serr;
        if (!serialize_http_request(req, wire, &serr)) {
            set_fetch_error(result, FetchErrorCode::InvalidUrl,
                            "cannot build request: " + serr, false);
            break;
        }

        // Check total timeout before connecting.
        int rem = remaining_ms(deadline, has_total);
        if (has_total && rem <= 0) {
            set_fetch_error(result, FetchErrorCode::Timeout,
                            "total request timeout expired", true);
            break;
        }

        TransportTimeouts timeouts;
        timeouts.connect_ms = options_.connect_timeout_ms;
        timeouts.io_ms = options_.io_timeout_ms;
        if (has_total && (timeouts.connect_ms <= 0 || rem < timeouts.connect_ms)) {
            timeouts.connect_ms = rem;
        }
        if (has_total && (timeouts.io_ms <= 0 || rem < timeouts.io_ms)) {
            timeouts.io_ms = rem;
        }

        TransportError terr;
        std::unique_ptr<Transport> transport;
        if (parsed.is_https()) {
            if (tls_backend_ == nullptr) {
                set_fetch_error(result, FetchErrorCode::TlsUnavailable,
                                "HTTPS requires a configured TLS backend; none was supplied",
                                false);
                break;
            }
            transport = tls_backend_->connect(parsed.host, parsed.effective_port(),
                                              parsed.host, timeouts, terr);
        } else {
            transport = connect_tcp(parsed.host, parsed.effective_port(), timeouts, terr);
        }
        if (!transport) {
            FetchErrorCode code = FetchErrorCode::Connect;
            bool retryable = true;
            map_transport_error(terr, code, retryable);
            if (terr.code == TransportError::Code::None) {
                terr.message = "transport returned no connection";
            }
            set_fetch_error(result, code, terr.message, retryable);
            break;
        }

        // Write request.
        rem = remaining_ms(deadline, has_total);
        if (has_total && rem <= 0) {
            transport->close();
            set_fetch_error(result, FetchErrorCode::Timeout,
                            "total request timeout expired while sending", true);
            break;
        }
        int write_timeout = options_.io_timeout_ms;
        if (has_total && (write_timeout <= 0 || rem < write_timeout)) write_timeout = rem;
        terr.clear();
        if (!transport->write_all(wire.data(), wire.size(), write_timeout, terr)) {
            transport->close();
            FetchErrorCode code = FetchErrorCode::Io;
            bool retryable = true;
            map_transport_error(terr, code, retryable);
            set_fetch_error(result, code, terr.message, retryable);
            break;
        }

        // Read and parse response.
        HttpParserLimits limits;
        limits.max_header_bytes = options_.max_header_bytes;
        limits.max_body_bytes = options_.max_response_bytes;
        limits.max_header_count = options_.max_header_count;
        HttpResponseParser parser(limits);
        parser.set_request_method("GET");

        bool transport_failed = false;
        std::string transport_error_message;
        FetchErrorCode transport_error_code = FetchErrorCode::Io;
        bool transport_retryable = true;
        for (;;) {
            rem = remaining_ms(deadline, has_total);
            if (has_total && rem <= 0) {
                transport_failed = true;
                transport_error_code = FetchErrorCode::Timeout;
                transport_retryable = true;
                transport_error_message = "total request timeout expired while reading";
                break;
            }
            int read_timeout = options_.io_timeout_ms;
            if (has_total && (read_timeout <= 0 || rem < read_timeout)) {
                read_timeout = rem;
            }
            char buf[16384];
            std::size_t n = 0;
            terr.clear();
            if (!transport->read_some(buf, sizeof(buf), n, read_timeout, terr)) {
                transport_failed = true;
                map_transport_error(terr, transport_error_code, transport_retryable);
                transport_error_message = terr.message;
                break;
            }
            if (n == 0) {
                if (!parser.finish()) {
                    transport_failed = true;
                    transport_error_code = FetchErrorCode::Protocol;
                    transport_retryable = true;
                    transport_error_message = parser.error();
                }
                break;
            }
            if (!parser.feed(buf, n)) {
                // Protocol errors are not transport failures, but incomplete
                // stream errors from feed are rare (feed reports structural).
                transport_failed = true;
                transport_error_code = FetchErrorCode::Protocol;
                transport_retryable = false;
                transport_error_message = parser.error();
                break;
            }
            if (parser.complete()) break;
        }
        transport->close();

        result.bytes_received = parser.wire_bytes();
        result.status_code = parser.has_head() ? parser.head().status_code : 0;
        result.reason = parser.has_head() ? parser.head().reason : "";
        result.headers = parser.has_head() ? parser.head().headers : HttpHeaders();

        if (transport_failed) {
            // Preserve any status/headers parsed so callers can inspect a
            // partial response, but report the failure.
            set_fetch_error(result, transport_error_code,
                            transport_error_message, transport_retryable);
            break;
        }
        result.final_url = parsed.to_string(false);
        result.body_truncated = parser.body_truncated();
        result.body = parser.body();
        result.content_type =
            parse_content_type(find_header(result.headers, "content-type"));
        result.raw_content_encoding =
            trim(find_header(result.headers, "content-encoding"));
        result.effective_charset = result.content_type.charset;

        // Redirect handling.
        int status = result.status_code;
        bool is_redirect = status == 301 || status == 302 || status == 303 ||
                           status == 307 || status == 308;
        std::string location = trim(find_header(result.headers, "location"));
        if (is_redirect && !location.empty() && options_.allow_redirects) {
            if (result.redirect_count >= options_.max_redirects) {
                set_fetch_error(result, FetchErrorCode::TooManyRedirects,
                                "redirect limit exceeded (" +
                                    std::to_string(options_.max_redirects) + ")",
                                false);
                break;
            }
            Url next;
            std::string rerr;
            if (!resolve_url(result.final_url, location, next, &rerr)) {
                set_fetch_error(result, FetchErrorCode::InvalidUrl,
                                "invalid redirect location '" + location + "': " + rerr,
                                false);
                break;
            }
            if (!next.is_http_scheme() ||
                (next.is_http() && !options_.allow_http) ||
                (next.is_https() && !options_.allow_https)) {
                set_fetch_error(result, FetchErrorCode::UnsupportedScheme,
                                "redirect to disallowed scheme: " + next.scheme, false);
                break;
            }
            if (parsed.is_https() && next.is_http() && !options_.allow_https_to_http) {
                set_fetch_error(result, FetchErrorCode::Protocol,
                                "blocked HTTPS to HTTP redirect downgrade", false);
                break;
            }
            ++result.redirect_count;
            current = next.to_string(false);
            result.redirect_chain.push_back(current);
            // Reset response fields for the next hop; redirect_count and
            // chain are preserved.
            result.status_code = 0;
            result.final_url.clear();
            result.reason.clear();
            result.headers.clear();
            result.body.clear();
            result.body_truncated = false;
            result.body_decompressed = false;
            result.raw_content_encoding.clear();
            result.content_type = ContentType();
            result.effective_charset.clear();
            continue;
        }

        // Size policy.
        if (result.body_truncated && !options_.truncate_oversize_body) {
            set_fetch_error(result, FetchErrorCode::TooLarge,
                            "HTTP response body exceeds max_response_bytes", false);
            break;
        }

        // Content-Encoding decoding (multiple codings applied in reverse).
        if (options_.decompress_content_encoding &&
            !result.raw_content_encoding.empty()) {
            std::vector<std::string> codings;
            std::string enc = lower_str(result.raw_content_encoding);
            std::size_t start = 0;
            while (start <= enc.size()) {
                std::size_t comma = enc.find(',', start);
                std::string item = trim(enc.substr(
                    start, comma == std::string::npos ? std::string::npos
                                                      : comma - start));
                if (!item.empty() && item != "identity") codings.push_back(item);
                if (comma == std::string::npos) break;
                start = comma + 1;
            }
            bool decode_failed = false;
            FetchErrorCode decode_code = FetchErrorCode::Protocol;
            bool decode_retryable = false;
            std::string decode_error;
            for (auto it = codings.rbegin(); it != codings.rend(); ++it) {
                const std::string& coding = *it;
                std::string decoded;
                std::string derr;
                bool dtrunc = false;
                bool ok = false;
                if (coding == "gzip" || coding == "x-gzip") {
                    ok = gzip_inflate(result.body, decoded,
                                      options_.max_decompressed_bytes, &derr, &dtrunc);
                } else if (coding == "deflate") {
                    ok = zlib_inflate(result.body, decoded,
                                      options_.max_decompressed_bytes, &derr, &dtrunc);
                    if (!ok && !dtrunc) {
                        // Some servers send raw DEFLATE despite the HTTP name.
                        decoded.clear();
                        derr.clear();
                        dtrunc = false;
                        ok = raw_inflate(result.body, decoded,
                                         options_.max_decompressed_bytes, &derr, &dtrunc);
                    }
                } else {
                    decode_failed = true;
                    decode_code = FetchErrorCode::UnsupportedContentEncoding;
                    decode_retryable = false;
                    decode_error = "unsupported Content-Encoding: " + coding;
                    break;
                }
                if (!ok) {
                    decode_failed = true;
                    decode_error = "failed to decode Content-Encoding " + coding +
                                   (derr.empty() ? "" : ": " + derr);
                    if (dtrunc && options_.truncate_decompressed) {
                        result.body = std::move(decoded);
                        result.body_truncated = true;
                        result.body_decompressed = true;
                        // Treat truncated decompressed output like a body cap.
                        decode_failed = false;
                        break;
                    }
                    decode_code = dtrunc ? FetchErrorCode::TooLarge
                                         : FetchErrorCode::Protocol;
                    decode_retryable = dtrunc ? false : true;
                    break;
                }
                result.body = std::move(decoded);
                result.body_decompressed = true;
            }
            if (decode_failed) {
                set_fetch_error(result, decode_code, decode_error, decode_retryable);
                break;
            }
        }

        // Content-type allow-list (if configured).
        if (!options_.allowed_media_types.empty()) {
            bool allowed = false;
            for (const std::string& mt : options_.allowed_media_types) {
                if (lower_str(mt) == result.content_type.media_type) {
                    allowed = true;
                    break;
                }
            }
            if (!allowed) {
                set_fetch_error(result, FetchErrorCode::UnsupportedContentType,
                                "content type not allowed: " +
                                    (result.content_type.media_type.empty()
                                         ? std::string("(missing)")
                                         : result.content_type.media_type),
                                false);
                break;
            }
        }

        // HTTP status classification.
        if (status >= 200 && status < 300) {
            result.ok = true;
            result.error.clear();
        } else if (is_redirect) {
            // Redirect with no Location, or redirects disabled.
            set_fetch_error(result, FetchErrorCode::HttpStatus,
                            "HTTP " + std::to_string(status) +
                                " redirect was not followed",
                            false);
        } else {
            int retry_after = parse_retry_after(find_header(result.headers, "retry-after"));
            set_fetch_error(result, FetchErrorCode::HttpStatus,
                            "HTTP " + std::to_string(status) +
                                (result.reason.empty() ? "" : " " + result.reason),
                            is_retryable_status(status), retry_after);
        }
        break;
    }

    auto finished = std::chrono::steady_clock::now();
    result.elapsed_ms =
        std::chrono::duration_cast<std::chrono::milliseconds>(finished - started).count();
    if (result.final_url.empty() && result.status_code == 0) {
        // Keep the last attempted URL for diagnostics.
        result.final_url = current;
    }
    return result;
}

bool is_retryable_error(const FetchError& error) {
    return !error.ok() && error.retryable;
}

int retry_delay_ms(const FetchResult& result, int attempt) {
    if (result.error.retry_after_seconds >= 0) {
        return result.error.retry_after_seconds * 1000;
    }
    int a = attempt < 0 ? 0 : attempt;
    if (a > 8) a = 8;
    int base = 250 << a;  // 250ms, 500ms, 1s, ... capped below
    if (base > 30000) base = 30000;
    return base;
}

}  // namespace qwan::scrape::fetch
