#include "fastweight_qbin_v3.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>
#include <utility>

namespace qwan::train::fastweights {

namespace {

constexpr uint32_t kBlobMagic = 0x31445746u;  // "FWD1" little-endian
constexpr uint32_t kBlobVersion = 1;
constexpr uint32_t kBlobFlagHasVelocity = 1u << 0;
constexpr uint32_t kBlobFlagHasName = 1u << 1;

bool fail(FastWeightError* err, const char* code, const std::string& msg) {
    if (err != nullptr) {
        err->code = code;
        err->message = msg;
    }
    return false;
}

void put_u32(std::vector<uint8_t>& out, std::size_t off, uint32_t v) {
    out[off + 0] = static_cast<uint8_t>(v & 0xFFu);
    out[off + 1] = static_cast<uint8_t>((v >> 8) & 0xFFu);
    out[off + 2] = static_cast<uint8_t>((v >> 16) & 0xFFu);
    out[off + 3] = static_cast<uint8_t>((v >> 24) & 0xFFu);
}

void put_u64(std::vector<uint8_t>& out, std::size_t off, uint64_t v) {
    for (int i = 0; i < 8; ++i) {
        out[off + static_cast<std::size_t>(i)] =
            static_cast<uint8_t>((v >> (8 * i)) & 0xFFu);
    }
}

void put_f32(std::vector<uint8_t>& out, std::size_t off, float v) {
    uint32_t bits = 0;
    std::memcpy(&bits, &v, sizeof(bits));
    put_u32(out, off, bits);
}

uint32_t get_u32(const std::vector<uint8_t>& in, std::size_t off) {
    return static_cast<uint32_t>(in[off + 0]) |
           (static_cast<uint32_t>(in[off + 1]) << 8) |
           (static_cast<uint32_t>(in[off + 2]) << 16) |
           (static_cast<uint32_t>(in[off + 3]) << 24);
}

uint64_t get_u64(const std::vector<uint8_t>& in, std::size_t off) {
    uint64_t v = 0;
    for (int i = 0; i < 8; ++i) {
        v |= static_cast<uint64_t>(in[off + static_cast<std::size_t>(i)]) << (8 * i);
    }
    return v;
}

float get_f32(const std::vector<uint8_t>& in, std::size_t off) {
    const uint32_t bits = get_u32(in, off);
    float v = 0.0f;
    std::memcpy(&v, &bits, sizeof(v));
    return v;
}

void append_u32(std::vector<uint8_t>& out, uint32_t v) {
    out.push_back(static_cast<uint8_t>(v & 0xFFu));
    out.push_back(static_cast<uint8_t>((v >> 8) & 0xFFu));
    out.push_back(static_cast<uint8_t>((v >> 16) & 0xFFu));
    out.push_back(static_cast<uint8_t>((v >> 24) & 0xFFu));
}

void append_f32(std::vector<uint8_t>& out, float v) {
    uint32_t bits = 0;
    std::memcpy(&bits, &v, sizeof(bits));
    append_u32(out, bits);
}

bool valid_enum_u32(uint32_t v, uint32_t max_inclusive) { return v <= max_inclusive; }

bool fits_add(std::size_t a, std::size_t b) {
    return a <= std::numeric_limits<std::size_t>::max() - b;
}

void finalize_section(FastWeightSectionPayload& s) {
    s.crc32c = fastweight_crc32c(s.payload.data(), s.payload.size());
    s.crc32 = fastweight_crc32(s.payload.data(), s.payload.size());
}

std::vector<uint8_t> encode_config_record(const FastWeightBundle& bundle) {
    const FastWeightConfig& cfg = bundle.config;
    std::vector<uint8_t> rec(kFastWeightConfigRecordSize, 0);
    put_u32(rec, 0, 1);  // record schema version
    uint32_t flags = 0;
    if (cfg.default_mode == FastWeightMode::Persisted) flags |= ConfigFlagDefaultPersisted;
    if (cfg.serialize_ephemeral) flags |= ConfigFlagSerializeEphemeral;
    if (cfg.strict_validation) flags |= ConfigFlagStrictValidation;
    if (cfg.reset_ephemeral_on_session_end) {
        flags |= ConfigFlagResetEphemeralOnSessionEnd;
    }
    put_u32(rec, 4, flags);
    put_u32(rec, 8, static_cast<uint32_t>(bundle.entries.size()));
    put_u32(rec, 12, cfg.max_entries);
    put_u32(rec, 16, static_cast<uint32_t>(cfg.default_rule));
    put_u32(rec, 20, static_cast<uint32_t>(cfg.default_write_head));
    put_u32(rec, 24, static_cast<uint32_t>(cfg.default_read_head));
    put_u32(rec, 28, static_cast<uint32_t>(cfg.default_reset_policy));
    put_f32(rec, 32, cfg.default_lr);
    put_f32(rec, 36, cfg.default_decay);
    put_f32(rec, 40, cfg.default_momentum);
    put_f32(rec, 44, cfg.default_temperature);
    put_f32(rec, 48, cfg.default_gate_bias);
    put_f32(rec, 52, cfg.default_norm_bound);
    put_u32(rec, 56, cfg.default_hidden_dim);
    put_u32(rec, 60, cfg.default_rank);
    return rec;
}

struct EncodedEntry {
    std::vector<uint8_t> directory_record;
    std::vector<uint8_t> blob;
    uint64_t offset = 0;
};

bool encode_one_entry(const FastWeightEntry& entry, bool include_names,
                      uint64_t data_offset, EncodedEntry& out, FastWeightError* error) {
    const FastWeightEntryConfig& ecfg = entry.config();
    const std::size_t param_n = entry.parameter_count();
    if (entry.parameters().size() != param_n) {
        return fail(error, "bad_fast_weight_bundle", "entry parameter size mismatch");
    }
    const bool has_vel = !entry.velocity().empty();
    const std::size_t vel_n = entry.velocity().size();
    const bool has_name = include_names && !ecfg.name.empty();
    const std::size_t name_len = has_name ? ecfg.name.size() : 0;
    if (name_len > std::numeric_limits<uint32_t>::max()) {
        return fail(error, "bad_fast_weight_bundle", "entry name too long");
    }
    const std::size_t name_padded = (name_len + 7u) & ~static_cast<std::size_t>(7u);
    const uint64_t total_floats = static_cast<uint64_t>(param_n) + vel_n;
    if (total_floats > (std::numeric_limits<uint64_t>::max() - 16 - name_padded) / 4) {
        return fail(error, "bad_fast_weight_bundle", "entry blob size overflow");
    }
    const std::size_t blob_len =
        16u + name_padded + static_cast<std::size_t>(total_floats) * 4u;
    std::vector<uint8_t> blob(blob_len, 0);
    put_u32(blob, 0, kBlobMagic);
    put_u32(blob, 4, kBlobVersion);
    uint32_t blob_flags = 0;
    if (has_vel) blob_flags |= kBlobFlagHasVelocity;
    if (has_name) blob_flags |= kBlobFlagHasName;
    put_u32(blob, 8, blob_flags);
    put_u32(blob, 12, static_cast<uint32_t>(name_len));
    if (has_name) {
        std::memcpy(blob.data() + 16, ecfg.name.data(), name_len);
    }
    std::size_t pos = 16u + name_padded;
    for (std::size_t i = 0; i < param_n; ++i) {
        put_f32(blob, pos, entry.parameters()[i]);
        pos += 4;
    }
    for (std::size_t i = 0; i < vel_n; ++i) {
        put_f32(blob, pos, entry.velocity()[i]);
        pos += 4;
    }

    std::vector<uint8_t> rec(kFastWeightDirectoryRecordSize, 0);
    const uint32_t name_hash = has_name ? fastweight_name_hash(ecfg.name) : 0u;
    put_u32(rec, 0, name_hash);
    put_u32(rec, 4, static_cast<uint32_t>(ecfg.kind));
    put_u32(rec, 8, static_cast<uint32_t>(ecfg.rule));
    put_u32(rec, 12, static_cast<uint32_t>(ecfg.write_head));
    put_u32(rec, 16, static_cast<uint32_t>(ecfg.read_head));
    put_u32(rec, 20, static_cast<uint32_t>(ecfg.reset_policy));
    put_u32(rec, 24, ecfg.key_dim);
    put_u32(rec, 28, ecfg.value_dim);
    put_u32(rec, 32, ecfg.layer_index);
    put_u32(rec, 36, ecfg.reset_after_writes);
    put_u32(rec, 40, ecfg.binding_flags);
    uint32_t eflags = 0;
    if (ecfg.mode == FastWeightMode::Persisted) eflags |= EntryFlagPersisted;
    if (ecfg.frozen) eflags |= EntryFlagFrozen;
    if (has_name) eflags |= EntryFlagNameInBlob;
    put_u32(rec, 44, eflags);
    put_u32(rec, 48, ecfg.hidden_dim);
    put_u32(rec, 52, ecfg.rank);
    put_u64(rec, 56, data_offset);
    put_u64(rec, 64, static_cast<uint64_t>(blob.size()));
    put_u64(rec, 72, ecfg.max_memory_bytes);
    put_u64(rec, 80, entry.step_count());
    put_u64(rec, 88, entry.write_count());
    put_u64(rec, 96, entry.read_count());
    put_u64(rec, 104, entry.generation());
    put_f32(rec, 112, ecfg.lr);
    put_f32(rec, 116, ecfg.decay);
    put_f32(rec, 120, ecfg.momentum);
    put_f32(rec, 124, ecfg.temperature);
    put_f32(rec, 128, ecfg.gate_bias);
    put_f32(rec, 132, ecfg.norm_bound);
    put_f32(rec, 136, ecfg.weight_scale);
    put_u32(rec, 140, 0);  // reserved0
    const uint32_t blob_crc = fastweight_crc32c(blob.data(), blob.size());
    put_u64(rec, 144, static_cast<uint64_t>(blob_crc));
    put_u64(rec, 152, 0);  // reserved1

    out.directory_record = std::move(rec);
    out.blob = std::move(blob);
    out.offset = data_offset;
    return true;
}

}  // namespace

bool validate_fastweight_section(const FastWeightSectionPayload& section,
                                 FastWeightError* error) {
    if (section.id != kFastWeightConfigSectionId &&
        section.id != kFastWeightDirectorySectionId &&
        section.id != kFastWeightDataSectionId) {
        return fail(error, "bad_fast_weight", "unknown fast-weight section id");
    }
    if (section.kind != kFastWeightSectionKind) {
        return fail(error, "bad_fast_weight", "wrong section kind");
    }
    if (section.payload_version != kFastWeightSectionPayloadVersion) {
        return fail(error, "bad_fast_weight", "unsupported payload version");
    }
    if (section.alignment < kFastWeightSectionAlignment ||
        section.alignment > (1u << 20) ||
        (section.alignment & (section.alignment - 1u)) != 0) {
        return fail(error, "bad_fast_weight",
                    "alignment must be a power of two in [64, 2^20]");
    }
    if (section.id == kFastWeightConfigSectionId &&
        (section.payload.size() != kFastWeightConfigRecordSize || section.count != 1)) {
        return fail(error, "bad_fast_weight", "config section must be 64 bytes/count 1");
    }
    if (section.id == kFastWeightDirectorySectionId &&
        section.payload.size() % kFastWeightDirectoryRecordSize != 0) {
        return fail(error, "bad_fast_weight", "directory payload not a multiple of 160");
    }
    if (section.id == kFastWeightDataSectionId && section.count != 0) {
        return fail(error, "bad_fast_weight", "data section count must be 0");
    }
    const uint32_t c = fastweight_crc32c(section.payload.data(), section.payload.size());
    const uint32_t c2 = fastweight_crc32(section.payload.data(), section.payload.size());
    if (c != section.crc32c || c2 != section.crc32) {
        return fail(error, "bad_fast_weight", "section CRC mismatch");
    }
    return true;
}

bool encode_fastweight_sections(const FastWeightBundle& input_bundle,
                                FastWeightSectionSet& out,
                                const FastWeightSerializationOptions& options,
                                FastWeightError* error) {
    FastWeightBundle bundle = input_bundle;
    FastWeightStore validator;
    if (!validator.configure(bundle.config, error)) {
        return false;
    }
    if (!validator.validate_bundle(bundle, error)) {
        return false;
    }
    if (bundle.entries.size() > std::numeric_limits<uint32_t>::max()) {
        return fail(error, "bad_fast_weight_bundle", "too many entries");
    }

    std::vector<FastWeightEntry> selected;
    selected.reserve(bundle.entries.size());
    for (const auto& e : bundle.entries) {
        const bool take = e.config().mode == FastWeightMode::Persisted ||
                          options.include_ephemeral || bundle.config.serialize_ephemeral;
        if (take) {
            selected.push_back(e);
        }
    }
    bundle.entries = std::move(selected);

    FastWeightSectionSet sections;
    // Config section (144).
    sections.config.id = kFastWeightConfigSectionId;
    sections.config.kind = kFastWeightSectionKind;
    sections.config.flags = 0;
    sections.config.alignment = kFastWeightSectionAlignment;
    sections.config.payload_version = kFastWeightSectionPayloadVersion;
    sections.config.count = 1;
    sections.config.payload = encode_config_record(bundle);
    finalize_section(sections.config);

    // Directory + data sections (145/146).
    std::vector<uint8_t> data_payload;
    std::vector<uint8_t> directory_payload;
    directory_payload.reserve(bundle.entries.size() * kFastWeightDirectoryRecordSize);
    for (const auto& entry : bundle.entries) {
        // 64-byte align each data region relative to the section payload.
        const std::size_t pad = (64u - (data_payload.size() % 64u)) % 64u;
        data_payload.insert(data_payload.end(), pad, 0u);
        const uint64_t offset = static_cast<uint64_t>(data_payload.size());
        EncodedEntry enc;
        if (!encode_one_entry(entry, options.include_names, offset, enc, error)) {
            return false;
        }
        data_payload.insert(data_payload.end(), enc.blob.begin(), enc.blob.end());
        directory_payload.insert(directory_payload.end(), enc.directory_record.begin(),
                                 enc.directory_record.end());
    }

    sections.directory.id = kFastWeightDirectorySectionId;
    sections.directory.kind = kFastWeightSectionKind;
    sections.directory.flags = 0;
    sections.directory.alignment = kFastWeightSectionAlignment;
    sections.directory.payload_version = kFastWeightSectionPayloadVersion;
    sections.directory.count = static_cast<uint64_t>(bundle.entries.size());
    sections.directory.payload = std::move(directory_payload);
    finalize_section(sections.directory);

    sections.data.id = kFastWeightDataSectionId;
    sections.data.kind = kFastWeightSectionKind;
    sections.data.flags = kQbinSectionFlagBlob;
    sections.data.alignment = kFastWeightSectionAlignment;
    sections.data.payload_version = kFastWeightSectionPayloadVersion;
    sections.data.count = 0;
    sections.data.payload = std::move(data_payload);
    finalize_section(sections.data);

    out = std::move(sections);
    return true;
}

bool encode_fastweight_sections(const FastWeightStore& store, FastWeightSectionSet& out,
                                const FastWeightSerializationOptions& options,
                                FastWeightError* error) {
    FastWeightBundle bundle;
    const bool include_ephemeral = options.include_ephemeral || store.config().serialize_ephemeral;
    if (!const_cast<FastWeightStore&>(store).snapshot(bundle, include_ephemeral, error)) {
        return false;
    }
    return encode_fastweight_sections(bundle, out, options, error);
}

bool encode_store(const FastWeightStore& store, FastWeightSectionSet& out,
                  const FastWeightSerializationOptions& options,
                  FastWeightError* error) {
    return encode_fastweight_sections(store, out, options, error);
}

bool decode_fastweight_sections(const FastWeightSectionSet& in, FastWeightBundle& out,
                                const FastWeightDecodeOptions& options,
                                FastWeightError* error) {
    if (!in.complete()) {
        return fail(error, "bad_fast_weight_section_set",
                    "section set must contain IDs 144, 145, and 146");
    }
    if (!validate_fastweight_section(in.config, error) ||
        !validate_fastweight_section(in.directory, error) ||
        !validate_fastweight_section(in.data, error)) {
        return false;
    }
    FastWeightConfig base = options.base_config;
    if (!validate_fastweight_config(base, error)) {
        return false;
    }

    // Parse config record.
    const std::vector<uint8_t>& crec = in.config.payload;
    if (get_u32(crec, 0) != 1) {
        return fail(error, "bad_fast_weight", "unsupported config record version");
    }
    const uint32_t cflags = get_u32(crec, 4);
    if ((cflags & ~0xFu) != 0) {
        return fail(error, "bad_fast_weight", "unknown config flags");
    }
    const uint32_t entry_count = get_u32(crec, 8);
    if (static_cast<uint64_t>(entry_count) != in.directory.count) {
        return fail(error, "bad_fast_weight", "config entry_count != directory count");
    }
    if (in.directory.payload.size() !=
        static_cast<std::size_t>(entry_count) * kFastWeightDirectoryRecordSize) {
        return fail(error, "bad_fast_weight", "directory payload size mismatch");
    }

    FastWeightConfig cfg = base;
    cfg.default_mode = (cflags & ConfigFlagDefaultPersisted) ? FastWeightMode::Persisted
                                                             : FastWeightMode::Ephemeral;
    cfg.serialize_ephemeral = (cflags & ConfigFlagSerializeEphemeral) != 0;
    cfg.strict_validation = (cflags & ConfigFlagStrictValidation) != 0;
    cfg.reset_ephemeral_on_session_end =
        (cflags & ConfigFlagResetEphemeralOnSessionEnd) != 0;
    cfg.max_entries = std::max(base.max_entries, entry_count);
    const uint32_t default_rule = get_u32(crec, 16);
    const uint32_t default_wh = get_u32(crec, 20);
    const uint32_t default_rh = get_u32(crec, 24);
    const uint32_t default_rp = get_u32(crec, 28);
    if (!valid_enum_u32(default_rule, 2) || !valid_enum_u32(default_wh, 2) ||
        !valid_enum_u32(default_rh, 2) || !valid_enum_u32(default_rp, 6)) {
        return fail(error, "bad_fast_weight", "config enum out of range");
    }
    cfg.default_rule = static_cast<UpdateRule>(default_rule);
    cfg.default_write_head = static_cast<WriteHead>(default_wh);
    cfg.default_read_head = static_cast<ReadHead>(default_rh);
    cfg.default_reset_policy = static_cast<ResetPolicy>(default_rp);
    cfg.default_lr = get_f32(crec, 32);
    cfg.default_decay = get_f32(crec, 36);
    cfg.default_momentum = get_f32(crec, 40);
    cfg.default_temperature = get_f32(crec, 44);
    cfg.default_gate_bias = get_f32(crec, 48);
    cfg.default_norm_bound = get_f32(crec, 52);
    cfg.default_hidden_dim = get_u32(crec, 56);
    cfg.default_rank = get_u32(crec, 60);
    // Ensure runtime capacity covers the serialized data payload.
    const uint64_t estimated_mem =
        static_cast<uint64_t>(in.data.payload.size()) +
        static_cast<uint64_t>(entry_count) * 1024ull + 4096ull;
    cfg.max_memory_bytes = std::max(cfg.max_memory_bytes, estimated_mem);
    if (!validate_fastweight_config(cfg, error)) {
        return false;
    }

    struct Interval {
        uint64_t begin;
        uint64_t end;
    };
    std::vector<Interval> intervals;
    intervals.reserve(entry_count);
    FastWeightBundle bundle;
    bundle.config = cfg;
    bundle.entries.reserve(entry_count);

    for (uint32_t i = 0; i < entry_count; ++i) {
        const std::size_t base_off = static_cast<std::size_t>(i) * kFastWeightDirectoryRecordSize;
        const std::vector<uint8_t>& rec = in.directory.payload;
        const uint32_t name_hash = get_u32(rec, base_off + 0);
        const uint32_t kind_u = get_u32(rec, base_off + 4);
        const uint32_t rule_u = get_u32(rec, base_off + 8);
        const uint32_t wh_u = get_u32(rec, base_off + 12);
        const uint32_t rh_u = get_u32(rec, base_off + 16);
        const uint32_t rp_u = get_u32(rec, base_off + 20);
        if (!valid_enum_u32(kind_u, 2) || !valid_enum_u32(rule_u, 2) ||
            !valid_enum_u32(wh_u, 2) || !valid_enum_u32(rh_u, 2) ||
            !valid_enum_u32(rp_u, 6)) {
            return fail(error, "bad_fast_weight", "directory enum out of range");
        }
        const uint32_t key_dim = get_u32(rec, base_off + 24);
        const uint32_t value_dim = get_u32(rec, base_off + 28);
        const uint32_t layer_index = get_u32(rec, base_off + 32);
        const uint32_t reset_after_writes = get_u32(rec, base_off + 36);
        const uint32_t binding_flags = get_u32(rec, base_off + 40);
        const uint32_t eflags = get_u32(rec, base_off + 44);
        if ((eflags & ~0x7u) != 0) {
            return fail(error, "bad_fast_weight", "unknown entry flags");
        }
        const uint32_t hidden_dim = get_u32(rec, base_off + 48);
        const uint32_t rank = get_u32(rec, base_off + 52);
        const uint64_t data_offset = get_u64(rec, base_off + 56);
        const uint64_t data_bytes = get_u64(rec, base_off + 64);
        const uint64_t max_mem = get_u64(rec, base_off + 72);
        const uint64_t step_count = get_u64(rec, base_off + 80);
        const uint64_t write_count = get_u64(rec, base_off + 88);
        const uint64_t read_count = get_u64(rec, base_off + 96);
        const uint64_t generation = get_u64(rec, base_off + 104);
        if (get_u32(rec, base_off + 140) != 0 || get_u64(rec, base_off + 152) != 0) {
            return fail(error, "bad_fast_weight", "nonzero directory reserved field");
        }
        if (data_offset % 64u != 0) {
            return fail(error, "bad_fast_weight", "entry data offset not 64-byte aligned");
        }
        if (data_offset > in.data.payload.size() ||
            data_bytes > in.data.payload.size() - data_offset) {
            return fail(error, "bad_fast_weight", "entry data region out of bounds");
        }
        intervals.push_back(Interval{data_offset, data_offset + data_bytes});

        FastWeightEntryConfig ecfg;
        ecfg.kind = static_cast<FastWeightKind>(kind_u);
        ecfg.rule = static_cast<UpdateRule>(rule_u);
        ecfg.write_head = static_cast<WriteHead>(wh_u);
        ecfg.read_head = static_cast<ReadHead>(rh_u);
        ecfg.reset_policy = static_cast<ResetPolicy>(rp_u);
        ecfg.key_dim = key_dim;
        ecfg.value_dim = value_dim;
        ecfg.layer_index = layer_index;
        ecfg.reset_after_writes = reset_after_writes;
        ecfg.binding_flags = binding_flags;
        ecfg.hidden_dim = hidden_dim;
        ecfg.rank = rank;
        ecfg.max_memory_bytes = max_mem;
        ecfg.mode = (eflags & EntryFlagPersisted) ? FastWeightMode::Persisted
                                                  : FastWeightMode::Ephemeral;
        ecfg.frozen = (eflags & EntryFlagFrozen) != 0;
        ecfg.lr = get_f32(rec, base_off + 112);
        ecfg.decay = get_f32(rec, base_off + 116);
        ecfg.momentum = get_f32(rec, base_off + 120);
        ecfg.temperature = get_f32(rec, base_off + 124);
        ecfg.gate_bias = get_f32(rec, base_off + 128);
        ecfg.norm_bound = get_f32(rec, base_off + 132);
        ecfg.weight_scale = get_f32(rec, base_off + 136);
        if (!validate_entry_config(ecfg, cfg, error)) {
            return false;
        }

        // Parse entry data blob.
        if (data_bytes < 16) {
            return fail(error, "bad_fast_weight", "entry data blob too small");
        }
        const std::size_t blob_start = static_cast<std::size_t>(data_offset);
        const std::size_t blob_len = static_cast<std::size_t>(data_bytes);
        std::vector<uint8_t> blob(in.data.payload.begin() +
                                      static_cast<std::ptrdiff_t>(blob_start),
                                  in.data.payload.begin() +
                                      static_cast<std::ptrdiff_t>(blob_start + blob_len));
        if (get_u32(blob, 0) != kBlobMagic) {
            return fail(error, "bad_fast_weight", "bad entry data blob magic");
        }
        if (get_u32(blob, 4) != kBlobVersion) {
            return fail(error, "bad_fast_weight", "unsupported entry data blob version");
        }
        const uint32_t blob_flags = get_u32(blob, 8);
        if ((blob_flags & ~(kBlobFlagHasVelocity | kBlobFlagHasName)) != 0) {
            return fail(error, "bad_fast_weight", "unknown entry data blob flags");
        }
        const uint32_t name_len = get_u32(blob, 12);
        if (name_len > blob.size() - 16) {
            return fail(error, "bad_fast_weight", "entry name out of bounds");
        }
        const std::size_t name_padded = (static_cast<std::size_t>(name_len) + 7u) &
                                        ~static_cast<std::size_t>(7u);
        if (!fits_add(16u, name_padded) || 16u + name_padded > blob.size()) {
            return fail(error, "bad_fast_weight", "entry name padding out of bounds");
        }
        if (name_len > 0) {
            ecfg.name.assign(reinterpret_cast<const char*>(blob.data() + 16), name_len);
            if (fastweight_name_hash(ecfg.name) != name_hash) {
                return fail(error, "bad_fast_weight", "entry name hash mismatch");
            }
        } else if (name_hash != 0) {
            return fail(error, "bad_fast_weight", "name hash set without name bytes");
        }
        if (name_len > 0 && (blob_flags & kBlobFlagHasName) == 0) {
            return fail(error, "bad_fast_weight", "name bytes without name flag");
        }

        FastWeightEntry layout(ecfg);
        const std::size_t param_n = layout.parameter_count();
        const std::size_t expected_vel = layout.velocity_count();
        const bool has_vel = (blob_flags & kBlobFlagHasVelocity) != 0;
        if (has_vel != (expected_vel > 0)) {
            return fail(error, "bad_fast_weight", "velocity presence does not match momentum");
        }
        const std::size_t vel_n = has_vel ? expected_vel : 0;
        if (param_n > (std::numeric_limits<std::size_t>::max() - 16 - name_padded) / 4) {
            return fail(error, "bad_fast_weight", "entry blob size overflow");
        }
        const std::size_t expected_blob =
            16u + name_padded + (param_n + vel_n) * 4u;
        if (blob.size() != expected_blob) {
            return fail(error, "bad_fast_weight", "entry data blob size mismatch");
        }
        const uint64_t stored_crc = get_u64(rec, base_off + 144);
        if ((stored_crc >> 32) != 0) {
            return fail(error, "bad_fast_weight", "entry data CRC high bits nonzero");
        }
        if (static_cast<uint32_t>(stored_crc & 0xFFFFFFFFull) !=
            fastweight_crc32c(blob.data(), blob.size())) {
            return fail(error, "bad_fast_weight", "entry data CRC mismatch");
        }

        FastWeightEntry entry(ecfg);
        entry.mark_initialized();
        entry.mutable_parameters().resize(param_n);
        entry.mutable_velocity().resize(vel_n);
        std::size_t pos = 16u + name_padded;
        for (std::size_t k = 0; k < param_n; ++k) {
            const float v = get_f32(blob, pos);
            pos += 4;
            if (!std::isfinite(v)) {
                return fail(error, "bad_fast_weight", "non-finite serialized parameter");
            }
            entry.mutable_parameters()[k] = v;
        }
        for (std::size_t k = 0; k < vel_n; ++k) {
            const float v = get_f32(blob, pos);
            pos += 4;
            if (!std::isfinite(v)) {
                return fail(error, "bad_fast_weight", "non-finite serialized velocity");
            }
            entry.mutable_velocity()[k] = v;
        }
        entry.set_step_count(step_count);
        entry.set_write_count(write_count);
        entry.set_read_count(read_count);
        entry.set_generation(generation);
        bundle.entries.push_back(std::move(entry));
    }

    std::sort(intervals.begin(), intervals.end(),
              [](const Interval& a, const Interval& b) { return a.begin < b.begin; });
    for (std::size_t i = 1; i < intervals.size(); ++i) {
        if (intervals[i].begin < intervals[i - 1].end) {
            return fail(error, "bad_fast_weight", "overlapping entry data regions");
        }
    }

    FastWeightStore validator;
    if (!validator.configure(bundle.config, error)) {
        return false;
    }
    if (!validator.validate_bundle(bundle, error)) {
        return false;
    }
    out = std::move(bundle);
    return true;
}

bool decode_into_store(const FastWeightSectionSet& in, FastWeightStore& store,
                       const FastWeightDecodeOptions& options,
                       FastWeightError* error) {
    FastWeightDecodeOptions opts = options;
    // If the caller did not customize base_config, inherit the store's limits
    // so decoding respects the destination runtime's budget.
    if (opts.base_config.max_entries == FastWeightConfig{}.max_entries &&
        opts.base_config.max_memory_bytes == FastWeightConfig{}.max_memory_bytes &&
        opts.base_config.max_compute_ops_per_step ==
            FastWeightConfig{}.max_compute_ops_per_step) {
        opts.base_config = store.config();
    }
    FastWeightBundle bundle;
    if (!decode_fastweight_sections(in, bundle, opts, error)) {
        return false;
    }
    return store.restore(bundle, error);
}

}  // namespace qwan::train::fastweights
