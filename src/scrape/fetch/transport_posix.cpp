#include "transport.hpp"

#include <algorithm>
#include <cerrno>
#include <cstring>
#include <memory>
#include <string>

#ifndef _WIN32

#include <fcntl.h>
#include <netdb.h>
#include <poll.h>
#include <sys/socket.h>
#include <sys/types.h>
#include <unistd.h>

namespace qwan::scrape::fetch {
namespace {

void set_error(TransportError& err, TransportError::Code code,
               const std::string& message, bool retryable) {
    err.code = code;
    err.message = message;
    err.retryable = retryable;
}

int remaining_or_default(int timeout_ms) {
    return timeout_ms < 0 ? -1 : timeout_ms;
}

bool poll_fd(int fd, short events, int timeout_ms, TransportError& err) {
    for (;;) {
        struct pollfd pfd;
        pfd.fd = fd;
        pfd.events = events;
        pfd.revents = 0;
        int rc = ::poll(&pfd, 1, timeout_ms);
        if (rc > 0) {
            if (pfd.revents & (POLLERR | POLLNVAL)) {
                set_error(err, TransportError::Code::Io, "socket poll error", true);
                return false;
            }
            if ((pfd.revents & POLLHUP) && !(pfd.revents & events)) {
                // Peer closed; report readable/writable so recv/send can
                // surface EOF or EPIPE deterministically.
                return true;
            }
            if (pfd.revents & events) return true;
            continue;
        }
        if (rc == 0) {
            set_error(err, TransportError::Code::Timeout,
                      "socket operation timed out", true);
            return false;
        }
        if (errno == EINTR) continue;
        set_error(err, TransportError::Code::Io,
                  std::string("poll failed: ") + std::strerror(errno), true);
        return false;
    }
}

class PosixTcpTransport final : public Transport {
 public:
    explicit PosixTcpTransport(int fd, std::string peer)
        : fd_(fd), peer_(std::move(peer)) {}

    ~PosixTcpTransport() override { close(); }

    bool read_some(char* buffer, std::size_t capacity, std::size_t& n,
                   int timeout_ms, TransportError& error) override {
        n = 0;
        if (fd_ < 0) {
            set_error(error, TransportError::Code::Closed, "socket is closed", false);
            return false;
        }
        if (capacity == 0) return true;
        for (;;) {
            ssize_t rc = ::recv(fd_, buffer, capacity, 0);
            if (rc > 0) {
                n = static_cast<std::size_t>(rc);
                return true;
            }
            if (rc == 0) {
                n = 0;
                return true;
            }
            if (errno == EINTR) continue;
            if (errno == EAGAIN || errno == EWOULDBLOCK) {
                if (!poll_fd(fd_, POLLIN, remaining_or_default(timeout_ms), error)) {
                    return false;
                }
                continue;
            }
            set_error(error, TransportError::Code::Io,
                      std::string("recv failed: ") + std::strerror(errno), true);
            return false;
        }
    }

    bool write_all(const char* data, std::size_t size, int timeout_ms,
                   TransportError& error) override {
        if (fd_ < 0) {
            set_error(error, TransportError::Code::Closed, "socket is closed", false);
            return false;
        }
        std::size_t sent = 0;
        while (sent < size) {
            ssize_t rc;
#ifdef MSG_NOSIGNAL
            rc = ::send(fd_, data + sent, size - sent, MSG_NOSIGNAL);
#else
            rc = ::send(fd_, data + sent, size - sent, 0);
#endif
            if (rc > 0) {
                sent += static_cast<std::size_t>(rc);
                continue;
            }
            if (rc < 0 && errno == EINTR) continue;
            if (rc < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) {
                if (!poll_fd(fd_, POLLOUT, remaining_or_default(timeout_ms), error)) {
                    return false;
                }
                continue;
            }
            set_error(error, TransportError::Code::Io,
                      std::string("send failed: ") + std::strerror(errno), true);
            return false;
        }
        return true;
    }

