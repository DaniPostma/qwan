// Checkpoint I/O for the A14 runtime loader. Serializes a deterministic
// qbin-v2-compatible bundle using the same fallback section layouts that
// loader.cpp parses (see docs/swarm/A14-report.md): Meta, Strings,
// TensorDirectory, TensorData.

#include "checkpoint.hpp"
#include "format_internal.hpp"

#include <algorithm>
#include <atomic>
#include <cerrno>
#include <cmath>
#include <cstring>
#include <fcntl.h>
#include <limits>
#include <set>
#include <sstream>
#include <sys/stat.h>
#include <unistd.h>

namespace qwan {
namespace runtime {

namespace {

using namespace wire;

static bool byte_less(const std::string& a, const std::string& b) {
    size_t n = std::min(a.size(), b.size());
    for (size_t i = 0; i < n; ++i) {
        unsigned char ca = (unsigned char)a[i];
        unsigned char cb = (unsigned char)b[i];
        if (ca != cb) return ca < cb;
    }
    return a.size() < b.size();
}

static bool checked_shape_numel(const std::vector<uint64_t>& shape, uint64_t& numel) {
    numel = 1;
    for (uint64_t d : shape) {
        if (!checked_mul(numel, d, numel)) return false;
    }
    return true;
}

static void quant_ranges(DType dt, int& qmin, int& qmax) {
    switch (dt) {
        case DType::I8: qmin = -128; qmax = 127; break;
        case DType::I4: qmin = -8; qmax = 7; break;
        case DType::U8: qmin = 0; qmax = 255; break;
        default: qmin = 0; qmax = 127; break;
    }
}

static bool zero_point_in_range(DType dt, double zp) {
    if (!std::isfinite(zp) || std::floor(zp) != zp) return false;
    int qmin = 0, qmax = 0;
    quant_ranges(dt, qmin, qmax);
    return zp >= (double)qmin && zp <= (double)qmax;
}

static bool validate_quant(const CheckpointTensor& t, std::string& error) {
    const QuantParams& q = t.quant;
    if (q.scheme == QuantScheme::None) {
        if (!q.scales.empty() || !q.zero_points.empty()) {
            error = "tensor '" + t.name + "' has quant arrays with scheme=none";
            return false;
        }
        return true;
    }
    if (q.scheme != QuantScheme::PerTensor && q.scheme != QuantScheme::PerChannel &&
        q.scheme != QuantScheme::PerGroup) {
        error = "tensor '" + t.name + "' has invalid quant scheme";
        return false;
    }
    if (q.scales.empty()) {
        error = "tensor '" + t.name + "' quantized without scales";
        return false;
    }
    if (q.scales.size() != q.zero_points.size()) {
        error = "tensor '" + t.name + "' scales/zero_points count mismatch";
        return false;
    }
    for (float s : q.scales) {
        if (!std::isfinite(s) || !(s > 0.0f)) {
            error = "tensor '" + t.name + "' has non-positive/non-finite scale";
            return false;
        }
    }
    for (float zp : q.zero_points) {
        if (!zero_point_in_range(t.dtype, (double)zp)) {
            error = "tensor '" + t.name + "' zero point out of dtype range";
            return false;
        }
    }
    uint64_t numel = 0;
    if (!checked_shape_numel(t.shape, numel)) {
        error = "tensor '" + t.name + "' shape overflow";
        return false;
    }
    uint64_t expected = 0;
    if (q.scheme == QuantScheme::PerTensor) {
        expected = 1;
    } else if (q.scheme == QuantScheme::PerChannel) {
        if (t.shape.empty()) {
            error = "tensor '" + t.name + "' per_channel requires rank >= 1";
            return false;
        }
        if (q.axis >= t.shape.size()) {
            error = "tensor '" + t.name + "' per_channel axis out of range";
            return false;
        }
        expected = t.shape[q.axis];
    } else {
        if (q.group_size == 0) {
            error = "tensor '" + t.name + "' per_group requires group_size > 0";
            return false;
        }
        expected = (numel + (uint64_t)q.group_size - 1) / (uint64_t)q.group_size;
    }
    if ((uint64_t)q.scales.size() != expected) {
        error = "tensor '" + t.name + "' quant count mismatch: expected " +
                std::to_string(expected) + " got " +
                std::to_string(q.scales.size());
        return false;
    }
    return true;
}

// Deterministic in-memory writer for the loader's fallback section schemas.
struct OutSection {
    uint32_t id = 0;
    uint16_t kind = 0;
    uint16_t flags = 0;
    uint64_t count = 0;
    uint32_t alignment = 64;
    uint32_t payload_version = 1;
    std::vector<uint8_t> payload;
    uint64_t offset = 0;
    uint32_t crc32c = 0;
    uint32_t crc32 = 0;
};

struct StringPoolBuild {
    std::vector<std::string> strings;
    std::vector<uint32_t> offsets;  // absolute offsets within Strings section
    uint32_t data_off = 0;
    uint32_t data_size = 0;
    std::vector<uint8_t> payload;
};

static bool build_string_pool(const std::set<std::string, decltype(&byte_less)>& unique,
                              StringPoolBuild& pool, std::string& error) {
    pool = StringPoolBuild{};
    pool.strings.assign(unique.begin(), unique.end());
    if (pool.strings.empty() || !pool.strings.front().empty()) {
        pool.strings.insert(pool.strings.begin(), std::string());
    }
    uint64_t count = pool.strings.size();
    if (count > UINT32_MAX) {
        error = "too many strings for string pool";
        return false;
    }
    uint64_t entries_end = 0;
    if (!checked_mul(count, (uint64_t)kStringEntrySize, entries_end) ||
        !checked_add((uint64_t)kStringPoolHeaderSize, entries_end, entries_end)) {
        error = "string pool entry table overflow";
        return false;
    }
    uint64_t data_off64 = 0;
    if (!align_up(entries_end, 8, data_off64) || data_off64 > UINT32_MAX) {
        error = "string pool data offset overflow";
        return false;
    }
    uint64_t data_size64 = 0;
    for (const std::string& s : pool.strings) {
        if (s.size() > UINT32_MAX || data_size64 > UINT32_MAX - s.size()) {
            error = "string pool data exceeds 32-bit limit";
            return false;
        }
        data_size64 += s.size();
    }
    pool.data_off = (uint32_t)data_off64;
    pool.data_size = (uint32_t)data_size64;
    pool.offsets.resize(pool.strings.size());
    pool.payload.assign((size_t)(data_off64 + data_size64), 0);
    uint8_t* base = pool.payload.data();

    std::memcpy(base, "QSTR", 4);
    write_u16(base + 4, 1);
    write_u16(base + 6, (uint16_t)kStringPoolHeaderSize);
    write_u32(base + 8, (uint32_t)count);
    write_u32(base + 12, pool.data_off);
    write_u32(base + 16, pool.data_size);
    write_u32(base + 20, 0);
    write_u32(base + 24, 0);
    write_u32(base + 28, 0);

    uint64_t rel = 0;
    for (size_t i = 0; i < pool.strings.size(); ++i) {
        const std::string& s = pool.strings[i];
        uint64_t abs_off = data_off64 + rel;
        if (abs_off > UINT32_MAX) {
            error = "string pool offset overflow";
            return false;
        }
        pool.offsets[i] = (uint32_t)abs_off;
        uint8_t* ent = base + kStringPoolHeaderSize + i * kStringEntrySize;
        write_u32(ent, (uint32_t)abs_off);
        write_u32(ent + 4, (uint32_t)s.size());
        uint32_t hash = s.empty() ? 0u
                                  : crc32c(reinterpret_cast<const uint8_t*>(s.data()),
                                           s.size());
        write_u32(ent + 8, hash);
        write_u32(ent + 12, 0);
        if (!s.empty()) {
            std::memcpy(base + abs_off, s.data(), s.size());
        }
        rel += s.size();
    }
    return true;
}

static bool write_file_atomic(const std::string& path, const std::vector<uint8_t>& bytes,
                              bool fsync_file, std::string& error) {
    if (path.empty()) {
        error = "empty checkpoint path";
        return false;
    }
    static std::atomic<uint64_t> counter{0};
    std::string tmp;
    int fd = -1;
    for (int attempt = 0; attempt < 16; ++attempt) {
        uint64_t seq = counter.fetch_add(1);
        tmp = path + ".tmp." + std::to_string((long long)::getpid()) + "." +
              std::to_string((unsigned long long)seq);
        fd = ::open(tmp.c_str(), O_WRONLY | O_CREAT | O_EXCL, 0644);
        if (fd >= 0) break;
        if (errno != EEXIST) {
            error = std::string("open temp checkpoint failed: ") + std::strerror(errno);
            return false;
        }
    }
    if (fd < 0) {
        error = "could not create unique temp checkpoint file";
        return false;
    }
    size_t written = 0;
    while (written < bytes.size()) {
        ssize_t n = ::write(fd, bytes.data() + written, bytes.size() - written);
        if (n < 0) {
            if (errno == EINTR) continue;
            error = std::string("write checkpoint failed: ") + std::strerror(errno);
            ::close(fd);
            ::unlink(tmp.c_str());
            return false;
        }
        written += (size_t)n;
    }
    if (fsync_file) {
        if (::fsync(fd) != 0) {
            error = std::string("fsync checkpoint failed: ") + std::strerror(errno);
            ::close(fd);
            ::unlink(tmp.c_str());
            return false;
        }
    }
    if (::close(fd) != 0) {
        error = std::string("close checkpoint failed: ") + std::strerror(errno);
        ::unlink(tmp.c_str());
        return false;
    }
    if (::rename(tmp.c_str(), path.c_str()) != 0) {
        error = std::string("rename checkpoint failed: ") + std::strerror(errno);
        ::unlink(tmp.c_str());
        return false;
    }
    return true;
}

static bool parse_step_value(const std::string& text, uint64_t& step) {
    if (text.empty()) return false;
    uint64_t v = 0;
    for (char c : text) {
        if (c < '0' || c > '9') return false;
        uint64_t d = (uint64_t)(c - '0');
        if (v > (UINT64_MAX - d) / 10) return false;
        v = v * 10 + d;
    }
    step = v;
    return true;
}

} // namespace

bool validate_checkpoint(const CheckpointData& data, std::string& error) {
    error.clear();
    for (const auto& kv : data.metadata) {
        if (kv.first.empty()) {
            error = "checkpoint metadata key is empty";
            return false;
        }
    }
    std::set<std::string, decltype(&byte_less)> names(&byte_less);
    for (const CheckpointTensor& t : data.tensors) {
        if (t.name.empty()) {
            error = "checkpoint tensor has empty name";
            return false;
        }
        if (!names.insert(t.name).second) {
            error = "duplicate checkpoint tensor name '" + t.name + "'";
            return false;
        }
        if (t.dtype == DType::Unknown || t.dtype > DType::F64 ||
            dtype_storage_bits(t.dtype) == 0) {
            error = "tensor '" + t.name + "' has invalid dtype";
            return false;
        }
        if (t.shape.size() > kMaxTensorRank) {
            error = "tensor '" + t.name + "' rank exceeds 8";
            return false;
        }
        uint64_t numel = 0;
        if (!checked_shape_numel(t.shape, numel)) {
            error = "tensor '" + t.name + "' shape product overflow";
            return false;
        }
        for (uint64_t d : t.shape) {
            if (d > UINT32_MAX) {
                error = "tensor '" + t.name + "' dimension exceeds 32-bit descriptor";
                return false;
            }
        }
        uint64_t expected = 0;
        if (!dtype_storage_bytes(t.dtype, numel, expected)) {
            error = "tensor '" + t.name + "' storage size overflow";
            return false;
        }
        if ((uint64_t)t.data.size() != expected) {
            error = "tensor '" + t.name + "' data size mismatch: expected " +
                    std::to_string(expected) + " got " +
                    std::to_string(t.data.size());
            return false;
        }
        std::string qerr;
        if (!validate_quant(t, qerr)) {
            error = qerr;
            return false;
        }
    }
    return true;
}

bool save_checkpoint(const std::string& path, const CheckpointData& data,
                     const CheckpointOptions& options, LoadError& error) {
    error.clear();
    if (path.empty()) {
        error.code = LoadErrorCode::InvalidArgument;
        error.message = "empty checkpoint path";
        return false;
    }
    std::string verr;
    if (!validate_checkpoint(data, verr)) {
        error.code = LoadErrorCode::InvalidArgument;
        error.message = verr;
        return false;
    }

    // Deterministic tensor order: ascending name bytes.
    std::vector<const CheckpointTensor*> tensors;
    tensors.reserve(data.tensors.size());
    for (const CheckpointTensor& t : data.tensors) tensors.push_back(&t);
    std::sort(tensors.begin(), tensors.end(),
              [](const CheckpointTensor* a, const CheckpointTensor* b) {
                  return byte_less(a->name, b->name);
              });

    // Build canonical sorted Meta key/value list (step is stored as "step").
    std::vector<std::pair<std::string, std::string>> meta;
    meta.reserve(data.metadata.size() + 1);
    for (const auto& kv : data.metadata) {
        if (kv.first == "step") continue;
        meta.push_back(kv);
    }
    meta.emplace_back("step", std::to_string(data.step));
    std::sort(meta.begin(), meta.end(),
              [](const std::pair<std::string, std::string>& a,
                 const std::pair<std::string, std::string>& b) {
                  return byte_less(a.first, b.first);
              });

    // Collect every distinct string: empty, metadata keys/values, tensor names.
    std::set<std::string, decltype(&byte_less)> uniq(&byte_less);
    uniq.insert(std::string());
    for (const auto& kv : meta) {
        uniq.insert(kv.first);
        uniq.insert(kv.second);
    }
    for (const CheckpointTensor* t : tensors) uniq.insert(t->name);

    StringPoolBuild pool;
    if (!build_string_pool(uniq, pool, verr)) {
        error.code = LoadErrorCode::InvalidArgument;
        error.message = verr;
        return false;
    }
    auto string_offset = [&](const std::string& s, uint32_t& off) -> bool {
        // Offsets array aligns 1:1 with sorted pool.strings; binary search.
        auto it = std::lower_bound(pool.strings.begin(), pool.strings.end(), s,
                                   &byte_less);
        if (it == pool.strings.end() || *it != s) return false;
        off = pool.offsets[(size_t)(it - pool.strings.begin())];
        return true;
    };

    // Meta payload.
    std::vector<uint8_t> meta_payload(meta.size() * kMetaRecSize, 0);
    for (size_t i = 0; i < meta.size(); ++i) {
        uint32_t koff = 0, voff = 0;
        if (!string_offset(meta[i].first, koff) ||
            !string_offset(meta[i].second, voff)) {
            error.code = LoadErrorCode::InternalError;
            error.message = "internal string pool lookup failed";
            return false;
        }
        uint8_t* r = meta_payload.data() + i * kMetaRecSize;
        write_u32(r, koff);
        write_u32(r + 4, (uint32_t)meta[i].first.size());
        write_u32(r + 8, voff);
        write_u32(r + 12, (uint32_t)meta[i].second.size());
        write_u32(r + 16, 4);  // string value type (informational)
        write_u32(r + 20, 0);
        write_u32(r + 24, 0);
        write_u32(r + 28, 0);
    }

    // TensorData payload + descriptors.
    std::vector<uint8_t> tdata;
    std::vector<uint8_t> tdir(kTensorDirHeaderSize + tensors.size() * kTensorDescSize, 0);
    for (size_t i = 0; i < tensors.size(); ++i) {
        const CheckpointTensor& t = *tensors[i];
        uint64_t numel = 0;
        checked_shape_numel(t.shape, numel);

        auto align_data = [&](std::vector<uint8_t>& buf) {
            uint64_t aligned = 0;
            align_up((uint64_t)buf.size(), 64, aligned);
            if (aligned > buf.size()) buf.resize((size_t)aligned, 0);
            return (uint64_t)buf.size();
        };

        uint64_t data_off = align_data(tdata);
        if (!t.data.empty()) {
            tdata.insert(tdata.end(), t.data.begin(), t.data.end());
        }
        uint64_t data_size = t.data.size();

        uint64_t scales_off = 0, scales_size = 0;
        if (!t.quant.scales.empty()) {
            scales_off = align_data(tdata);
            for (float s : t.quant.scales) append_f32(tdata, s);
            scales_size = (uint64_t)t.quant.scales.size() * 4;
        }
        uint64_t zp_off = 0, zp_size = 0;
        if (!t.quant.zero_points.empty()) {
            zp_off = align_data(tdata);
            for (float z : t.quant.zero_points) append_f32(tdata, z);
            zp_size = (uint64_t)t.quant.zero_points.size() * 4;
        }

        uint32_t name_off = 0;
        if (!string_offset(t.name, name_off)) {
            error.code = LoadErrorCode::InternalError;
            error.message = "internal tensor name lookup failed";
            return false;
        }
        uint8_t* d = tdir.data() + kTensorDirHeaderSize + i * kTensorDescSize;
        write_u32(d, (uint32_t)i);
        write_u32(d + 4, name_off);
        write_u32(d + 8, (uint32_t)t.name.size());
        write_u32(d + 12, (uint32_t)t.dtype);
        write_u32(d + 16, (uint32_t)t.shape.size());
        write_u32(d + 20, (uint32_t)t.quant.scheme);
        write_u32(d + 24, (uint32_t)t.quant.group_size);
        write_u32(d + 28, 0);  // flags
        write_u64(d + 32, data_off);
        write_u64(d + 40, data_size);
        write_u64(d + 48, numel);
        write_u64(d + 56, scales_off);
        write_u64(d + 64, scales_size);
        write_u64(d + 72, zp_off);
        write_u64(d + 80, zp_size);
        uint32_t dcrc = data_size == 0
                            ? 0u
                            : crc32c(t.data.data(), t.data.size());
        write_u32(d + 88, dcrc);
        write_u32(d + 92, 0);
        for (size_t k = 0; k < t.shape.size(); ++k) {
            write_u32(d + 96 + k * 4, (uint32_t)t.shape[k]);
        }
    }
    std::memcpy(tdir.data(), "QTNS", 4);
    write_u16(tdir.data() + 4, 1);
    write_u16(tdir.data() + 6, (uint16_t)kTensorDirHeaderSize);
    write_u32(tdir.data() + 8, (uint32_t)tensors.size());
    write_u32(tdir.data() + 12, (uint32_t)kTensorDescSize);
    write_u32(tdir.data() + 16, kSecTensorData);
    write_u32(tdir.data() + 20, 0);
    write_u64(tdir.data() + 24, 0);

    // Assemble sections in ascending ID/offset order.
    std::vector<OutSection> sections;
    OutSection sm;
    sm.id = kSecMeta;
    sm.kind = kKindMeta;
    sm.flags = kSectionFlagRequired;
    sm.count = meta.size();
    sm.payload = std::move(meta_payload);
    sections.push_back(std::move(sm));

    OutSection ss;
    ss.id = kSecStrings;
    ss.kind = kKindStrings;
    ss.flags = kSectionFlagRequired;
    ss.count = pool.strings.size();
    ss.payload = std::move(pool.payload);
    sections.push_back(std::move(ss));

    OutSection sd;
    sd.id = kSecTensorDirectory;
    sd.kind = kKindTensors;
    sd.flags = kSectionFlagRequired;
    sd.count = tensors.size();
    sd.payload = std::move(tdir);
    sections.push_back(std::move(sd));

    OutSection st;
    st.id = kSecTensorData;
    st.kind = kKindTensors;
    st.flags = kSectionFlagRequired | kSectionFlagBlob;
    st.count = 0;
    st.payload = std::move(tdata);
    sections.push_back(std::move(st));

    uint64_t section_count = sections.size();
    if (section_count > kMaxSections) {
        error.code = LoadErrorCode::InvalidArgument;
        error.message = "too many checkpoint sections";
        return false;
    }
    uint64_t dir_off = kHeaderSize;
    uint64_t dir_size = section_count * kDirectoryEntrySize;
    uint64_t first_sec = 0;
    if (!checked_add(dir_off, dir_size, first_sec) ||
        !align_up(first_sec, 64, first_sec)) {
        error.code = LoadErrorCode::InvalidArgument;
        error.message = "checkpoint directory size overflow";
        return false;
    }
    uint64_t cursor = first_sec;
    for (OutSection& s : sections) {
        if (!align_up(cursor, 64, cursor)) {
            error.code = LoadErrorCode::InvalidArgument;
            error.message = "checkpoint section offset overflow";
            return false;
        }
        s.offset = cursor;
        s.crc32c = crc32c(s.payload.data(), s.payload.size());
        s.crc32 = crc32_ieee(s.payload.data(), s.payload.size());
        if (!checked_add(cursor, (uint64_t)s.payload.size(), cursor)) {
            error.code = LoadErrorCode::InvalidArgument;
            error.message = "checkpoint size overflow";
            return false;
        }
    }
    uint64_t footer_off = 0;
    uint64_t file_size = 0;
    if (!align_up(cursor, 64, footer_off) ||
        !checked_add(footer_off, (uint64_t)kFooterSize, file_size) ||
        file_size > (uint64_t)SIZE_MAX) {
        error.code = LoadErrorCode::InvalidArgument;
        error.message = "checkpoint file size overflow";
        return false;
    }

    std::vector<uint8_t> bytes((size_t)file_size, 0);
    // Directory.
    for (size_t i = 0; i < sections.size(); ++i) {
        const OutSection& s = sections[i];
        uint8_t* e = bytes.data() + kHeaderSize + i * kDirectoryEntrySize;
        write_u32(e, s.id);
        write_u16(e + 4, s.kind);
        write_u16(e + 6, s.flags);
        write_u64(e + 8, s.offset);
        write_u64(e + 16, s.payload.size());
        write_u64(e + 24, s.count);
        write_u32(e + 32, s.crc32c);
        write_u32(e + 36, s.crc32);
        write_u32(e + 40, s.alignment);
        write_u32(e + 44, s.payload_version);
        write_u64(e + 48, 0);
        write_u64(e + 56, 0);
    }
    uint32_t dir_crc = crc32c(bytes.data() + kHeaderSize, (size_t)dir_size);
    for (const OutSection& s : sections) {
        if (!s.payload.empty()) {
            std::memcpy(bytes.data() + s.offset, s.payload.data(), s.payload.size());
        }
    }

    // Header.
    uint8_t* h = bytes.data();
    std::memcpy(h, kHeaderMagic, 8);
    write_u16(h + 8, kFormatMajor);
    write_u16(h + 10, kFormatMinor);
    write_u32(h + 12, kHeaderSize);
    write_u32(h + 16, (uint32_t)section_count);
    uint32_t header_flags = kFlagLE | kFlagZeroCopyClean | kFlagStrictChecksums |
                            kFlagDeterministicBuild;
    write_u32(h + 20, header_flags);
    write_u32(h + 24, kChecksumAlgCrc32c);
    write_u32(h + 28, 0);
    write_u64(h + 32, dir_off);
    write_u64(h + 40, dir_size);
    write_u32(h + 48, dir_crc);
    write_u32(h + 52, 0);
    write_u64(h + 56, file_size);
    write_u64(h + 64, footer_off);
    write_u64(h + 72, options.created_unix);
    uint64_t feature_bits = kFeatureMeta | kFeatureStrings | kFeatureTensors;
    write_u64(h + 80, feature_bits);
    write_u64(h + 88, first_sec);
    write_u64(h + 96, 0);
    write_u64(h + 104, 0);
    write_u64(h + 112, 0);
    write_u64(h + 120, 0);
    write_u32(h + 28, crc32c(h, kHeaderSize));

    // Footer.
    uint8_t* f = bytes.data() + footer_off;
    std::memcpy(f, kFooterMagic, 8);
    write_u32(f + 8, kFooterSize);
    write_u32(f + 12, kChecksumAlgCrc32c);
    write_u64(f + 16, dir_off);
    write_u64(f + 24, dir_size);
    write_u32(f + 32, dir_crc);
    write_u32(f + 36, 0);
    write_u64(f + 40, file_size);
    write_u32(f + 48, crc32c(bytes.data(), (size_t)footer_off));
    write_u32(f + 52, 0);
    std::memcpy(f + 56, kEndMagic, 8);
    write_u32(f + 36, crc32c(f, kFooterSize));

    std::string ioerr;
    if (!write_file_atomic(path, bytes, options.fsync_file, ioerr)) {
        error.code = LoadErrorCode::IoError;
        error.message = ioerr;
        return false;
    }
    return true;
}

bool load_checkpoint(const std::string& path, CheckpointData& out,
                     const CheckpointOptions& options, LoadError& error) {
    error.clear();
    LoadOptions lo;
    lo.verify_checksums = options.verify_checksums;
    lo.verify_file_crc = options.verify_file_crc;
    lo.verify_zero_gaps = options.verify_zero_gaps;
    lo.verify_tensor_crc = options.verify_tensor_crc;
    lo.max_minor_supported = options.max_minor_supported;
    lo.allow_minor_forward = options.allow_minor_forward;
    lo.validate_graph = true;
    lo.require_tensors = false;
    lo.require_graph = false;
    lo.require_tokenizer = false;

    Loader loader;
    std::shared_ptr<RuntimeModel> model;
    LoadError lerr;
    if (!loader.load(path, lo, model, lerr)) {
        error = lerr;
        return false;
    }
    if (!model) {
        error.code = LoadErrorCode::InternalError;
        error.message = "loader returned null model";
        return false;
    }

    CheckpointData result;
    for (const MetadataEntry& e : model->metadata) {
        if (e.key == "step") {
            if (!parse_step_value(e.value, result.step)) {
                error.code = LoadErrorCode::BadMeta;
                error.message = "invalid checkpoint step value '" + e.value + "'";
                return false;
            }
            continue;
        }
        result.metadata[e.key] = e.value;
    }
    result.tensors.reserve(model->tensors.size());
    for (const RuntimeTensor& rt : model->tensors) {
        CheckpointTensor t;
        t.name = rt.name;
        t.dtype = rt.dtype;
        t.shape = rt.shape;
        t.quant = rt.quant;
        if (!rt.data.empty()) {
            if (!rt.data.data) {
                error.code = LoadErrorCode::BadTensor;
                error.message = "tensor '" + rt.name + "' has null data span";
                return false;
            }
            t.data.assign(rt.data.data, rt.data.data + rt.data.size);
        }
        result.tensors.push_back(std::move(t));
    }
    std::sort(result.tensors.begin(), result.tensors.end(),
              [](const CheckpointTensor& a, const CheckpointTensor& b) {
                  return byte_less(a.name, b.name);
              });
    std::string verr;
    if (!validate_checkpoint(result, verr)) {
        error.code = LoadErrorCode::BadTensor;
        error.message = verr;
        return false;
    }
    out = std::move(result);
    return true;
}

bool make_f32_tensor(const std::string& name, const std::vector<uint64_t>& shape,
                     const std::vector<float>& values, CheckpointTensor& out,
                     std::string& error) {
    error.clear();
    if (name.empty()) {
        error = "make_f32_tensor: empty name";
        return false;
    }
    if (shape.size() > kMaxTensorRank) {
        error = "make_f32_tensor: rank exceeds 8";
        return false;
    }
    uint64_t numel = 0;
    if (!checked_shape_numel(shape, numel)) {
        error = "make_f32_tensor: shape overflow";
        return false;
    }
    if (numel != values.size()) {
        error = "make_f32_tensor: shape numel " + std::to_string(numel) +
                " != values size " + std::to_string(values.size());
        return false;
    }
    for (uint64_t d : shape) {
        if (d > UINT32_MAX) {
            error = "make_f32_tensor: dimension exceeds 32-bit descriptor";
            return false;
        }
    }
    CheckpointTensor t;
    t.name = name;
    t.dtype = DType::F32;
    t.shape = shape;
    t.quant = QuantParams{};
    t.data.reserve(values.size() * 4);
    for (float v : values) {
        if (!std::isfinite(v)) {
            error = "make_f32_tensor: non-finite value";
            return false;
        }
        append_f32(t.data, v);
    }
    out = std::move(t);
    return true;
}

bool make_quantized_tensor(const std::string& name, const std::vector<uint64_t>& shape,
                           const std::vector<float>& values, DType dtype,
                           QuantScheme scheme, uint32_t group_size,
                           const std::vector<float>& scales,
                           const std::vector<float>& zero_points,
                           CheckpointTensor& out, std::string& error) {
    error.clear();
    if (name.empty()) {
        error = "make_quantized_tensor: empty name";
        return false;
    }
    if (dtype != DType::I8 && dtype != DType::U8 && dtype != DType::I4) {
        error = "make_quantized_tensor: dtype must be i8, u8, or i4";
        return false;
    }
    if (scheme == QuantScheme::None) scheme = QuantScheme::PerTensor;
    if (scheme != QuantScheme::PerTensor && scheme != QuantScheme::PerChannel &&
        scheme != QuantScheme::PerGroup) {
        error = "make_quantized_tensor: invalid quant scheme";
        return false;
    }
    if (shape.size() > kMaxTensorRank) {
        error = "make_quantized_tensor: rank exceeds 8";
        return false;
    }
    uint64_t numel = 0;
    if (!checked_shape_numel(shape, numel)) {
        error = "make_quantized_tensor: shape overflow";
        return false;
    }
    if (numel != values.size()) {
        error = "make_quantized_tensor: shape numel " + std::to_string(numel) +
                " != values size " + std::to_string(values.size());
        return false;
    }
    for (uint64_t d : shape) {
        if (d > UINT32_MAX) {
            error = "make_quantized_tensor: dimension exceeds 32-bit descriptor";
            return false;
        }
    }
    for (float v : values) {
        if (!std::isfinite(v)) {
            error = "make_quantized_tensor: non-finite input value";
            return false;
        }
    }

    const int qmin_i = (dtype == DType::I8) ? -128 : (dtype == DType::I4 ? -8 : 0);
    const int qmax_i = (dtype == DType::I8) ? 127 : (dtype == DType::I4 ? 7 : 255);
    const double qmin = (double)qmin_i;
    const double qmax = (double)qmax_i;

    uint32_t axis = 0;
    uint32_t gs = 0;
    uint64_t groups = 0;
    if (scheme == QuantScheme::PerTensor) {
        axis = 0;
        groups = 1;
    } else if (scheme == QuantScheme::PerChannel) {
        if (shape.empty()) {
            error = "make_quantized_tensor: per_channel requires rank >= 1";
            return false;
        }
        axis = 0;
        groups = shape[0];
    } else {
        if (group_size == 0) {
            error = "make_quantized_tensor: per_group requires group_size > 0";
            return false;
        }
        axis = shape.empty() ? 0 : (uint32_t)(shape.size() - 1);
        gs = group_size;
        groups = (numel + gs - 1) / gs;
    }

    // Build index lists per group.
    auto group_bounds = [&](uint64_t g, uint64_t& begin, uint64_t& end) {
        if (scheme == QuantScheme::PerTensor) {
            begin = 0;
            end = numel;
        } else if (scheme == QuantScheme::PerChannel) {
            uint64_t channels = shape[0];
            uint64_t per = channels == 0 ? 0 : numel / channels;
            begin = g * per;
            end = begin + per;
        } else {
            begin = g * gs;
            end = std::min<uint64_t>(numel, begin + gs);
        }
    };

    std::vector<float> qscales;
    std::vector<float> qzps;
    if (!scales.empty() || !zero_points.empty()) {
        if (scales.empty() || zero_points.empty()) {
            error = "make_quantized_tensor: scales and zero_points must both be given or both empty";
            return false;
        }
        if ((uint64_t)scales.size() != groups ||
            (uint64_t)zero_points.size() != groups) {
            error = "make_quantized_tensor: supplied quant count mismatch, expected " +
                    std::to_string(groups);
            return false;
        }
        qscales = scales;
        qzps = zero_points;
        for (size_t i = 0; i < qscales.size(); ++i) {
            if (!std::isfinite(qscales[i]) || !(qscales[i] > 0.0f)) {
                error = "make_quantized_tensor: scale must be positive finite";
                return false;
            }
            if (!zero_point_in_range(dtype, (double)qzps[i])) {
                error = "make_quantized_tensor: zero point out of range/integer";
                return false;
            }
        }
    } else {
        qscales.resize((size_t)groups);
        qzps.resize((size_t)groups);
        for (uint64_t g = 0; g < groups; ++g) {
            uint64_t begin = 0, end = 0;
            group_bounds(g, begin, end);
            double mn = 0.0, mx = 0.0;
            bool any = false;
            for (uint64_t i = begin; i < end; ++i) {
                double v = (double)values[(size_t)i];
                if (!any) {
                    mn = mx = v;
                    any = true;
                } else {
                    mn = std::min(mn, v);
                    mx = std::max(mx, v);
                }
            }
            double scale = 1.0;
            double zp = 0.0;
            if (!any || mx == mn) {
                if (!any || mx == 0.0) {
                    scale = 1.0;
                    zp = std::max((double)qmin_i, std::min((double)qmax_i, 0.0));
                } else {
                    double max_abs_q = std::max(std::fabs(qmin), std::fabs(qmax));
                    scale = std::fabs(mx) / max_abs_q;
                    if (!(scale > 0.0)) scale = 1.0;
                    zp = round_half_even_double(qmin - mn / scale);
                    zp = std::max((double)qmin_i, std::min((double)qmax_i, zp));
                }
            } else {
                scale = (mx - mn) / (qmax - qmin);
                if (!(scale > 0.0) || !std::isfinite(scale)) scale = 1.0;
                zp = round_half_even_double(qmin - mn / scale);
                zp = std::max((double)qmin_i, std::min((double)qmax_i, zp));
            }
            qscales[(size_t)g] = (float)scale;
            qzps[(size_t)g] = (float)zp;
        }
    }

    // Assign each flat element to its group and quantize.
    std::vector<uint8_t> packed;
    if (dtype == DType::I4) {
        packed.assign((size_t)((numel + 1) / 2), 0);
    } else {
        packed.assign((size_t)numel, 0);
    }
    for (uint64_t g = 0; g < groups; ++g) {
        uint64_t begin = 0, end = 0;
        group_bounds(g, begin, end);
        double scale = (double)qscales[(size_t)g];
        double zp = (double)qzps[(size_t)g];
        for (uint64_t i = begin; i < end; ++i) {
            double x = (double)values[(size_t)i];
            double qd = round_half_even_double(x / scale + zp);
            if (qd < qmin) qd = qmin;
            if (qd > qmax) qd = qmax;
            int q = (int)qd;
            if (dtype == DType::I4) {
                uint8_t nibble = (uint8_t)(q & 0x0F);
                if ((i & 1u) == 0) {
                    packed[(size_t)(i / 2)] |= nibble;
                } else {
                    packed[(size_t)(i / 2)] |= (uint8_t)(nibble << 4);
                }
            } else if (dtype == DType::I8) {
                packed[(size_t)i] = (uint8_t)(int8_t)q;
            } else {
                packed[(size_t)i] = (uint8_t)q;
            }
        }
    }

    CheckpointTensor t;
    t.name = name;
    t.dtype = dtype;
    t.shape = shape;
    t.quant.scheme = scheme;
    t.quant.axis = axis;
    t.quant.group_size = gs;
    t.quant.bits = dtype_storage_bits(dtype);
    t.quant.scales = std::move(qscales);
    t.quant.zero_points = std::move(qzps);
    t.data = std::move(packed);

    CheckpointData probe;
    probe.tensors.push_back(t);
    std::string verr;
    if (!validate_checkpoint(probe, verr)) {
        error = "make_quantized_tensor: " + verr;
        return false;
    }
    out = std::move(t);
    return true;
}

} // namespace runtime
} // namespace qwan
