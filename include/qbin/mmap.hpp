#pragma once

// Read-only memory-mapped file wrapper with RAII, move-only semantics and a
// portable read-into-memory fallback when POSIX mmap is unavailable.
// Zero-copy ByteView access into the mapping; empty files are valid.

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

#include "qbin/format.hpp"

namespace qbin {

class MmapFile {
   public:
    MmapFile() noexcept = default;
    ~MmapFile();

    MmapFile(const MmapFile&) = delete;
    MmapFile& operator=(const MmapFile&) = delete;

    MmapFile(MmapFile&& other) noexcept;
    MmapFile& operator=(MmapFile&& other) noexcept;

    // Opens an existing file read-only and maps it. On failure returns an
    // error Status and leaves this object closed.
    Status open(const std::string& path);

    // Unmaps/closes and releases any fallback buffer. Safe to call repeatedly.
    void close() noexcept;

    bool is_open() const noexcept { return open_; }
    bool empty() const noexcept { return size_ == 0; }
    std::size_t size() const noexcept { return size_; }
    const std::uint8_t* data() const noexcept { return data_; }

    // Full mapping as a ByteView (may be empty with data()==nullptr).
    ByteView view() const noexcept { return ByteView(data_, size_); }

    // Bounds-checked slice. Returns an empty view on failure and, if non-null,
    // sets *ok to false.
    ByteView slice(std::size_t offset, std::size_t length,
                   bool* ok = nullptr) const noexcept;

    // True when backed by an actual mmap (false for empty files and fallback).
    bool is_mapped() const noexcept { return mapped_; }

   private:
    int fd_ = -1;
    void* map_ = nullptr;
    bool mapped_ = false;
    bool open_ = false;
    const std::uint8_t* data_ = nullptr;
    std::size_t size_ = 0;
    std::vector<std::uint8_t> buffer_;  // portable fallback storage
};

}  // namespace qbin
