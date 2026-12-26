#include "qbin_v3_types.hpp"

#include <limits>

namespace qwan {
namespace compiler {
namespace backend {

std::uint16_t sectionKindV3(std::uint32_t id) noexcept {
    switch (id) {
        case 1: return 1;
        case 2: return 2;
        case 3:
        case 4: return 18;
        case 5:
        case 6:
        case 7:
        case 8:
        case 9: return 9;
        case 16:
        case 17:
        case 18:
        case 19:
        case 20: return 3;
        case 32:
        case 33: return 4;
        case 34:
        case 35:
        case 36: return 10;
        case 40:
        case 41:
        case 42:
        case 43: return 11;
        case 48:
        case 49:
        case 50:
        case 51:
        case 52:
        case 53:
        case 54: return 5;
        case 64:
        case 65:
        case 66:
        case 67:
        case 68:
        case 69:
        case 70:
        case 71: return 6;
        case 80:
        case 82:
        case 83:
        case 84: return 7;
        case 96:
        case 97:
        case 98:
        case 99:
        case 100:
        case 101:
        case 102:
        case 103: return 8;
        case 104:
        case 105:
        case 106:
        case 107:
        case 108:
        case 109:
        case 110:
        case 111:
        case 112:
        case 113: return 15;
        case 120:
        case 121:
        case 122:
        case 123:
        case 124:
        case 125:
        case 126:
        case 127: return 16;
        case 136:
        case 137:
        case 138: return 13;
        case 144:
        case 145:
        case 146: return 14;
        case 152:
        case 153:
        case 154: return 12;
        case 155:
        case 156:
        case 157: return 17;
        default: return 0;
    }
}

const char* sectionKindNameV3(std::uint16_t kind) noexcept {
    switch (kind) {
        case 1: return "Metadata";
        case 2: return "Strings";
        case 3: return "Tokenizer";
        case 4: return "Tensors";
        case 5: return "Graph";
        case 6: return "Index";
        case 7: return "Patterns";
        case 8: return "Reasoning";
        case 9: return "Control";
        case 10: return "Sparse";
        case 11: return "MoE";
        case 12: return "Streaming";
        case 13: return "Adapters";
        case 14: return "FastWeights";
        case 15: return "Caches";
        case 16: return "Training";
        case 17: return "Execution";
        case 18: return "ModelConfig";
        default: return "Unknown";
    }
}

const char* sectionNameV3(std::uint32_t id) noexcept {
    switch (id) {
        case 1: return "Meta";
        case 2: return "Strings";
        case 3: return "ModelConfig";
        case 4: return "ModelSpec";
        case 5: return "SectionGraph";
        case 6: return "IntegrityManifest";
        case 7: return "Signatures";
        case 8: return "BuildProvenance";
        case 9: return "MigrationHints";
        case 16: return "TokenizerConfig";
        case 17: return "TokenizerVocab";
        case 18: return "TokenizerMerges";
        case 19: return "TokenizerScores";
        case 20: return "TokenizerCompat";
        case 32: return "TensorDirectory";
        case 33: return "TensorData";
        case 34: return "SparseDirectory";
        case 35: return "SparseIndexData";
        case 36: return "SparseValueData";
        case 40: return "MoEConfig";
        case 41: return "MoELayerTable";
        case 42: return "MoEExpertTable";
        case 43: return "MoEExpertTensorMap";
        case 48: return "GraphMeta";
        case 49: return "GraphNodes";
        case 50: return "GraphEdges";
        case 51: return "GraphAttrs";
        case 52: return "GraphAttrData";
        case 53: return "OpRegistry";
        case 54: return "Subgraphs";
        case 64: return "IndexConfig";
        case 65: return "IndexDocs";
        case 66: return "IndexDocContent";
        case 67: return "IndexTerms";
        case 68: return "IndexPostings";
        case 69: return "IndexSkip";
        case 70: return "IndexDocMap";
        case 71: return "IndexBinding";
        case 80: return "PatternTable";
        case 82: return "Aliases";
        case 83: return "Pins";
        case 84: return "Cues";
        case 96: return "Symbols";
        case 97: return "SymbolEdgeOff";
        case 98: return "SymbolEdges";
        case 99: return "Rules";
        case 100: return "RuleConds";
        case 101: return "EvidenceLinks";
        case 102: return "TypeSchema";
        case 103: return "IntentSeeds";
        case 104: return "TraceConfig";
        case 105: return "TraceEvents";
        case 106: return "TraceData";
        case 107: return "ReasoningCacheConfig";
        case 108: return "ReasoningCacheEntries";
        case 109: return "ReasoningCacheData";
        case 110: return "KVCacheConfig";
        case 111: return "KVCacheDirectory";
        case 112: return "KVCacheIndex";
        case 113: return "KVCacheData";
        case 120: return "TrainState";
        case 121: return "TrainCheckpointDirectory";
        case 122: return "TrainCheckpointData";
        case 123: return "TrainOptimizerState";
        case 124: return "TrainDeltaDirectory";
        case 125: return "TrainDeltaData";
        case 126: return "TrainRollback";
        case 127: return "TrainHistory";
        case 136: return "AdapterConfig";
        case 137: return "AdapterDirectory";
        case 138: return "AdapterData";
        case 144: return "FastWeightConfig";
        case 145: return "FastWeightDirectory";
        case 146: return "FastWeightData";
        case 152: return "StreamingPlan";
        case 153: return "BandwidthHints";
        case 154: return "TensorLayout";
        case 155: return "KernelSelectionHints";
        case 156: return "FusedKernels";
        case 157: return "OffloadMap";
        default: return "Unknown";
    }
}

bool isKnownSectionIdV3(std::uint32_t id) noexcept {
    return sectionKindV3(id) != 0;
}

std::uint32_t expectedPayloadVersionV3(std::uint32_t id) noexcept {
    switch (id) {
        case 32:
        case 33:
        case 48:
        case 49: return 2;
        default: return 1;
    }
}

bool isSupportedPayloadVersionV3(std::uint32_t id,
                                 std::uint32_t payload_version) noexcept {
    if (!isKnownSectionIdV3(id)) return false;
    switch (id) {
        case 32:
        case 33:
        case 48:
        case 49:
            // v3 writers use 2; v3 readers must also accept v2 pv1.
            return payload_version == 1 || payload_version == 2;
        default:
            return payload_version == 1;
    }
}

bool isPowerOfTwo64(std::uint64_t value) noexcept {
    return value != 0 && (value & (value - 1)) == 0;
}

bool checkedAdd64(std::uint64_t a, std::uint64_t b,
                  std::uint64_t& out) noexcept {
    if (a > std::numeric_limits<std::uint64_t>::max() - b) return false;
    out = a + b;
    return true;
}

bool checkedMul64(std::uint64_t a, std::uint64_t b,
                  std::uint64_t& out) noexcept {
    if (a != 0 && b > std::numeric_limits<std::uint64_t>::max() / a) {
        return false;
    }
    out = a * b;
    return true;
}

bool alignUpChecked(std::uint64_t value, std::uint64_t alignment,
                    std::uint64_t& out) noexcept {
    if (!isPowerOfTwo64(alignment)) return false;
    const std::uint64_t mask = alignment - 1;
    if (value > std::numeric_limits<std::uint64_t>::max() - mask) return false;
    out = (value + mask) & ~mask;
    return true;
}

std::uint64_t align64V3(std::uint64_t value) noexcept {
    return (value + 63u) & ~std::uint64_t(63u);
}

bool dtypeElementCount(const std::uint64_t* dims, std::uint8_t rank,
                       std::uint64_t& elems) noexcept {
    if (rank == 0 || rank > 8 || dims == nullptr) return false;
    std::uint64_t p = 1;
    for (std::uint8_t i = 0; i < rank; ++i) {
        if (dims[i] == 0) return false;
        if (!checkedMul64(p, dims[i], p)) return false;
        if (p > kQbinV3MaxTensorElements) return false;
    }
    elems = p;
    return true;
}

std::uint32_t dtypeBits(std::uint16_t dtype) noexcept {
    switch (dtype) {
        case kV3DtypeF32: return 32;
        case kV3DtypeF16: return 16;
        case kV3DtypeI8: return 8;
        case kV3DtypeI4: return 4;
        case kV3DtypeI32: return 32;
        case kV3DtypeU8: return 8;
        case kV3DtypeBF16: return 16;
        case kV3DtypeI16: return 16;
        case kV3DtypeU16: return 16;
        case kV3DtypeU32: return 32;
        case kV3DtypeI64: return 64;
        case kV3DtypeU64: return 64;
        case kV3DtypeF8E4M3: return 8;
        case kV3DtypeF8E5M2: return 8;
        case kV3DtypeI2: return 2;
        case kV3DtypeI3: return 3;
        case kV3DtypeU2: return 2;
        case kV3DtypeU3: return 3;
        case kV3DtypeU4: return 4;
        default: return 0;
    }
}

bool dtypeStorageBytes(std::uint16_t dtype, std::uint64_t elems,
                       std::uint64_t& bytes) noexcept {
    const std::uint32_t bits = dtypeBits(dtype);
    if (bits == 0) return false;
    std::uint64_t total = 0;
    if (!checkedMul64(elems, bits, total)) return false;
    bytes = (total + 7u) / 8u;
    return true;
}

bool dtypeIsSignedInt(std::uint16_t dtype) noexcept {
    switch (dtype) {
        case kV3DtypeI8:
        case kV3DtypeI4:
        case kV3DtypeI32:
        case kV3DtypeI16:
        case kV3DtypeI64:
        case kV3DtypeI2:
        case kV3DtypeI3: return true;
        default: return false;
    }
}

bool dtypeIsQuantizable(std::uint16_t dtype) noexcept {
    switch (dtype) {
        case kV3DtypeI2:
        case kV3DtypeI3:
        case kV3DtypeI4:
        case kV3DtypeI8:
        case kV3DtypeI16: return true;
        default: return false;
    }
}

} // namespace backend
} // namespace compiler
} // namespace qwan
