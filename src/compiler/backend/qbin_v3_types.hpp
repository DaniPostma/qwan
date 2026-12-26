// QWAN compiler backend — qbin v3 format constants, section table and
// small overflow-safe helpers shared by the v3 emitter and validator.
//
// Normative authority: docs/spec/qbin-v3.md.
#ifndef QWAN_COMPILER_BACKEND_QBIN_V3_TYPES_HPP
#define QWAN_COMPILER_BACKEND_QBIN_V3_TYPES_HPP

#include <cstddef>
#include <cstdint>

namespace qwan {
namespace compiler {
namespace backend {

// ---------------------------------------------------------------------------
// Container constants (qbin-v3.md sections 2-6)
// ---------------------------------------------------------------------------
constexpr std::size_t kQbinV3HeaderSize = 128;
constexpr std::size_t kQbinV3FooterSize = 64;
constexpr std::size_t kQbinV3DirectoryEntrySize = 64;
constexpr std::uint64_t kQbinV3DirectoryOffset = 128;
constexpr std::uint32_t kQbinV3MaxSectionCount = 8192;
constexpr std::uint32_t kQbinV3ChecksumAlgCrc32c = 1;
constexpr std::uint32_t kQbinV3MinAlignment = 64;
constexpr std::uint32_t kQbinV3MaxAlignment = 1u << 20;
constexpr std::uint32_t kQbinV3MaxStringEntries = (1u << 24) - 1u;
constexpr std::uint64_t kQbinV3MaxFileSize = (1ull << 48) - 1ull;
constexpr std::uint64_t kQbinV3MaxSectionSize = (1ull << 46) - 1ull;
constexpr std::uint64_t kQbinV3MaxTensorElements = 1ull << 48;

// Header flag bits.
constexpr std::uint32_t kV3HeaderFlagLe = 1u << 0;
constexpr std::uint32_t kV3HeaderFlagZeroCopyClean = 1u << 1;
constexpr std::uint32_t kV3HeaderFlagStrictChecksums = 1u << 2;
constexpr std::uint32_t kV3HeaderFlagDeterministic = 1u << 3;
constexpr std::uint32_t kV3HeaderFlagHasSectionGraph = 1u << 4;
constexpr std::uint32_t kV3HeaderFlagSigned = 1u << 5;
constexpr std::uint32_t kV3HeaderFlagStreamingPlan = 1u << 6;
constexpr std::uint32_t kV3HeaderFlagFusedPlans = 1u << 7;
constexpr std::uint32_t kV3HeaderKnownMask = 0xFFu;
constexpr std::uint32_t kV3HeaderRequiredMask =
    kV3HeaderFlagLe | kV3HeaderFlagZeroCopyClean |
    kV3HeaderFlagHasSectionGraph;

// Directory entry flags.
constexpr std::uint16_t kV3SectionFlagRequired = 1u << 0;
constexpr std::uint16_t kV3SectionFlagBlob = 1u << 1;
constexpr std::uint16_t kV3SectionFlagCompressed = 1u << 2; // MUST be 0
constexpr std::uint16_t kV3SectionFlagStreaming = 1u << 3;
constexpr std::uint16_t kV3SectionFlagKnownMask =
    kV3SectionFlagRequired | kV3SectionFlagBlob | kV3SectionFlagStreaming;
constexpr std::uint16_t kV3SectionFlagValidMask =
    kV3SectionFlagRequired | kV3SectionFlagBlob | kV3SectionFlagStreaming;

// Section IDs (qbin-v3.md section 6.3).
enum : std::uint32_t {
    kV3SecMeta = 1,
    kV3SecStrings = 2,
    kV3SecModelConfig = 3,
    kV3SecModelSpec = 4,
    kV3SecSectionGraph = 5,
    kV3SecIntegrityManifest = 6,
    kV3SecSignatures = 7,
    kV3SecBuildProvenance = 8,
    kV3SecMigrationHints = 9,

    kV3SecTokenizerConfig = 16,
    kV3SecTokenizerVocab = 17,
    kV3SecTokenizerMerges = 18,
    kV3SecTokenizerScores = 19,
    kV3SecTokenizerCompat = 20,

    kV3SecTensorDirectory = 32,
    kV3SecTensorData = 33,
    kV3SecSparseDirectory = 34,
    kV3SecSparseIndexData = 35,
    kV3SecSparseValueData = 36,

    kV3SecMoEConfig = 40,
    kV3SecMoELayerTable = 41,
    kV3SecMoEExpertTable = 42,
    kV3SecMoEExpertTensorMap = 43,

    kV3SecGraphMeta = 48,
    kV3SecGraphNodes = 49,
    kV3SecGraphEdges = 50,
    kV3SecGraphAttrs = 51,
    kV3SecGraphAttrData = 52,
    kV3SecOpRegistry = 53,
    kV3SecSubgraphs = 54,

    kV3SecIndexConfig = 64,
    kV3SecIndexDocs = 65,
    kV3SecIndexDocContent = 66,
    kV3SecIndexTerms = 67,
    kV3SecIndexPostings = 68,
    kV3SecIndexSkip = 69,
    kV3SecIndexDocMap = 70,
    kV3SecIndexBinding = 71,

