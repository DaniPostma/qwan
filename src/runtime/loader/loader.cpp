#include "loader.hpp"
#include "format_internal.hpp"

#include <algorithm>
#include <cerrno>
#include <cstring>
#include <fcntl.h>
#include <set>
#include <sstream>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

namespace qwan {
namespace runtime {

using namespace wire;

const char* load_error_code_name(LoadErrorCode code) {
    switch (code) {
        case LoadErrorCode::Ok: return "ok";
        case LoadErrorCode::IoError: return "io_error";
        case LoadErrorCode::BadMagic: return "bad_magic";
        case LoadErrorCode::UnsupportedVersion: return "unsupported_version";
        case LoadErrorCode::Truncated: return "truncated";
        case LoadErrorCode::BadHeader: return "bad_header";
        case LoadErrorCode::BadFooter: return "bad_footer";
        case LoadErrorCode::BadChecksum: return "bad_checksum";
        case LoadErrorCode::BadDirectory: return "bad_directory";
        case LoadErrorCode::BadSection: return "bad_section";
        case LoadErrorCode::BadStrings: return "bad_strings";
        case LoadErrorCode::BadMeta: return "bad_meta";
        case LoadErrorCode::BadTensor: return "bad_tensor";
        case LoadErrorCode::BadGraph: return "bad_graph";
        case LoadErrorCode::BadTokenizer: return "bad_tokenizer";
        case LoadErrorCode::BadIndex: return "bad_index";
        case LoadErrorCode::InvalidArgument: return "invalid_argument";
        case LoadErrorCode::OutOfMemory: return "out_of_memory";
        default: return "internal_error";
    }
}

std::string LoadError::to_string() const {
    std::ostringstream os;
    os << load_error_code_name(code);
    if (section_id != 0) os << " [section " << section_id << "]";
    if (!message.empty()) os << ": " << message;
    return os.str();
}

// ---- MappedFile ------------------------------------------------------------

MappedFile::~MappedFile() { close(); }

bool MappedFile::open(const std::string& path, std::string& error) {
    close();
    int fd = ::open(path.c_str(), O_RDONLY);
    if (fd < 0) {
        error = std::string("open failed for '") + path + "': " + std::strerror(errno);
        return false;
    }
    struct stat st;
    if (::fstat(fd, &st) != 0) {
        error = std::string("fstat failed: ") + std::strerror(errno);
        ::close(fd);
        return false;
    }
    if (st.st_size <= 0) {
        error = "file is empty";
        ::close(fd);
        return false;
    }
    uint64_t sz = (uint64_t)st.st_size;
    void* p = ::mmap(nullptr, (size_t)sz, PROT_READ, MAP_PRIVATE, fd, 0);
    if (p == MAP_FAILED) {
        error = std::string("mmap failed: ") + std::strerror(errno);
        ::close(fd);
        return false;
    }
    // Keep the fd closed; the mapping remains valid independently.
    ::close(fd);
    fd_ = -1;
    data_ = static_cast<const uint8_t*>(p);
    size_ = sz;
    path_ = path;
    return true;
}

void MappedFile::close() {
    if (data_ && size_ > 0) {
        ::munmap(const_cast<uint8_t*>(data_), (size_t)size_);
    }
    data_ = nullptr;
    size_ = 0;
    if (fd_ >= 0) {
        ::close(fd_);
        fd_ = -1;
    }
    path_.clear();
}

// ---- AttrValue -------------------------------------------------------------

bool AttrValue::as_int(int64_t& out) const {
    if (kind == Kind::Int) {
        out = i;
        return true;
    }
    if (kind == Kind::Float) {
        out = (int64_t)f;
        return true;
    }
    if (kind == Kind::Ints && ints.size() == 1) {
        out = ints[0];
        return true;
    }
    return false;
}

bool AttrValue::as_float(double& out) const {
    if (kind == Kind::Float) {
        out = f;
        return true;
    }
    if (kind == Kind::Int) {
        out = (double)i;
        return true;
    }
    if (kind == Kind::Floats && floats.size() == 1) {
        out = floats[0];
        return true;
    }
    if (kind == Kind::Ints && ints.size() == 1) {
        out = (double)ints[0];
        return true;
    }
    return false;
}

bool AttrValue::as_string(std::string& out) const {
    if (kind == Kind::String) {
        out = s;
        return true;
    }
    return false;
}

bool AttrValue::as_ints(std::vector<int64_t>& out) const {
    if (kind == Kind::Ints) {
        out = ints;
        return true;
    }
    if (kind == Kind::Int) {
        out.assign(1, i);
        return true;
    }
    if (kind == Kind::Floats) {
        out.clear();
        for (float v : floats) out.push_back((int64_t)v);
        return true;
    }
    return false;
}

// ---- IndexHandles ----------------------------------------------------------

bool IndexHandles::has_section(uint32_t id) const {
    switch (id) {
        case kSecIndexConfig: return config.data != nullptr;
        case kSecIndexDocs: return docs.data != nullptr;
        case kSecIndexDocContent: return doc_content.data != nullptr;
        case kSecIndexTerms: return terms.data != nullptr;
        case kSecIndexPostings: return postings.data != nullptr;
        case kSecIndexSkip: return skip.data != nullptr;
        case kSecIndexDocMap: return doc_map.data != nullptr;
        case kSecPatternTable: return patterns.data != nullptr;
        case kSecAliases: return aliases.data != nullptr;
        case kSecPins: return pins.data != nullptr;
        case kSecCues: return cues.data != nullptr;
        case kSecSymbols: return symbols.data != nullptr;
        case kSecSymbolEdgeOff: return symbol_edge_offsets.data != nullptr;
        case kSecSymbolEdges: return symbol_edges.data != nullptr;
        case kSecRules: return rules.data != nullptr;
        case kSecRuleConds: return rule_conditions.data != nullptr;
        case kSecEvidenceLinks: return evidence_links.data != nullptr;
        case kSecTypeSchema: return type_schema.data != nullptr;
        case kSecIntentSeeds: return intent_seeds.data != nullptr;
        default: return false;
    }
}

ByteSpan IndexHandles::section_span(uint32_t id) const {
    switch (id) {
        case kSecIndexConfig: return config;
        case kSecIndexDocs: return docs;
        case kSecIndexDocContent: return doc_content;
        case kSecIndexTerms: return terms;
        case kSecIndexPostings: return postings;
        case kSecIndexSkip: return skip;
        case kSecIndexDocMap: return doc_map;
        case kSecPatternTable: return patterns;
        case kSecAliases: return aliases;
        case kSecPins: return pins;
        case kSecCues: return cues;
        case kSecSymbols: return symbols;
        case kSecSymbolEdgeOff: return symbol_edge_offsets;
        case kSecSymbolEdges: return symbol_edges;
        case kSecRules: return rules;
        case kSecRuleConds: return rule_conditions;
        case kSecEvidenceLinks: return evidence_links;
        case kSecTypeSchema: return type_schema;
        case kSecIntentSeeds: return intent_seeds;
        default: return ByteSpan{};
    }
}

// ---- RuntimeModel lookups --------------------------------------------------

const SectionInfo* RuntimeModel::find_section(uint32_t id) const {
    auto it = section_index.find(id);
    return it == section_index.end() ? nullptr : &sections[it->second];
}

ByteSpan RuntimeModel::section_span(uint32_t id) const {
    const SectionInfo* s = find_section(id);
    if (!s || !mapping) return ByteSpan{};
    return ByteSpan{mapping->data() + s->offset, s->size};
}

const RuntimeTensor* RuntimeModel::find_tensor(const std::string& name) const {
    auto it = tensor_by_name.find(name);
    return it == tensor_by_name.end() ? nullptr : &tensors[it->second];
}

const RuntimeTensor* RuntimeModel::find_tensor(uint32_t id) const {
    auto it = tensor_by_id.find(id);
    return it == tensor_by_id.end() ? nullptr : &tensors[it->second];
}

const std::string* RuntimeModel::find_meta(const std::string& key) const {
    auto it = meta.find(key);
    return it == meta.end() ? nullptr : &it->second;
}

ByteSpan RuntimeModel::string_span(uint32_t off, uint32_t len) const {
    if (!strings_payload.data) return ByteSpan{};
    uint64_t o = off;
    uint64_t l = len;
    if (o < strings_data_offset || o > strings_payload.size) return ByteSpan{};
    if (l > strings_payload.size - o) return ByteSpan{};
    if (o + l > strings_data_offset + strings_data_size) return ByteSpan{};
    return ByteSpan{strings_payload.data + o, l};
}

std::string RuntimeModel::string_copy(uint32_t off, uint32_t len, bool* ok) const {
    ByteSpan s = string_span(off, len);
    if (len != 0 && s.data == nullptr) {
        if (ok) *ok = false;
        return std::string();
    }
    if (ok) *ok = true;
    return std::string(reinterpret_cast<const char*>(s.data), (size_t)s.size);
}

uint64_t RuntimeModel::mapped_size() const { return mapping ? mapping->size() : 0; }

std::string ValidationReport::to_string() const {
    std::ostringstream os;
    os << (valid ? "valid" : "invalid") << " file_size=" << file_size
       << " sections=" << section_count;
    for (const std::string& e : errors) os << "\n  " << e;
    return os.str();
}

// ---- Version probing -------------------------------------------------------

bool probe_qbin_version(const std::string& path, VersionInfo& info, LoadError& error) {
    error.clear();
    info = VersionInfo{};
    int fd = ::open(path.c_str(), O_RDONLY);
    if (fd < 0) {
        error.code = LoadErrorCode::IoError;
        error.message = std::string("open failed: ") + std::strerror(errno);
        return false;
    }
    uint8_t h[kHeaderSize];
    size_t got = 0;
    while (got < kHeaderSize) {
        ssize_t n = ::read(fd, h + got, kHeaderSize - got);
        if (n < 0) {
            if (errno == EINTR) continue;
            error.code = LoadErrorCode::IoError;
            error.message = std::string("read failed: ") + std::strerror(errno);
            ::close(fd);
            return false;
        }
        if (n == 0) break;
        got += (size_t)n;
    }
    ::close(fd);
    if (got < kHeaderSize) {
        error.code = LoadErrorCode::Truncated;
        error.message = "file shorter than 128-byte header";
        return false;
    }
    if (std::memcmp(h, kHeaderMagic, 8) != 0) {
        error.code = LoadErrorCode::BadMagic;
        error.message = "header magic mismatch";
        return false;
    }
    info.major = read_u16(h + 8);
    info.minor = read_u16(h + 10);
    info.flags = read_u32(h + 20);
    info.checksum_alg = read_u32(h + 24);
    info.header_crc32c = read_u32(h + 28);
    info.section_count = read_u32(h + 16);
    info.file_size = read_u64(h + 56);
    info.footer_offset = read_u64(h + 64);
    info.created_unix = read_u64(h + 72);
    info.feature_bits = read_u64(h + 80);
    info.first_section_offset = read_u64(h + 88);

    uint8_t copy[kHeaderSize];
    std::memcpy(copy, h, kHeaderSize);
    write_u32(copy + 28, 0);
    uint32_t crc = crc32c(copy, kHeaderSize);
    if (crc != info.header_crc32c) {
        error.code = LoadErrorCode::BadChecksum;
        error.message = "header crc32c mismatch";
        return false;
    }
    return true;
}

bool check_version_compatible(const VersionInfo& info, const LoadOptions& options,
                              std::string& error) {
    if (info.major != kFormatMajor) {
        error = "unsupported qbin major version " + std::to_string(info.major);
        return false;
    }
    if (info.minor > options.max_minor_supported && !options.allow_minor_forward) {
        error = "unsupported qbin minor version " + std::to_string(info.minor);
        return false;
    }
    if ((info.flags & ~kKnownHeaderFlags) != 0) {
        error = "unknown header flag bits set";
        return false;
    }
    if ((info.flags & kFlagLE) == 0 || (info.flags & kFlagZeroCopyClean) == 0) {
        error = "required header flags LE/ZERO_COPY_CLEAN not set";
        return false;
    }
    if (info.checksum_alg != kChecksumAlgCrc32c) {
        error = "unsupported checksum algorithm";
        return false;
    }
    if (info.section_count > kMaxSections) {
        error = "section_count exceeds 4096";
        return false;
    }
    if (info.file_size < (uint64_t)kHeaderSize + (uint64_t)kFooterSize) {
        error = "file_size too small";
        return false;
    }
    if ((info.feature_bits & ~(uint64_t)kKnownFeatureBits) != 0) {
        error = "reserved feature_bits set";
        return false;
    }
    return true;
}

// ---- Parse implementation --------------------------------------------------

namespace {

struct ParseCtx {
    std::shared_ptr<MappedFile> mapping;
    const uint8_t* base = nullptr;
    uint64_t file_size = 0;
    const LoadOptions* options = nullptr;
    RuntimeModel* model = nullptr;
    LoadError* error = nullptr;

