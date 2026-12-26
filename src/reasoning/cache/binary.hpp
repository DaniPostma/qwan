#pragma once

// Bounds-checked little-endian binary writer/reader used by the reasoning
// trace cache and qbin v3 trace/reasoning-cache section hooks.

#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <limits>
#include <string>
#include <string_view>

namespace qwan {
namespace reasoning {
namespace cache {

class ByteWriter {
 public:
    void reserve(std::size_t n) { buffer_.reserve(n); }

    void u8(std::uint8_t v) { buffer_.push_back(static_cast<char>(v)); }

    void u16(std::uint16_t v) {
        buffer_.push_back(static_cast<char>(v & 0xFFU));
        buffer_.push_back(static_cast<char>((v >> 8) & 0xFFU));
    }

    void u32(std::uint32_t v) {
        for (int i = 0; i < 4; ++i) {
            buffer_.push_back(static_cast<char>((v >> (8 * i)) & 0xFFU));
        }
    }

    void u64(std::uint64_t v) {
        for (int i = 0; i < 8; ++i) {
            buffer_.push_back(static_cast<char>((v >> (8 * i)) & 0xFFU));
        }
    }

    void i64(std::int64_t v) { u64(static_cast<std::uint64_t>(v)); }

    void f32(float v) {
        std::uint32_t bits = 0;
        std::memcpy(&bits, &v, sizeof(bits));
        u32(bits);
    }

    void f64(double v) {
        std::uint64_t bits = 0;
        std::memcpy(&bits, &v, sizeof(bits));
        u64(bits);
    }

    void boolean(bool v) { u8(v ? 1U : 0U); }

    void bytes(std::string_view data) {
        buffer_.append(data.data(), data.size());
    }

    void str(std::string_view data) {
        u32(static_cast<std::uint32_t>(data.size()));
        bytes(data);
    }

    void pad_to(std::size_t alignment, std::uint8_t fill = 0) {
        if (alignment == 0) return;
        const std::size_t rem = buffer_.size() % alignment;
        if (rem == 0) return;
        buffer_.append(alignment - rem, static_cast<char>(fill));
    }

    std::size_t size() const noexcept { return buffer_.size(); }
    const std::string& data() const noexcept { return buffer_; }
    std::string take() { return std::move(buffer_); }
    void clear() { buffer_.clear(); }

 private:
    std::string buffer_;
};

class ByteReader {
 public:
    explicit ByteReader(std::string_view data) : data_(data) {}

    bool ok() const noexcept { return ok_; }
    const std::string& error() const noexcept { return error_; }
    std::size_t pos() const noexcept { return pos_; }
    std::size_t remaining() const noexcept { return data_.size() - pos_; }
    bool eof() const noexcept { return pos_ == data_.size(); }

    bool need(std::size_t n) {
        if (!ok_) return false;
        if (n > data_.size() || pos_ > data_.size() - n) {
            fail("binary read out of bounds");
            return false;
        }
        return true;
    }

    std::uint8_t u8() {
        if (!need(1)) return 0;
        return static_cast<std::uint8_t>(data_[pos_++]);
    }

    std::uint16_t u16() {
        if (!need(2)) return 0;
        std::uint16_t v = static_cast<std::uint8_t>(data_[pos_]);
        v |= static_cast<std::uint16_t>(
            static_cast<std::uint8_t>(data_[pos_ + 1])) << 8;
        pos_ += 2;
        return v;
    }

    std::uint32_t u32() {
        if (!need(4)) return 0;
        std::uint32_t v = 0;
        for (int i = 0; i < 4; ++i) {
            v |= static_cast<std::uint32_t>(
                     static_cast<std::uint8_t>(data_[pos_ + static_cast<std::size_t>(i)]))
                 << (8 * i);
        }
        pos_ += 4;
        return v;
    }

    std::uint64_t u64() {
        if (!need(8)) return 0;
        std::uint64_t v = 0;
        for (int i = 0; i < 8; ++i) {
            v |= static_cast<std::uint64_t>(
                     static_cast<std::uint8_t>(data_[pos_ + static_cast<std::size_t>(i)]))
                 << (8 * i);
        }
        pos_ += 8;
        return v;
    }

    std::int64_t i64() { return static_cast<std::int64_t>(u64()); }

    float f32() {
        const std::uint32_t bits = u32();
        float v = 0.0F;
        std::memcpy(&v, &bits, sizeof(v));
        return v;
    }

    double f64() {
        const std::uint64_t bits = u64();
        double v = 0.0;
        std::memcpy(&v, &bits, sizeof(v));
        return v;
    }

    bool boolean() { return u8() != 0; }

    std::string bytes(std::size_t n) {
        if (!need(n)) return std::string();
        std::string out(data_.substr(pos_, n));
        pos_ += n;
        return out;
    }

    bool skip(std::size_t n) {
        if (!need(n)) return false;
        pos_ += n;
        return true;
    }

    // Reads a u32-length-prefixed string, bounded by max_len to avoid
    // excessive allocation on corrupt input.
    std::string str(std::size_t max_len = 64ULL * 1024ULL * 1024ULL) {
        if (!ok_) return std::string();
        const std::size_t mark = pos_;
        const std::uint32_t len = u32();
        if (!ok_) return std::string();
        if (len > max_len) {
            pos_ = mark;
            fail("string length exceeds limit");
            return std::string();
        }
        return bytes(len);
    }

    void fail(const std::string& message) {
        if (ok_) {
            ok_ = false;
            error_ = message;
        }
    }

 private:
    std::string_view data_;
    std::size_t pos_ = 0;
    bool ok_ = true;
    std::string error_;
};

}  // namespace cache
}  // namespace reasoning
}  // namespace qwan