    kV3SecPatternTable = 80,
    kV3SecAliases = 82,
    kV3SecPins = 83,
    kV3SecCues = 84,

    kV3SecSymbols = 96,
    kV3SecSymbolEdgeOff = 97,
    kV3SecSymbolEdges = 98,
    kV3SecRules = 99,
    kV3SecRuleConds = 100,
    kV3SecEvidenceLinks = 101,
    kV3SecTypeSchema = 102,
    kV3SecIntentSeeds = 103,

    kV3SecTraceConfig = 104,
    kV3SecTraceEvents = 105,
    kV3SecTraceData = 106,
    kV3SecReasoningCacheConfig = 107,
    kV3SecReasoningCacheEntries = 108,
    kV3SecReasoningCacheData = 109,
    kV3SecKVCacheConfig = 110,
    kV3SecKVCacheDirectory = 111,
    kV3SecKVCacheIndex = 112,
    kV3SecKVCacheData = 113,

    kV3SecTrainState = 120,
    kV3SecTrainCheckpointDirectory = 121,
    kV3SecTrainCheckpointData = 122,
    kV3SecTrainOptimizerState = 123,
    kV3SecTrainDeltaDirectory = 124,
    kV3SecTrainDeltaData = 125,
    kV3SecTrainRollback = 126,
    kV3SecTrainHistory = 127,

    kV3SecAdapterConfig = 136,
    kV3SecAdapterDirectory = 137,
    kV3SecAdapterData = 138,

    kV3SecFastWeightConfig = 144,
    kV3SecFastWeightDirectory = 145,
    kV3SecFastWeightData = 146,