    bool fail(LoadErrorCode code, const std::string& msg, uint32_t sid = 0) {
        error->code = code;
        error->message = msg;
        error->section_id = sid;
        return false;
    }
};

static const uint8_t* section_ptr(const RuntimeModel& model, const SectionInfo* s) {
    if (!s || !model.mapping) return nullptr;
    return model.mapping->data() + s->offset;
}

static bool bytes_are_zero(const uint8_t* p, uint64_t n) {
    for (uint64_t i = 0; i < n; ++i) {
        if (p[i] != 0) return false;
    }
    return true;
}

static bool parse_strings(ParseCtx& c) {
    RuntimeModel& m = *c.model;
    const SectionInfo* sec = m.find_section(kSecStrings);
    if (!sec) return true;
    const uint8_t* sp = section_ptr(m, sec);
    if (sec->size < kStringPoolHeaderSize) {
        return c.fail(LoadErrorCode::BadStrings, "Strings section shorter than header", sec->id);
    }
    if (std::memcmp(sp, "QSTR", 4) != 0) {
        return c.fail(LoadErrorCode::BadStrings, "Strings magic mismatch", sec->id);
    }
    uint16_t version = read_u16(sp + 4);
    uint16_t hsize = read_u16(sp + 6);
    uint32_t count = read_u32(sp + 8);
    uint32_t data_off = read_u32(sp + 12);
    uint32_t data_size = read_u32(sp + 16);
    uint32_t flags = read_u32(sp + 20);
    uint32_t r0 = read_u32(sp + 24);
    uint32_t r1 = read_u32(sp + 28);
    (void)flags;
    if (version != 1 || hsize != kStringPoolHeaderSize) {
        return c.fail(LoadErrorCode::BadStrings, "Strings header version/size mismatch", sec->id);
    }
    if (r0 != 0 || r1 != 0) {
        return c.fail(LoadErrorCode::BadStrings, "Strings reserved fields nonzero", sec->id);
    }
    if (sec->count != count) {
        return c.fail(LoadErrorCode::BadStrings, "Strings section count mismatch", sec->id);
    }
    uint64_t entries_end = 0;
    if (!checked_mul(count, kStringEntrySize, entries_end) ||
        !checked_add(kStringPoolHeaderSize, entries_end, entries_end)) {
        return c.fail(LoadErrorCode::BadStrings, "Strings entry table overflow", sec->id);
    }
    if (entries_end > sec->size) {
        return c.fail(LoadErrorCode::BadStrings, "Strings entry table out of bounds", sec->id);
    }
    if (data_off < entries_end || data_size > sec->size - data_off || data_off > sec->size) {
        return c.fail(LoadErrorCode::BadStrings, "Strings data region out of bounds", sec->id);
    }
    m.strings_payload = ByteSpan{sp, sec->size};
    m.strings_data_offset = data_off;
    m.strings_data_size = data_size;
    m.strings.reserve(count);
    for (uint32_t i = 0; i < count; ++i) {
        const uint8_t* ent = sp + kStringPoolHeaderSize + (uint64_t)i * kStringEntrySize;
        uint32_t off = read_u32(ent);
        uint32_t len = read_u32(ent + 4);
        uint32_t hash = read_u32(ent + 8);
        uint32_t res = read_u32(ent + 12);
        if (res != 0) {
            return c.fail(LoadErrorCode::BadStrings, "Strings entry reserved nonzero", sec->id);
        }
        if (off < data_off || off > sec->size || len > sec->size - off ||
            (uint64_t)off + len > (uint64_t)data_off + data_size) {
            return c.fail(LoadErrorCode::BadStrings, "Strings entry out of bounds", sec->id);
        }
        if (hash != 0 && c.options->verify_checksums) {
            if (crc32c(sp + off, len) != hash) {
                return c.fail(LoadErrorCode::BadChecksum, "Strings entry hash32 mismatch", sec->id);
            }
        }
        StringEntryView v;
        v.text = ByteSpan{sp + off, len};
        v.hash32 = hash;
        v.payload_offset = off;
        m.strings.push_back(v);
    }
    return true;
}

static bool parse_meta(ParseCtx& c) {
    RuntimeModel& m = *c.model;
    const SectionInfo* sec = m.find_section(kSecMeta);
    if (!sec) return true;
    const uint8_t* mp = section_ptr(m, sec);
    uint64_t need = 0;
    if (!checked_mul(sec->count, kMetaRecSize, need)) {
        return c.fail(LoadErrorCode::BadMeta, "Meta record size overflow", sec->id);
    }
    if (need != sec->size) {
        return c.fail(LoadErrorCode::BadMeta, "Meta payload size does not match count", sec->id);
    }
    m.metadata.reserve((size_t)sec->count);
    for (uint64_t i = 0; i < sec->count; ++i) {
        const uint8_t* r = mp + i * kMetaRecSize;
        uint32_t key_off = read_u32(r);
        uint32_t key_len = read_u32(r + 4);
        uint32_t val_off = read_u32(r + 8);
        uint32_t val_len = read_u32(r + 12);
        uint32_t type = read_u32(r + 16);
        uint32_t flags = read_u32(r + 20);
        uint32_t r0 = read_u32(r + 24);
        uint32_t r1 = read_u32(r + 28);
        if (r0 != 0 || r1 != 0) {
            return c.fail(LoadErrorCode::BadMeta, "Meta reserved fields nonzero", sec->id);
        }
        bool ok_key = false, ok_val = false;
        std::string key = m.string_copy(key_off, key_len, &ok_key);
        std::string val = m.string_copy(val_off, val_len, &ok_val);
        if (!ok_key || !ok_val || key.empty()) {
            return c.fail(LoadErrorCode::BadMeta, "Meta key/value string reference invalid", sec->id);
        }
        if (m.meta.find(key) != m.meta.end()) {
            return c.fail(LoadErrorCode::BadMeta, "duplicate Meta key '" + key + "'", sec->id);
        }
        MetadataEntry e;
        e.key = key;
        e.value = val;
        e.type = type;
        e.flags = flags;
        m.metadata.push_back(e);
        m.meta[key] = val;
    }
    return true;
}

static bool parse_tensors(ParseCtx& c) {
    RuntimeModel& m = *c.model;
    const SectionInfo* dir_sec = m.find_section(kSecTensorDirectory);
    const SectionInfo* data_sec = m.find_section(kSecTensorData);
    if (!dir_sec) {
        if (c.options->require_tensors && data_sec) {
            return c.fail(LoadErrorCode::BadTensor, "TensorData present without TensorDirectory");
        }
        return true;
    }
    const uint8_t* dp = section_ptr(m, dir_sec);
    if (dir_sec->size < kTensorDirHeaderSize) {
        return c.fail(LoadErrorCode::BadTensor, "TensorDirectory shorter than header", dir_sec->id);
    }
    if (std::memcmp(dp, "QTNS", 4) != 0) {
        return c.fail(LoadErrorCode::BadTensor, "TensorDirectory magic mismatch", dir_sec->id);
    }
    uint16_t version = read_u16(dp + 4);
    uint16_t hsize = read_u16(dp + 6);
    uint32_t tensor_count = read_u32(dp + 8);
    uint32_t desc_size = read_u32(dp + 12);
    uint32_t data_sec_id = read_u32(dp + 16);
    uint32_t flags = read_u32(dp + 20);
    uint64_t reserved = read_u64(dp + 24);
    if (version != 1 || hsize != kTensorDirHeaderSize || desc_size != kTensorDescSize) {
        return c.fail(LoadErrorCode::BadTensor, "TensorDirectory header fields invalid", dir_sec->id);
    }
    if (data_sec_id != kSecTensorData) {
        return c.fail(LoadErrorCode::BadTensor, "TensorDirectory unexpected data section id", dir_sec->id);
    }
    if (reserved != 0) {
        return c.fail(LoadErrorCode::BadTensor, "TensorDirectory reserved nonzero", dir_sec->id);
    }
    (void)flags;
    if (dir_sec->count != tensor_count) {
        return c.fail(LoadErrorCode::BadTensor, "TensorDirectory count mismatch", dir_sec->id);
    }
    uint64_t need = 0;
    if (!checked_mul(tensor_count, kTensorDescSize, need) ||
        !checked_add(kTensorDirHeaderSize, need, need)) {
        return c.fail(LoadErrorCode::BadTensor, "TensorDirectory size overflow", dir_sec->id);
    }
    if (need != dir_sec->size) {
        return c.fail(LoadErrorCode::BadTensor, "TensorDirectory payload size mismatch", dir_sec->id);
    }
    const uint8_t* tdata = nullptr;
    uint64_t tdata_size = 0;
    if (data_sec) {
        tdata = section_ptr(m, data_sec);
        tdata_size = data_sec->size;
    }
    m.tensors.reserve(tensor_count);
    std::set<uint32_t> seen_ids;
    std::set<std::string> seen_names;
    for (uint32_t i = 0; i < tensor_count; ++i) {
        const uint8_t* d = dp + kTensorDirHeaderSize + (uint64_t)i * kTensorDescSize;
        RuntimeTensor t;
        t.id = read_u32(d);
        uint32_t name_off = read_u32(d + 4);
        uint32_t name_len = read_u32(d + 8);
        uint32_t dtype_u = read_u32(d + 12);
        uint32_t rank = read_u32(d + 16);
        uint32_t qscheme_u = read_u32(d + 20);
        uint32_t group_size = read_u32(d + 24);
        t.flags = read_u32(d + 28);
        uint64_t data_off = read_u64(d + 32);
        uint64_t data_size = read_u64(d + 40);
        uint64_t numel = read_u64(d + 48);
        uint64_t scales_off = read_u64(d + 56);
        uint64_t scales_size = read_u64(d + 64);
        uint64_t zp_off = read_u64(d + 72);
        uint64_t zp_size = read_u64(d + 80);
        t.data_crc32c = read_u32(d + 88);
        uint32_t res = read_u32(d + 92);
        if (res != 0) {
            return c.fail(LoadErrorCode::BadTensor, "TensorDesc reserved nonzero", dir_sec->id);
        }
        if (dtype_u == 0 || dtype_u > (uint32_t)DType::F64) {
            return c.fail(LoadErrorCode::BadTensor, "TensorDesc invalid dtype", dir_sec->id);
        }
        t.dtype = (DType)dtype_u;
        t.storage_dtype = t.dtype;
        if (rank > kMaxTensorRank) {
            return c.fail(LoadErrorCode::BadTensor, "TensorDesc rank exceeds 8", dir_sec->id);
        }
        if (qscheme_u > (uint32_t)QuantScheme::PerGroup) {
            return c.fail(LoadErrorCode::BadTensor, "TensorDesc invalid quant scheme", dir_sec->id);
        }
        t.quant.scheme = (QuantScheme)qscheme_u;
        t.quant.group_size = group_size;
        t.quant.bits = dtype_storage_bits(t.dtype);
        if (t.quant.scheme == QuantScheme::PerGroup && group_size == 0) {
            return c.fail(LoadErrorCode::BadTensor, "PerGroup tensor missing group_size", dir_sec->id);
        }
        if (name_len == 0) {
            return c.fail(LoadErrorCode::BadTensor, "TensorDesc empty name", dir_sec->id);
        }
        bool ok_name = false;
        t.name = m.string_copy(name_off, name_len, &ok_name);
        if (!ok_name) {
            return c.fail(LoadErrorCode::BadTensor, "TensorDesc name string out of bounds", dir_sec->id);
        }
        if (!seen_ids.insert(t.id).second) {
            return c.fail(LoadErrorCode::BadTensor, "duplicate tensor id", dir_sec->id);
        }
        if (!seen_names.insert(t.name).second) {
            return c.fail(LoadErrorCode::BadTensor, "duplicate tensor name '" + t.name + "'", dir_sec->id);
        }
        uint64_t shape_numel = 1;
        for (uint32_t k = 0; k < rank; ++k) {
            uint32_t dim = read_u32(d + 96 + 4 * k);
            t.shape.push_back(dim);
            if (!checked_mul(shape_numel, dim, shape_numel)) {
                return c.fail(LoadErrorCode::BadTensor, "tensor shape product overflow", dir_sec->id);
            }
        }
        if (rank == 0) shape_numel = 1;
        if (shape_numel != numel) {
            return c.fail(LoadErrorCode::BadTensor, "tensor numel does not match shape", dir_sec->id);
        }
        t.numel = numel;

        // Tensor payload.
        if (data_size > 0) {
            if (!data_sec) {
                return c.fail(LoadErrorCode::BadTensor, "tensor data requires TensorData section", dir_sec->id);
            }
            if (data_off > tdata_size || data_size > tdata_size - data_off) {
                return c.fail(LoadErrorCode::BadTensor, "tensor data out of bounds", dir_sec->id);
            }
            if ((data_off % 64) != 0) {
                return c.fail(LoadErrorCode::BadTensor, "tensor data offset not 64-byte aligned", dir_sec->id);
            }
            t.data = ByteSpan{tdata + data_off, data_size};
            t.data_section_offset = data_off;
            t.data_file_offset = data_sec->offset + data_off;
            if (c.options->verify_checksums && c.options->verify_tensor_crc && t.data_crc32c != 0) {
                if (crc32c(tdata + data_off, (size_t)data_size) != t.data_crc32c) {
                    return c.fail(LoadErrorCode::BadChecksum,
                                  "tensor data_crc32c mismatch for '" + t.name + "'", dir_sec->id);
                }
            }
        }
        uint64_t expect_bytes = 0;
        if (!dtype_storage_bytes(t.dtype, numel, expect_bytes)) {
            return c.fail(LoadErrorCode::BadTensor, "tensor dtype storage size overflow", dir_sec->id);
        }
        if (expect_bytes > data_size) {
            return c.fail(LoadErrorCode::BadTensor,
                          "tensor data smaller than dtype/numel requires for '" + t.name + "'",
                          dir_sec->id);
        }
        if (expect_bytes == 0 && data_size != 0 && numel == 0) {
            // harmless extra bytes allowed
        }
        // Scales.
        if (scales_size > 0) {
            if (!data_sec || scales_off > tdata_size || scales_size > tdata_size - scales_off) {
                return c.fail(LoadErrorCode::BadTensor, "tensor scales out of bounds", dir_sec->id);
            }
            if ((scales_off % 64) != 0 || (scales_size % 4) != 0) {
                return c.fail(LoadErrorCode::BadTensor, "tensor scales alignment/size invalid", dir_sec->id);
            }
            t.scales_raw = ByteSpan{tdata + scales_off, scales_size};
            uint64_t n = scales_size / 4;
            t.quant.scales.reserve((size_t)n);
            for (uint64_t k = 0; k < n; ++k) {
                t.quant.scales.push_back(read_f32(tdata + scales_off + k * 4));
            }
        }
        // Zero points.
        if (zp_size > 0) {
            if (!data_sec || zp_off > tdata_size || zp_size > tdata_size - zp_off) {
                return c.fail(LoadErrorCode::BadTensor, "tensor zero points out of bounds", dir_sec->id);
            }
            if ((zp_off % 64) != 0 || (zp_size % 4) != 0) {
                return c.fail(LoadErrorCode::BadTensor, "tensor zero points alignment/size invalid", dir_sec->id);
            }
            t.zero_points_raw = ByteSpan{tdata + zp_off, zp_size};
            uint64_t n = zp_size / 4;
            t.quant.zero_points.reserve((size_t)n);
            for (uint64_t k = 0; k < n; ++k) {
                t.quant.zero_points.push_back(read_f32(tdata + zp_off + k * 4));
            }
        }
        t.valid = true;
        m.tensor_by_id[t.id] = m.tensors.size();
        m.tensor_by_name[t.name] = m.tensors.size();
        m.tensors.push_back(t);
    }
    if (c.options->require_tensors && m.tensors.empty()) {
        return c.fail(LoadErrorCode::BadTensor, "model has no tensors", dir_sec->id);
    }
    return true;
}

static bool decode_attr(ParseCtx& c, uint32_t kind, const uint8_t* p, uint32_t len,
                        AttrValue& out, uint32_t sid) {
    switch (kind) {
        case 1: {  // signed integers (i64 array, or i32 array fallback)
            out.kind = AttrValue::Kind::Ints;
            if (len == 8) {
                out.kind = AttrValue::Kind::Int;
                out.i = (int64_t)read_u64(p);
                return true;
            }
            if ((len % 8) == 0) {
                out.ints.clear();
                for (uint32_t off = 0; off < len; off += 8) {
                    out.ints.push_back((int64_t)read_u64(p + off));
                }
                return true;
            }
            if ((len % 4) == 0) {
                out.ints.clear();
                for (uint32_t off = 0; off < len; off += 4) {
                    out.ints.push_back((int64_t)(int32_t)read_u32(p + off));
                }
                return true;
            }
            return c.fail(LoadErrorCode::BadGraph, "graph int attribute length invalid", sid);
        }
        case 2: {  // f32 array
            if ((len % 4) != 0) {
                return c.fail(LoadErrorCode::BadGraph, "graph float attribute length invalid", sid);
            }
            if (len == 4) {
                out.kind = AttrValue::Kind::Float;
                out.f = (double)read_f32(p);
                return true;
            }
            out.kind = AttrValue::Kind::Floats;
            out.floats.clear();
            for (uint32_t off = 0; off < len; off += 4) {
                out.floats.push_back(read_f32(p + off));
            }
            return true;
        }
        case 3: {  // UTF-8 string
            out.kind = AttrValue::Kind::String;
            out.s.assign(reinterpret_cast<const char*>(p), len);
            return true;
        }
        case 4: {  // raw bytes
            out.kind = AttrValue::Kind::Bytes;
            out.bytes.assign(p, p + len);
            return true;
        }
        default:
            return c.fail(LoadErrorCode::BadGraph, "unknown graph attribute kind", sid);
    }
}

static bool parse_graph(ParseCtx& c) {
    RuntimeModel& m = *c.model;
    const SectionInfo* meta_sec = m.find_section(kSecGraphMeta);
    const SectionInfo* nodes_sec = m.find_section(kSecGraphNodes);
    const SectionInfo* edges_sec = m.find_section(kSecGraphEdges);
    const SectionInfo* attrs_sec = m.find_section(kSecGraphAttrs);
    const SectionInfo* adata_sec = m.find_section(kSecGraphAttrData);
    if (!meta_sec && !nodes_sec && !edges_sec && !attrs_sec && !adata_sec) {
        if (c.options->require_graph) {
            return c.fail(LoadErrorCode::BadGraph, "model has no graph");
        }
        return true;
    }
    if (!meta_sec) {
        return c.fail(LoadErrorCode::BadGraph, "graph sections present without GraphMeta");
    }
    const uint8_t* gp = section_ptr(m, meta_sec);
    if (meta_sec->size != kGraphMetaSize || meta_sec->count != 1) {
        return c.fail(LoadErrorCode::BadGraph, "GraphMeta size/count invalid", meta_sec->id);
    }
    if (std::memcmp(gp, "QGRP", 4) != 0) {
        return c.fail(LoadErrorCode::BadGraph, "GraphMeta magic mismatch", meta_sec->id);
    }
    uint16_t version = read_u16(gp + 4);
    uint16_t hsize = read_u16(gp + 6);
    uint32_t node_count = read_u32(gp + 8);
    uint32_t edge_count = read_u32(gp + 12);
    uint32_t attr_count = read_u32(gp + 16);
    uint32_t input_count = read_u32(gp + 20);
    uint32_t output_count = read_u32(gp + 24);
    uint32_t gflags = read_u32(gp + 28);
    if (version != 1 || hsize != kGraphMetaSize) {
        return c.fail(LoadErrorCode::BadGraph, "GraphMeta version/header size invalid", meta_sec->id);
    }

    const uint8_t* np = nullptr;
    const uint8_t* ep = nullptr;
    const uint8_t* ap = nullptr;
    const uint8_t* adp = nullptr;
    uint64_t adsize = 0;
    if (node_count > 0) {
        if (!nodes_sec) return c.fail(LoadErrorCode::BadGraph, "GraphNodes missing");
        uint64_t need = 0;
        if (!checked_mul(node_count, kGraphNodeRecSize, need) || need != nodes_sec->size ||
            nodes_sec->count != node_count) {
            return c.fail(LoadErrorCode::BadGraph, "GraphNodes size/count mismatch", nodes_sec->id);
        }
        np = section_ptr(m, nodes_sec);
    } else if (nodes_sec && (nodes_sec->size != 0 || nodes_sec->count != 0)) {
        return c.fail(LoadErrorCode::BadGraph, "GraphNodes nonempty but node_count is 0", nodes_sec->id);
    }
    if (edge_count > 0) {
        if (!edges_sec) return c.fail(LoadErrorCode::BadGraph, "GraphEdges missing");
        uint64_t need = 0;
        if (!checked_mul(edge_count, kGraphEdgeRecSize, need) || need != edges_sec->size ||
            edges_sec->count != edge_count) {
            return c.fail(LoadErrorCode::BadGraph, "GraphEdges size/count mismatch", edges_sec->id);
        }
        ep = section_ptr(m, edges_sec);
    } else if (edges_sec && (edges_sec->size != 0 || edges_sec->count != 0)) {
        return c.fail(LoadErrorCode::BadGraph, "GraphEdges nonempty but edge_count is 0", edges_sec->id);
    }
    if (attr_count > 0) {
        if (!attrs_sec) return c.fail(LoadErrorCode::BadGraph, "GraphAttrs missing");
        uint64_t need = 0;
        if (!checked_mul(attr_count, kGraphAttrRecSize, need) || need != attrs_sec->size ||
            attrs_sec->count != attr_count) {
            return c.fail(LoadErrorCode::BadGraph, "GraphAttrs size/count mismatch", attrs_sec->id);
        }
        ap = section_ptr(m, attrs_sec);
        if (!adata_sec) return c.fail(LoadErrorCode::BadGraph, "GraphAttrData missing");
        adp = section_ptr(m, adata_sec);
        adsize = adata_sec->size;
    } else if (adata_sec && adata_sec->size == 0) {
        adp = section_ptr(m, adata_sec);
        adsize = 0;
    } else if (adata_sec) {
        adp = section_ptr(m, adata_sec);
        adsize = adata_sec->size;
    }
    if (adata_sec && !adp) {
        adp = section_ptr(m, adata_sec);
        adsize = adata_sec->size;
    }

    Graph g;
    g.present = true;
    g.flags = gflags;
    g.inputs.reserve(input_count);
    g.outputs.reserve(output_count);
    if (input_count > 0 || output_count > 0) {
        if (!adp) return c.fail(LoadErrorCode::BadGraph, "graph inputs/outputs require GraphAttrData");
        uint64_t total = (uint64_t)input_count + output_count;
        if (total > UINT32_MAX / 4 || total * 4 > adsize) {
            return c.fail(LoadErrorCode::BadGraph, "graph input/output table out of bounds");
        }
    }
    for (uint32_t i = 0; i < input_count; ++i) g.inputs.push_back(read_u32(adp + i * 4));
    for (uint32_t i = 0; i < output_count; ++i) {
        g.outputs.push_back(read_u32(adp + (input_count + i) * 4));
    }

    g.nodes.reserve(node_count);
    for (uint32_t i = 0; i < node_count; ++i) {
        const uint8_t* r = np + (uint64_t)i * kGraphNodeRecSize;
        GraphNode n;
        n.id = read_u32(r);
        uint32_t op_off = read_u32(r + 4);
        uint32_t op_len = read_u32(r + 8);
        uint32_t name_off = read_u32(r + 12);
        uint32_t name_len = read_u32(r + 16);
        uint32_t input_off = read_u32(r + 20);
        uint32_t input_cnt = read_u32(r + 24);
        uint32_t output_off = read_u32(r + 28);
        uint32_t output_cnt = read_u32(r + 32);
        uint32_t attr_begin = read_u32(r + 36);
        uint32_t attr_cnt = read_u32(r + 40);
        if (g.node_by_id.find(n.id) != g.node_by_id.end()) {
            return c.fail(LoadErrorCode::BadGraph, "duplicate graph node id");
        }
        bool ok_op = false, ok_name = true;
        n.op = m.string_copy(op_off, op_len, &ok_op);
        n.name = m.string_copy(name_off, name_len, &ok_name);
        if (!ok_op || !ok_name || n.op.empty()) {
            return c.fail(LoadErrorCode::BadGraph, "graph node op/name string invalid");
        }
        if (input_cnt > 0) {
            if (!adp) return c.fail(LoadErrorCode::BadGraph, "graph node inputs missing AttrData");
            if ((input_off % 4) != 0 || input_off > adsize ||
                (uint64_t)input_cnt * 4 > adsize - input_off) {
                return c.fail(LoadErrorCode::BadGraph, "graph node input array out of bounds");
            }
            n.inputs.reserve(input_cnt);
            for (uint32_t k = 0; k < input_cnt; ++k) {
                n.inputs.push_back(read_u32(adp + input_off + k * 4));
            }
        }
        if (output_cnt > 0) {
            if (!adp) return c.fail(LoadErrorCode::BadGraph, "graph node outputs missing AttrData");
            if ((output_off % 4) != 0 || output_off > adsize ||
                (uint64_t)output_cnt * 4 > adsize - output_off) {
                return c.fail(LoadErrorCode::BadGraph, "graph node output array out of bounds");
            }
            n.outputs.reserve(output_cnt);
            for (uint32_t k = 0; k < output_cnt; ++k) {
                n.outputs.push_back(read_u32(adp + output_off + k * 4));
            }
        }
        if ((uint64_t)attr_begin + attr_cnt > attr_count) {
            return c.fail(LoadErrorCode::BadGraph, "graph node attr range out of bounds");
        }
        g.node_by_id[n.id] = g.nodes.size();
        g.nodes.push_back(std::move(n));
    }
    if (ep) {
        g.edges.reserve(edge_count);
        for (uint32_t i = 0; i < edge_count; ++i) {
            const uint8_t* r = ep + (uint64_t)i * kGraphEdgeRecSize;
            GraphEdge e;
            e.from = read_u32(r);
            e.to = read_u32(r + 4);
            e.port = read_u32(r + 8);
            uint32_t res = read_u32(r + 12);
            if (res != 0) return c.fail(LoadErrorCode::BadGraph, "GraphEdge reserved nonzero");
            if (!g.find_node(e.from) || !g.find_node(e.to)) {
                return c.fail(LoadErrorCode::BadGraph, "GraphEdge references unknown node");
            }
            g.edges.push_back(e);
        }
    }
    if (ap) {
        for (uint32_t i = 0; i < attr_count; ++i) {
            const uint8_t* r = ap + (uint64_t)i * kGraphAttrRecSize;
            uint32_t node_id = read_u32(r);
            uint32_t name_off = read_u32(r + 4);
            uint32_t name_len = read_u32(r + 8);
            uint32_t kind = read_u32(r + 12);
            uint32_t data_off = read_u32(r + 16);
            uint32_t data_len = read_u32(r + 20);
            GraphNode* node = g.find_node(node_id);
            if (!node) return c.fail(LoadErrorCode::BadGraph, "GraphAttr references unknown node");
            bool ok_name = false;
            std::string name = m.string_copy(name_off, name_len, &ok_name);
            if (!ok_name || name.empty()) {
                return c.fail(LoadErrorCode::BadGraph, "GraphAttr name string invalid");
            }
            if (!adp || data_off > adsize || data_len > adsize - data_off) {
                return c.fail(LoadErrorCode::BadGraph, "GraphAttr data out of bounds");
            }
            AttrValue val;
            if (!decode_attr(c, kind, adp + data_off, data_len, val, attrs_sec ? attrs_sec->id : 0)) {
                return false;
            }
            if (node->attrs.find(name) != node->attrs.end()) {
                return c.fail(LoadErrorCode::BadGraph, "duplicate attribute '" + name + "' on node");
            }
            node->attrs[name] = std::move(val);
        }
    }
    if (c.options->validate_graph) {
        std::unordered_map<uint32_t, uint32_t> producer;
        for (const GraphNode& n : g.nodes) {
            for (uint32_t out_id : n.outputs) {
                auto it = producer.find(out_id);
                if (it != producer.end()) {
                    return c.fail(LoadErrorCode::BadGraph,
                                  "tensor id " + std::to_string(out_id) +
                                      " has multiple producers");
                }
                producer[out_id] = n.id;
            }
        }
    }
    m.graph = std::move(g);
    return true;
}

static bool parse_tokenizer(ParseCtx& c) {
    RuntimeModel& m = *c.model;
    const SectionInfo* cfg = m.find_section(kSecTokenizerConfig);
    const SectionInfo* vocab = m.find_section(kSecTokenizerVocab);
    const SectionInfo* merges = m.find_section(kSecTokenizerMerges);
    const SectionInfo* scores = m.find_section(kSecTokenizerScores);
    if (!cfg && !vocab && !merges && !scores) {
        if (c.options->require_tokenizer) {
            return c.fail(LoadErrorCode::BadTokenizer, "model has no tokenizer");
        }
        return true;
    }
    TokenizerData& t = m.tokenizer;
    t.present = true;
    if (cfg) {
        const uint8_t* p = section_ptr(m, cfg);
        if (cfg->size != 64 || cfg->count != 1) {
            return c.fail(LoadErrorCode::BadTokenizer,
                          "TokenizerConfig must be 64 bytes with count 1", cfg->id);
        }
        t.config_present = true;
        t.config_raw = ByteSpan{p, cfg->size};
        t.vocab_size = read_u32(p + 0);
        t.merge_count = read_u32(p + 4);
        t.bos_id = (int32_t)read_u32(p + 8);
        t.eos_id = (int32_t)read_u32(p + 12);
        t.pad_id = (int32_t)read_u32(p + 16);
        t.unk_id = (int32_t)read_u32(p + 20);
        t.model_type = read_u32(p + 24);
        t.score_count = read_u32(p + 28);
        t.flags = read_u32(p + 32);
    }
    if (vocab) {
        const uint8_t* p = section_ptr(m, vocab);
        t.vocab_raw = ByteSpan{p, vocab->size};
        if (!t.config_present) t.vocab_size = (uint32_t)vocab->count;
        if (vocab->count > 0 && vocab->size == vocab->count * 16) {
            t.vocab_tokens.reserve((size_t)vocab->count);
            t.vocab_ids.reserve((size_t)vocab->count);
            for (uint64_t i = 0; i < vocab->count; ++i) {
                const uint8_t* r = p + i * 16;
                uint32_t off = read_u32(r);
                uint32_t len = read_u32(r + 4);
                uint32_t id = read_u32(r + 8);
                bool ok = false;
                std::string s = m.string_copy(off, len, &ok);
                if (!ok) {
                    return c.fail(LoadErrorCode::BadTokenizer,
                                  "TokenizerVocab token string invalid", vocab->id);
                }
                t.vocab_tokens.push_back(std::move(s));
                t.vocab_ids.push_back(id);
            }
        }
    }
    if (merges) {
        const uint8_t* p = section_ptr(m, merges);
        t.merges_raw = ByteSpan{p, merges->size};
        if (merges->count > 0 && merges->size == merges->count * 16) {
            for (uint64_t i = 0; i < merges->count; ++i) {
                const uint8_t* r = p + i * 16;
                bool ok1 = false, ok2 = false;
                std::string a = m.string_copy(read_u32(r), read_u32(r + 4), &ok1);
                std::string b = m.string_copy(read_u32(r + 8), read_u32(r + 12), &ok2);
                if (!ok1 || !ok2) {
                    return c.fail(LoadErrorCode::BadTokenizer,
                                  "TokenizerMerge string reference invalid", merges->id);
                }
                t.merges.emplace_back(std::move(a), std::move(b));
            }
        }
    }
    if (scores) {
        const uint8_t* p = section_ptr(m, scores);
        t.scores_raw = ByteSpan{p, scores->size};
        if (scores->count > 0 && scores->size == scores->count * 16) {
            for (uint64_t i = 0; i < scores->count; ++i) {
                const uint8_t* r = p + i * 16;
                bool ok = false;
                std::string s = m.string_copy(read_u32(r), read_u32(r + 4), &ok);
                if (!ok) {
                    return c.fail(LoadErrorCode::BadTokenizer,
                                  "TokenizerScore string reference invalid", scores->id);
                }
                t.scores.emplace_back(std::move(s), read_f32(r + 8));
            }
        }
    }
    return true;
}

static bool parse_index_sections(ParseCtx& c) {
    RuntimeModel& m = *c.model;
    auto set_span = [&](uint32_t id, ByteSpan& dst, const SectionInfo*& sec_out) -> bool {
        const SectionInfo* s = m.find_section(id);
        sec_out = s;
        if (!s) return true;
        dst = ByteSpan{c.base + s->offset, s->size};
        return true;
    };
    const SectionInfo* secs[19] = {};
    if (!set_span(kSecIndexConfig, m.index.config, secs[0])) return false;
    set_span(kSecIndexDocs, m.index.docs, secs[1]);
    set_span(kSecIndexDocContent, m.index.doc_content, secs[2]);
    set_span(kSecIndexTerms, m.index.terms, secs[3]);
    set_span(kSecIndexPostings, m.index.postings, secs[4]);
    set_span(kSecIndexSkip, m.index.skip, secs[5]);
    set_span(kSecIndexDocMap, m.index.doc_map, secs[6]);
    set_span(kSecPatternTable, m.index.patterns, secs[7]);
    set_span(kSecAliases, m.index.aliases, secs[8]);
    set_span(kSecPins, m.index.pins, secs[9]);
    set_span(kSecCues, m.index.cues, secs[10]);
    set_span(kSecSymbols, m.index.symbols, secs[11]);
    set_span(kSecSymbolEdgeOff, m.index.symbol_edge_offsets, secs[12]);
    set_span(kSecSymbolEdges, m.index.symbol_edges, secs[13]);
    set_span(kSecRules, m.index.rules, secs[14]);
    set_span(kSecRuleConds, m.index.rule_conditions, secs[15]);
    set_span(kSecEvidenceLinks, m.index.evidence_links, secs[16]);
    set_span(kSecTypeSchema, m.index.type_schema, secs[17]);
    set_span(kSecIntentSeeds, m.index.intent_seeds, secs[18]);

    if (secs[0]) {
        if (secs[0]->size != 64 || secs[0]->count != 1) {
            return c.fail(LoadErrorCode::BadIndex,
                          "IndexConfig must be 64 bytes with count 1", secs[0]->id);
        }
    }
    m.index.present = secs[0] || secs[1] || secs[2] || secs[3] || secs[4] || secs[5] || secs[6];
    if (secs[1]) m.index.doc_count = secs[1]->count;
    if (secs[3]) m.index.term_count = secs[3]->count;
    if (secs[5]) m.index.skip_count = secs[5]->count;
    if (secs[6]) m.index.doc_map_count = secs[6]->count;
    return true;
}

static bool parse_model(const std::shared_ptr<MappedFile>& mapping, const LoadOptions& options,
                        std::shared_ptr<RuntimeModel>& out, LoadError& error) {
    ParseCtx c;
    c.mapping = mapping;
    c.base = mapping->data();
    c.file_size = mapping->size();
    c.options = &options;
    c.error = &error;

    if (!is_le_host()) {
        return c.fail(LoadErrorCode::UnsupportedVersion,
                      "big-endian host is not supported by the zero-copy loader");
    }
    if (c.file_size < (uint64_t)kHeaderSize + kFooterSize) {
        return c.fail(LoadErrorCode::Truncated, "file smaller than header + footer");
    }
    const uint8_t* h = c.base;
    if (std::memcmp(h, kHeaderMagic, 8) != 0) {
        return c.fail(LoadErrorCode::BadMagic, "header magic mismatch");
    }
    uint16_t major = read_u16(h + 8);
    uint16_t minor = read_u16(h + 10);
    uint32_t hsize = read_u32(h + 12);
    uint32_t section_count = read_u32(h + 16);
    uint32_t flags = read_u32(h + 20);
    uint32_t checksum_alg = read_u32(h + 24);
    uint32_t header_crc = read_u32(h + 28);
    uint64_t dir_off = read_u64(h + 32);
    uint64_t dir_size = read_u64(h + 40);
    uint32_t dir_crc = read_u32(h + 48);
    uint32_t r0 = read_u32(h + 52);
    uint64_t file_size = read_u64(h + 56);
    uint64_t footer_off = read_u64(h + 64);
    uint64_t created = read_u64(h + 72);
    uint64_t feature_bits = read_u64(h + 80);
    uint64_t first_sec = read_u64(h + 88);
    uint64_t hr1 = read_u64(h + 96);
    uint64_t hr2 = read_u64(h + 104);
    uint64_t hr3 = read_u64(h + 112);
    uint64_t hr4 = read_u64(h + 120);

    VersionInfo vi;
    vi.major = major;
    vi.minor = minor;
    vi.flags = flags;
    vi.checksum_alg = checksum_alg;
    vi.section_count = section_count;
    vi.header_crc32c = header_crc;
    vi.file_size = file_size;
    vi.footer_offset = footer_off;
    vi.created_unix = created;
    vi.feature_bits = feature_bits;
    vi.first_section_offset = first_sec;

    std::string compat_err;
    if (!check_version_compatible(vi, options, compat_err)) {
        return c.fail(LoadErrorCode::UnsupportedVersion, compat_err);
    }
    if (hsize != kHeaderSize) return c.fail(LoadErrorCode::BadHeader, "header_size is not 128");
    if (r0 != 0 || hr1 != 0 || hr2 != 0 || hr3 != 0 || hr4 != 0) {
        return c.fail(LoadErrorCode::BadHeader, "header reserved fields nonzero");
    }
    {
        uint8_t copy[kHeaderSize];
        std::memcpy(copy, h, kHeaderSize);
        write_u32(copy + 28, 0);
        if (crc32c(copy, kHeaderSize) != header_crc) {
            return c.fail(LoadErrorCode::BadChecksum, "header crc32c mismatch");
        }
    }
    if (dir_off != kHeaderSize) return c.fail(LoadErrorCode::BadHeader, "directory_offset is not 128");
    uint64_t expected_dir_size = 0;
    if (!checked_mul(section_count, (uint64_t)kDirectoryEntrySize, expected_dir_size) ||
        dir_size != expected_dir_size) {
        return c.fail(LoadErrorCode::BadHeader, "directory_size mismatch");
    }
    uint64_t expected_first = 0;
    if (!checked_add(kHeaderSize, dir_size, expected_first) ||
        !align_up(expected_first, 64, expected_first)) {
        return c.fail(LoadErrorCode::BadHeader, "first_section_offset overflow");
    }
    if (first_sec != expected_first) {
        return c.fail(LoadErrorCode::BadHeader, "first_section_offset mismatch");
    }
    if (file_size != c.file_size) {
        return c.fail(LoadErrorCode::BadHeader, "file_size does not match actual file size");
    }
    if (footer_off != file_size - kFooterSize || footer_off < expected_first ||
        (footer_off % 64) != 0) {
        return c.fail(LoadErrorCode::BadHeader, "footer_offset invalid");
    }
    if (crc32c(c.base + kHeaderSize, (size_t)dir_size) != dir_crc) {
        return c.fail(LoadErrorCode::BadChecksum, "directory crc32c mismatch");
    }

    // Footer.
    const uint8_t* f = c.base + footer_off;
    if (std::memcmp(f, kFooterMagic, 8) != 0) {
        return c.fail(LoadErrorCode::BadFooter, "footer magic mismatch");
    }
    if (read_u32(f + 8) != kFooterSize) return c.fail(LoadErrorCode::BadFooter, "footer_size != 64");
    if (read_u32(f + 12) != kChecksumAlgCrc32c) {
        return c.fail(LoadErrorCode::BadFooter, "footer checksum_alg invalid");
    }
    if (read_u64(f + 16) != dir_off || read_u64(f + 24) != dir_size ||
        read_u32(f + 32) != dir_crc || read_u64(f + 40) != file_size) {
        return c.fail(LoadErrorCode::BadFooter, "footer/header field mismatch");
    }
    {
        uint8_t fcopy[kFooterSize];
        std::memcpy(fcopy, f, kFooterSize);
        write_u32(fcopy + 36, 0);
        if (crc32c(fcopy, kFooterSize) != read_u32(f + 36)) {
            return c.fail(LoadErrorCode::BadChecksum, "footer crc32c mismatch");
        }
    }
    if (std::memcmp(f + 56, kEndMagic, 8) != 0) {
        return c.fail(LoadErrorCode::BadFooter, "end magic mismatch");
    }
    if (read_u32(f + 52) != 0) return c.fail(LoadErrorCode::BadFooter, "footer reserved nonzero");
    if (options.verify_file_crc) {
        if (crc32c(c.base, (size_t)footer_off) != read_u32(f + 48)) {
            return c.fail(LoadErrorCode::BadChecksum, "file crc32c mismatch");
        }
    }

    auto model = std::make_shared<RuntimeModel>();
    model->mapping = mapping;
    model->path = mapping->path();
    model->version = vi;
    c.model = model.get();

    // Gap between directory end and first section must be zeros.
    if (options.verify_zero_gaps) {
        uint64_t gap_start = kHeaderSize + dir_size;
        if (gap_start < first_sec &&
            !bytes_are_zero(c.base + gap_start, first_sec - gap_start)) {
            return c.fail(LoadErrorCode::BadDirectory, "nonzero gap before first section");
        }
    }

    // Directory entries.
    std::set<uint32_t> seen_ids;
    uint64_t prev_offset = 0;
    uint64_t prev_end = expected_first;
    bool first_entry = true;
    model->sections.reserve(section_count);
    for (uint32_t i = 0; i < section_count; ++i) {
        const uint8_t* e = c.base + kHeaderSize + (uint64_t)i * kDirectoryEntrySize;
        SectionInfo s;
        s.id = read_u32(e);
        s.kind = read_u16(e + 4);
        s.flags = read_u16(e + 6);
        s.offset = read_u64(e + 8);
        s.size = read_u64(e + 16);
        s.count = read_u64(e + 24);
        s.crc32c = read_u32(e + 32);
        s.crc32_ieee = read_u32(e + 36);
        s.alignment = read_u32(e + 40);
        s.payload_version = read_u32(e + 44);
        uint64_t er0 = read_u64(e + 48);
        uint64_t er1 = read_u64(e + 56);
        if (er0 != 0 || er1 != 0) {
            return c.fail(LoadErrorCode::BadDirectory, "directory reserved fields nonzero", s.id);
        }
        if (!seen_ids.insert(s.id).second) {
            return c.fail(LoadErrorCode::BadDirectory, "duplicate section id", s.id);
        }
        if (!is_known_kind(s.kind)) {
            return c.fail(LoadErrorCode::BadDirectory, "unknown section kind", s.id);
        }
        s.known = is_known_section_id(s.id);
        if (s.known) {
            uint16_t expect_kind = expected_kind_for_section(s.id);
            if (expect_kind != 0 && expect_kind != s.kind) {
                return c.fail(LoadErrorCode::BadDirectory, "section kind mismatch for id", s.id);
            }
        }
        if ((s.flags & ~kKnownSectionFlags) != 0) {
            return c.fail(LoadErrorCode::BadDirectory, "unknown/reserved section flags set", s.id);
        }
        if (!is_power_of_two(s.alignment) || s.alignment < 64) {
            return c.fail(LoadErrorCode::BadDirectory, "invalid section alignment", s.id);
        }
        if (!s.known && (s.flags & kSectionFlagRequired) != 0 &&
            !options.allow_unknown_required) {
            return c.fail(LoadErrorCode::BadDirectory, "unknown required section", s.id);
        }
        if (!s.known && !options.allow_unknown_sections) {
            return c.fail(LoadErrorCode::BadDirectory, "unknown section disallowed", s.id);
        }
        if ((s.offset % s.alignment) != 0) {
            return c.fail(LoadErrorCode::BadDirectory, "section offset not aligned", s.id);
        }
        if (s.offset < expected_first) {
            return c.fail(LoadErrorCode::BadDirectory, "section offset overlaps directory", s.id);
        }
        if (!first_entry && s.offset < prev_offset) {
            return c.fail(LoadErrorCode::BadDirectory, "directory not sorted by offset", s.id);
        }
        uint64_t end = 0;
        if (!checked_add(s.offset, s.size, end) || end > footer_off) {
            return c.fail(LoadErrorCode::BadDirectory, "section payload out of bounds", s.id);
        }
        if (s.offset < prev_end) {
            return c.fail(LoadErrorCode::BadDirectory, "section payload overlaps previous section", s.id);
        }
        if (options.verify_zero_gaps && s.offset > prev_end &&
            !bytes_are_zero(c.base + prev_end, s.offset - prev_end)) {
            return c.fail(LoadErrorCode::BadDirectory, "nonzero gap between sections", s.id);
        }
        if (s.known && s.payload_version > 1) {
            return c.fail(LoadErrorCode::UnsupportedVersion,
                          "unsupported section payload_version", s.id);
        }
        if (s.payload_version == 0 || s.payload_version > 1) {
            if (s.known) {
                return c.fail(LoadErrorCode::BadDirectory, "invalid section payload_version", s.id);
            }
        }
        if (options.verify_checksums) {
            const uint8_t* p = c.base + s.offset;
            if (crc32c(p, (size_t)s.size) != s.crc32c) {
                return c.fail(LoadErrorCode::BadChecksum, "section crc32c mismatch", s.id);
            }
            if (crc32_ieee(p, (size_t)s.size) != s.crc32_ieee) {
                return c.fail(LoadErrorCode::BadChecksum, "section crc32 mismatch", s.id);
            }
            s.validated = true;
        }
        prev_offset = s.offset;
        prev_end = end;
        first_entry = false;
        model->section_index[s.id] = model->sections.size();
        model->sections.push_back(s);
    }
    if (options.verify_zero_gaps && prev_end < footer_off &&
        !bytes_are_zero(c.base + prev_end, footer_off - prev_end)) {
        return c.fail(LoadErrorCode::BadDirectory, "nonzero gap before footer");
    }

    if (!parse_strings(c)) return false;
    if (!parse_meta(c)) return false;
    if (!parse_tensors(c)) return false;
    if (!parse_tokenizer(c)) return false;
    if (!parse_index_sections(c)) return false;
    if (!parse_graph(c)) return false;

    if (options.require_tensors && model->tensors.empty()) {
        return c.fail(LoadErrorCode::BadTensor, "model has no tensors");
    }
    if (options.require_graph && !model->graph.present) {
        return c.fail(LoadErrorCode::BadGraph, "model has no graph");
    }
    if (options.require_tokenizer && !model->tokenizer.present) {
        return c.fail(LoadErrorCode::BadTokenizer, "model has no tokenizer");
    }

    out = model;
    return true;
}

} // namespace

// ---- Loader ----------------------------------------------------------------

bool Loader::load(const std::string& path, const LoadOptions& options,
                  std::shared_ptr<RuntimeModel>& out_model, LoadError& error) {
    error.clear();
    if (path.empty()) {
        error.code = LoadErrorCode::InvalidArgument;
        error.message = "empty path";
        return false;
    }
    auto mapping = std::make_shared<MappedFile>();
    std::string map_err;
    if (!mapping->open(path, map_err)) {
        error.code = LoadErrorCode::IoError;
        error.message = map_err;
        return false;
    }
    std::shared_ptr<RuntimeModel> model;
    if (!parse_model(mapping, options, model, error)) {
        return false;
    }
    out_model = std::move(model);
    return true;
}

bool Loader::load(const std::string& path, const LoadOptions& options, LoadError& error) {
    std::shared_ptr<RuntimeModel> model;
    if (!load(path, options, model, error)) return false;
    path_ = path;
    options_ = options;
    model_ = std::move(model);
    return true;
}

bool Loader::reload(LoadError& error) {
    if (path_.empty()) {
        error.clear();
        error.code = LoadErrorCode::InvalidArgument;
        error.message = "no file has been loaded";
        return false;
    }
    return reload(path_, options_, error);
}

bool Loader::reload(const std::string& path, const LoadOptions& options, LoadError& error) {
    std::shared_ptr<RuntimeModel> model;
    if (!load(path, options, model, error)) {
        // Keep prior model/path/options on failure.
        return false;
    }
    path_ = path;
    options_ = options;
    model_ = std::move(model);
    return true;
}

bool Loader::validate_only(const std::string& path, const LoadOptions& options,
                           ValidationReport& report) {
    report = ValidationReport{};
    LoadError err;
    std::shared_ptr<RuntimeModel> model;
    bool ok = load(path, options, model, err);
    if (ok && model) {
        report.valid = true;
        report.file_size = model->mapped_size();
        report.section_count = (uint32_t)model->sections.size();
    } else {
        report.valid = false;
        report.errors.push_back(err.to_string());
        if (model) {
            report.file_size = model->mapped_size();
            report.section_count = (uint32_t)model->sections.size();
        }
    }
    return ok;
}

bool Loader::probe_version(const std::string& path, VersionInfo& info, LoadError& error) {
    return probe_qbin_version(path, info, error);
}

} // namespace runtime
} // namespace qwan
