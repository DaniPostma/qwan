#pragma once

// HTTP(S) fetcher with redirects, timeouts, size limits, content-type handling,
// gzip/deflate decoding, and retry-friendly error classification.
//
// HTTPS requires an injected TlsBackend (see transport.hpp). The fetcher
// deliberately contains no bundled cryptographic code; without a TLS backend
// https requests fail with FetchErrorCode::TlsUnavailable.

#include "http.hpp"
#include "transport.hpp"
#include "url.hpp"

#include <cstddef>
#include <cstdint>
#include <memory>
#include <string>
#include <vector>

namespace qwan::scrape::fetch {

enum class FetchErrorCode {
    None = 0,
    InvalidUrl,
    UnsupportedScheme,
    TlsUnavailable,
    Dns,
    Connect,
    Timeout,
    Tls,
    Protocol,
    TooLarge,
    TooManyRedirects,
    UnsupportedContentEncoding,
    UnsupportedContentType,
    HttpStatus,
    Io,
    Cancelled,
};

struct FetchError {
    FetchErrorCode code = FetchErrorCode::None;
    std::string message;
    bool retryable = false;
    int http_status = 0;
    int retry_after_seconds = -1;

    bool ok() const { return code == FetchErrorCode::None; }
    void clear() {
        code = FetchErrorCode::None;
        message.clear();
        retryable = false;
        http_status = 0;
        retry_after_seconds = -1;
    }
};

struct FetchOptions {
    std::string user_agent = "QWAN-Scraper/1.0 (+local research crawler)";
    std::string accept =
        "text/html,application/xhtml+xml,application/pdf,text/plain;q=0.9,*/*;q=0.5";
    std::string accept_language = "en;q=0.8,*;q=0.5";
    std::vector<std::pair<std::string, std::string>> extra_headers;

    int connect_timeout_ms = 10000;
    int io_timeout_ms = 15000;
    int total_timeout_ms = 30000;

    int max_redirects = 5;
    bool allow_redirects = true;
    bool allow_http = true;
    bool allow_https = true;
    bool allow_https_to_http = false;

    std::size_t max_header_bytes = 64 * 1024;
    std::size_t max_response_bytes = 8 * 1024 * 1024;
    std::size_t max_decompressed_bytes = 16 * 1024 * 1024;
    bool truncate_oversize_body = true;
    bool truncate_decompressed = true;

    bool decompress_content_encoding = true;
    // Optional media-type allow-list (lower-case "type/subtype"). Empty means
    // no client-side filtering; unsupported types are judged by the parser.
    std::vector<std::string> allowed_media_types;

    std::size_t max_header_count = 256;
};

struct FetchResult {
    bool ok = false;
    FetchError error;
    int status_code = 0;
    std::string reason;
    std::string requested_url;
    std::string final_url;
    HttpHeaders headers;
    std::string body;  // decoded bytes (after gzip/deflate if enabled)
    ContentType content_type;
    std::string raw_content_encoding;
    std::string effective_charset;
    bool body_truncated = false;
    bool body_decompressed = false;
    std::size_t bytes_received = 0;
    int redirect_count = 0;
    std::vector<std::string> redirect_chain;
    long long elapsed_ms = 0;

    bool is_success() const {
        return ok && error.code == FetchErrorCode::None && status_code >= 200 &&
               status_code < 300;
    }
    bool is_retryable() const { return !ok && error.retryable; }
    std::string retry_hint() const;
};

class Fetcher {
 public:
    explicit Fetcher(FetchOptions options = FetchOptions(),
                     TlsBackend* tls_backend = nullptr);
    FetchResult fetch(const std::string& url) const;
    FetchResult get(const std::string& url) const { return fetch(url); }
    const FetchOptions& options() const { return options_; }
    void set_options(const FetchOptions& options) { options_ = options; }

 private:
    FetchOptions options_;
    TlsBackend* tls_backend_ = nullptr;
};

// True for transport/HTTP failures that are usually transient (etag/429/5xx,
// DNS, connect, timeout, incomplete response).
bool is_retryable_error(const FetchError& error);
// Recommended delay before retrying based on Retry-After (or a small backoff
// derived from attempt). Returns milliseconds.
int retry_delay_ms(const FetchResult& result, int attempt = 0);

}  // namespace qwan::scrape::fetch
