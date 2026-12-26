// QWAN compiler backend — public backend API (qbin v2 emitter).
//
// Entry point: qwan::compiler::backend::compile(EmitterModel, BuildOptions).
// The backend assembles a complete qbin v2 image in memory, resolves all
// section and intra-section offsets in two passes, computes CRC32C/CRC32
// checksums, produces a deterministic build manifest, and (when
// options.write_file and output_path are set) writes the file atomically.
#ifndef QWAN_COMPILER_BACKEND_BACKEND_HPP
#define QWAN_COMPILER_BACKEND_BACKEND_HPP

#include <cstdint>
#include <string>
#include <vector>

#include "emitter_model.hpp"

namespace qwan {
namespace compiler {
namespace backend {

// Desired default tensor storage dtype for tensors whose EmitterTensor::dtype
// is TensorDtype::Auto.
enum class Quantization : std::uint8_t {
    F32 = 0,
    Int8 = 1,
    Int4 = 2,
};

// Quantization granularity used when EmitterTensor::quant is QuantScheme::Auto
// and the tensor is stored as i8/i4.
enum class QuantGranularity : std::uint8_t {
    PerTensor = 0,
    PerChannel = 1,
    PerGroup = 2,
};

struct BuildOptions {
    // Destination .qbin path. Empty means build in memory only (no file is
    // written even when write_file is true).
    std::string output_path;

    // Requested section/tensor alignment: 32 or 64. qbin v2 requires section
    // alignment >= 64, so the effective on-disk section alignment is
    // max(64, alignment); tensor payloads always use 64-byte alignment per
    // spec section 13.1.
    std::uint32_t alignment = 64;

    // Deterministic build: created_unix forced to 0 (unless explicitly set),
    // all ordering rules applied, header flag DETERMINISTIC_BUILD set.
    bool determinism = true;

    // Deduplicate identical tensor constant blocks (shared offsets in
    // section 33). Off by default for strict non-overlap validation.
    bool dedup_constants = false;

    // Default tensor quantization for TensorDtype::Auto tensors.
    Quantization quantization = Quantization::F32;
    QuantGranularity granularity = QuantGranularity::PerTensor;

    // Feature-group gates for passthrough sections.
    bool include_tokenizer = true;
    bool include_index = true;
    bool include_patterns = true;
    bool include_reasoning = true;

    // If true and output_path is non-empty, compile() writes the file.
    bool write_file = true;

    // Used when determinism == false and created_unix == 0 (current time).
    // When determinism == true the emitted value is forced to 0 unless
    // force_created_unix is set.
    std::uint64_t created_unix = 0;
    bool force_created_unix = false;

    // Optional path for the JSON build manifest. Empty means not written.
    std::string manifest_path;
};

enum class Severity : std::uint8_t {
    Info = 0,
    Warning = 1,
    Error = 2,
};

struct Diagnostic {
    Severity severity = Severity::Info;
    std::string code;
    std::string message;
    std::uint32_t section_id = 0;

    std::string toString() const;
};

class Diagnostics {
public:
    void add(Severity severity, const std::string& code,
             const std::string& message, std::uint32_t section_id = 0);
    void info(const std::string& code, const std::string& message,
              std::uint32_t section_id = 0);
    void warning(const std::string& code, const std::string& message,
                 std::uint32_t section_id = 0);
    void error(const std::string& code, const std::string& message,
               std::uint32_t section_id = 0);

    bool hasErrors() const;
    bool hasWarnings() const;
    std::size_t errorCount() const;
    std::size_t count() const { return entries_.size(); }
    const std::vector<Diagnostic>& entries() const { return entries_; }
    std::string format() const;

private:
    std::vector<Diagnostic> entries_;
};

struct SectionManifestEntry {
    std::uint32_t id = 0;
    std::uint16_t kind = 0;
    std::string kind_name;
    std::string name;
    std::uint16_t flags = 0;
    std::uint64_t offset = 0;
    std::uint64_t size = 0;
    std::uint64_t count = 0;
    std::uint32_t crc32c = 0;
    std::uint32_t crc32 = 0;
    std::uint32_t alignment = 64;
    std::uint32_t payload_version = 1;
};

struct TensorManifestEntry {
    std::string name;
    std::string dtype;
    std::uint32_t quant_scheme = 0;
    std::uint64_t elem_count = 0;
    std::vector<std::uint64_t> shape;
    std::uint64_t data_offset = 0;
    std::uint64_t data_size = 0;
    std::uint32_t data_crc32c = 0;
    std::uint32_t scale_count = 0;
    std::uint32_t zero_point_count = 0;
};

struct BuildCounts {
    std::uint32_t section_count = 0;
    std::uint32_t metadata_count = 0;
    std::uint32_t string_count = 0;
    std::uint32_t tensor_count = 0;
    std::uint32_t node_count = 0;
    std::uint32_t edge_count = 0;
    std::uint32_t attr_count = 0;
    std::uint32_t vocab_count = 0;
    std::uint32_t merge_count = 0;
    std::uint32_t doc_count = 0;
    std::uint32_t index_term_count = 0;
    std::uint32_t pattern_count = 0;
};

struct BuildManifest {
    std::uint32_t format_major = 2;
    std::uint32_t format_minor = 0;
    bool deterministic = true;
    std::uint32_t alignment = 64;
    std::string quantization;
    std::string granularity;

    std::uint64_t created_unix = 0;
    std::uint64_t file_size = 0;
    std::uint64_t footer_offset = 0;
    std::uint64_t first_section_offset = 0;

    std::uint32_t flags = 0;
    std::uint64_t feature_bits = 0;
    std::uint32_t header_crc32c = 0;
    std::uint32_t directory_crc32c = 0;
    std::uint32_t footer_crc32c = 0;
    std::uint32_t file_crc32c = 0;

    std::string build_id; // deterministic 16-hex FNV-1a 64 of manifest+file crc
    std::vector<SectionManifestEntry> sections;
    std::vector<TensorManifestEntry> tensors;
    BuildCounts counts;
};

struct BuildResult {
    bool ok = false;
    Diagnostics diagnostics;
    std::vector<std::uint8_t> bytes;
    BuildManifest manifest;
    std::string output_path;

    // Human-readable summary of the first error (empty when ok).
    std::string error() const;
};

// Build a qbin v2 image from the emitter model.
BuildResult compile(const EmitterModel& model, const BuildOptions& options);
BuildResult compile(const EmitterModel& model, const BuildOptions& options,
                    std::vector<std::uint8_t>& out_bytes);
BuildResult compile(const EmitterModel& model);

// Atomic write helper (temp file in same directory + rename). Returns false
// and fills diagnostics on failure.
bool writeFileAtomic(const std::string& path,
                     const std::vector<std::uint8_t>& bytes,
                     Diagnostics& diagnostics);

// Section naming/kind helpers from qbin v2 section 7.
std::uint16_t sectionKind(std::uint32_t id);
const char* sectionKindName(std::uint16_t kind);
const char* sectionName(std::uint32_t id);
bool isKnownSectionId(std::uint32_t id);

} // namespace backend
} // namespace compiler
} // namespace qwan

#endif // QWAN_COMPILER_BACKEND_BACKEND_HPP
