#include "http.hpp"

#include <algorithm>
#include <cctype>
#include <cstdio>
#include <cstdlib>
#include <limits>
#include <sstream>
#include <string>

namespace qwan::scrape::fetch {
namespace {

char lower_ascii(char c) {
    return (c >= 'A' && c <= 'Z') ? static_cast<char>(c - 'A' + 'a') : c;
}
std::string lower_str(const std::string& s) {
    std::string out = s;
    for (char& c : out) c = lower_ascii(c);
    return out;
}
std::string trim_ows(const std::string& s) {
    std::size_t a = 0;
    std::size_t b = s.size();
    while (a < b && (s[a] == ' ' || s[a] == '\t')) ++a;
    while (b > a && (s[b - 1] == ' ' || s[b - 1] == '\t')) --b;
    return s.substr(a, b - a);
}
bool is_token_char(unsigned char c) {
    if (c >= 0x80) return false;
    if (std::isalnum(c)) return true;
    switch (c) {
        case '!': case '#': case '$': case '%': case '&': case '\'':
        case '*': case '+': case '-': case '.': case '^': case '_':
        case '`': case '|': case '~':
            return true;
        default:
            return false;
    }
}
bool is_valid_token(const std::string& s) {
    if (s.empty()) return false;
    for (unsigned char c : s) {
        if (!is_token_char(c)) return false;
    }
    return true;
}
bool has_crlf(const std::string& s) {
    return s.find('\r') != std::string::npos || s.find('\n') != std::string::npos;
}

}  // namespace

bool ContentType::is_docx() const {
    return media_type ==
           "application/vnd.openxmlformats-officedocument.wordprocessingml.document";
}

bool ContentType::is_text() const {
    return type == "text" || media_type == "application/json" ||
           media_type == "application/xml" || media_type == "application/javascript" ||
           media_type == "application/xhtml+xml";
}

std::string find_header(const HttpHeaders& headers, const std::string& name) {
    std::string key = lower_str(name);
    for (const HttpHeader& h : headers) {
        if (lower_str(h.name) == key) return h.value;
    }
    return std::string();
}

std::vector<std::string> find_headers(const HttpHeaders& headers,
                                      const std::string& name) {
    std::string key = lower_str(name);
    std::vector<std::string> out;
    for (const HttpHeader& h : headers) {
        if (lower_str(h.name) == key) out.push_back(h.value);
    }
    return out;
}

bool header_has_token(const std::string& value, const std::string& token) {
    std::string key = lower_str(token);
    std::size_t pos = 0;
    while (pos <= value.size()) {
        std::size_t comma = value.find(',', pos);
        std::string item = value.substr(
            pos, comma == std::string::npos ? std::string::npos : comma - pos);
        // Strip parameters such as "gzip; q=0" from a coding token.
        std::size_t semi = item.find(';');
        if (semi != std::string::npos) item = item.substr(0, semi);
        item = lower_str(trim_ows(item));
        if (item == key) return true;
        if (comma == std::string::npos) break;
        pos = comma + 1;
    }
    return false;
}

bool serialize_http_request(const HttpRequest& request, std::string& out,
                            std::string* error) {
    out.clear();
    if (!is_valid_token(request.method)) {
        if (error) *error = "invalid HTTP method";
        return false;
    }
    if (request.target.empty() || request.target[0] != '/' ||
        has_crlf(request.target) || has_crlf(request.host)) {
        if (error) *error = "invalid HTTP request target or host";
        return false;
    }
    for (unsigned char c : request.target) {
        if (c <= 0x20 || c == 0x7f) {
            if (error) *error = "HTTP request target contains whitespace/control";
            return false;
        }
    }
    bool has_host = false;
    bool has_connection = false;
    std::string headers_out;
    for (const HttpHeader& h : request.headers) {
        if (!is_valid_token(h.name) || has_crlf(h.value)) {
            if (error) *error = "invalid HTTP header";
            return false;
        }
        for (unsigned char c : h.value) {
            if (c == '\r' || c == '\n' || c == 0) {
                if (error) *error = "invalid HTTP header value";
                return false;
            }
        }
        std::string lname = lower_str(h.name);
        if (lname == "host") has_host = true;
        if (lname == "connection") has_connection = true;
        headers_out += h.name + ": " + h.value + "\r\n";
    }
    out.reserve(128 + request.target.size() + headers_out.size() + request.host.size());
    out += request.method + " " + request.target + " HTTP/1.1\r\n";
    if (!has_host) out += "Host: " + request.host + "\r\n";
    out += headers_out;
    if (!has_connection) out += "Connection: close\r\n";
    out += "\r\n";
    return true;
}

ContentType parse_content_type(const std::string& value) {
    ContentType ct;
    std::string s = value;
    // Split parameters on ';' outside quotes.
    std::vector<std::string> parts;
    std::string current;
    bool in_quotes = false;
    bool escaped = false;
    for (char c : s) {
        if (escaped) {
            current.push_back(c);
            escaped = false;
        } else if (in_quotes && c == '\\') {
            escaped = true;
        } else if (c == '"') {
            in_quotes = !in_quotes;
            current.push_back(c);
        } else if (c == ';' && !in_quotes) {
            parts.push_back(current);
            current.clear();
        } else {
            current.push_back(c);
        }
    }
    parts.push_back(current);
    if (parts.empty()) return ct;
    std::string mt = lower_str(trim_ows(parts[0]));
    std::size_t slash = mt.find('/');
    if (slash == std::string::npos || slash == 0 || slash + 1 >= mt.size()) {
        return ct;
    }
    ct.type = trim_ows(mt.substr(0, slash));
    ct.subtype = trim_ows(mt.substr(slash + 1));
    if (!is_valid_token(ct.type) || !is_valid_token(ct.subtype)) {
        ct = ContentType();
        return ct;
    }
    ct.media_type = ct.type + "/" + ct.subtype;
    for (std::size_t i = 1; i < parts.size(); ++i) {
        std::string p = trim_ows(parts[i]);
        if (p.empty()) continue;
        std::size_t eq = p.find('=');
        std::string key;
        std::string val;
        if (eq == std::string::npos) {
            key = lower_str(p);
        } else {
            key = lower_str(trim_ows(p.substr(0, eq)));
            val = trim_ows(p.substr(eq + 1));
            if (val.size() >= 2 && val.front() == '"' && val.back() == '"') {
                std::string unq;
                for (std::size_t j = 1; j + 1 < val.size(); ++j) {
                    if (val[j] == '\\' && j + 2 < val.size()) {
                        ++j;
                    }
                    unq.push_back(val[j]);
                }
                val = unq;
            }
        }
        if (!key.empty()) {
            ct.params[key] = val;
            if (key == "charset") ct.charset = lower_str(trim_ows(val));
        }
    }
    return ct;
}

HttpResponseParser::HttpResponseParser(HttpParserLimits limits)
    : limits_(limits) {}

void HttpResponseParser::set_request_method(const std::string& method) {
    request_method_ = method;
    for (char& c : request_method_) c = static_cast<char>(std::toupper(static_cast<unsigned char>(c)));
}

void HttpResponseParser::set_limits(const HttpParserLimits& limits) {
    limits_ = limits;
}

bool HttpResponseParser::fail(const std::string& message, bool incomplete) {
    error_ = message;
    error_incomplete_ = incomplete;
    state_ = State::Error;
    return false;
}

bool HttpResponseParser::keep_alive() const {
    if (!has_head_) return false;
    std::string conn = lower_str(find_header(head_.headers, "connection"));
    if (head_.http_version == "HTTP/1.0") {
        return header_has_token(conn, "keep-alive");
    }
    return !header_has_token(conn, "close");
}

bool HttpResponseParser::parse_head(const std::string& block) {
    if (block.empty()) return fail("empty HTTP response");
    // Find end of status line.
    std::size_t line_end = block.find('\n');
    std::string status_line =
        line_end == std::string::npos ? block : block.substr(0, line_end);
    if (!status_line.empty() && status_line.back() == '\r') status_line.pop_back();
    if (status_line.compare(0, 5, "HTTP/") != 0) {
        return fail("malformed HTTP status line");
    }
    std::size_t sp1 = status_line.find(' ');
    if (sp1 == std::string::npos) return fail("malformed HTTP status line");
    std::string version = status_line.substr(0, sp1);
    if (version != "HTTP/1.1" && version != "HTTP/1.0") {
        return fail("unsupported HTTP version: " + version);
    }
    std::size_t sp2 = status_line.find(' ', sp1 + 1);
    std::string code_str = status_line.substr(
        sp1 + 1, sp2 == std::string::npos ? std::string::npos : sp2 - sp1 - 1);
    if (code_str.size() != 3) return fail("malformed HTTP status code");
    for (char c : code_str) {
        if (c < '0' || c > '9') return fail("malformed HTTP status code");
    }
    int code = (code_str[0] - '0') * 100 + (code_str[1] - '0') * 10 +
               (code_str[2] - '0');
    if (code < 100 || code > 599) return fail("HTTP status code out of range");
    HttpResponseHead head;
    head.http_version = version;
    head.status_code = code;
    if (sp2 != std::string::npos) {
        head.reason = trim_ows(status_line.substr(sp2 + 1));
    }
    // Parse header lines.
    std::size_t pos = (line_end == std::string::npos) ? block.size() : line_end + 1;
    while (pos < block.size()) {
        std::size_t nl = block.find('\n', pos);
        std::string line =
            nl == std::string::npos ? block.substr(pos) : block.substr(pos, nl - pos);
        pos = (nl == std::string::npos) ? block.size() : nl + 1;
        if (!line.empty() && line.back() == '\r') line.pop_back();
        if (line.empty()) continue;
        if (line[0] == ' ' || line[0] == '\t') {
            if (head.headers.empty()) {
                return fail("HTTP header continuation without a header");
            }
            head.headers.back().value += " " + trim_ows(line);
            continue;
        }
        if (head.headers.size() >= limits_.max_header_count) {
            return fail("too many HTTP headers");
        }
        std::size_t colon = line.find(':');
        if (colon == std::string::npos || colon == 0) {
            return fail("malformed HTTP header line");
        }
        std::string name = trim_ows(line.substr(0, colon));
        if (!is_valid_token(name)) return fail("invalid HTTP header name");
        std::string value = trim_ows(line.substr(colon + 1));
        for (unsigned char c : value) {
            if (c == 0 || c == '\r' || c == '\n') {
                return fail("invalid control character in HTTP header value");
            }
        }
        head.headers.push_back(HttpHeader{name, value});
    }
    head_ = head;
    has_head_ = true;

    // Informational responses (except 101) are interim: reset and continue.
    if (code >= 100 && code < 200 && code != 101) {
        head_ = HttpResponseHead();
        has_head_ = false;
        state_ = State::Headers;
        return true;
    }

    bool no_body = request_method_ == "HEAD" || code == 204 || code == 304 ||
                   (code >= 100 && code < 200);
    if (no_body) {
        state_ = State::Complete;
        return true;
    }

    std::string te = find_header(head_.headers, "transfer-encoding");
    if (!te.empty()) {
        if (header_has_token(te, "chunked")) {
            state_ = State::BodyChunked;
            chunk_state_ = ChunkState::SizeLine;
            return true;
        }
        // Unknown transfer codings cannot be framed reliably; treat as
        // close-delimited only if no Content-Length is present.
        if (find_header(head_.headers, "content-length").empty()) {
            state_ = State::BodyUntilClose;
            return true;
        }
    }

    std::vector<std::string> cl_values = find_headers(head_.headers, "content-length");
    if (!cl_values.empty()) {
        bool have_length = false;
        std::size_t length = 0;
        for (const std::string& raw : cl_values) {
            std::size_t start = 0;
            while (start <= raw.size()) {
                std::size_t comma = raw.find(',', start);
                std::string item = trim_ows(raw.substr(
                    start, comma == std::string::npos ? std::string::npos
                                                      : comma - start));
                if (item.empty()) {
                    if (comma != std::string::npos) {
                        start = comma + 1;
                        continue;
                    }
                    return fail("empty Content-Length value");
                }
                std::size_t value = 0;
                for (char c : item) {
                    if (c < '0' || c > '9') {
                        return fail("invalid Content-Length value");
                    }
                    unsigned digit = static_cast<unsigned>(c - '0');
                    if (value > (std::numeric_limits<std::size_t>::max() - digit) / 10) {
                        return fail("Content-Length overflow");
                    }
                    value = value * 10 + digit;
                }
                if (have_length && value != length) {
                    return fail("conflicting Content-Length values");
                }
                have_length = true;
                length = value;
                if (comma == std::string::npos) break;
                start = comma + 1;
            }
        }
        if (length == 0) {
            state_ = State::Complete;
            return true;
        }
        content_remaining_ = length;
        state_ = State::BodyLength;
        return true;
    }

    state_ = State::BodyUntilClose;
    return true;
}

bool HttpResponseParser::append_body(const char* data, std::size_t size) {
    if (size == 0) return true;
    std::size_t room = limits_.max_body_bytes > body_.size()
                           ? limits_.max_body_bytes - body_.size()
                           : 0;
    if (size > room) {
        body_.append(data, room);
        body_truncated_ = true;
        state_ = State::Complete;
        return false;  // tells callers "stop parsing, not an error"
    }
    body_.append(data, size);
    return true;
}

bool HttpResponseParser::process_body(const char* data, std::size_t size) {
    if (state_ == State::BodyLength) {
        std::size_t take = std::min(size, content_remaining_);
        bool room_ok = append_body(data, take);
        if (!room_ok) return true;  // truncated to limit, complete
        content_remaining_ -= take;
        if (content_remaining_ == 0) state_ = State::Complete;
        return true;
    }
    if (state_ == State::BodyUntilClose) {
        append_body(data, size);
        return true;  // truncation switches to Complete
    }
    if (state_ == State::BodyChunked) {
        return process_chunked(data, size);
    }
    return true;
}

bool HttpResponseParser::process_chunked(const char* data, std::size_t size) {
    std::size_t i = 0;
    while (i < size && state_ == State::BodyChunked) {
        if (chunk_state_ == ChunkState::SizeLine) {
            char c = data[i++];
            if (c == '\n') {
                std::string line = line_buf_;
                line_buf_.clear();
                if (!line.empty() && line.back() == '\r') line.pop_back();
                std::string hex = trim_ows(line);
                // Strip chunk extensions.
                std::size_t semi = hex.find(';');
                if (semi != std::string::npos) hex = trim_ows(hex.substr(0, semi));
                if (hex.empty()) {
                    return fail("missing chunk size");
                }
                std::size_t chunk_size = 0;
                for (char h : hex) {
                    int v = -1;
                    if (h >= '0' && h <= '9') v = h - '0';
                    else if (h >= 'a' && h <= 'f') v = h - 'a' + 10;
                    else if (h >= 'A' && h <= 'F') v = h - 'A' + 10;
                    if (v < 0) return fail("invalid chunk size");
                    if (chunk_size >
                        (std::numeric_limits<std::size_t>::max() - static_cast<std::size_t>(v)) / 16) {
                        return fail("chunk size overflow");
                    }
                    chunk_size = chunk_size * 16 + static_cast<std::size_t>(v);
                }
                if (chunk_size == 0) {
                    chunk_state_ = ChunkState::Trailer;
                    trailer_buf_.clear();
                } else {
                    chunk_remaining_ = chunk_size;
                    chunk_state_ = ChunkState::Data;
                }
            } else {
                if (line_buf_.size() >= limits_.max_chunk_line_bytes) {
                    return fail("chunk size line too long");
                }
                line_buf_.push_back(c);
            }
        } else if (chunk_state_ == ChunkState::Data) {
            std::size_t avail = size - i;
            std::size_t take = std::min(avail, chunk_remaining_);
            if (!append_body(data + i, take)) {
                // Reached body limit: truncated and state now Complete.
                return true;
            }
            i += take;
            chunk_remaining_ -= take;
            if (chunk_remaining_ == 0) {
                chunk_state_ = ChunkState::DataCrlf;
                crlf_pos_ = 0;
            }
        } else if (chunk_state_ == ChunkState::DataCrlf) {
            char c = data[i++];
            if (crlf_pos_ == 0) {
                if (c == '\n') {
                    chunk_state_ = ChunkState::SizeLine;
                    line_buf_.clear();
                } else if (c == '\r') {
                    crlf_pos_ = 1;
                } else {
                    return fail("missing CRLF after chunk data");
                }
            } else {
                if (c != '\n') return fail("invalid CRLF after chunk data");
                crlf_pos_ = 0;
                chunk_state_ = ChunkState::SizeLine;
                line_buf_.clear();
            }
        } else if (chunk_state_ == ChunkState::Trailer) {
            char c = data[i++];
            trailer_buf_.push_back(c);
            if (trailer_buf_.size() > limits_.max_header_bytes) {
                return fail("chunk trailers too large");
            }
            if (trailer_buf_.compare(0, 2, "\r\n") == 0) {
                state_ = State::Complete;
                break;
            }
            if (trailer_buf_.size() >= 4 &&
                trailer_buf_.compare(trailer_buf_.size() - 4, 4, "\r\n\r\n") == 0) {
                state_ = State::Complete;
                break;
            }
            if (trailer_buf_ == "\n") {
                state_ = State::Complete;
                break;
            }
        }
    }
    return true;
}

bool HttpResponseParser::feed(const char* data, std::size_t size) {
    if (state_ == State::Error) return false;
    if (state_ == State::Complete) return true;
    wire_bytes_ += size;

    if (state_ == State::Headers) {
        // Accumulate header bytes and look for the block terminator.
        std::size_t offset = 0;
        while (offset < size && state_ == State::Headers) {
            header_buf_.append(data + offset, size - offset);
            if (header_buf_.size() > limits_.max_header_bytes) {
                return fail("HTTP response headers exceed size limit");
            }
            offset = size;
            std::size_t pos_crlf = header_buf_.find("\r\n\r\n");
            std::size_t pos_lf = header_buf_.find("\n\n");
            std::size_t pos = std::string::npos;
            std::size_t delim_len = 0;
            if (pos_crlf != std::string::npos) {
                pos = pos_crlf;
                delim_len = 4;
            }
            if (pos_lf != std::string::npos &&
                (pos == std::string::npos || pos_lf < pos)) {
                pos = pos_lf;
                delim_len = 2;
            }
            if (pos == std::string::npos) break;
            std::string block = header_buf_.substr(0, pos);
            std::string leftover = header_buf_.substr(pos + delim_len);
            header_buf_.clear();
            if (!parse_head(block)) return false;
            if (state_ == State::Headers) {
                // Interim 1xx: parse the leftover as a new head.
                if (!leftover.empty()) {
                    if (!feed(leftover.data(), leftover.size())) return false;
                }
                return true;
            }
            if (state_ == State::Complete) return true;
            if (!leftover.empty()) {
                if (!process_body(leftover.data(), leftover.size())) return false;
            }
            return true;
        }
        return true;
    }
    if (size > 0) {
        if (!process_body(data, size)) return false;
    }
    return true;
}

bool HttpResponseParser::finish() {
    if (state_ == State::Error) return false;
    if (state_ == State::Complete) return true;
    if (state_ == State::Headers) {
        return fail("connection closed before HTTP response headers completed", true);
    }
    if (state_ == State::BodyUntilClose) {
        state_ = State::Complete;
        return true;
    }
    if (state_ == State::BodyLength) {
        if (content_remaining_ == 0) {
            state_ = State::Complete;
            return true;
        }
        return fail("connection closed before Content-Length bytes were received", true);
    }
    if (state_ == State::BodyChunked) {
        return fail("connection closed inside chunked response body", true);
    }
    return true;
}

}  // namespace qwan::scrape::fetch
