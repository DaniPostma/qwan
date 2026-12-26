#pragma once

#include "../checksum.hpp"

#include <cstdint>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <string>
#include <utility>
#include <vector>

namespace qwan::train::online {

// Minimal deterministic little-endian binary codec shared by replay buffers,
// EWC state, LoRA adapters, snapshots and session persistence. All methods are
// header-only so every component can serialize itself without extra link
// dependencies beyond the training library.
class ByteWriter {
public:
    std::vector<uint8_t> data;

    void reserve(std::size_t n) { data.reserve(n); }

    void u8(uint8_t v) { data.push_back(v); }

    void u32(uint32_t v) {
        for (int i = 0; i < 4; ++i) {
            data.push_back(static_cast<uint8_t>((v >> (8 * i)) & 0xFFu));
        }
    }

    void u64(uint64_t v) {
        for (int i = 0; i < 8; ++i) {
            data.push_back(static_cast<uint8_t>((v >> (8 * i)) & 0xFFu));
        }
    }

    void i32(int32_t v) { u32(static_cast<uint32_t>(v)); }

    void f32(float v) {
        uint32_t bits = 0;
        static_assert(sizeof(bits) == sizeof(v), "float must be 32-bit");
        std::memcpy(&bits, &v, sizeof(bits));
        u32(bits);
    }

    void f64(double v) {
        uint64_t bits = 0;
        static_assert(sizeof(bits) == sizeof(v), "double must be 64-bit");
        std::memcpy(&bits, &v, sizeof(bits));
        u64(bits);
    }

    void bytes(const uint8_t* p, std::size_t n) {
        if (n == 0 || p == nullptr) {
            return;
        }
        data.insert(data.end(), p, p + n);
    }

    void str(const std::string& s) {
        u64(static_cast<uint64_t>(s.size()));
        if (!s.empty()) {
            data.insert(data.end(), reinterpret_cast<const uint8_t*>(s.data()),
                        reinterpret_cast<const uint8_t*>(s.data()) + s.size());
        }
    }

    void vec_f32(const std::vector<float>& v) {
        u64(static_cast<uint64_t>(v.size()));
        for (float x : v) {
            f32(x);
        }
    }

    void vec_f64(const std::vector<double>& v) {
        u64(static_cast<uint64_t>(v.size()));
        for (double x : v) {
            f64(x);
        }
    }

    void vec_i32(const std::vector<int32_t>& v) {
        u64(static_cast<uint64_t>(v.size()));
        for (int32_t x : v) {
            i32(x);
        }
    }

    void vec_u32(const std::vector<uint32_t>& v) {
        u64(static_cast<uint64_t>(v.size()));
        for (uint32_t x : v) {
            u32(x);
        }
    }
};

class ByteReader {
public:
    ByteReader(const uint8_t* data, std::size_t size) : data_(data), size_(size) {}
    explicit ByteReader(const std::vector<uint8_t>& buffer)
        : data_(buffer.data()), size_(buffer.size()) {}

    bool ok() const { return ok_; }
    std::size_t pos() const { return pos_; }
    std::size_t remaining() const { return pos_ <= size_ ? size_ - pos_ : 0; }
    bool empty_left() const { return pos_ == size_; }

    uint8_t u8() {
        if (!require(1)) {
            return 0;
        }
        return data_[pos_++];
    }

    uint32_t u32() {
        if (!require(4)) {
            return 0;
        }
        uint32_t v = 0;
        for (int i = 0; i < 4; ++i) {
            v |= static_cast<uint32_t>(data_[pos_ + static_cast<std::size_t>(i)]) << (8 * i);
        }
        pos_ += 4;
        return v;
    }

    uint64_t u64() {
        if (!require(8)) {
            return 0;
        }
        uint64_t v = 0;
        for (int i = 0; i < 8; ++i) {
            v |= static_cast<uint64_t>(data_[pos_ + static_cast<std::size_t>(i)]) << (8 * i);
        }
        pos_ += 8;
        return v;
    }

    int32_t i32() { return static_cast<int32_t>(u32()); }

    float f32() {
        uint32_t bits = u32();
        float v = 0.0f;
        std::memcpy(&v, &bits, sizeof(v));
        return v;
    }

    double f64() {
        uint64_t bits = u64();
        double v = 0.0;
        std::memcpy(&v, &bits, sizeof(v));
        return v;
    }

    bool bytes(uint8_t* out, std::size_t n) {
        if (!require(n)) {
            return false;
        }
        if (n != 0) {
            std::memcpy(out, data_ + pos_, n);
        }
        pos_ += n;
        return true;
    }

    bool str(std::string& out) {
        uint64_t n = u64();
        if (!ok_ || n > remaining()) {
            fail();
            return false;
        }
        out.assign(reinterpret_cast<const char*>(data_ + pos_), static_cast<std::size_t>(n));
        pos_ += static_cast<std::size_t>(n);
        return true;
    }

    bool vec_f32(std::vector<float>& out) {
        uint64_t n = u64();
        if (!ok_ || n > remaining() / 4) {
            fail();
            return false;
        }
        out.resize(static_cast<std::size_t>(n));
        for (uint64_t i = 0; i < n; ++i) {
            out[static_cast<std::size_t>(i)] = f32();
        }
        return ok_;
    }

    bool vec_f64(std::vector<double>& out) {
        uint64_t n = u64();
        if (!ok_ || n > remaining() / 8) {
            fail();
            return false;
        }
        out.resize(static_cast<std::size_t>(n));
        for (uint64_t i = 0; i < n; ++i) {
            out[static_cast<std::size_t>(i)] = f64();
        }
        return ok_;
    }

