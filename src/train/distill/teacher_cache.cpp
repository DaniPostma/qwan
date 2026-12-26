#include "teacher_cache.hpp"

#include "../checksum.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <fstream>
#include <limits>
#include <utility>

namespace qwan::train::distill {

namespace {

void put_u16(std::vector<uint8_t>& b, uint16_t v) {
    b.push_back(static_cast<uint8_t>(v & 0xFFu));
    b.push_back(static_cast<uint8_t>((v >> 8) & 0xFFu));
}
void put_u32(std::vector<uint8_t>& b, uint32_t v) {
    for (int i = 0; i < 4; ++i) b.push_back(static_cast<uint8_t>((v >> (8 * i)) & 0xFFu));
}
void put_u64(std::vector<uint8_t>& b, uint64_t v) {
    for (int i = 0; i < 8; ++i) b.push_back(static_cast<uint8_t>((v >> (8 * i)) & 0xFFu));
}
void put_i32(std::vector<uint8_t>& b, int32_t v) {
    put_u32(b, static_cast<uint32_t>(v));
}
void put_f32(std::vector<uint8_t>& b, float v) {
    uint32_t bits = 0;
    std::memcpy(&bits, &v, sizeof(bits));
    put_u32(b, bits);
}
void put_bytes(std::vector<uint8_t>& b, const void* data, std::size_t n) {
    const uint8_t* p = static_cast<const uint8_t*>(data);
    b.insert(b.end(), p, p + n);
}

uint16_t get_u16(const uint8_t* p) {
    return static_cast<uint16_t>(p[0] | (static_cast<uint16_t>(p[1]) << 8));
}
uint32_t get_u32(const uint8_t* p) {
    uint32_t v = 0;
    for (int i = 0; i < 4; ++i) v |= static_cast<uint32_t>(p[i]) << (8 * i);
    return v;
}
uint64_t get_u64(const uint8_t* p) {
    uint64_t v = 0;
    for (int i = 0; i < 8; ++i) v |= static_cast<uint64_t>(p[i]) << (8 * i);
    return v;
}
float bits_f32(uint32_t bits) {
    float f = 0.0f;
    std::memcpy(&f, &bits, sizeof(f));
    return f;
}

void write_u32_at(std::vector<uint8_t>& b, std::size_t off, uint32_t v) {
    for (int i = 0; i < 4; ++i) b[off + static_cast<std::size_t>(i)] =
        static_cast<uint8_t>((v >> (8 * i)) & 0xFFu);
}
void write_u64_at(std::vector<uint8_t>& b, std::size_t off, uint64_t v) {
    for (int i = 0; i < 8; ++i) b[off + static_cast<std::size_t>(i)] =
        static_cast<uint8_t>((v >> (8 * i)) & 0xFFu);
}

bool checked_mul(uint64_t a, uint64_t b, uint64_t& out) {
    if (a != 0 && b > std::numeric_limits<uint64_t>::max() / a) return false;
    out = a * b;
    return true;
}

struct Cursor {
    const uint8_t* p = nullptr;
    std::size_t size = 0;
    std::size_t pos = 0;
    bool need(std::size_t n) const { return n <= size - pos && pos <= size; }
};

bool read_u32(Cursor& c, uint32_t& v) {
    if (!c.need(4)) return false;
    v = get_u32(c.p + c.pos);
    c.pos += 4;
    return true;
}

bool encode_trace_record(const TraceRecord& rec, std::vector<uint8_t>& out,
                         std::string* error);

uint64_t record_wire_size(const TraceRecord& rec) {
    uint64_t n = 8 + 8 + 4 * 6;  // header fields = 40
    n += static_cast<uint64_t>(rec.input_ids.size()) * 4;
    n += static_cast<uint64_t>(rec.labels.size()) * 4;
    n += rec.valid_rows.size();
    n += static_cast<uint64_t>(rec.teacher_logits.size()) * 4;
    for (const auto& f : rec.teacher_features) {
        n += 12 + static_cast<uint64_t>(f.values.size()) * 4;
    }
    for (const auto& a : rec.teacher_attentions) {
        n += 16 + static_cast<uint64_t>(a.values.size()) * 4;
    }
    return n;
}

bool decode_trace_record(Cursor& c, TraceRecord& rec, std::string* error) {
    auto fail = [&](const char* msg) {
        if (error) *error = msg;
        return false;
    };
    if (!c.need(40)) return fail("trace record: truncated header");
    rec = TraceRecord();
    rec.sample_id = get_u64(c.p + c.pos); c.pos += 8;
    rec.step = get_u64(c.p + c.pos); c.pos += 8;
    rec.rows = get_u32(c.p + c.pos); c.pos += 4;
    rec.vocab = get_u32(c.p + c.pos); c.pos += 4;
    uint32_t nfeat = get_u32(c.p + c.pos); c.pos += 4;
    uint32_t nattn = get_u32(c.p + c.pos); c.pos += 4;
    uint32_t flags = get_u32(c.p + c.pos); c.pos += 4;
    uint32_t reserved = get_u32(c.p + c.pos); c.pos += 4;
    if (reserved != 0) return fail("trace record: nonzero reserved field");
    if ((flags & ~1u) != 0) return fail("trace record: unknown flags");
    if (rec.rows == 0 || rec.vocab == 0) return fail("trace record: zero rows/vocab");
    uint64_t elems = 0;
    if (!checked_mul(rec.rows, rec.vocab, elems)) {
        return fail("trace record: logits size overflow");
    }
    if (nfeat > 4096 || nattn > 4096) return fail("trace record: too many hint maps");
    uint64_t bytes_in = static_cast<uint64_t>(rec.rows) * 4;
    if (bytes_in > c.size - c.pos) return fail("trace record: truncated input_ids");
    rec.input_ids.resize(rec.rows);
    for (uint32_t i = 0; i < rec.rows; ++i) {
        rec.input_ids[i] = static_cast<int32_t>(get_u32(c.p + c.pos));
        c.pos += 4;
    }
    if (bytes_in > c.size - c.pos) return fail("trace record: truncated labels");
    rec.labels.resize(rec.rows);
    for (uint32_t i = 0; i < rec.rows; ++i) {
        rec.labels[i] = static_cast<int32_t>(get_u32(c.p + c.pos));
        c.pos += 4;
    }
    if (flags & 1u) {
        if (rec.rows > c.size - c.pos) return fail("trace record: truncated valid_rows");
        rec.valid_rows.assign(c.p + c.pos, c.p + c.pos + rec.rows);
        for (uint8_t v : rec.valid_rows) {
            if (v > 1) return fail("trace record: valid_rows must be 0/1");
        }
        c.pos += rec.rows;
    }
    uint64_t logit_bytes = 0;
    if (!checked_mul(elems, 4, logit_bytes) || logit_bytes > c.size - c.pos) {
        return fail("trace record: truncated teacher_logits");
    }
    rec.teacher_logits.resize(static_cast<std::size_t>(elems));
    for (std::size_t i = 0; i < rec.teacher_logits.size(); ++i) {
        rec.teacher_logits[i] = bits_f32(get_u32(c.p + c.pos));
        c.pos += 4;
    }
    rec.teacher_features.reserve(nfeat);
    for (uint32_t fi = 0; fi < nfeat; ++fi) {
        if (!c.need(12)) return fail("trace record: truncated feature header");
        FeatureMap fm;
        fm.layer_id = get_u32(c.p + c.pos); c.pos += 4;
        fm.rows = get_u32(c.p + c.pos); c.pos += 4;
        fm.cols = get_u32(c.p + c.pos); c.pos += 4;
        uint64_t count = 0;
        if (!checked_mul(fm.rows, fm.cols, count)) {
            return fail("trace record: feature shape overflow");
        }
        uint64_t nb = 0;
        if (!checked_mul(count, 4, nb) || nb > c.size - c.pos) {
            return fail("trace record: truncated feature values");
        }
        fm.values.resize(static_cast<std::size_t>(count));
        for (std::size_t i = 0; i < fm.values.size(); ++i) {
            fm.values[i] = bits_f32(get_u32(c.p + c.pos));
            c.pos += 4;
        }
        rec.teacher_features.push_back(std::move(fm));
    }
    rec.teacher_attentions.reserve(nattn);
    for (uint32_t ai = 0; ai < nattn; ++ai) {
        if (!c.need(16)) return fail("trace record: truncated attention header");
        AttentionMap am;
        am.layer_id = get_u32(c.p + c.pos); c.pos += 4;
        am.head = get_u32(c.p + c.pos); c.pos += 4;
        am.rows = get_u32(c.p + c.pos); c.pos += 4;
        am.cols = get_u32(c.p + c.pos); c.pos += 4;
        uint64_t count = 0;
        if (!checked_mul(am.rows, am.cols, count)) {
            return fail("trace record: attention shape overflow");
        }
        uint64_t nb = 0;
        if (!checked_mul(count, 4, nb) || nb > c.size - c.pos) {
            return fail("trace record: truncated attention values");
        }
        am.values.resize(static_cast<std::size_t>(count));
        for (std::size_t i = 0; i < am.values.size(); ++i) {
            am.values[i] = bits_f32(get_u32(c.p + c.pos));
            c.pos += 4;
        }
        rec.teacher_attentions.push_back(std::move(am));
    }
    return true;
}

bool encode_trace_record(const TraceRecord& rec, std::vector<uint8_t>& out,
                         std::string* error) {
    if (!validate_trace_record(rec, error)) return false;
    put_u64(out, rec.sample_id);
    put_u64(out, rec.step);
    put_u32(out, rec.rows);
    put_u32(out, rec.vocab);
    put_u32(out, static_cast<uint32_t>(rec.teacher_features.size()));
    put_u32(out, static_cast<uint32_t>(rec.teacher_attentions.size()));
    uint32_t flags = rec.valid_rows.empty() ? 0u : 1u;
    put_u32(out, flags);
    put_u32(out, 0u);
    for (int32_t v : rec.input_ids) put_i32(out, v);
    for (int32_t v : rec.labels) put_i32(out, v);
    if (!rec.valid_rows.empty()) put_bytes(out, rec.valid_rows.data(), rec.valid_rows.size());
    for (float v : rec.teacher_logits) put_f32(out, v);
    for (const auto& f : rec.teacher_features) {
        put_u32(out, f.layer_id);
        put_u32(out, f.rows);
        put_u32(out, f.cols);
        for (float v : f.values) put_f32(out, v);
    }
    for (const auto& a : rec.teacher_attentions) {
        put_u32(out, a.layer_id);
        put_u32(out, a.head);
        put_u32(out, a.rows);
        put_u32(out, a.cols);
        for (float v : a.values) put_f32(out, v);
    }
    return true;
}

bool encode_metadata(const std::map<std::string, std::string>& meta,
                     std::vector<uint8_t>& out) {
    put_u32(out, static_cast<uint32_t>(meta.size()));
    for (const auto& kv : meta) {
        put_u32(out, static_cast<uint32_t>(kv.first.size()));
        put_bytes(out, kv.first.data(), kv.first.size());
        put_u32(out, static_cast<uint32_t>(kv.second.size()));
        put_bytes(out, kv.second.data(), kv.second.size());
    }
    return true;
}

bool decode_metadata(Cursor& c, std::size_t end, std::map<std::string, std::string>& meta,
                     std::string* error) {
    if (end > c.size || end < c.pos) {
        if (error) *error = "trace cache: bad metadata bounds";
        return false;
    }
    uint32_t count = 0;
    if (!read_u32(c, count)) {
        if (error) *error = "trace cache: truncated metadata count";
        return false;
    }
    if (count > 65536) {
        if (error) *error = "trace cache: too many metadata entries";
        return false;
    }
    for (uint32_t i = 0; i < count; ++i) {
        uint32_t klen = 0, vlen = 0;
        if (!read_u32(c, klen) || klen > end - c.pos) {
            if (error) *error = "trace cache: truncated metadata key";
            return false;
        }
        std::string k(reinterpret_cast<const char*>(c.p + c.pos), klen);
        c.pos += klen;
        if (!read_u32(c, vlen) || vlen > end - c.pos) {
            if (error) *error = "trace cache: truncated metadata value";
            return false;
        }
        std::string v(reinterpret_cast<const char*>(c.p + c.pos), vlen);
        c.pos += vlen;
        meta[std::move(k)] = std::move(v);
    }
    if (c.pos != end) {
        if (error) *error = "trace cache: metadata size mismatch";
        return false;
    }
    return true;
}

bool parse_cache_header(const std::vector<uint8_t>& bytes, TraceCacheHeader& header,
                        std::size_t& payload_start, std::string* error) {
    auto fail = [&](const char* msg) {
        if (error) *error = msg;
        return false;
    };
    static const uint8_t kMagic[4] = {'Q', 'W', 'T', 'D'};
    if (bytes.size() < kTraceCacheHeaderSize) return fail("trace cache: truncated header");
    if (std::memcmp(bytes.data(), kMagic, 4) != 0) return fail("trace cache: bad magic");
    uint16_t major = get_u16(bytes.data() + 8);
    uint16_t minor = get_u16(bytes.data() + 10);
    uint32_t header_size = get_u32(bytes.data() + 12);
    if (major != 1u || minor != 0u) return fail("trace cache: unsupported version");
    if (header_size != kTraceCacheHeaderSize) return fail("trace cache: bad header size");
    header = TraceCacheHeader();
    header.version_major = major;
    header.version_minor = minor;
    header.record_count = get_u64(bytes.data() + 16);
    header.metadata_size = get_u64(bytes.data() + 24);
    header.payload_size = get_u64(bytes.data() + 32);
    header.payload_crc32c = get_u32(bytes.data() + 40);
    header.flags = get_u32(bytes.data() + 44);
    header.teacher_vocab = get_u32(bytes.data() + 48);
    header.hidden_size = get_u32(bytes.data() + 52);
    uint64_t reserved = get_u64(bytes.data() + 56);
    if (header.flags != 0 || reserved != 0) return fail("trace cache: nonzero reserved fields");
    if (header.metadata_size > header.payload_size) return fail("trace cache: metadata exceeds payload");
    if (header.payload_size > bytes.size() - kTraceCacheHeaderSize) {
        return fail("trace cache: truncated payload");
    }
    if (header.payload_size != bytes.size() - kTraceCacheHeaderSize) {
        return fail("trace cache: trailing or missing payload bytes");
    }
    const uint8_t* payload = bytes.data() + kTraceCacheHeaderSize;
    uint32_t crc = crc32c(payload, static_cast<std::size_t>(header.payload_size));
    if (crc != header.payload_crc32c) return fail("trace cache: payload CRC mismatch");
    payload_start = kTraceCacheHeaderSize;
    Cursor meta_cur{payload, static_cast<std::size_t>(header.metadata_size), 0};
    if (!decode_metadata(meta_cur, static_cast<std::size_t>(header.metadata_size),
                         header.metadata, error)) {
        return false;
    }
    return true;
}

}  // namespace

bool validate_trace_record(const TraceRecord& rec, std::string* error) {
    auto fail = [&](const char* msg) {
        if (error) *error = msg;
        return false;
    };
    if (rec.rows == 0 || rec.vocab == 0) return fail("trace record: rows and vocab must be > 0");
    if (rec.input_ids.size() != rec.rows) return fail("trace record: input_ids size != rows");
    if (rec.labels.size() != rec.rows) return fail("trace record: labels size != rows");
    if (!rec.valid_rows.empty() && rec.valid_rows.size() != rec.rows) {
        return fail("trace record: valid_rows size != rows");
    }
    uint64_t elems = 0;
    if (!checked_mul(rec.rows, rec.vocab, elems) ||
        rec.teacher_logits.size() != elems) {
        return fail("trace record: teacher_logits size != rows*vocab");
    }
    for (int32_t id : rec.input_ids) {
        if (id < 0) return fail("trace record: negative input id");
    }
    for (float v : rec.teacher_logits) {
        if (!std::isfinite(v)) return fail("trace record: non-finite teacher logit");
    }
    for (const auto& f : rec.teacher_features) {
        uint64_t n = 0;
        if (!checked_mul(f.rows, f.cols, n) || f.values.size() != n || f.rows == 0 ||
            f.cols == 0) {
            return fail("trace record: invalid feature map shape");
        }
        for (float v : f.values) {
            if (!std::isfinite(v)) return fail("trace record: non-finite feature value");
        }
    }
    for (const auto& a : rec.teacher_attentions) {
        uint64_t n = 0;
        if (!checked_mul(a.rows, a.cols, n) || a.values.size() != n || a.rows == 0 ||
            a.cols == 0) {
            return fail("trace record: invalid attention map shape");
        }
        for (float v : a.values) {
            if (!std::isfinite(v) || v < 0.0f) {
                return fail("trace record: invalid attention value");
            }
        }
    }
    return true;
}

bool serialize_trace_cache(const TraceCacheHeader& header_in,
                           const std::vector<TraceRecord>& records,
                           std::vector<uint8_t>& out, std::string* error) {
    if (header_in.flags != 0) {
        if (error) *error = "serialize_trace_cache: nonzero header flags";
        return false;
    }
    TraceCacheHeader header = header_in;
    if (header.version_major != 1 || header.version_minor != 0) {
        if (error) *error = "serialize_trace_cache: unsupported version";
        return false;
    }
    if (header.record_count != 0 && header.record_count != records.size()) {
        if (error) *error = "serialize_trace_cache: record_count mismatch";
        return false;
    }
    header.record_count = records.size();
    for (const auto& rec : records) {
        if (!validate_trace_record(rec, error)) return false;
        if (header.teacher_vocab == 0) header.teacher_vocab = rec.vocab;
        if (header.teacher_vocab != rec.vocab) {
            if (error) *error = "serialize_trace_cache: mixed vocabularies unsupported";
            return false;
        }
    }
    std::vector<uint8_t> meta;
    encode_metadata(header.metadata, meta);
    std::vector<uint8_t> payload;
    payload.reserve(meta.size() + records.size() * 64);
    payload.insert(payload.end(), meta.begin(), meta.end());
    for (const auto& rec : records) {
        if (!encode_trace_record(rec, payload, error)) return false;
    }
    header.metadata_size = meta.size();
    header.payload_size = payload.size();
    header.payload_crc32c = payload.empty()
                                ? 0u
                                : crc32c(payload.data(), payload.size());
    out.clear();
    out.reserve(kTraceCacheHeaderSize + payload.size());
    static const uint8_t kMagic[8] = {'Q', 'W', 'T', 'D', 1, 0, 0, 0};
    out.insert(out.end(), kMagic, kMagic + 8);
    put_u16(out, header.version_major);
    put_u16(out, header.version_minor);
    put_u32(out, static_cast<uint32_t>(kTraceCacheHeaderSize));
    put_u64(out, header.record_count);
    put_u64(out, header.metadata_size);
    put_u64(out, header.payload_size);
    put_u32(out, header.payload_crc32c);
    put_u32(out, header.flags);
    put_u32(out, header.teacher_vocab);
    put_u32(out, header.hidden_size);
    put_u64(out, 0);
    out.insert(out.end(), payload.begin(), payload.end());
    return true;
}

bool deserialize_trace_cache(const std::vector<uint8_t>& bytes,
                             TraceCacheHeader& header,
                             std::vector<TraceRecord>& records,
                             std::string* error) {
    std::size_t payload_start = 0;
    if (!parse_cache_header(bytes, header, payload_start, error)) return false;
    if (header.record_count > 100000000ULL) {
        if (error) *error = "trace cache: unreasonable record count";
        return false;
    }
    records.clear();
    std::size_t rec_start = payload_start + static_cast<std::size_t>(header.metadata_size);
    Cursor cur{bytes.data() + rec_start,
               static_cast<std::size_t>(header.payload_size - header.metadata_size), 0};
    records.reserve(static_cast<std::size_t>(header.record_count));
    for (uint64_t i = 0; i < header.record_count; ++i) {
        TraceRecord rec;
        if (!decode_trace_record(cur, rec, error)) return false;
        if (!validate_trace_record(rec, error)) return false;
        if (header.teacher_vocab != 0 && rec.vocab != header.teacher_vocab) {
            if (error) *error = "trace cache: record vocab mismatch";
            return false;
        }
        records.push_back(std::move(rec));
    }
    if (cur.pos != cur.size) {
        if (error) *error = "trace cache: payload has trailing bytes";
        return false;
    }
    return true;
}

bool save_trace_cache_file(const std::string& path,
                           const TraceCacheHeader& header,
                           const std::vector<TraceRecord>& records,
                           std::string* error) {
    std::vector<uint8_t> bytes;
    if (!serialize_trace_cache(header, records, bytes, error)) return false;
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    if (!out) {
        if (error) *error = "trace cache: cannot open file for writing";
        return false;
    }
    out.write(reinterpret_cast<const char*>(bytes.data()),
              static_cast<std::streamsize>(bytes.size()));
    if (!out) {
        if (error) *error = "trace cache: write failed";
        return false;
    }
    return true;
}

bool load_trace_cache_file(const std::string& path, TraceCacheHeader& header,
                           std::vector<TraceRecord>& records, std::string* error) {
    std::ifstream in(path, std::ios::binary);
    if (!in) {
        if (error) *error = "trace cache: cannot open file";
        return false;
    }
    in.seekg(0, std::ios::end);
    std::streamoff size = in.tellg();
    if (size < 0) {
        if (error) *error = "trace cache: cannot determine file size";
        return false;
    }
    in.seekg(0, std::ios::beg);
    std::vector<uint8_t> bytes(static_cast<std::size_t>(size));
    if (size > 0) {
        in.read(reinterpret_cast<char*>(bytes.data()), size);
        if (!in) {
            if (error) *error = "trace cache: read failed";
            return false;
        }
    }
    return deserialize_trace_cache(bytes, header, records, error);
}

TraceCacheWriter::TraceCacheWriter(uint32_t teacher_vocab, uint32_t hidden_size)
    : teacher_vocab_(teacher_vocab), hidden_size_(hidden_size) {}

void TraceCacheWriter::set_metadata(const std::string& key, const std::string& value) {
    metadata_[key] = value;
}

bool TraceCacheWriter::add_record(const TraceRecord& record, std::string* error) {
    if (!validate_trace_record(record, error)) return false;
    if (teacher_vocab_ == 0) teacher_vocab_ = record.vocab;
    if (teacher_vocab_ != record.vocab) {
        if (error) *error = "TraceCacheWriter: vocab mismatch";
        return false;
    }
    if (!encode_trace_record(record, record_bytes_, error)) return false;
    ++record_count_;
    return true;
}

bool TraceCacheWriter::finalize(std::vector<uint8_t>& out, std::string* error) const {
    TraceCacheHeader header;
    header.record_count = record_count_;
    header.flags = 0;
    header.teacher_vocab = teacher_vocab_;
    header.hidden_size = hidden_size_;
    header.metadata = metadata_;
    std::vector<uint8_t> meta;
    encode_metadata(metadata_, meta);
    std::vector<uint8_t> payload;
    payload.reserve(meta.size() + record_bytes_.size());
    payload.insert(payload.end(), meta.begin(), meta.end());
    payload.insert(payload.end(), record_bytes_.begin(), record_bytes_.end());
    header.metadata_size = meta.size();
    header.payload_size = payload.size();
    header.payload_crc32c = payload.empty() ? 0u : crc32c(payload.data(), payload.size());
    out.clear();
    out.reserve(kTraceCacheHeaderSize + payload.size());
    static const uint8_t kMagic[8] = {'Q', 'W', 'T', 'D', 1, 0, 0, 0};
    out.insert(out.end(), kMagic, kMagic + 8);
    put_u16(out, header.version_major);
    put_u16(out, header.version_minor);
    put_u32(out, static_cast<uint32_t>(kTraceCacheHeaderSize));
    put_u64(out, header.record_count);
    put_u64(out, header.metadata_size);
    put_u64(out, header.payload_size);
    put_u32(out, header.payload_crc32c);
    put_u32(out, header.flags);
    put_u32(out, header.teacher_vocab);
    put_u32(out, header.hidden_size);
    put_u64(out, 0);
    out.insert(out.end(), payload.begin(), payload.end());
    return true;
}

bool TraceCacheWriter::save_file(const std::string& path, std::string* error) const {
    std::vector<uint8_t> bytes;
    if (!finalize(bytes, error)) return false;
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    if (!out) {
        if (error) *error = "TraceCacheWriter: cannot open file";
        return false;
    }
    out.write(reinterpret_cast<const char*>(bytes.data()),
              static_cast<std::streamsize>(bytes.size()));
    if (!out) {
        if (error) *error = "TraceCacheWriter: write failed";
        return false;
    }
    return true;
}

void TraceCacheWriter::clear() {
    record_count_ = 0;
    metadata_.clear();
    payload_.clear();
    record_bytes_.clear();
}

bool TraceCacheReader::open(const std::vector<uint8_t>& bytes, std::string* error) {
    bytes_ = bytes;
    std::size_t payload_start = 0;
    if (!parse_cache_header(bytes_, header_, payload_start, error)) return false;
    record_start_ = payload_start + static_cast<std::size_t>(header_.metadata_size);
    offset_ = record_start_;
    read_ = 0;
    return true;
}

bool TraceCacheReader::open_file(const std::string& path, std::string* error) {
    std::ifstream in(path, std::ios::binary);
    if (!in) {
        if (error) *error = "TraceCacheReader: cannot open file";
        return false;
    }
    in.seekg(0, std::ios::end);
    std::streamoff size = in.tellg();
    if (size < 0) {
        if (error) *error = "TraceCacheReader: cannot determine size";
        return false;
    }
    in.seekg(0, std::ios::beg);
    std::vector<uint8_t> bytes(static_cast<std::size_t>(size));
    if (size > 0) {
        in.read(reinterpret_cast<char*>(bytes.data()), size);
        if (!in) {
            if (error) *error = "TraceCacheReader: read failed";
            return false;
        }
    }
    return open(bytes, error);
}

void TraceCacheReader::rewind() {
    offset_ = record_start_;
    read_ = 0;
}

bool TraceCacheReader::next(TraceRecord& out, std::string* error) {
    if (read_ >= header_.record_count) {
        if (error) *error = "TraceCacheReader: end of cache";
        return false;
    }
    if (offset_ > bytes_.size()) {
        if (error) *error = "TraceCacheReader: offset out of range";
        return false;
    }
    Cursor cur{bytes_.data() + offset_, bytes_.size() - offset_, 0};
    TraceRecord rec;
    if (!decode_trace_record(cur, rec, error)) return false;
    if (!validate_trace_record(rec, error)) return false;
    offset_ += cur.pos;
    ++read_;
    out = std::move(rec);
    return true;
}

bool TraceCacheReader::skip(uint64_t count, std::string* error) {
    for (uint64_t i = 0; i < count; ++i) {
        TraceRecord rec;
        if (!next(rec, error)) return false;
    }
    return true;
}

bool PortableTraceCacheV1::load(const std::string& path, TraceCacheHeader& header,
                                std::vector<TraceRecord>& records, std::string* error) {
    return load_trace_cache_file(path, header, records, error);
}

bool PortableTraceCacheV1::save(const std::string& path, const TraceCacheHeader& header,
                                const std::vector<TraceRecord>& records,
                                std::string* error) {
    return save_trace_cache_file(path, header, records, error);
}

bool pack_qbin_trace_sections(const TraceCacheHeader& header,
                              const std::vector<TraceRecord>& records,
                              QbinTraceSections& out, std::string* error) {
    std::vector<uint8_t> cache;
    if (!serialize_trace_cache(header, records, cache, error)) return false;
    if (cache.size() < kTraceCacheHeaderSize) {
        if (error) *error = "pack_qbin_trace_sections: cache image too small";
        return false;
    }
    const uint64_t metadata_size = get_u64(cache.data() + 24);
    const uint64_t payload_size = get_u64(cache.data() + 32);
    const uint64_t record_count = get_u64(cache.data() + 16);
    const uint32_t vocab = get_u32(cache.data() + 48);
    const uint32_t hidden = get_u32(cache.data() + 52);
    out = QbinTraceSections();
    out.data = cache;
    out.event_count = record_count;
    out.events.clear();
    out.events.reserve(static_cast<std::size_t>(record_count) * kTraceEventRecordSize);
    uint64_t total_tokens = 0;
    uint64_t offset = kTraceCacheHeaderSize + metadata_size;
    for (const auto& rec : records) {
        const uint64_t wire = record_wire_size(rec);
        if (offset + wire > cache.size()) {
            if (error) *error = "pack_qbin_trace_sections: record offset overflow";
            return false;
        }
        std::vector<uint8_t> ev;
        ev.reserve(kTraceEventRecordSize);
        put_u64(ev, rec.sample_id);
        put_u64(ev, rec.step);
        put_u32(ev, rec.rows);
        put_u32(ev, rec.vocab);
        put_u32(ev, rec.valid_rows.empty() ? 0u : 1u);
        put_u32(ev, 0u);
        put_u64(ev, offset);
        put_u64(ev, wire);
        put_u32(ev, crc32c(cache.data() + offset, static_cast<std::size_t>(wire)));
        put_u32(ev, 0u);
        put_u64(ev, 0u);
        out.events.insert(out.events.end(), ev.begin(), ev.end());
        offset += wire;
        total_tokens += rec.rows;
    }
    if (offset != kTraceCacheHeaderSize + payload_size) {
        if (error) *error = "pack_qbin_trace_sections: payload size mismatch";
        return false;
    }
    // TraceConfigRec (64 bytes).
    std::vector<uint8_t> cfg;
    cfg.reserve(kTraceConfigRecordSize);
    put_u32(cfg, 1u);
    put_u32(cfg, 0u);
    put_u32(cfg, vocab);
    put_u32(cfg, hidden);
    put_u64(cfg, record_count);
    put_u64(cfg, 0u);
    put_u64(cfg, total_tokens);
    put_u64(cfg, cache.size());
    put_u64(cfg, metadata_size);
    put_u64(cfg, 0u);
    std::copy(cfg.begin(), cfg.end(), out.config.begin());
    return true;
}

bool unpack_qbin_trace_sections(const QbinTraceSections& sections,
                                TraceCacheHeader& header,
                                std::vector<TraceRecord>& records,
                                std::string* error) {
    auto fail = [&](const char* msg) {
        if (error) *error = msg;
        return false;
    };
    if (sections.config.size() != kTraceConfigRecordSize) {
        return fail("unpack_qbin_trace_sections: bad config size");
    }
    const uint8_t* cfg = sections.config.data();
    uint32_t version = get_u32(cfg);
    uint32_t flags = get_u32(cfg + 4);
    uint64_t record_count = get_u64(cfg + 16);
    uint64_t data_size = get_u64(cfg + 40);
    uint64_t metadata_size = get_u64(cfg + 48);
    uint64_t reserved = get_u64(cfg + 56);
    if (version != 1u || flags != 0u || reserved != 0u) {
        return fail("unpack_qbin_trace_sections: unsupported config record");
    }
    if (sections.event_count != record_count) {
        return fail("unpack_qbin_trace_sections: event count mismatch");
    }
    if (sections.events.size() !=
        static_cast<std::size_t>(record_count) * kTraceEventRecordSize) {
        return fail("unpack_qbin_trace_sections: events size mismatch");
    }
    if (sections.data.size() != data_size) {
        return fail("unpack_qbin_trace_sections: data size mismatch");
    }
    if (sections.data.size() < kTraceCacheHeaderSize) {
        return fail("unpack_qbin_trace_sections: data too small");
    }
    if (metadata_size > sections.data.size() - kTraceCacheHeaderSize) {
        return fail("unpack_qbin_trace_sections: metadata out of range");
    }
    uint64_t expected_offset = kTraceCacheHeaderSize + metadata_size;
    for (uint64_t i = 0; i < record_count; ++i) {
        const uint8_t* ev = sections.events.data() + i * kTraceEventRecordSize;
        uint64_t offset = get_u64(ev + 32);
        uint64_t size = get_u64(ev + 40);
        uint32_t crc = get_u32(ev + 48);
        uint64_t ev_reserved = get_u64(ev + 56);
        if (get_u32(ev + 28) != 0u || get_u32(ev + 52) != 0u || ev_reserved != 0u) {
            return fail("unpack_qbin_trace_sections: nonzero event reserved field");
        }
        if (offset != expected_offset || offset > sections.data.size() ||
            size > sections.data.size() - offset) {
            return fail("unpack_qbin_trace_sections: event offset mismatch");
        }
        if (crc32c(sections.data.data() + offset, static_cast<std::size_t>(size)) != crc) {
            return fail("unpack_qbin_trace_sections: event CRC mismatch");
        }
        expected_offset += size;
    }
    return deserialize_trace_cache(sections.data, header, records, error);
}

}  // namespace qwan::train::distill
