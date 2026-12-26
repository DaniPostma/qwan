// QWAN compiler backend — internal emitter-facing model (IR hand-off types).
//
// This header defines the documented internal interface between the compiler
// IR (A09) and the qbin v2 backend (A10).  A09 lowers its typed neural IR into
// an EmitterModel; the backend lowers an EmitterModel into a deterministic
// qbin v2 file (docs/spec/qbin-v2.md) using the byte layouts frozen there and
// the op/attribute vocabulary from docs/spec/neural-ir.md.
#ifndef QWAN_COMPILER_BACKEND_EMITTER_MODEL_HPP
#define QWAN_COMPILER_BACKEND_EMITTER_MODEL_HPP

#include <cstdint>
#include <cstring>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

namespace qwan {
namespace compiler {
namespace backend {

// ---------------------------------------------------------------------------
// Small little-endian byte helpers shared by the backend translation units.
// ---------------------------------------------------------------------------
namespace detail {

inline void appendU8(std::vector<std::uint8_t>& out, std::uint8_t v) {
    out.push_back(v);
}

inline void appendU16(std::vector<std::uint8_t>& out, std::uint16_t v) {
    out.push_back(static_cast<std::uint8_t>(v & 0xFFu));
    out.push_back(static_cast<std::uint8_t>((v >> 8) & 0xFFu));
}

inline void appendU32(std::vector<std::uint8_t>& out, std::uint32_t v) {
    out.push_back(static_cast<std::uint8_t>(v & 0xFFu));
    out.push_back(static_cast<std::uint8_t>((v >> 8) & 0xFFu));
    out.push_back(static_cast<std::uint8_t>((v >> 16) & 0xFFu));
    out.push_back(static_cast<std::uint8_t>((v >> 24) & 0xFFu));
}

inline void appendU64(std::vector<std::uint8_t>& out, std::uint64_t v) {
    for (int i = 0; i < 8; ++i) {
        out.push_back(static_cast<std::uint8_t>((v >> (8 * i)) & 0xFFu));
    }
}

inline void writeU16(std::vector<std::uint8_t>& buf, std::size_t off,
                     std::uint16_t v) {
    if (off + 2 > buf.size()) return;
    buf[off] = static_cast<std::uint8_t>(v & 0xFFu);
    buf[off + 1] = static_cast<std::uint8_t>((v >> 8) & 0xFFu);
}

inline void writeU32(std::vector<std::uint8_t>& buf, std::size_t off,
                     std::uint32_t v) {
    if (off + 4 > buf.size()) return;
    buf[off] = static_cast<std::uint8_t>(v & 0xFFu);
    buf[off + 1] = static_cast<std::uint8_t>((v >> 8) & 0xFFu);
    buf[off + 2] = static_cast<std::uint8_t>((v >> 16) & 0xFFu);
    buf[off + 3] = static_cast<std::uint8_t>((v >> 24) & 0xFFu);
}

inline void writeU64(std::vector<std::uint8_t>& buf, std::size_t off,
                     std::uint64_t v) {
    if (off + 8 > buf.size()) return;
    for (int i = 0; i < 8; ++i) {
        buf[off + static_cast<std::size_t>(i)] =
            static_cast<std::uint8_t>((v >> (8 * i)) & 0xFFu);
    }
}

inline std::uint32_t readU32(const std::vector<std::uint8_t>& buf,
                             std::size_t off) {
    if (off + 4 > buf.size()) return 0;
    return static_cast<std::uint32_t>(buf[off]) |
           (static_cast<std::uint32_t>(buf[off + 1]) << 8) |
           (static_cast<std::uint32_t>(buf[off + 2]) << 16) |
           (static_cast<std::uint32_t>(buf[off + 3]) << 24);
}

inline std::uint64_t readU64(const std::vector<std::uint8_t>& buf,
                             std::size_t off) {
    if (off + 8 > buf.size()) return 0;
    std::uint64_t v = 0;
    for (int i = 0; i < 8; ++i) {
        v |= static_cast<std::uint64_t>(buf[off + static_cast<std::size_t>(i)])
             << (8 * i);
    }
    return v;
}

inline std::uint64_t alignUp(std::uint64_t value, std::uint64_t alignment) {
    if (alignment == 0) return value;
    return (value + alignment - 1) & ~(alignment - 1);
}

inline void padTo(std::vector<std::uint8_t>& out, std::uint64_t alignment) {
    const std::uint64_t target = alignUp(out.size(), alignment);
    if (target > out.size()) {
        out.resize(static_cast<std::size_t>(target), 0);
    }
}

} // namespace detail

// ---------------------------------------------------------------------------
// String interner
//
// Collects every byte string referenced by the model, sorts/deduplicates in
// ascending unsigned byte order and assigns deterministic string IDs.
// String ID 0 is always the empty string.
// ---------------------------------------------------------------------------
class StringInterner {
public:
    StringInterner();

