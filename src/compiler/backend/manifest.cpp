#include "manifest.hpp"

#include <sstream>

#include "checksum.hpp"

namespace qwan {
namespace compiler {
namespace backend {

std::string hexU32(std::uint32_t value) {
    static const char* digits = "0123456789abcdef";
    std::string s(8, '0');
    for (int i = 7; i >= 0; --i) {
        s[static_cast<std::size_t>(i)] = digits[value & 0xFu];
        value >>= 4;
    }
    return s;
}

std::string hexU64(std::uint64_t value) {
    static const char* digits = "0123456789abcdef";
    std::string s(16, '0');
    for (int i = 15; i >= 0; --i) {
        s[static_cast<std::size_t>(i)] = digits[value & 0xFu];
        value >>= 4;
    }
    return s;
}

namespace {

std::string jsonEscape(const std::string& in) {
    std::string out;
    out.reserve(in.size() + 2);
    out.push_back('"');
    for (unsigned char c : in) {
        switch (c) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\b': out += "\\b"; break;
            case '\f': out += "\\f"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (c < 0x20) {
                    static const char* digits = "0123456789abcdef";
                    out += "\\u00";
                    out.push_back(digits[(c >> 4) & 0xF]);
                    out.push_back(digits[c & 0xF]);
                } else {
                    out.push_back(static_cast<char>(c));
                }
                break;
        }
    }
    out.push_back('"');
    return out;
}

void key(std::ostringstream& os, const std::string& k, int indent) {
    os << std::string(static_cast<std::size_t>(indent * 2), ' ') << '"' << k
       << "\": ";
}

std::string shapeJson(const std::vector<std::uint64_t>& shape) {
    std::ostringstream os;
    os << '[';
    for (std::size_t i = 0; i < shape.size(); ++i) {
        if (i) os << ", ";
        os << shape[i];
    }
    os << ']';
    return os.str();
}

} // namespace

std::string manifestToJson(const BuildManifest& m, bool include_build_id) {
    std::ostringstream os;
    os << "{\n";
    key(os, "backend", 1) << "\"qwan-compiler-backend\"";
    os << ",\n";

    key(os, "format_major", 1) << m.format_major << ",\n";
    key(os, "format_minor", 1) << m.format_minor << ",\n";
    key(os, "deterministic", 1) << (m.deterministic ? "true" : "false") << ",\n";
    key(os, "alignment", 1) << m.alignment << ",\n";
    key(os, "quantization", 1) << jsonEscape(m.quantization) << ",\n";
    key(os, "granularity", 1) << jsonEscape(m.granularity) << ",\n";
    key(os, "created_unix", 1) << m.created_unix << ",\n";
    key(os, "file_size", 1) << m.file_size << ",\n";
    key(os, "footer_offset", 1) << m.footer_offset << ",\n";
    key(os, "first_section_offset", 1) << m.first_section_offset << ",\n";
    key(os, "flags", 1) << m.flags << ",\n";
    key(os, "feature_bits", 1) << m.feature_bits << ",\n";
    key(os, "header_crc32c", 1) << jsonEscape("0x" + hexU32(m.header_crc32c)) << ",\n";
    key(os, "directory_crc32c", 1)
        << jsonEscape("0x" + hexU32(m.directory_crc32c)) << ",\n";
    key(os, "footer_crc32c", 1)
        << jsonEscape("0x" + hexU32(m.footer_crc32c)) << ",\n";
    key(os, "file_crc32c", 1) << jsonEscape("0x" + hexU32(m.file_crc32c)) << ",\n";
    if (include_build_id) {
        key(os, "build_id", 1) << jsonEscape(m.build_id) << ",\n";
    }

    key(os, "counts", 1) << "{\n";
    key(os, "section_count", 2) << m.counts.section_count << ",\n";
    key(os, "metadata_count", 2) << m.counts.metadata_count << ",\n";
    key(os, "string_count", 2) << m.counts.string_count << ",\n";
    key(os, "tensor_count", 2) << m.counts.tensor_count << ",\n";
    key(os, "node_count", 2) << m.counts.node_count << ",\n";
    key(os, "edge_count", 2) << m.counts.edge_count << ",\n";
    key(os, "attr_count", 2) << m.counts.attr_count << ",\n";
    key(os, "vocab_count", 2) << m.counts.vocab_count << ",\n";
    key(os, "merge_count", 2) << m.counts.merge_count << ",\n";
    key(os, "doc_count", 2) << m.counts.doc_count << ",\n";
    key(os, "index_term_count", 2) << m.counts.index_term_count << ",\n";
    key(os, "pattern_count", 2) << m.counts.pattern_count << "\n";
    os << "  },\n";

    key(os, "sections", 1) << "[\n";
    for (std::size_t i = 0; i < m.sections.size(); ++i) {
        const SectionManifestEntry& s = m.sections[i];
        os << "    {\n";
        key(os, "id", 3) << s.id << ",\n";
        key(os, "kind", 3) << s.kind << ",\n";
        key(os, "kind_name", 3) << jsonEscape(s.kind_name) << ",\n";
        key(os, "name", 3) << jsonEscape(s.name) << ",\n";
        key(os, "flags", 3) << s.flags << ",\n";
        key(os, "offset", 3) << s.offset << ",\n";
        key(os, "size", 3) << s.size << ",\n";
        key(os, "count", 3) << s.count << ",\n";
        key(os, "crc32c", 3) << jsonEscape("0x" + hexU32(s.crc32c)) << ",\n";
        key(os, "crc32", 3) << jsonEscape("0x" + hexU32(s.crc32)) << ",\n";
        key(os, "alignment", 3) << s.alignment << ",\n";
        key(os, "payload_version", 3) << s.payload_version << "\n";
        os << "    }" << (i + 1 < m.sections.size() ? "," : "") << "\n";
    }
    os << "  ],\n";

    key(os, "tensors", 1) << "[\n";
    for (std::size_t i = 0; i < m.tensors.size(); ++i) {
        const TensorManifestEntry& t = m.tensors[i];
        os << "    {\n";
        key(os, "name", 3) << jsonEscape(t.name) << ",\n";
        key(os, "dtype", 3) << jsonEscape(t.dtype) << ",\n";
        key(os, "quant_scheme", 3) << t.quant_scheme << ",\n";
        key(os, "elem_count", 3) << t.elem_count << ",\n";
        key(os, "shape", 3) << shapeJson(t.shape) << ",\n";
        key(os, "data_offset", 3) << t.data_offset << ",\n";
        key(os, "data_size", 3) << t.data_size << ",\n";
        key(os, "data_crc32c", 3)
            << jsonEscape("0x" + hexU32(t.data_crc32c)) << ",\n";
        key(os, "scale_count", 3) << t.scale_count << ",\n";
        key(os, "zero_point_count", 3) << t.zero_point_count << "\n";
        os << "    }" << (i + 1 < m.tensors.size() ? "," : "") << "\n";
    }
    os << "  ]\n";

    os << "}\n";
    return os.str();
}

std::string computeBuildId(const BuildManifest& manifest) {
    const std::string body = manifestToJson(manifest, false);
    std::uint64_t h = fnv1a64(body.data(), body.size());
    const std::uint8_t crc_le[4] = {
        static_cast<std::uint8_t>(manifest.file_crc32c & 0xFFu),
        static_cast<std::uint8_t>((manifest.file_crc32c >> 8) & 0xFFu),
        static_cast<std::uint8_t>((manifest.file_crc32c >> 16) & 0xFFu),
        static_cast<std::uint8_t>((manifest.file_crc32c >> 24) & 0xFFu),
    };
    h ^= fnv1a64(crc_le, sizeof(crc_le));
    h *= 0x100000001b3ull;
    return hexU64(h);
}

void finalizeManifest(BuildManifest& manifest) {
    manifest.build_id = computeBuildId(manifest);
}

} // namespace backend
} // namespace compiler
} // namespace qwan
