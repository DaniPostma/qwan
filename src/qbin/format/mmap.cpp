#include "qbin/mmap.hpp"

#include <cerrno>
#include <cstring>
#include <limits>
#include <utility>

#if defined(__unix__) || defined(__APPLE__) || defined(__linux__)
#define QWAN_QBIN_HAVE_MMAP 1
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>
#else
#define QWAN_QBIN_HAVE_MMAP 0
#include <fstream>
#endif

namespace qbin {
namespace {

std::string errno_message(const char* what) {
    return std::string(what) + ": " + std::strerror(errno);
}

}  // namespace

MmapFile::~MmapFile() { close(); }

MmapFile::MmapFile(MmapFile&& other) noexcept
    : fd_(other.fd_),
      map_(other.map_),
      mapped_(other.mapped_),
      open_(other.open_),
      data_(other.data_),
      size_(other.size_),
      buffer_(std::move(other.buffer_)) {
    if (!mapped_ && !buffer_.empty()) {
        data_ = buffer_.data();
    }
    other.fd_ = -1;
    other.map_ = nullptr;
    other.mapped_ = false;
    other.open_ = false;
    other.data_ = nullptr;
    other.size_ = 0;
}

MmapFile& MmapFile::operator=(MmapFile&& other) noexcept {
    if (this != &other) {
        close();
        fd_ = other.fd_;
        map_ = other.map_;
        mapped_ = other.mapped_;
        open_ = other.open_;
        data_ = other.data_;
        size_ = other.size_;
        buffer_ = std::move(other.buffer_);
        if (!mapped_ && !buffer_.empty()) {
            data_ = buffer_.data();
        }
        other.fd_ = -1;
        other.map_ = nullptr;
        other.mapped_ = false;
        other.open_ = false;
        other.data_ = nullptr;
        other.size_ = 0;
    }
    return *this;
}

void MmapFile::close() noexcept {
#if QWAN_QBIN_HAVE_MMAP
    if (mapped_ && map_ != nullptr) {
        ::munmap(map_, size_);
    }
    if (fd_ >= 0) {
        ::close(fd_);
    }
#else
    (void)fd_;
#endif
    map_ = nullptr;
    mapped_ = false;
    fd_ = -1;
    open_ = false;
    data_ = nullptr;
    size_ = 0;
    std::vector<std::uint8_t>().swap(buffer_);
}

ByteView MmapFile::slice(std::size_t offset, std::size_t length,
                         bool* ok) const noexcept {
    ByteView out;
    const bool good = view().slice(offset, length, out);
    if (ok != nullptr) *ok = good;
    return good ? out : ByteView();
}

Status MmapFile::open(const std::string& path) {
    if (open_) close();
    if (path.empty()) {
        return Status::error(ErrorCode::kInvalidArgument, "empty file path");
    }

#if QWAN_QBIN_HAVE_MMAP
    int fd = ::open(path.c_str(), O_RDONLY | O_CLOEXEC);
    if (fd < 0) {
        return Status::error(ErrorCode::kIoError, errno_message("open"));
    }
    struct stat st;
    if (::fstat(fd, &st) != 0) {
        const std::string msg = errno_message("fstat");
        ::close(fd);
        return Status::error(ErrorCode::kIoError, msg);
    }
    if (st.st_size < 0) {
        ::close(fd);
        return Status::error(ErrorCode::kInvalidArgument,
                             "negative file size");
    }
    const std::uint64_t file_size = static_cast<std::uint64_t>(st.st_size);
    if (file_size > static_cast<std::uint64_t>(
                        std::numeric_limits<std::size_t>::max())) {
        ::close(fd);
        return Status::error(ErrorCode::kOverflow,
                             "file size exceeds addressable memory");
    }
    if (file_size == 0) {
        // Empty file: valid, no mapping. Keep the descriptor open so is_open()
        // reflects a successfully opened file.
        fd_ = fd;
        open_ = true;
        size_ = 0;
        data_ = nullptr;
        return Status::success();
    }
    void* p = ::mmap(nullptr, static_cast<std::size_t>(file_size), PROT_READ,
                     MAP_PRIVATE, fd, 0);
    if (p == MAP_FAILED) {
        const std::string msg = errno_message("mmap");
        ::close(fd);
        return Status::error(ErrorCode::kIoError, msg);
    }
    fd_ = fd;
    map_ = p;
    mapped_ = true;
    open_ = true;
    data_ = static_cast<const std::uint8_t*>(p);
    size_ = static_cast<std::size_t>(file_size);
    return Status::success();
#else
    std::ifstream in(path, std::ios::binary | std::ios::ate);
    if (!in) {
        return Status::error(ErrorCode::kIoError,
                             "unable to open file: " + path);
    }
    const std::streamoff end = in.tellg();
    if (end < 0) {
        return Status::error(ErrorCode::kIoError,
                             "unable to determine file size: " + path);
    }
    const std::uint64_t file_size = static_cast<std::uint64_t>(end);
    if (file_size >
        static_cast<std::uint64_t>(std::numeric_limits<std::size_t>::max())) {
        return Status::error(ErrorCode::kOverflow,
                             "file size exceeds addressable memory");
    }
    buffer_.resize(static_cast<std::size_t>(file_size));
    if (file_size != 0) {
        in.seekg(0, std::ios::beg);
        if (!in.read(reinterpret_cast<char*>(buffer_.data()),
                     static_cast<std::streamsize>(file_size))) {
            buffer_.clear();
            return Status::error(ErrorCode::kIoError,
                                 "failed to read file: " + path);
        }
    }
    fd_ = -1;
    map_ = nullptr;
    mapped_ = false;
    open_ = true;
    size_ = buffer_.size();
    data_ = buffer_.empty() ? nullptr : buffer_.data();
    return Status::success();
#endif
}

}  // namespace qbin