    // Register a string. Returns a provisional handle (not the final ID until
    // finalize() has been called; callers should look IDs up by value after
    // finalize()).
    void add(const std::string& value);
    void addBytes(const std::uint8_t* data, std::size_t size);
    void addBytes(const std::vector<std::uint8_t>& bytes);

    // Sort and assign IDs. Must be called before idOf()/entries()/data().
    void finalize();

    bool finalized() const { return finalized_; }
    std::uint32_t count() const { return static_cast<std::uint32_t>(strings_.size()); }
    std::uint32_t idOf(const std::string& value) const;
    std::uint32_t idOfBytes(const std::uint8_t* data, std::size_t size) const;

    const std::vector<std::string>& strings() const { return strings_; }
    const std::vector<std::uint64_t>& offsets() const { return offsets_; }
    const std::vector<std::uint32_t>& hashes() const { return hashes_; }
    const std::vector<std::uint8_t>& data() const { return data_; }

private:
    std::vector<std::string> pending_;
    std::vector<std::string> strings_;
    std::vector<std::uint64_t> offsets_;
    std::vector<std::uint32_t> hashes_;
    std::vector<std::uint8_t> data_;
    std::unordered_map<std::string, std::uint32_t> index_;
    bool finalized_ = false;
};

// ---------------------------------------------------------------------------
// Metadata
// ---------------------------------------------------------------------------
enum class MetaKind : std::uint8_t {
    U64 = 0,
    I64 = 1,
    F64 = 2,
    Bool = 3,
    String = 4,
    Bytes = 5,
};

struct MetaValue {
    MetaKind kind = MetaKind::String;
    std::uint64_t u64 = 0;
    std::int64_t i64 = 0;
    double f64 = 0.0;
    bool boolean = false;
    std::string text;
    std::vector<std::uint8_t> bytes;

    static MetaValue makeU64(std::uint64_t v) {
        MetaValue m;
        m.kind = MetaKind::U64;
        m.u64 = v;
        return m;
    }
    static MetaValue makeI64(std::int64_t v) {
        MetaValue m;
        m.kind = MetaKind::I64;
        m.i64 = v;
        return m;
    }
    static MetaValue makeF64(double v) {
        MetaValue m;
        m.kind = MetaKind::F64;
        m.f64 = v;
        return m;
    }
    static MetaValue makeBool(bool v) {
        MetaValue m;
        m.kind = MetaKind::Bool;
        m.boolean = v;
        return m;
    }
    static MetaValue makeString(const std::string& v) {
        MetaValue m;
        m.kind = MetaKind::String;
        m.text = v;
        return m;
    }
    static MetaValue makeBytes(const std::vector<std::uint8_t>& v) {
        MetaValue m;
        m.kind = MetaKind::Bytes;
        m.bytes = v;
        return m;
    }
};

struct EmitterMetaEntry {
    std::string key;
    MetaValue value;
};

// ---------------------------------------------------------------------------
// Tensors
// ---------------------------------------------------------------------------
// Dtype codes match qbin v2 TensorDesc.dtype (1..6). Auto defers to
// BuildOptions::quantization.
enum class TensorDtype : std::uint8_t {
    Auto = 0,
    F32 = 1,
    F16 = 2,
    I8 = 3,
    I4 = 4,
    I32 = 5,
    U8 = 6,
};

enum class QuantScheme : std::uint8_t {
    Auto = 255,
    None = 0,
    PerTensor = 1,
    PerChannel = 2,
    PerGroup = 3,
};

struct EmitterTensor {
    std::string name;
    std::vector<std::uint64_t> shape; // rank 1..8, dims > 0
    TensorDtype dtype = TensorDtype::Auto;
    std::uint32_t layout = 0;         // 0 = row-major, 1 = column-major
    std::uint32_t flags = 0;          // bit0 constant, bit1 trainable