    bool vec_i32(std::vector<int32_t>& out) {
        uint64_t n = u64();
        if (!ok_ || n > remaining() / 4) {
            fail();
            return false;
        }
        out.resize(static_cast<std::size_t>(n));
        for (uint64_t i = 0; i < n; ++i) {
            out[static_cast<std::size_t>(i)] = i32();
        }
        return ok_;
    }

    bool vec_u32(std::vector<uint32_t>& out) {
        uint64_t n = u64();
        if (!ok_ || n > remaining() / 4) {
            fail();
            return false;
        }
        out.resize(static_cast<std::size_t>(n));
        for (uint64_t i = 0; i < n; ++i) {
            out[static_cast<std::size_t>(i)] = u32();
        }
        return ok_;
    }

    void fail() { ok_ = false; }

private:
    bool require(std::size_t n) {
        if (!ok_ || n > remaining()) {
            fail();
            return false;
        }
        return true;
    }

    const uint8_t* data_ = nullptr;
    std::size_t size_ = 0;
    std::size_t pos_ = 0;
    bool ok_ = true;
};

// Envelope: 4-byte magic | u32 version | u64 payload size | payload | u32 CRC32C.
inline std::vector<uint8_t> pack_envelope(const char magic[4], uint32_t version,
                                          const std::vector<uint8_t>& payload) {
    ByteWriter w;
    w.u8(static_cast<uint8_t>(magic[0]));
    w.u8(static_cast<uint8_t>(magic[1]));
    w.u8(static_cast<uint8_t>(magic[2]));
    w.u8(static_cast<uint8_t>(magic[3]));
    w.u32(version);
    w.u64(static_cast<uint64_t>(payload.size()));
    w.bytes(payload.data(), payload.size());
    const uint32_t crc = crc32c(w.data.data(), w.data.size());
    w.u32(crc);
    return w.data;
}

inline bool unpack_envelope(const char magic[4], uint32_t expected_version,
                            const std::vector<uint8_t>& bytes,
                            std::vector<uint8_t>& payload_out, std::string* error = nullptr) {
    auto fail = [&](const std::string& msg) {
        if (error) {
            *error = msg;
        }
        return false;
    };
    if (bytes.size() < 4 + 4 + 8 + 4) {
        return fail("online: envelope too small");
    }
    if (bytes[0] != static_cast<uint8_t>(magic[0]) ||
        bytes[1] != static_cast<uint8_t>(magic[1]) ||
        bytes[2] != static_cast<uint8_t>(magic[2]) ||
        bytes[3] != static_cast<uint8_t>(magic[3])) {
        return fail("online: envelope magic mismatch");
    }
    ByteReader r(bytes);
    uint8_t m[4];
    if (!r.bytes(m, 4)) {
        return fail("online: envelope magic read failed");
    }
    const uint32_t version = r.u32();
    const uint64_t size = r.u64();
    if (!r.ok()) {
        return fail("online: envelope header truncated");
    }
    if (version != expected_version) {
        return fail("online: envelope version mismatch");
    }
    if (size > r.remaining() || r.remaining() - static_cast<std::size_t>(size) != 4) {
        return fail("online: envelope payload size mismatch");
    }
    payload_out.resize(static_cast<std::size_t>(size));
    if (!r.bytes(payload_out.data(), static_cast<std::size_t>(size))) {
        return fail("online: envelope payload truncated");
    }
    const uint32_t stored_crc = r.u32();
    if (!r.ok()) {
        return fail("online: envelope checksum missing");
    }
    const uint32_t actual_crc =
        crc32c(bytes.data(), bytes.size() - 4);
    if (stored_crc != actual_crc) {
        return fail("online: envelope checksum mismatch");
    }
    return true;
}

inline bool write_file_atomic(const std::string& path, const std::vector<uint8_t>& data,
                              std::string* error = nullptr) {
    const std::string tmp = path + ".tmp";
    {
        std::ofstream out(tmp, std::ios::binary | std::ios::trunc);
        if (!out) {
            if (error) {
                *error = "online: cannot open temp file for writing: " + tmp;
            }
            return false;
        }
        if (!data.empty()) {
            out.write(reinterpret_cast<const char*>(data.data()),
                      static_cast<std::streamsize>(data.size()));
        }
        out.flush();
        if (!out) {
            if (error) {
                *error = "online: failed writing temp file: " + tmp;
            }
            out.close();
            std::remove(tmp.c_str());
            return false;
        }
    }
    if (std::rename(tmp.c_str(), path.c_str()) != 0) {
        if (error) {
            *error = "online: failed to rename temp file into place: " + path;
        }
        std::remove(tmp.c_str());
        return false;
    }
    return true;
}

inline bool read_file_all(const std::string& path, std::vector<uint8_t>& out,
                          std::string* error = nullptr) {
    std::ifstream in(path, std::ios::binary);
    if (!in) {
        if (error) {
            *error = "online: cannot open file for reading: " + path;
        }
        return false;
    }
    in.seekg(0, std::ios::end);
    const std::streamoff size = in.tellg();
    if (size < 0) {
        if (error) {
            *error = "online: cannot determine file size: " + path;
        }
        return false;
    }
    in.seekg(0, std::ios::beg);
    out.resize(static_cast<std::size_t>(size));
    if (size > 0) {
        in.read(reinterpret_cast<char*>(out.data()), static_cast<std::streamsize>(size));
    }
    if (!in && size > 0) {
        if (error) {
            *error = "online: failed reading file: " + path;
        }
        return false;
    }
    return true;
}

}  // namespace qwan::train::online
