#pragma once

// HTTP/1.1 request serialization, content-type parsing, and an incremental
// response parser (status line, headers, Content-Length, chunked transfer
// coding, close-delimited bodies, strict size limits). C++17 standard library
// only.

#include <cstddef>
#include <cstdint>
#include <map>
#include <string>
#include <vector>

namespace qwan::scrape::fetch {

struct HttpHeader {
    std::string name;
    std::string value;
};
using HttpHeaders = std::vector<HttpHeader>;

struct HttpRequest {
    std::string method = "GET";
    std::string target = "/";
    std::string host;
    HttpHeaders headers;
};

// Returns the first matching header value (case-insensitive) or empty string.
std::string find_header(const HttpHeaders& headers, const std::string& name);
// Returns all values for a header name in order.
std::vector<std::string> find_headers(const HttpHeaders& headers,
                                      const std::string& name);
// True if the (possibly comma-separated) token list contains token.
bool header_has_token(const std::string& value, const std::string& token);

// Serializes an HTTP/1.1 request. Returns false if the method, target, host or
// any header contains CR/LF or invalid characters.
bool serialize_http_request(const HttpRequest& request, std::string& out,
                            std::string* error = nullptr);

struct ContentType {
    std::string media_type;  // lower-case "type/subtype"
    std::string type;
    std::string subtype;
    std::string charset;     // lower-case, unquoted, may be empty
    std::map<std::string, std::string> params;

    bool empty() const { return media_type.empty(); }
    bool is(const std::string& mt) const { return media_type == mt; }
    bool is_html() const {
        return media_type == "text/html" || media_type == "application/xhtml+xml";
    }
    bool is_pdf() const { return media_type == "application/pdf"; }
    bool is_docx() const;
    bool is_text() const;
};

ContentType parse_content_type(const std::string& value);

struct HttpResponseHead {
    std::string http_version;
    int status_code = 0;
    std::string reason;
    HttpHeaders headers;
};

struct HttpParserLimits {
    std::size_t max_header_bytes = 64 * 1024;
    std::size_t max_body_bytes = 8 * 1024 * 1024;
    std::size_t max_chunk_line_bytes = 8 * 1024;
    std::size_t max_header_count = 256;
};

class HttpResponseParser {
 public:
    explicit HttpResponseParser(HttpParserLimits limits = HttpParserLimits());

    // Feeds raw response bytes. Returns false on protocol error; see error().
    bool feed(const char* data, std::size_t size);
    // Signals EOF from the peer. Returns false if the message is incomplete.
    bool finish();

    void set_request_method(const std::string& method);
    void set_limits(const HttpParserLimits& limits);

    bool has_head() const { return has_head_; }
    bool complete() const { return state_ == State::Complete; }
    bool body_truncated() const { return body_truncated_; }
    bool keep_alive() const;
    int status_code() const { return head_.status_code; }
    const HttpResponseHead& head() const { return head_; }
    const std::string& body() const { return body_; }
    std::size_t wire_bytes() const { return wire_bytes_; }
    const std::string& error() const { return error_; }
    bool error_is_incomplete() const { return error_incomplete_; }

 private:
    enum class State {
        Headers,
        BodyLength,
        BodyChunked,
        BodyUntilClose,
        BodyNone,
        Complete,
        Error,
    };
    enum class ChunkState { SizeLine, Data, DataCrlf, Trailer };

    bool fail(const std::string& message, bool incomplete = false);
    bool parse_head(const std::string& block);
    bool process_body(const char* data, std::size_t size);
    bool process_chunked(const char* data, std::size_t size);
    bool append_body(const char* data, std::size_t size);

    HttpParserLimits limits_;
    std::string request_method_ = "GET";
    State state_ = State::Headers;
    ChunkState chunk_state_ = ChunkState::SizeLine;
    bool has_head_ = false;
    bool body_truncated_ = false;
    bool error_incomplete_ = false;
    bool chunk_header_seen_ = false;
    HttpResponseHead head_;
    std::string body_;
    std::string header_buf_;
    std::string line_buf_;
    std::string trailer_buf_;
    std::size_t content_remaining_ = 0;
    std::size_t chunk_remaining_ = 0;
    int crlf_pos_ = 0;
    std::size_t wire_bytes_ = 0;
    std::string error_;
};

}  // namespace qwan::scrape::fetch