    // Master f32 values. Used when raw_data is empty.
    std::vector<float> values;

    // Pre-encoded element payload (little-endian, already quantized if i8/i4).
    // When non-empty it takes precedence over values for the data payload.
    std::vector<std::uint8_t> raw_data;

    QuantScheme quant = QuantScheme::Auto;
    std::uint32_t quant_axis = 0;
    std::uint32_t group_size = 64;

    // Optional pre-computed quant parameters (count must match scheme).
    std::vector<float> explicit_scales;
    std::vector<std::int32_t> explicit_zero_points;
};

// ---------------------------------------------------------------------------
// Graph
// ---------------------------------------------------------------------------
// Op codes from docs/spec/neural-ir.md section 3.2.
enum class OpCode : std::uint16_t {
    NONE = 0,
    INPUT = 1,
    OUTPUT = 2,
    CONST = 3,
    MATMUL = 4,
    LINEAR = 5,
    EMBEDDING = 6,
    LAYERNORM = 7,
    RMSNORM = 8,
    RELU = 9,
    GELU = 10,
    SILU = 11,
    SOFTMAX = 12,
    ATTENTION = 13,
    CROSS_ENTROPY = 14,
    MSE = 15,
    ADD = 16,
    MUL = 17,
    RESHAPE = 18,
    TRANSPOSE = 19,
    CONCAT = 20,
    CAST = 21,
    QUANTIZE = 22,
    DEQUANTIZE = 23,
};

const char* opName(OpCode op);
bool opCodeFromName(const std::string& name, OpCode& out);
bool isValidOpCode(std::uint16_t code);

enum class AttrType : std::uint8_t {
    U64 = 0,
    I64 = 1,
    F64 = 2,
    Bool = 3,
    String = 4,
    Tensor = 5,
    U64Array = 6,
    I64Array = 7,
    F64Array = 8,
    U32Array = 9,
};

struct EmitterAttr {
    std::string key;
    AttrType type = AttrType::U64;

    std::uint64_t u64 = 0;
    std::int64_t i64 = 0;
    double f64 = 0.0;
    bool boolean = false;
    std::string text;
    std::uint32_t tensor_id = 0;

    std::vector<std::uint64_t> u64s;
    std::vector<std::int64_t> i64s;
    std::vector<double> f64s;
    std::vector<std::uint32_t> u32s;