    void close() override {
        if (fd_ >= 0) {
            ::close(fd_);
            fd_ = -1;
        }
    }

    std::string description() const override { return "tcp:" + peer_; }

 private:
    int fd_ = -1;
    std::string peer_;
};

}  // namespace

std::unique_ptr<Transport> connect_tcp(const std::string& host, uint16_t port,
                                       const TransportTimeouts& timeouts,
                                       TransportError& error) {
    error.clear();
    if (host.empty()) {
        set_error(error, TransportError::Code::Connect, "empty host", false);
        return nullptr;
    }
    struct addrinfo hints;
    std::memset(&hints, 0, sizeof(hints));
    hints.ai_family = AF_UNSPEC;
    hints.ai_socktype = SOCK_STREAM;
    hints.ai_protocol = IPPROTO_TCP;
    std::string service = std::to_string(static_cast<unsigned>(port));
    struct addrinfo* results = nullptr;
    int gai = ::getaddrinfo(host.c_str(), service.c_str(), &hints, &results);
    if (gai != 0 || results == nullptr) {
        set_error(error, TransportError::Code::Dns,
                  std::string("DNS resolution failed for ") + host + ": " +
                      ::gai_strerror(gai),
                  true);
        if (results) ::freeaddrinfo(results);
        return nullptr;
    }
    std::string last_error = "connection failed";
    bool timed_out = false;
    for (struct addrinfo* ai = results; ai != nullptr; ai = ai->ai_next) {
        int fd = ::socket(ai->ai_family, ai->ai_socktype, ai->ai_protocol);
        if (fd < 0) {
            last_error = std::string("socket failed: ") + std::strerror(errno);
            continue;
        }
        int flags = ::fcntl(fd, F_GETFL, 0);
        if (flags < 0 || ::fcntl(fd, F_SETFL, flags | O_NONBLOCK) < 0) {
            last_error = std::string("fcntl failed: ") + std::strerror(errno);
            ::close(fd);
            continue;
        }
        int rc = ::connect(fd, ai->ai_addr, ai->ai_addrlen);
        if (rc == 0) {
            error.clear();
            return std::make_unique<PosixTcpTransport>(fd, host);
        }
        if (errno == EINPROGRESS) {
            TransportError poll_err;
            if (!poll_fd(fd, POLLOUT, timeouts.connect_ms, poll_err)) {
                if (poll_err.code == TransportError::Code::Timeout) {
                    timed_out = true;
                    last_error = "connect timed out";
                } else {
                    last_error = poll_err.message;
                }
                ::close(fd);
                continue;
            }
            int so_error = 0;
            socklen_t len = sizeof(so_error);
            if (::getsockopt(fd, SOL_SOCKET, SO_ERROR, &so_error, &len) == 0 &&
                so_error == 0) {
                error.clear();
                return std::make_unique<PosixTcpTransport>(fd, host);
            }
            last_error = std::string("connect failed: ") +
                         std::strerror(so_error == 0 ? errno : so_error);
            ::close(fd);
            continue;
        }
        last_error = std::string("connect failed: ") + std::strerror(errno);
        ::close(fd);
    }
    ::freeaddrinfo(results);
    set_error(error,
              timed_out ? TransportError::Code::Timeout
                        : TransportError::Code::Connect,
              last_error, true);
    return nullptr;
}

}  // namespace qwan::scrape::fetch

#else  // _WIN32

namespace qwan::scrape::fetch {

std::unique_ptr<Transport> connect_tcp(const std::string&, uint16_t,
                                       const TransportTimeouts&,
                                       TransportError& error) {
    error.code = TransportError::Code::Unsupported;
    error.message = "POSIX socket transport is not available on this platform";
    error.retryable = false;
    return nullptr;
}

}  // namespace qwan::scrape::fetch

#endif