    kV3SecStreamingPlan = 152,
    kV3SecBandwidthHints = 153,
    kV3SecTensorLayout = 154,
    kV3SecKernelSelectionHints = 155,
    kV3SecFusedKernels = 156,
    kV3SecOffloadMap = 157
};

// Record sizes frozen by qbin-v3.md (and, for sections whose record layouts
// are not expanded in revision 3.0.0, the backend's stable descriptor sizes
// matching the section table).
constexpr std::uint32_t kV3TensorDirHeaderSize = 48;
constexpr std::uint32_t kV3TensorDescSize = 256;
constexpr std::uint32_t kV3SparseDirHeaderSize = 32;
constexpr std::uint32_t kV3SparseDescSize = 160;
constexpr std::uint32_t kV3MoEConfigSize = 64;
constexpr std::uint32_t kV3MoELayerRecSize = 64;
constexpr std::uint32_t kV3MoEExpertRecSize = 96;
constexpr std::uint32_t kV3MoETensorMapRecSize = 32;
constexpr std::uint32_t kV3AdapterConfigSize = 64;
constexpr std::uint32_t kV3AdapterDescSize = 128;
constexpr std::uint32_t kV3StreamingPlanHeaderSize = 48;
constexpr std::uint32_t kV3StreamEntryRecSize = 96;
constexpr std::uint32_t kV3BandwidthHeaderSize = 48;
constexpr std::uint32_t kV3BandwidthHintRecSize = 48;
constexpr std::uint32_t kV3TensorLayoutHeaderSize = 32;
constexpr std::uint32_t kV3LayoutChunkRecSize = 64;
constexpr std::uint32_t kV3KernelHintsHeaderSize = 48;
constexpr std::uint32_t kV3KernelHintRecSize = 64;
constexpr std::uint32_t kV3FusedKernelsHeaderSize = 48;
constexpr std::uint32_t kV3FusedKernelDescSize = 128;
constexpr std::uint32_t kV3OffloadHeaderSize = 48;
constexpr std::uint32_t kV3OffloadRecSize = 64;
constexpr std::uint32_t kV3ModelConfigSize = 128;
constexpr std::uint32_t kV3ModelSpecHeaderSize = 32;
constexpr std::uint32_t kV3SectionGraphHeaderSize = 48;
constexpr std::uint32_t kV3SectionNodeRecSize = 24;
constexpr std::uint32_t kV3SectionEdgeRecSize = 16;
constexpr std::uint32_t kV3SectionRefRecSize = 24;

// Quantization schemes, dtypes and format codes (qbin-v3.md 11.3/11.4).
enum : std::uint16_t {
    kV3DtypeF32 = 1,
    kV3DtypeF16 = 2,
    kV3DtypeI8 = 3,
    kV3DtypeI4 = 4,
    kV3DtypeI32 = 5,
    kV3DtypeU8 = 6,
    kV3DtypeBF16 = 7,
    kV3DtypeI16 = 8,
    kV3DtypeU16 = 9,
    kV3DtypeU32 = 10,
    kV3DtypeI64 = 11,
    kV3DtypeU64 = 12,
    kV3DtypeF8E4M3 = 13,
    kV3DtypeF8E5M2 = 14,
    kV3DtypeI2 = 15,
    kV3DtypeI3 = 16,
    kV3DtypeU2 = 17,
    kV3DtypeU3 = 18,
    kV3DtypeU4 = 19
};

enum : std::uint8_t {
    kV3QuantNone = 0,
    kV3QuantPerTensorAffine = 1,
    kV3QuantPerChannelAffine = 2,
    kV3QuantPerGroupAffine = 3,
    kV3QuantPerExpertAffine = 4,
    kV3QuantBlockFP = 5,
    kV3QuantPerGroupSymmetric = 6,
    kV3QuantPerChannelSymmetric = 7,
    kV3QuantPerTensorSymmetric = 8
};

enum : std::uint8_t {
    kV3ScaleF32 = 0,
    kV3ScaleF16 = 1,
    kV3ScaleE8M0 = 2
};

enum : std::uint8_t {
    kV3ZeroNone = 0,
    kV3ZeroI8 = 1,
    kV3ZeroI16 = 2,
    kV3ZeroI32 = 3,
    kV3ZeroF16 = 4
};

// Storage flags (TensorDescV3.storage_flags).
constexpr std::uint8_t kV3TensorFlagConstant = 1u << 0;
constexpr std::uint8_t kV3TensorFlagTrainable = 1u << 1;
constexpr std::uint8_t kV3TensorFlagHasZeroPoints = 1u << 2;
constexpr std::uint8_t kV3TensorFlagTied = 1u << 3;
constexpr std::uint8_t kV3TensorFlagSparseView = 1u << 4;
constexpr std::uint8_t kV3TensorFlagMoEWeight = 1u << 5;
constexpr std::uint8_t kV3TensorFlagFastWeight = 1u << 6;
constexpr std::uint8_t kV3TensorFlagAdapterWeight = 1u << 7;
constexpr std::uint8_t kV3TensorFlagKnownMask = 0xFFu;

// Codec flags.
constexpr std::uint16_t kV3CodecFlagSymmetric = 1u << 0;
constexpr std::uint16_t kV3CodecFlagBlockFP = 1u << 1;
constexpr std::uint16_t kV3CodecFlagPerExpert = 1u << 2;
constexpr std::uint16_t kV3CodecFlagRowStridePadded = 1u << 3;
constexpr std::uint16_t kV3CodecFlagRawInteger = 1u << 4;
constexpr std::uint16_t kV3CodecFlagKnownMask = 0x1Fu;

// Section graph edge relations (qbin-v3.md section 10).
enum : std::uint16_t {
    kV3RelContains = 1,
    kV3RelReferences = 2,
    kV3RelPatches = 3,
    kV3RelDerivedFrom = 4,
    kV3RelIndexFor = 5,
    kV3RelAdapterFor = 6,
    kV3RelCacheFor = 7,
    kV3RelCheckpointFor = 8,
    kV3RelStreamFrom = 9,
    kV3RelKernelFor = 10,
    kV3RelIntegrityFor = 11
};

// SectionRefRec ref_kind values.
enum : std::uint16_t {
    kV3RefTensor = 1,
    kV3RefGraphNode = 2,
    kV3RefAdapter = 3,
    kV3RefCache = 4,
    kV3RefTraining = 5,
    kV3RefKernel = 6,
    kV3RefModelConfig = 7,
    kV3RefTokenizer = 8,
    kV3RefIndex = 9
};

// ---------------------------------------------------------------------------
// Section table helpers
// ---------------------------------------------------------------------------
std::uint16_t sectionKindV3(std::uint32_t id) noexcept;
const char* sectionKindNameV3(std::uint16_t kind) noexcept;
const char* sectionNameV3(std::uint32_t id) noexcept;
bool isKnownSectionIdV3(std::uint32_t id) noexcept;
std::uint32_t expectedPayloadVersionV3(std::uint32_t id) noexcept;
bool isSupportedPayloadVersionV3(std::uint32_t id,
                                 std::uint32_t payload_version) noexcept;

// ---------------------------------------------------------------------------
// Overflow-safe arithmetic
// ---------------------------------------------------------------------------
bool isPowerOfTwo64(std::uint64_t value) noexcept;
bool checkedAdd64(std::uint64_t a, std::uint64_t b,
                  std::uint64_t& out) noexcept;
bool checkedMul64(std::uint64_t a, std::uint64_t b,
                  std::uint64_t& out) noexcept;
bool alignUpChecked(std::uint64_t value, std::uint64_t alignment,
                    std::uint64_t& out) noexcept;
std::uint64_t align64V3(std::uint64_t value) noexcept;

// Byte-size formulas from qbin-v3.md section 11.3. Returns false for an
// invalid/reserved dtype or arithmetic overflow.
bool dtypeElementCount(const std::uint64_t* dims, std::uint8_t rank,
                       std::uint64_t& elems) noexcept;
bool dtypeStorageBytes(std::uint16_t dtype, std::uint64_t elems,
                       std::uint64_t& bytes) noexcept;
bool dtypeIsSignedInt(std::uint16_t dtype) noexcept;
bool dtypeIsQuantizable(std::uint16_t dtype) noexcept;
std::uint32_t dtypeBits(std::uint16_t dtype) noexcept;

} // namespace backend
} // namespace compiler
} // namespace qwan

#endif // QWAN_COMPILER_BACKEND_QBIN_V3_TYPES_HPP