    static EmitterAttr makeU64(const std::string& k, std::uint64_t v) {
        EmitterAttr a;
        a.key = k;
        a.type = AttrType::U64;
        a.u64 = v;
        return a;
    }
    static EmitterAttr makeI64(const std::string& k, std::int64_t v) {
        EmitterAttr a;
        a.key = k;
        a.type = AttrType::I64;
        a.i64 = v;
        return a;
    }
    static EmitterAttr makeF64(const std::string& k, double v) {
        EmitterAttr a;
        a.key = k;
        a.type = AttrType::F64;
        a.f64 = v;
        return a;
    }
    static EmitterAttr makeBool(const std::string& k, bool v) {
        EmitterAttr a;
        a.key = k;
        a.type = AttrType::Bool;
        a.boolean = v;
        return a;
    }
    static EmitterAttr makeString(const std::string& k, const std::string& v) {
        EmitterAttr a;
        a.key = k;
        a.type = AttrType::String;
        a.text = v;
        return a;
    }
    static EmitterAttr makeTensor(const std::string& k, std::uint32_t id) {
        EmitterAttr a;
        a.key = k;
        a.type = AttrType::Tensor;
        a.tensor_id = id;
        return a;
    }
    static EmitterAttr makeU64Array(const std::string& k,
                                    const std::vector<std::uint64_t>& v) {
        EmitterAttr a;
        a.key = k;
        a.type = AttrType::U64Array;
        a.u64s = v;
        return a;
    }
    static EmitterAttr makeI64Array(const std::string& k,
                                    const std::vector<std::int64_t>& v) {
        EmitterAttr a;
        a.key = k;
        a.type = AttrType::I64Array;
        a.i64s = v;
        return a;
    }
    static EmitterAttr makeF64Array(const std::string& k,
                                    const std::vector<double>& v) {
        EmitterAttr a;
        a.key = k;
        a.type = AttrType::F64Array;
        a.f64s = v;
        return a;
    }
    static EmitterAttr makeU32Array(const std::string& k,
                                    const std::vector<std::uint32_t>& v) {
        EmitterAttr a;
        a.key = k;
        a.type = AttrType::U32Array;
        a.u32s = v;
        return a;
    }
};

struct EmitterNode {
    // Unique non-empty node name. INPUT nodes export graph input names,
    // OUTPUT nodes export output names.
    std::string name;
    OpCode op = OpCode::NONE;
    // Number of output slots. For OUTPUT nodes this should be 0. When 0 for
    // non-OUTPUT nodes the serializer derives it from outgoing edges.
    std::uint32_t output_count = 0;
    std::vector<EmitterAttr> attrs;
};

struct EmitterEdge {
    // Indices into EmitterGraph::nodes in the caller's ordering. The
    // serializer topologically sorts nodes and remaps these indices.
    std::uint32_t src_node = 0;
    std::uint16_t src_slot = 0;
    std::uint32_t dst_node = 0;
    std::uint16_t dst_slot = 0;
};

struct EmitterGraph {
    std::vector<EmitterNode> nodes;
    std::vector<EmitterEdge> edges;
};

// ---------------------------------------------------------------------------
// Raw passthrough sections (tokenizer / index / pattern / reasoning groups)
// ---------------------------------------------------------------------------
// The backend emits these payloads verbatim after validating the section ID,
// count and checksum metadata. This keeps A07/A04/A05-produced payloads
// byte-identical and lets the backend stay independent of those modules.
struct RawSection {
    std::uint32_t id = 0;
    std::uint16_t flags = 0;          // directory flags bits (REQUIRED/BLOB)
    std::uint32_t alignment = 0;      // 0 -> 64; must be power of two >= 64
    std::uint32_t payload_version = 1;
    std::uint64_t count = 0;
    std::vector<std::uint8_t> payload;
};

struct EmitterModel {
    std::vector<EmitterMetaEntry> metadata;
    std::vector<EmitterTensor> tensors;
    EmitterGraph graph;
    bool has_graph = false;

    std::vector<RawSection> tokenizer_sections; // IDs 16..19
    std::vector<RawSection> index_sections;     // IDs 64..70
    std::vector<RawSection> pattern_sections;   // IDs 80, 82, 83, 84
    std::vector<RawSection> reasoning_sections; // IDs 96..103
};

} // namespace backend
} // namespace compiler
} // namespace qwan

#endif // QWAN_COMPILER_BACKEND_EMITTER_MODEL_HPP
