// QWAN runtime sparsity/MoE: qbin v3 sparse/MoE metadata records.
#include "qbin_v3_metadata.hpp"

#include <cmath>
#include <cstring>
#include <limits>
#include <string>

namespace qwan {
namespace sparse {
namespace qbin_v3 {
namespace {

void put_u16(uint8_t* p, uint16_t v) {
    p[0] = static_cast<uint8_t>(v & 0xFFu);
    p[1] = static_cast<uint8_t>((v >> 8) & 0xFFu);
}

uint16_t get_u16(const uint8_t* p) {
    return static_cast<uint16_t>(static_cast<uint16_t>(p[0]) |
                                 (static_cast<uint16_t>(p[1]) << 8));
}

void put_u32(uint8_t* p, uint32_t v) {
    for (int i = 0; i < 4; ++i) {
        p[i] = static_cast<uint8_t>((v >> (8 * i)) & 0xFFu);
    }
}

uint32_t get_u32(const uint8_t* p) {
    uint32_t v = 0;
    for (int i = 0; i < 4; ++i) {
        v |= static_cast<uint32_t>(p[i]) << (8 * i);
    }
    return v;
}

void put_u64(uint8_t* p, uint64_t v) {
    for (int i = 0; i < 8; ++i) {
        p[i] = static_cast<uint8_t>((v >> (8 * i)) & 0xFFu);
    }
}

uint64_t get_u64(const uint8_t* p) {
    uint64_t v = 0;
    for (int i = 0; i < 8; ++i) {
        v |= static_cast<uint64_t>(p[i]) << (8 * i);
    }
    return v;
}

void put_f32(uint8_t* p, float v) {
    uint32_t bits = 0;
    std::memcpy(&bits, &v, sizeof(bits));
    put_u32(p, bits);
}

float get_f32(const uint8_t* p) {
    const uint32_t bits = get_u32(p);
    float v = 0.0f;
    std::memcpy(&v, &bits, sizeof(v));
    return v;
}

Status bad(const char* what) {
    return invalid_argument(std::string("qbin_v3_metadata: ") + what);
}

Status check_pair_no_overflow(uint64_t off, uint64_t bytes,
                              const char* what) {
    if (bytes > std::numeric_limits<uint64_t>::max() - off) {
        return bad(what);
    }
    return Status::success();
}

}  // namespace

std::vector<uint8_t> serialize_moe_config(const MoEConfigRec& rec) {
    std::vector<uint8_t> out(kMoEConfigRecSize, 0);
    uint8_t* p = out.data();
    put_u32(p + 0, rec.num_experts);
    put_u32(p + 4, rec.top_k);
    put_u32(p + 8, rec.num_layers);
    put_u32(p + 12, rec.num_shared_experts);
    put_u32(p + 16, rec.expert_intermediate);
    put_u32(p + 20, rec.hidden_size);
    put_u32(p + 24, rec.scoring_mode);
    put_u32(p + 28, rec.normalize_gates);
    put_u32(p + 32, rec.noisy_gating);
    put_u32(p + 36, rec.flags);
    put_u32(p + 40, rec.min_capacity);
    put_u32(p + 44, rec.overflow_policy);
    put_f32(p + 48, rec.noise_scale);
    put_f32(p + 52, rec.capacity_factor);
    put_f32(p + 56, rec.temperature);
    put_f32(p + 60, rec.aux_loss_coeff);
    return out;
}

std::vector<uint8_t> serialize_moe_layer(const MoELayerRec& rec) {
    std::vector<uint8_t> out(kMoELayerRecSize, 0);
    uint8_t* p = out.data();
    put_u32(p + 0, rec.layer_index);
    put_u32(p + 4, rec.num_experts);
    put_u32(p + 8, rec.router_tensor);
    put_u32(p + 12, rec.expert_start);
    put_u32(p + 16, rec.expert_count);
    put_u32(p + 20, rec.shared_start);
    put_u32(p + 24, rec.shared_count);
    put_u32(p + 28, rec.sparse_desc_start);
    put_u32(p + 32, rec.tensor_map_start);
    put_u32(p + 36, rec.flags);
    put_u32(p + 40, rec.activation);
    put_u32(p + 44, rec.reserved0);
    put_f32(p + 48, rec.capacity_factor);
    put_f32(p + 52, rec.aux_loss_coeff);
    put_u32(p + 56, rec.reserved1);
    put_u32(p + 60, rec.reserved2);
    return out;
}

std::vector<uint8_t> serialize_moe_expert(const MoEExpertRec& rec) {
    std::vector<uint8_t> out(kMoEExpertRecSize, 0);
    uint8_t* p = out.data();
    put_u64(p + 0, rec.gate_params);
    put_u64(p + 8, rec.up_params);
    put_u64(p + 16, rec.down_params);
    put_u64(p + 24, rec.total_params);
    put_u64(p + 32, rec.weight_bytes);
    put_u32(p + 40, rec.expert_id);
    put_u32(p + 44, rec.layer_index);
    put_u32(p + 48, rec.gate_tensor);
    put_u32(p + 52, rec.up_tensor);
    put_u32(p + 56, rec.down_tensor);
    put_u32(p + 60, rec.gate_bias);
    put_u32(p + 64, rec.up_bias);
    put_u32(p + 68, rec.down_bias);
    put_u32(p + 72, rec.shared_index);
    put_u32(p + 76, rec.activation);
    put_u32(p + 80, rec.sparse_desc);
    put_u32(p + 84, rec.name_str_id);
    put_u32(p + 88, rec.flags);
    put_u32(p + 92, rec.reserved0);
    return out;
}

std::vector<uint8_t> serialize_moe_tensor_map(const MoETensorMapRec& rec) {
    std::vector<uint8_t> out(kMoETensorMapRecSize, 0);
    uint8_t* p = out.data();
    put_u64(p + 0, rec.byte_offset);
    put_u32(p + 8, rec.expert_index);
    put_u32(p + 12, rec.layer_index);
    put_u32(p + 16, rec.role);
    put_u32(p + 20, rec.tensor_id);
    put_u32(p + 24, rec.tensor_desc_index);
    put_u32(p + 28, rec.flags);
    return out;
}

std::vector<uint8_t> serialize_sparse_dir_header(const SparseDirHeader& rec) {
    std::vector<uint8_t> out(kSparseDirHeaderSize, 0);
    uint8_t* p = out.data();
    put_u32(p + 0, rec.magic);
    put_u16(p + 4, rec.version);
    put_u16(p + 6, rec.flags);
    put_u32(p + 8, rec.count);
    put_u32(p + 12, rec.index_section);
    put_u32(p + 16, rec.value_section);
    put_u32(p + 20, rec.reserved0);
    put_u64(p + 24, rec.desc_offset);
    return out;
}

std::vector<uint8_t> serialize_sparse_desc(const SparseDesc& rec) {
    std::vector<uint8_t> out(kSparseDescSize, 0);
    uint8_t* p = out.data();
    put_u32(p + 0, rec.sparse_id);
    put_u32(p + 4, rec.tensor_id);
    put_u32(p + 8, rec.format);
    put_u32(p + 12, rec.dtype);
    put_u32(p + 16, rec.rank);
    put_u32(p + 20, rec.flags);
    put_u64(p + 24, rec.rows);
    put_u64(p + 32, rec.cols);
    put_u64(p + 40, rec.nnz);
    put_u64(p + 48, rec.index_offset);
    put_u64(p + 56, rec.value_offset);
    put_u64(p + 64, rec.index_bytes);
    put_u64(p + 72, rec.value_bytes);
    put_u64(p + 80, rec.row_ptr_offset);
    put_u64(p + 88, rec.row_ptr_bytes);
    put_u64(p + 96, rec.meta_offset);
    put_u64(p + 104, rec.meta_bytes);
    put_u64(p + 112, rec.scale_offset);
    put_u64(p + 120, rec.scale_bytes);
    put_u64(p + 128, rec.zp_offset);
    put_u64(p + 136, rec.zp_bytes);
    put_u64(p + 144, rec.reserved64_0);
    put_u64(p + 152, rec.reserved64_1);
    return out;
}

Status parse_moe_config(const uint8_t* data, size_t size,
                        MoEConfigRec& out) {
    if (size != kMoEConfigRecSize || data == nullptr) {
        return bad("MoEConfigRec size/null");
    }
    MoEConfigRec r;
    r.num_experts = get_u32(data + 0);
    r.top_k = get_u32(data + 4);
    r.num_layers = get_u32(data + 8);
    r.num_shared_experts = get_u32(data + 12);
    r.expert_intermediate = get_u32(data + 16);
    r.hidden_size = get_u32(data + 20);
    r.scoring_mode = get_u32(data + 24);
    r.normalize_gates = get_u32(data + 28);
    r.noisy_gating = get_u32(data + 32);
    r.flags = get_u32(data + 36);
    r.min_capacity = get_u32(data + 40);
    r.overflow_policy = get_u32(data + 44);
    r.noise_scale = get_f32(data + 48);
    r.capacity_factor = get_f32(data + 52);
    r.temperature = get_f32(data + 56);
    r.aux_loss_coeff = get_f32(data + 60);

    if (r.num_experts == 0) return bad("MoE config num_experts == 0");
    if (r.top_k == 0 || r.top_k > r.num_experts) {
        return bad("MoE config top_k out of range");
    }
    if (r.num_layers == 0) return bad("MoE config num_layers == 0");
    if (r.hidden_size == 0 || r.expert_intermediate == 0) {
        return bad("MoE config zero model dimension");
    }
    if (r.scoring_mode > 1) return bad("MoE config scoring_mode");
    if (r.normalize_gates > 1) return bad("MoE config normalize_gates");
    if (r.noisy_gating > 1) return bad("MoE config noisy_gating");
    if (r.overflow_policy > 1) return bad("MoE config overflow_policy");
    if (!std::isfinite(r.noise_scale) || !std::isfinite(r.capacity_factor) ||
        !std::isfinite(r.temperature) || !std::isfinite(r.aux_loss_coeff)) {
        return bad("MoE config non-finite float");
    }
    if (r.temperature <= 0.0f) return bad("MoE config temperature <= 0");
    if (r.capacity_factor <= 0.0f) {
        return bad("MoE config capacity_factor <= 0");
    }
    out = r;
    return Status::success();
}

Status parse_moe_layer(const uint8_t* data, size_t size, MoELayerRec& out) {
    if (size != kMoELayerRecSize || data == nullptr) {
        return bad("MoELayerRec size/null");
    }
    MoELayerRec r;
    r.layer_index = get_u32(data + 0);
    r.num_experts = get_u32(data + 4);
    r.router_tensor = get_u32(data + 8);
    r.expert_start = get_u32(data + 12);
    r.expert_count = get_u32(data + 16);
    r.shared_start = get_u32(data + 20);
    r.shared_count = get_u32(data + 24);
    r.sparse_desc_start = get_u32(data + 28);
    r.tensor_map_start = get_u32(data + 32);
    r.flags = get_u32(data + 36);
    r.activation = get_u32(data + 40);
    r.reserved0 = get_u32(data + 44);
    r.capacity_factor = get_f32(data + 48);
    r.aux_loss_coeff = get_f32(data + 52);
    r.reserved1 = get_u32(data + 56);
    r.reserved2 = get_u32(data + 60);
    if (r.reserved0 != 0 || r.reserved1 != 0 || r.reserved2 != 0) {
        return bad("MoELayerRec reserved field nonzero");
    }
    if (r.num_experts == 0) return bad("MoELayerRec num_experts == 0");
    if (r.expert_count == 0) return bad("MoELayerRec expert_count == 0");
    if (static_cast<uint64_t>(r.expert_start) + r.expert_count >
        std::numeric_limits<uint32_t>::max()) {
        return bad("MoELayerRec expert range overflow");
    }
    if (static_cast<uint64_t>(r.shared_start) + r.shared_count >
        std::numeric_limits<uint32_t>::max()) {
        return bad("MoELayerRec shared range overflow");
    }
    if (r.activation > 3) return bad("MoELayerRec activation");
    if (!std::isfinite(r.capacity_factor) || r.capacity_factor <= 0.0f) {
        return bad("MoELayerRec capacity_factor");
    }
    if (!std::isfinite(r.aux_loss_coeff)) {
        return bad("MoELayerRec aux_loss_coeff");
    }
    out = r;
    return Status::success();
}

Status parse_moe_expert(const uint8_t* data, size_t size,
                        MoEExpertRec& out) {
    if (size != kMoEExpertRecSize || data == nullptr) {
        return bad("MoEExpertRec size/null");
    }
    MoEExpertRec r;
    r.gate_params = get_u64(data + 0);
    r.up_params = get_u64(data + 8);
    r.down_params = get_u64(data + 16);
    r.total_params = get_u64(data + 24);
    r.weight_bytes = get_u64(data + 32);
    r.expert_id = get_u32(data + 40);
    r.layer_index = get_u32(data + 44);
    r.gate_tensor = get_u32(data + 48);
    r.up_tensor = get_u32(data + 52);
    r.down_tensor = get_u32(data + 56);
    r.gate_bias = get_u32(data + 60);
    r.up_bias = get_u32(data + 64);
    r.down_bias = get_u32(data + 68);
    r.shared_index = get_u32(data + 72);
    r.activation = get_u32(data + 76);
    r.sparse_desc = get_u32(data + 80);
    r.name_str_id = get_u32(data + 84);
    r.flags = get_u32(data + 88);
    r.reserved0 = get_u32(data + 92);
    if (r.reserved0 != 0) return bad("MoEExpertRec reserved field nonzero");
    if (r.activation > 3) return bad("MoEExpertRec activation");
    if (r.gate_params > std::numeric_limits<uint64_t>::max() - r.up_params ||
        r.gate_params + r.up_params >
            std::numeric_limits<uint64_t>::max() - r.down_params) {
        return bad("MoEExpertRec parameter sum overflow");
    }
    const uint64_t sum = r.gate_params + r.up_params + r.down_params;
    if (sum != r.total_params) {
        return bad("MoEExpertRec total_params mismatch");
    }
    out = r;
    return Status::success();
}

Status parse_moe_tensor_map(const uint8_t* data, size_t size,
                            MoETensorMapRec& out) {
    if (size != kMoETensorMapRecSize || data == nullptr) {
        return bad("MoETensorMapRec size/null");
    }
    MoETensorMapRec r;
    r.byte_offset = get_u64(data + 0);
    r.expert_index = get_u32(data + 8);
    r.layer_index = get_u32(data + 12);
    r.role = get_u32(data + 16);
    r.tensor_id = get_u32(data + 20);
    r.tensor_desc_index = get_u32(data + 24);
    r.flags = get_u32(data + 28);
    if (r.role > static_cast<uint32_t>(TensorRole::SharedWeight)) {
        return bad("MoETensorMapRec role out of range");
    }
    out = r;
    return Status::success();
}

Status parse_sparse_dir_header(const uint8_t* data, size_t size,
                               SparseDirHeader& out) {
    if (size != kSparseDirHeaderSize || data == nullptr) {
        return bad("SparseDirHeader size/null");
    }
    SparseDirHeader r;
    r.magic = get_u32(data + 0);
    r.version = get_u16(data + 4);
    r.flags = get_u16(data + 6);
    r.count = get_u32(data + 8);
    r.index_section = get_u32(data + 12);
    r.value_section = get_u32(data + 16);
    r.reserved0 = get_u32(data + 20);
    r.desc_offset = get_u64(data + 24);
    if (r.magic != kSparseDirMagic) return bad("SparseDirHeader magic");
    if (r.version != kSparseDirVersion) return bad("SparseDirHeader version");
    if (r.reserved0 != 0) return bad("SparseDirHeader reserved nonzero");
    out = r;
    return Status::success();
}

Status parse_sparse_desc(const uint8_t* data, size_t size, SparseDesc& out) {
    if (size != kSparseDescSize || data == nullptr) {
        return bad("SparseDesc size/null");
    }
    SparseDesc r;
    r.sparse_id = get_u32(data + 0);
    r.tensor_id = get_u32(data + 4);
    r.format = get_u32(data + 8);
    r.dtype = get_u32(data + 12);
    r.rank = get_u32(data + 16);
    r.flags = get_u32(data + 20);
    r.rows = get_u64(data + 24);
    r.cols = get_u64(data + 32);
    r.nnz = get_u64(data + 40);
    r.index_offset = get_u64(data + 48);
    r.value_offset = get_u64(data + 56);
    r.index_bytes = get_u64(data + 64);
    r.value_bytes = get_u64(data + 72);
    r.row_ptr_offset = get_u64(data + 80);
    r.row_ptr_bytes = get_u64(data + 88);
    r.meta_offset = get_u64(data + 96);
    r.meta_bytes = get_u64(data + 104);
    r.scale_offset = get_u64(data + 112);
    r.scale_bytes = get_u64(data + 120);
    r.zp_offset = get_u64(data + 128);
    r.zp_bytes = get_u64(data + 136);
    r.reserved64_0 = get_u64(data + 144);
    r.reserved64_1 = get_u64(data + 152);
    if (r.reserved64_0 != 0 || r.reserved64_1 != 0) {
        return bad("SparseDesc reserved field nonzero");
    }
    if (r.format > static_cast<uint32_t>(SparseFormat::BlockSparse)) {
        return bad("SparseDesc format out of range");
    }
    if (r.rank > 8) return bad("SparseDesc rank > 8");
    if (r.rows != 0 && r.cols != 0) {
        if (r.rows > std::numeric_limits<uint64_t>::max() / r.cols) {
            return bad("SparseDesc shape overflow");
        }
        if (r.nnz > r.rows * r.cols) return bad("SparseDesc nnz > rows*cols");
    } else if (r.nnz > 0) {
        return bad("SparseDesc nnz with zero dimension");
    }
    Status s;
    s = check_pair_no_overflow(r.index_offset, r.index_bytes,
                               "SparseDesc index range overflow");
    if (!s.ok()) return s;
    s = check_pair_no_overflow(r.value_offset, r.value_bytes,
                               "SparseDesc value range overflow");
    if (!s.ok()) return s;
    s = check_pair_no_overflow(r.row_ptr_offset, r.row_ptr_bytes,
                               "SparseDesc row_ptr range overflow");
    if (!s.ok()) return s;
    s = check_pair_no_overflow(r.meta_offset, r.meta_bytes,
                               "SparseDesc meta range overflow");
    if (!s.ok()) return s;
    s = check_pair_no_overflow(r.scale_offset, r.scale_bytes,
                               "SparseDesc scale range overflow");
    if (!s.ok()) return s;
    s = check_pair_no_overflow(r.zp_offset, r.zp_bytes,
                               "SparseDesc zp range overflow");
    if (!s.ok()) return s;
    out = r;
    return Status::success();
}

Status parse_moe_layers(const uint8_t* data, size_t size,
                        std::vector<MoELayerRec>& out) {
    out.clear();
    if (size % kMoELayerRecSize != 0) {
        return bad("MoELayerTable size not a multiple of 64");
    }
    const size_t count = size / kMoELayerRecSize;
    if (count > 0 && data == nullptr) return bad("MoELayerTable null data");
    out.reserve(count);
    for (size_t i = 0; i < count; ++i) {
        MoELayerRec r;
        Status s = parse_moe_layer(data + i * kMoELayerRecSize,
                                   kMoELayerRecSize, r);
        if (!s.ok()) return s;
        out.push_back(r);
    }
    return Status::success();
}

Status parse_moe_experts(const uint8_t* data, size_t size,
                         std::vector<MoEExpertRec>& out) {
    out.clear();
    if (size % kMoEExpertRecSize != 0) {
        return bad("MoEExpertTable size not a multiple of 96");
    }
    const size_t count = size / kMoEExpertRecSize;
    if (count > 0 && data == nullptr) return bad("MoEExpertTable null data");
    out.reserve(count);
    for (size_t i = 0; i < count; ++i) {
        MoEExpertRec r;
        Status s = parse_moe_expert(data + i * kMoEExpertRecSize,
                                    kMoEExpertRecSize, r);
        if (!s.ok()) return s;
        out.push_back(r);
    }
    return Status::success();
}

Status parse_moe_tensor_maps(const uint8_t* data, size_t size,
                             std::vector<MoETensorMapRec>& out) {
    out.clear();
    if (size % kMoETensorMapRecSize != 0) {
        return bad("MoEExpertTensorMap size not a multiple of 32");
    }
    const size_t count = size / kMoETensorMapRecSize;
    if (count > 0 && data == nullptr) {
        return bad("MoEExpertTensorMap null data");
    }
    out.reserve(count);
    for (size_t i = 0; i < count; ++i) {
        MoETensorMapRec r;
        Status s = parse_moe_tensor_map(data + i * kMoETensorMapRecSize,
                                        kMoETensorMapRecSize, r);
        if (!s.ok()) return s;
        out.push_back(r);
    }
    return Status::success();
}

Status parse_sparse_descs(const uint8_t* data, size_t size,
                          std::vector<SparseDesc>& out) {
    out.clear();
    if (size % kSparseDescSize != 0) {
        return bad("SparseDirectory desc size not a multiple of 160");
    }
    const size_t count = size / kSparseDescSize;
    if (count > 0 && data == nullptr) {
        return bad("SparseDirectory null data");
    }
    out.reserve(count);
    for (size_t i = 0; i < count; ++i) {
        SparseDesc r;
        Status s = parse_sparse_desc(data + i * kSparseDescSize,
                                     kSparseDescSize, r);
        if (!s.ok()) return s;
        out.push_back(r);
    }
    return Status::success();
}

Status validate_moe_metadata_sections(const uint8_t* layer_payload,
                                      size_t layer_bytes,
                                      const uint8_t* expert_payload,
                                      size_t expert_bytes,
                                      const uint8_t* map_payload,
                                      size_t map_bytes,
                                      const MoEConfigRec* config) {
    std::vector<MoELayerRec> layers;
    std::vector<MoEExpertRec> experts;
    std::vector<MoETensorMapRec> maps;
    Status s = parse_moe_layers(layer_payload, layer_bytes, layers);
    if (!s.ok()) return s;
    s = parse_moe_experts(expert_payload, expert_bytes, experts);
    if (!s.ok()) return s;
    s = parse_moe_tensor_maps(map_payload, map_bytes, maps);
    if (!s.ok()) return s;
    if (config == nullptr) return Status::success();

    for (const MoELayerRec& layer : layers) {
        if (layer.layer_index >= config->num_layers) {
            return bad("MoE layer_index >= config.num_layers");
        }
        if (layer.num_experts != config->num_experts) {
            return bad("MoE layer num_experts mismatch");
        }
        if (static_cast<uint64_t>(layer.expert_start) + layer.expert_count >
            experts.size()) {
            return bad("MoE layer expert range outside expert table");
        }
        if (layer.shared_count > 0 &&
            static_cast<uint64_t>(layer.shared_start) + layer.shared_count >
                experts.size()) {
            return bad("MoE layer shared range outside expert table");
        }
        if (layer.tensor_map_start != kNoIndex && !maps.empty() &&
            layer.tensor_map_start >= maps.size()) {
            return bad("MoE layer tensor_map_start outside map table");
        }
    }
    for (const MoEExpertRec& ex : experts) {
        if (ex.expert_id >= config->num_experts) {
            return bad("MoE expert_id >= config.num_experts");
        }
        if (ex.layer_index >= config->num_layers) {
            return bad("MoE expert layer_index >= config.num_layers");
        }
    }
    for (const MoETensorMapRec& mp : maps) {
        if (mp.expert_index >= config->num_experts) {
            return bad("MoE tensor map expert_index >= config.num_experts");
        }
        if (mp.layer_index >= config->num_layers) {
            return bad("MoE tensor map layer_index >= config.num_layers");
        }
    }
    return Status::success();
}

}  // namespace qbin_v3
}  // namespace sparse
}  // namespace qwan
