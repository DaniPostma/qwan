#include "adapter_format.hpp"

#include "../checksum.hpp"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <limits>
#include <set>
#include <utility>

namespace qwan {
namespace train {
namespace adapters {

namespace {

uint32_t fbits(float f) {
    uint32_t bits = 0;
    std::memcpy(&bits, &f, sizeof(bits));
    return bits;
}

float bits_float(uint32_t bits) {
    float f = 0.0f;
    std::memcpy(&f, &bits, sizeof(f));
    return f;
}

bool finite_f(float v) { return std::isfinite(static_cast<double>(v)) != 0; }

void put_u32(std::vector<uint8_t>& b, std::size_t off, uint32_t v) {
    for (int i = 0; i < 4; ++i) {
        b[off + static_cast<std::size_t>(i)] =
            static_cast<uint8_t>((v >> (8 * i)) & 0xFFu);
    }
}

void put_u64(std::vector<uint8_t>& b, std::size_t off, uint64_t v) {
    for (int i = 0; i < 8; ++i) {
        b[off + static_cast<std::size_t>(i)] =
            static_cast<uint8_t>((v >> (8 * i)) & 0xFFu);
    }
}

void put_f32(std::vector<uint8_t>& b, std::size_t off, float v) {
    put_u32(b, off, fbits(v));
}

uint32_t get_u32(const uint8_t* p) {
    uint32_t v = 0;
    for (int i = 0; i < 4; ++i) {
        v |= static_cast<uint32_t>(p[i]) << (8 * i);
    }
    return v;
}

uint64_t get_u64(const uint8_t* p) {
    uint64_t v = 0;
    for (int i = 0; i < 8; ++i) {
        v |= static_cast<uint64_t>(p[i]) << (8 * i);
    }
    return v;
}

float get_f32(const uint8_t* p) { return bits_float(get_u32(p)); }

void append_u32(std::vector<uint8_t>& b, uint32_t v) {
    for (int i = 0; i < 4; ++i) {
        b.push_back(static_cast<uint8_t>((v >> (8 * i)) & 0xFFu));
    }
}

void append_f32(std::vector<uint8_t>& b, float v) { append_u32(b, fbits(v)); }

void pad64(std::vector<uint8_t>& b) {
    while ((b.size() & 63u) != 0) b.push_back(0);
}

bool set_err(std::string* error, const std::string& msg) {
    if (error) *error = msg;
    return false;
}

bool checked_mul(uint64_t a, uint64_t b, uint64_t& out) {
    if (a != 0 && b > std::numeric_limits<uint64_t>::max() / a) return false;
    out = a * b;
    return true;
}

uint64_t align64(uint64_t x) { return (x + 63ULL) & ~63ULL; }

struct StringRef {
    uint32_t off = 0;
    uint32_t len = 0;
};

StringRef add_string(std::vector<uint8_t>& blob, const std::string& s) {
    StringRef r;
    r.off = static_cast<uint32_t>(blob.size());
    r.len = static_cast<uint32_t>(s.size());
    blob.insert(blob.end(), s.begin(), s.end());
    return r;
}

struct TmpTarget {
    StringRef module;
    uint32_t a_off = 0;
    uint32_t b_off = 0;
    uint32_t a_crc = 0;
    uint32_t b_crc = 0;
    uint64_t a_elems = 0;
    uint64_t b_elems = 0;
};

struct TmpAdapter {
    StringRef name;
    StringRef description;
    StringRef tags;
    StringRef base_model;
    StringRef dataset;
    std::vector<TmpTarget> targets;
    uint64_t param_count = 0;
    uint64_t tensor_bytes = 0;
};

uint64_t target_a_bytes(const AdapterTarget& t, uint32_t rank) {
    return static_cast<uint64_t>(rank) * t.in_features * sizeof(float);
}

uint64_t target_b_bytes(const AdapterTarget& t, uint32_t rank) {
    return static_cast<uint64_t>(rank) * t.out_features * sizeof(float);
}

bool slice_ok(uint64_t off, uint64_t len, uint64_t total) {
    return off <= total && len <= total - off;
}

bool read_floats(const std::vector<uint8_t>& bytes, uint64_t off, uint64_t count,
                 std::vector<float>& out) {
    out.assign(static_cast<std::size_t>(count), 0.0f);
    for (uint64_t i = 0; i < count; ++i) {
        const uint32_t bits = get_u32(bytes.data() + off + i * 4);
        out[static_cast<std::size_t>(i)] = bits_float(bits);
        if (!finite_f(out[static_cast<std::size_t>(i)])) return false;
    }
    return true;
}

}  // namespace

bool encode_adapter_sections(const std::vector<Adapter>& adapters,
                             AdapterSectionSet& out, std::string* error) {
    out = AdapterSectionSet{};
    std::set<uint32_t> used_ids;
    std::vector<uint32_t> ids(adapters.size(), 0);
    uint32_t next_id = 1;
    for (std::size_t i = 0; i < adapters.size(); ++i) {
        if (!adapters[i].validate(error)) return false;
        uint32_t id = adapters[i].adapter_id();
        if (id == 0) {
            while (used_ids.count(next_id) != 0) ++next_id;
            id = next_id++;
        }
        if (id == 0 || !used_ids.insert(id).second) {
            return set_err(error, "adapter format: duplicate or zero adapter id");
        }
        ids[i] = id;
    }

    // 1. String blob.
    std::vector<uint8_t> string_blob;
    std::vector<TmpAdapter> tmp(adapters.size());
    uint64_t total_targets = 0;
    for (std::size_t i = 0; i < adapters.size(); ++i) {
        const Adapter& ad = adapters[i];
        TmpAdapter& ta = tmp[i];
        const std::string tags = join_tags(ad.metadata().tags);
        ta.name = add_string(string_blob, ad.metadata().name);
        ta.description = add_string(string_blob, ad.metadata().description);
        ta.tags = add_string(string_blob, tags);
        ta.base_model = add_string(string_blob, ad.metadata().base_model);
        ta.dataset = add_string(string_blob, ad.metadata().dataset);
        ta.targets.resize(ad.num_targets());
        for (std::size_t j = 0; j < ad.num_targets(); ++j) {
            const AdapterTarget& t = ad.target(j);
            uint64_t a_elems = 0, b_elems = 0;
            if (!checked_mul(ad.rank(), t.in_features, a_elems) ||
                !checked_mul(ad.rank(), t.out_features, b_elems)) {
                return set_err(error, "adapter format: target size overflow");
            }
            ta.targets[j].module = add_string(string_blob, t.module);
            ta.targets[j].a_elems = a_elems;
            ta.targets[j].b_elems = b_elems;
            ta.param_count += a_elems + b_elems;
            ta.tensor_bytes += (a_elems + b_elems) * sizeof(float);
        }
        total_targets += ad.num_targets();
    }
    if (string_blob.size() > std::numeric_limits<uint32_t>::max() ||
        total_targets > std::numeric_limits<uint32_t>::max()) {
        return set_err(error, "adapter format: string/target table exceeds u32");
    }

    // 2. Data section layout.
    std::vector<uint8_t> data(kAdapterDataHeaderBytes, 0);
    const uint32_t string_off = static_cast<uint32_t>(data.size());
    data.insert(data.end(), string_blob.begin(), string_blob.end());
    const uint32_t string_size = static_cast<uint32_t>(string_blob.size());
    pad64(data);
    const uint32_t target_table_off = static_cast<uint32_t>(data.size());
    const uint64_t target_table_bytes = total_targets * kTargetDescBytes;
    if (target_table_bytes > std::numeric_limits<uint32_t>::max()) {
        return set_err(error, "adapter format: target table too large");
    }
    data.resize(data.size() + static_cast<std::size_t>(target_table_bytes), 0);
    pad64(data);
    const uint64_t tensor_off = data.size();

    std::vector<uint8_t> target_records(static_cast<std::size_t>(target_table_bytes),
                                        0);
    std::size_t gtarget = 0;
    if (tensor_off > std::numeric_limits<uint32_t>::max()) {
        return set_err(error, "adapter format: data layout exceeds u32 offset");
    }
    for (std::size_t i = 0; i < adapters.size(); ++i) {
        const Adapter& ad = adapters[i];
        for (std::size_t j = 0; j < ad.num_targets(); ++j, ++gtarget) {
            const AdapterTarget& t = ad.target(j);
            TmpTarget& tt = tmp[i].targets[j];
            if (data.size() > std::numeric_limits<uint32_t>::max()) {
                return set_err(error, "adapter format: data payload exceeds 4 GiB");
            }
            tt.a_off = static_cast<uint32_t>(data.size());
            const std::size_t a_start = data.size();
            for (float v : t.a) append_f32(data, v);
            const std::size_t a_end = data.size();
            tt.a_crc = crc32c(data.data() + a_start, a_end - a_start);
            pad64(data);
            if (data.size() > std::numeric_limits<uint32_t>::max()) {
                return set_err(error, "adapter format: data payload exceeds 4 GiB");
            }
            tt.b_off = static_cast<uint32_t>(data.size());
            const std::size_t b_start = data.size();
            for (float v : t.b) append_f32(data, v);
            const std::size_t b_end = data.size();
            tt.b_crc = crc32c(data.data() + b_start, b_end - b_start);
            pad64(data);
            if (data.size() > std::numeric_limits<uint32_t>::max()) {
                return set_err(error, "adapter format: data payload exceeds 4 GiB");
            }

            std::vector<uint8_t>& rec = target_records;
            const std::size_t roff = gtarget * kTargetDescBytes;
            put_u32(rec, roff + 0, kAdapterPayloadVersion);
            put_u32(rec, roff + 4, kTargetDescBytes);
            put_u32(rec, roff + 8, tt.module.off);
            put_u32(rec, roff + 12, tt.module.len);
            put_u32(rec, roff + 16, static_cast<uint32_t>(t.in_features));
            put_u32(rec, roff + 20, static_cast<uint32_t>(t.out_features));
            put_u32(rec, roff + 24, ad.rank());
            put_u32(rec, roff + 28, 0);
            put_f32(rec, roff + 32, ad.alpha());
            put_f32(rec, roff + 36, ad.scale());
            put_u32(rec, roff + 40, tt.a_off);
            put_u32(rec, roff + 44, tt.b_off);
            put_u32(rec, roff + 48, tt.a_crc);
            put_u32(rec, roff + 52, tt.b_crc);
            put_u64(rec, roff + 56, 0);
        }
    }
    if (!target_records.empty()) {
        std::memcpy(data.data() + target_table_off, target_records.data(),
                    target_records.size());
    }
    const uint64_t tensor_size = data.size() - tensor_off;
    if (data.size() > std::numeric_limits<uint32_t>::max()) {
        return set_err(error, "adapter format: data payload exceeds 4 GiB");
    }
    const uint32_t string_crc = crc32c(string_blob.data(), string_blob.size());
    const uint32_t target_crc =
        crc32c(target_records.data(), target_records.size());
    const uint32_t tensor_crc = crc32c(data.data() + tensor_off, tensor_size);

    // 3. Data header.
    put_u32(data, 0, kAdapterConfigMagic);
    put_u32(data, 4, kAdapterPayloadVersion);
    put_u32(data, 8, kAdapterDataHeaderBytes);
    put_u32(data, 12, string_off);
    put_u32(data, 16, string_size);
    put_u32(data, 20, target_table_off);
    put_u32(data, 24, static_cast<uint32_t>(total_targets));
    put_u32(data, 28, kTargetDescBytes);
    put_u64(data, 32, tensor_off);
    put_u64(data, 40, tensor_size);
    put_u32(data, 48, string_crc);
    put_u32(data, 52, target_crc);
    put_u32(data, 56, tensor_crc);
    put_u32(data, 60, 0);

    // 4. Directory records.
    out.directory.assign(adapters.size() * kAdapterDescBytes, 0);
    uint64_t all_params = 0;
    uint32_t max_rank = 0;
    float first_alpha = 0.0f;
    for (std::size_t i = 0; i < adapters.size(); ++i) {
        const Adapter& ad = adapters[i];
        const TmpAdapter& ta = tmp[i];
        const std::size_t off = i * kAdapterDescBytes;
        put_u32(out.directory, off + 0, kAdapterPayloadVersion);
        put_u32(out.directory, off + 4, kAdapterDescBytes);
        put_u32(out.directory, off + 8, ids[i]);
        put_u32(out.directory, off + 12, static_cast<uint32_t>(AdapterKind::LoRA));
        put_u32(out.directory, off + 16, ad.enabled() ? 1u : 0u);
        put_u32(out.directory, off + 20, ta.name.off);
        put_u32(out.directory, off + 24, ta.name.len);
        put_u32(out.directory, off + 28, ta.description.off);
        put_u32(out.directory, off + 32, ta.description.len);
        put_u32(out.directory, off + 36, ta.tags.off);
        put_u32(out.directory, off + 40, ta.tags.len);
        put_u32(out.directory, off + 44, ta.base_model.off);
        put_u32(out.directory, off + 48, ta.base_model.len);
        put_u32(out.directory, off + 52, ta.dataset.off);
        put_u32(out.directory, off + 56, ta.dataset.len);
        put_u32(out.directory, off + 60, static_cast<uint32_t>(ad.num_targets()));
        // Compute target offset by accumulating per-adapter target counts.
        uint64_t prior = 0;
        for (std::size_t k = 0; k < i; ++k) prior += adapters[k].num_targets();
        const uint64_t target_off_val =
            static_cast<uint64_t>(target_table_off) + prior * kTargetDescBytes;
        if (target_off_val > std::numeric_limits<uint32_t>::max()) {
            return set_err(error, "adapter format: target table offset overflow");
        }
        put_u32(out.directory, off + 64, static_cast<uint32_t>(target_off_val));
        put_u32(out.directory, off + 68, ad.rank());
        put_f32(out.directory, off + 72, ad.alpha());
        put_f32(out.directory, off + 76, ad.dropout());
        put_u64(out.directory, off + 80, ta.param_count);
        put_u64(out.directory, off + 88, ad.metadata().trained_steps);
        put_u64(out.directory, off + 96, ad.metadata().created_unix);
        put_u64(out.directory, off + 104, ta.tensor_bytes);
        put_u64(out.directory, off + 112, 0);
        put_u64(out.directory, off + 120, 0);
        all_params += ta.param_count;
        if (ad.rank() > max_rank) max_rank = ad.rank();
        if (i == 0) first_alpha = ad.alpha();
    }

    // 5. Config record.
    out.config.assign(kAdapterConfigBytes, 0);
    put_u32(out.config, 0, kAdapterPayloadVersion);
    put_u32(out.config, 4, kAdapterConfigBytes);
    put_u32(out.config, 8, static_cast<uint32_t>(adapters.size()));
    put_u32(out.config, 12, max_rank);
    put_f32(out.config, 16, first_alpha);
    put_u32(out.config, 20, 0);
    put_u64(out.config, 24, data.size());
    put_u32(out.config, 32, crc32c(data.data(), data.size()));
    put_u32(out.config, 36, string_off);
    put_u32(out.config, 40, string_size);
    put_u32(out.config, 44, string_crc);
    put_u32(out.config, 48, target_table_off);
    put_u32(out.config, 52, static_cast<uint32_t>(total_targets));
    put_u64(out.config, 56, all_params);

    out.data = std::move(data);
    out.adapter_count = static_cast<uint32_t>(adapters.size());
    out.payload_version = kAdapterPayloadVersion;
    if (error) error->clear();
    return true;
}

bool decode_adapter_sections(const AdapterSectionSet& sections,
                             std::vector<Adapter>& out_adapters,
                             std::string* error) {
    out_adapters.clear();
    const std::vector<uint8_t>& cfg = sections.config;
    const std::vector<uint8_t>& dir = sections.directory;
    const std::vector<uint8_t>& data = sections.data;
    if (cfg.size() != kAdapterConfigBytes) {
        return set_err(error, "adapter format: config section must be 64 bytes");
    }
    if (dir.size() % kAdapterDescBytes != 0) {
        return set_err(error, "adapter format: directory size not a multiple of 128");
    }
    if (data.size() < kAdapterDataHeaderBytes) {
        return set_err(error, "adapter format: data section too small");
    }
    if (get_u32(cfg.data() + 0) != kAdapterPayloadVersion) {
        return set_err(error, "adapter format: unsupported config payload version");
    }
    if (get_u32(cfg.data() + 4) != kAdapterConfigBytes) {
        return set_err(error, "adapter format: config record_bytes mismatch");
    }
    const uint32_t adapter_count = get_u32(cfg.data() + 8);
    if (adapter_count != dir.size() / kAdapterDescBytes) {
        return set_err(error, "adapter format: adapter count does not match directory");
    }
    if (get_u32(cfg.data() + 20) != 0) {
        return set_err(error, "adapter format: nonzero config flags");
    }
    if (get_u64(cfg.data() + 24) != data.size()) {
        return set_err(error, "adapter format: data size mismatch");
    }
    if (get_u32(cfg.data() + 32) != crc32c(data.data(), data.size())) {
        return set_err(error, "adapter format: data CRC32C mismatch");
    }

    // Data header validation.
    if (get_u32(data.data() + 0) != kAdapterConfigMagic) {
        return set_err(error, "adapter format: bad data header magic");
    }
    if (get_u32(data.data() + 4) != kAdapterPayloadVersion) {
        return set_err(error, "adapter format: unsupported data header version");
    }
    if (get_u32(data.data() + 8) != kAdapterDataHeaderBytes ||
        get_u32(data.data() + 28) != kTargetDescBytes ||
        get_u32(data.data() + 60) != 0) {
        return set_err(error, "adapter format: invalid data header fields");
    }
    const uint32_t string_off = get_u32(data.data() + 12);
    const uint32_t string_size = get_u32(data.data() + 16);
    const uint32_t target_off = get_u32(data.data() + 20);
    const uint32_t target_count = get_u32(data.data() + 24);
    const uint64_t tensor_off = get_u64(data.data() + 32);
    const uint64_t tensor_size = get_u64(data.data() + 40);
    if (string_off != kAdapterDataHeaderBytes ||
        get_u32(cfg.data() + 36) != string_off ||
        get_u32(cfg.data() + 40) != string_size ||
        get_u32(cfg.data() + 44) != get_u32(data.data() + 48) ||
        get_u32(cfg.data() + 48) != target_off ||
        get_u32(cfg.data() + 52) != target_count) {
        return set_err(error, "adapter format: config/data header disagree");
    }
    if (!slice_ok(string_off, string_size, data.size()) ||
        !slice_ok(target_off, static_cast<uint64_t>(target_count) * kTargetDescBytes,
                  data.size()) ||
        tensor_off > data.size() || !slice_ok(tensor_off, tensor_size, data.size()) ||
        tensor_off + tensor_size != data.size() ||
        (string_off % 64u) != 0 || (target_off % 64u) != 0 ||
        (tensor_off % 64u) != 0) {
        return set_err(error, "adapter format: invalid data region layout");
    }
    const uint8_t* strings = data.data() + string_off;
    const uint8_t* targets_ptr = data.data() + target_off;
    if (get_u32(data.data() + 48) != crc32c(strings, string_size)) {
        return set_err(error, "adapter format: string blob CRC32C mismatch");
    }
    if (get_u32(data.data() + 52) !=
        crc32c(targets_ptr, static_cast<std::size_t>(target_count) * kTargetDescBytes)) {
        return set_err(error, "adapter format: target table CRC32C mismatch");
    }
    if (get_u32(data.data() + 56) != crc32c(data.data() + tensor_off, tensor_size)) {
        return set_err(error, "adapter format: tensor blob CRC32C mismatch");
    }
    // Check zero padding between header/string/target/tensor regions.
    for (std::size_t p = kAdapterDataHeaderBytes + string_size;
         p < target_off && p < data.size(); ++p) {
        if (data[p] != 0) {
            return set_err(error, "adapter format: nonzero padding before target table");
        }
    }
    for (std::size_t p = static_cast<std::size_t>(target_off) +
                         static_cast<std::size_t>(target_count) * kTargetDescBytes;
         p < tensor_off && p < data.size(); ++p) {
        if (data[p] != 0) {
            return set_err(error, "adapter format: nonzero padding before tensor blob");
        }
    }

    auto get_string = [&](uint32_t off, uint32_t len, std::string& out) -> bool {
        if (len == 0) {
            out.clear();
            return true;
        }
        if (!slice_ok(off, len, string_size)) {
            return set_err(error, "adapter format: string slice out of bounds");
        }
        // Offsets/lengths use 0/0 for empty; non-empty must start inside blob.
        out.assign(reinterpret_cast<const char*>(strings + off), len);
        return true;
    };

    std::set<uint32_t> seen_ids;
    std::vector<std::pair<uint64_t, uint64_t>> target_ranges;
    std::vector<std::pair<uint64_t, uint64_t>> tensor_ranges;
    uint64_t summed_targets = 0;
    uint64_t summed_params = 0;

    for (uint32_t i = 0; i < adapter_count; ++i) {
        const uint8_t* rec = dir.data() + static_cast<std::size_t>(i) * kAdapterDescBytes;
        if (get_u32(rec + 0) != kAdapterPayloadVersion ||
            get_u32(rec + 4) != kAdapterDescBytes) {
            return set_err(error, "adapter format: bad directory record version/size");
        }
        const uint32_t id = get_u32(rec + 8);
        if (id == 0 || !seen_ids.insert(id).second) {
            return set_err(error, "adapter format: duplicate or zero adapter id");
        }
        if (get_u32(rec + 12) != static_cast<uint32_t>(AdapterKind::LoRA)) {
            return set_err(error, "adapter format: unsupported adapter kind");
        }
        const uint32_t flags = get_u32(rec + 16);
        if ((flags & ~1u) != 0) {
            return set_err(error, "adapter format: unknown adapter flags");
        }
        if (get_u64(rec + 112) != 0 || get_u64(rec + 120) != 0) {
            return set_err(error, "adapter format: nonzero reserved descriptor fields");
        }
        AdapterMetadata meta;
        std::string joined_tags;
        if (!get_string(get_u32(rec + 20), get_u32(rec + 24), meta.name) ||
            !get_string(get_u32(rec + 28), get_u32(rec + 32), meta.description) ||
            !get_string(get_u32(rec + 36), get_u32(rec + 40), joined_tags) ||
            !get_string(get_u32(rec + 44), get_u32(rec + 48), meta.base_model) ||
            !get_string(get_u32(rec + 52), get_u32(rec + 56), meta.dataset)) {
            return false;
        }
        if (!split_tags(joined_tags, meta.tags, error)) return false;
        meta.trained_steps = get_u64(rec + 88);
        meta.created_unix = get_u64(rec + 96);
        const uint32_t rank = get_u32(rec + 68);
        const float alpha = get_f32(rec + 72);
        const float dropout = get_f32(rec + 76);
        const uint32_t tcount = get_u32(rec + 60);
        const uint32_t toff = get_u32(rec + 64);
        const uint64_t desc_params = get_u64(rec + 80);
        const uint64_t desc_tbytes = get_u64(rec + 104);
        if (toff % 64u != 0 || toff < target_off ||
            !slice_ok(toff, static_cast<uint64_t>(tcount) * kTargetDescBytes,
                      target_off + static_cast<uint64_t>(target_count) * kTargetDescBytes)) {
            return set_err(error, "adapter format: target descriptor range invalid");
        }
        target_ranges.emplace_back(toff, static_cast<uint64_t>(tcount) * kTargetDescBytes);
        summed_targets += tcount;

        Adapter ad;
        if (!ad.configure(meta, rank, alpha, dropout, error)) return false;
        ad.set_adapter_id(id);
        ad.set_enabled((flags & 1u) != 0);
        uint64_t calc_params = 0;
        uint64_t calc_tbytes = 0;
        std::set<std::string> used_modules;
        for (uint32_t j = 0; j < tcount; ++j) {
            const uint8_t* tr = data.data() + static_cast<std::size_t>(toff) +
                                static_cast<std::size_t>(j) * kTargetDescBytes;
            if (get_u32(tr + 0) != kAdapterPayloadVersion ||
                get_u32(tr + 4) != kTargetDescBytes) {
                return set_err(error, "adapter format: bad target record version/size");
            }
            if (get_u32(tr + 28) != 0 || get_u64(tr + 56) != 0) {
                return set_err(error, "adapter format: nonzero target flags/reserved");
            }
            AdapterTarget t;
            std::string module;
            if (!get_string(get_u32(tr + 8), get_u32(tr + 12), module)) return false;
            if (module.empty()) {
                return set_err(error, "adapter format: empty target module name");
            }
            if (!used_modules.insert(module).second) {
                return set_err(error, "adapter format: duplicate target module");
            }
            t.module = module;
            t.in_features = get_u32(tr + 16);
            t.out_features = get_u32(tr + 20);
            const uint32_t trank = get_u32(tr + 24);
            if (t.in_features == 0 || t.out_features == 0 || trank == 0 ||
                trank != rank) {
                return set_err(error, "adapter format: invalid target dimensions/rank");
            }
            const float talpha = get_f32(tr + 32);
            const float tscale = get_f32(tr + 36);
            if (!finite_f(talpha) || talpha != alpha || !finite_f(tscale)) {
                return set_err(error, "adapter format: target alpha/scale mismatch");
            }
            const float expected_scale = alpha / static_cast<float>(rank);
            const float tol = 1.0e-5f * (std::fabs(expected_scale) + 1.0f);
            if (std::fabs(tscale - expected_scale) > tol) {
                return set_err(error, "adapter format: target scale mismatch");
            }
            uint64_t a_elems = 0, b_elems = 0;
            if (!checked_mul(rank, t.in_features, a_elems) ||
                !checked_mul(rank, t.out_features, b_elems)) {
                return set_err(error, "adapter format: target element overflow");
            }
            if (a_elems > std::numeric_limits<uint64_t>::max() / sizeof(float) ||
                b_elems > std::numeric_limits<uint64_t>::max() / sizeof(float)) {
                return set_err(error, "adapter format: target byte size overflow");
            }
            const uint64_t a_bytes = a_elems * sizeof(float);
            const uint64_t b_bytes = b_elems * sizeof(float);
            const uint64_t a_off = get_u32(tr + 40);
            const uint64_t b_off = get_u32(tr + 44);
            if (a_off % 64u != 0 || b_off % 64u != 0 || a_off < tensor_off ||
                b_off < tensor_off || !slice_ok(a_off, a_bytes, tensor_off + tensor_size) ||
                !slice_ok(b_off, b_bytes, tensor_off + tensor_size)) {
                return set_err(error, "adapter format: target tensor range invalid");
            }
            if (get_u32(tr + 48) !=
                crc32c(data.data() + a_off, static_cast<std::size_t>(a_bytes))) {
                return set_err(error, "adapter format: A matrix CRC32C mismatch");
            }
            if (get_u32(tr + 52) !=
                crc32c(data.data() + b_off, static_cast<std::size_t>(b_bytes))) {
                return set_err(error, "adapter format: B matrix CRC32C mismatch");
            }
            if (!read_floats(data, a_off, a_elems, t.a) ||
                !read_floats(data, b_off, b_elems, t.b)) {
                return set_err(error, "adapter format: non-finite adapter tensor value");
            }
            t.grad_a.assign(t.a.size(), 0.0f);
            t.grad_b.assign(t.b.size(), 0.0f);
            tensor_ranges.emplace_back(a_off, a_bytes);
            tensor_ranges.emplace_back(b_off, b_bytes);
            calc_params += a_elems + b_elems;
            calc_tbytes += a_bytes + b_bytes;
            ad.targets().push_back(std::move(t));
        }
        if (calc_params != desc_params || calc_tbytes != desc_tbytes) {
            return set_err(error, "adapter format: descriptor parameter/tensor count mismatch");
        }
        summed_params += calc_params;
        if (!ad.validate(error)) return false;
        out_adapters.push_back(std::move(ad));
    }
    if (summed_targets != target_count || summed_params != get_u64(cfg.data() + 56)) {
        return set_err(error, "adapter format: aggregate target/parameter count mismatch");
    }
    // Target descriptor ranges must not overlap.
    std::sort(target_ranges.begin(), target_ranges.end());
    for (std::size_t i = 1; i < target_ranges.size(); ++i) {
        if (target_ranges[i].first <
            target_ranges[i - 1].first + target_ranges[i - 1].second) {
            return set_err(error, "adapter format: overlapping target descriptors");
        }
    }
    // Tensor ranges must not overlap.
    std::sort(tensor_ranges.begin(), tensor_ranges.end());
    for (std::size_t i = 1; i < tensor_ranges.size(); ++i) {
        if (tensor_ranges[i].first <
            tensor_ranges[i - 1].first + tensor_ranges[i - 1].second) {
            return set_err(error, "adapter format: overlapping adapter tensors");
        }
    }
    if (sections.payload_version != kAdapterPayloadVersion ||
        (sections.adapter_count != 0 && sections.adapter_count != adapter_count)) {
        return set_err(error, "adapter format: section set metadata mismatch");
    }
    if (error) error->clear();
    return true;
}

bool serialize_adapter_bundle(const std::vector<Adapter>& adapters,
                              std::vector<uint8_t>& out, std::string* error) {
    AdapterSectionSet sec;
    if (!encode_adapter_sections(adapters, sec, error)) return false;
    const uint64_t cfg_sz = sec.config.size();
    const uint64_t dir_sz = sec.directory.size();
    const uint64_t data_sz = sec.data.size();
    if (cfg_sz > std::numeric_limits<uint32_t>::max() ||
        dir_sz > std::numeric_limits<uint32_t>::max() ||
        data_sz > std::numeric_limits<uint32_t>::max()) {
        return set_err(error, "adapter format: artifact section too large");
    }
    out.assign(kAdapterArtifactHeaderBytes, 0);
    std::memcpy(out.data(), kAdapterArtifactMagic, 8);
    put_u32(out, 8, 1);
    put_u32(out, 12, kAdapterArtifactHeaderBytes);
    put_u32(out, 16, 3);
    put_u32(out, 20, sec.adapter_count);
    put_u64(out, 24, cfg_sz);
    put_u64(out, 32, dir_sz);
    put_u64(out, 40, data_sz);
    put_u32(out, 48, crc32c(sec.config.data(), sec.config.size()));
    put_u32(out, 52, crc32c(sec.directory.data(), sec.directory.size()));
    put_u32(out, 56, crc32c(sec.data.data(), sec.data.size()));
    put_u32(out, 60, 0);
    out.insert(out.end(), sec.config.begin(), sec.config.end());
    out.insert(out.end(), sec.directory.begin(), sec.directory.end());
    out.insert(out.end(), sec.data.begin(), sec.data.end());
    if (error) error->clear();
    return true;
}

bool deserialize_adapter_bundle(const std::vector<uint8_t>& bytes,
                                std::vector<Adapter>& out_adapters,
                                std::string* error) {
    out_adapters.clear();
    if (bytes.size() < kAdapterArtifactHeaderBytes) {
        return set_err(error, "adapter format: artifact shorter than header");
    }
    if (std::memcmp(bytes.data(), kAdapterArtifactMagic, 8) != 0) {
        return set_err(error, "adapter format: bad artifact magic");
    }
    if (get_u32(bytes.data() + 8) != 1 ||
        get_u32(bytes.data() + 12) != kAdapterArtifactHeaderBytes ||
        get_u32(bytes.data() + 16) != 3 || get_u32(bytes.data() + 60) != 0) {
        return set_err(error, "adapter format: invalid artifact header");
    }
    const uint32_t adapter_count = get_u32(bytes.data() + 20);
    const uint64_t cfg_sz = get_u64(bytes.data() + 24);
    const uint64_t dir_sz = get_u64(bytes.data() + 32);
    const uint64_t data_sz = get_u64(bytes.data() + 40);
    uint64_t total = kAdapterArtifactHeaderBytes;
    if (!checked_mul(1, cfg_sz, total) ||
        cfg_sz > std::numeric_limits<uint64_t>::max() - total) {
        return set_err(error, "adapter format: artifact size overflow");
    }
    total += cfg_sz;
    if (dir_sz > std::numeric_limits<uint64_t>::max() - total) {
        return set_err(error, "adapter format: artifact size overflow");
    }
    total += dir_sz;
    if (data_sz > std::numeric_limits<uint64_t>::max() - total) {
        return set_err(error, "adapter format: artifact size overflow");
    }
    total += data_sz;
    if (total != bytes.size()) {
        return set_err(error, "adapter format: artifact size mismatch");
    }
    AdapterSectionSet sec;
    const uint8_t* base = bytes.data() + kAdapterArtifactHeaderBytes;
    sec.config.assign(base, base + cfg_sz);
    sec.directory.assign(base + cfg_sz, base + cfg_sz + dir_sz);
    sec.data.assign(base + cfg_sz + dir_sz, base + cfg_sz + dir_sz + data_sz);
    sec.adapter_count = adapter_count;
    sec.payload_version = kAdapterPayloadVersion;
    if (get_u32(bytes.data() + 48) != crc32c(sec.config.data(), sec.config.size())) {
        return set_err(error, "adapter format: artifact config CRC32C mismatch");
    }
    if (get_u32(bytes.data() + 52) !=
        crc32c(sec.directory.data(), sec.directory.size())) {
        return set_err(error, "adapter format: artifact directory CRC32C mismatch");
    }
    if (get_u32(bytes.data() + 56) != crc32c(sec.data.data(), sec.data.size())) {
        return set_err(error, "adapter format: artifact data CRC32C mismatch");
    }
    if (!decode_adapter_sections(sec, out_adapters, error)) return false;
    if (out_adapters.size() != adapter_count) {
        out_adapters.clear();
        return set_err(error, "adapter format: artifact adapter count mismatch");
    }
    if (error) error->clear();
    return true;
}

bool save_adapter_file(const std::string& path,
                       const std::vector<Adapter>& adapters,
                       std::string* error) {
    std::vector<uint8_t> bytes;
    if (!serialize_adapter_bundle(adapters, bytes, error)) return false;
    const std::string tmp = path + ".tmp";
    {
        std::ofstream ofs(tmp, std::ios::binary | std::ios::trunc);
        if (!ofs) return set_err(error, "adapter format: cannot open temp file '" + tmp + "'");
        ofs.write(reinterpret_cast<const char*>(bytes.data()),
                  static_cast<std::streamsize>(bytes.size()));
        if (!ofs) {
            return set_err(error, "adapter format: failed writing '" + tmp + "'");
        }
    }
    if (std::rename(tmp.c_str(), path.c_str()) != 0) {
        std::remove(tmp.c_str());
        return set_err(error, "adapter format: failed to rename temp file to '" + path + "'");
    }
    if (error) error->clear();
    return true;
}

bool load_adapter_file(const std::string& path,
                       std::vector<Adapter>& out_adapters,
                       std::string* error) {
    std::ifstream ifs(path, std::ios::binary);
    if (!ifs) return set_err(error, "adapter format: cannot open '" + path + "'");
    ifs.seekg(0, std::ios::end);
    const std::streamoff len = ifs.tellg();
    if (len < 0) return set_err(error, "adapter format: cannot size '" + path + "'");
    ifs.seekg(0, std::ios::beg);
    std::vector<uint8_t> bytes(static_cast<std::size_t>(len));
    if (len > 0) {
        ifs.read(reinterpret_cast<char*>(bytes.data()), len);
        if (!ifs) return set_err(error, "adapter format: failed reading '" + path + "'");
    }
    return deserialize_adapter_bundle(bytes, out_adapters, error);
}

}  // namespace adapters
}  // namespace train
}  // namespace qwan
