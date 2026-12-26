#pragma once

// Byte-stream transport abstractions for the HTTP fetcher.
//
// The plain TCP transport is a real POSIX sockets implementation. TLS is a
// pluggable interface: this repository intentionally ships no bundled TLS
// implementation and performs no fake handshakes. Supply a TlsBackend (for
// example an OpenSSL/mbedTLS adapter) to enable https URLs; without one,
// https requests fail cleanly with TlsUnavailable.

#include <cstddef>
#include <cstdint>
#include <memory>
#include <string>

namespace qwan::scrape::fetch {

struct TransportTimeouts {
    int connect_ms = 10000;
    int io_ms = 15000;
};

struct TransportError {
    enum class Code {
        None = 0,
        Dns,
        Connect,
        Timeout,
        Closed,
        Io,
        Tls,
        Unsupported,
        Cancelled,
    };
    Code code = Code::None;
    std::string message;
    bool retryable = false;

    bool ok() const { return code == Code::None; }
    void clear() {
        code = Code::None;
        message.clear();
        retryable = false;
    }
};

// A connected byte stream (plain or TLS). read_some returns true with n == 0
// at clean EOF. Individual calls honour timeout_ms (<= 0 means no timeout).
class Transport {
 public:
    virtual ~Transport() = default;
    virtual bool read_some(char* buffer, std::size_t capacity, std::size_t& n,
                           int timeout_ms, TransportError& error) = 0;
    virtual bool write_all(const char* data, std::size_t size,
                           int timeout_ms, TransportError& error) = 0;
    virtual void close() = 0;
    virtual std::string description() const { return "transport"; }
};

// Pluggable TLS dialer. Implementations must establish a real TLS session and
// return a Transport that exposes the decrypted byte stream. The Fetcher takes
// a non-owning pointer; the caller keeps the backend alive for the fetch.
class TlsBackend {
 public:
    virtual ~TlsBackend() = default;
    virtual std::unique_ptr<Transport> connect(
        const std::string& host, uint16_t port, const std::string& server_name,
        const TransportTimeouts& timeouts, TransportError& error) = 0;
};

// Opens a real plain-TCP connection using POSIX sockets. Returns nullptr and
// fills error on failure. The returned socket is non-blocking and all waits go
// through poll() with the supplied timeouts.
std::unique_ptr<Transport> connect_tcp(const std::string& host, uint16_t port,
                                       const TransportTimeouts& timeouts,
                                       TransportError& error);

}  // namespace qwan::scrape::fetch
