#include "sparse_moe.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>
#include <set>
#include <string>
#include <utility>

#include "checksum.hpp"

namespace qwan {
namespace compiler {
namespace backend {

namespace {

std::uint64_t readLeWidth(const std::uint8_t* p, std::uint8_t width) {
    std::uint64_t v = 0;
    for (std::uint8_t i = 0; i < width; ++i) {
        v |= static_cast<std::uint64_t>(p[i]) << (8 * i);
    }
    return v;
}

bool pushAlignedBlob(std::vector<std::uint8_t>& blob, std::uint64_t& cursor,
                     const std::vector<std::uint8_t>& bytes,
                     std::uint64_t& offset, Diagnostics& diag,
                     const std::string& what) {
    if (bytes.empty()) {
        offset = 0;
        return true;
    }
    std::uint64_t aligned = 0;
    if (!alignUpChecked(cursor, kQbinV3MinAlignment, aligned) ||
        aligned > kQbinV3MaxSectionSize ||
        bytes.size() > kQbinV3MaxSectionSize - aligned) {
        diag.error("limit_exceeded", what + " blob overflow");
        return false;
    }
    blob.resize(static_cast<std::size_t>(aligned), 0);
    offset = aligned;
    blob.insert(blob.end(), bytes.begin(), bytes.end());
    cursor = aligned + bytes.size();
    return true;
}

bool sparseValuesSize(std::uint16_t dtype, std::uint64_t elems,
                      std::uint64_t& bytes, Diagnostics& diag) {
    if (!dtypeStorageBytes(dtype, elems, bytes)) {
        diag.error("bad_sparse", "sparse value dtype/size invalid");
        return false;
    }
    return true;
}

bool checkSparseIndices(const V3SparseTensor& s, Diagnostics& diag) {
    const std::uint8_t w = s.index_width;
    if (w != 1 && w != 2 && w != 4 && w != 8) {
        diag.error("bad_sparse", "sparse '" + s.name +
                   "' index_width must be 1,2,4,8", 34);
        return false;
    }
    const std::uint8_t rank = static_cast<std::uint8_t>(s.shape.size());
    if (rank < 2 || rank > 8) {
        diag.error("bad_sparse", "sparse '" + s.name + "' rank must be 2..8",
                   34);
        return false;
    }
    if (s.nnz > 0xFFFFFFFFull) {
        diag.error("limit_exceeded", "sparse '" + s.name +
                   "' nnz exceeds 2^32-1", 34);
        return false;
    }
    if (s.format > 3) {
        diag.error("bad_sparse", "sparse '" + s.name +
                   "' format must be 0..3", 34);
        return false;
    }
    if ((s.flags & ~0x000Fu) != 0) {
        diag.error("bad_sparse", "sparse '" + s.name +
                   "' reserved flag bits set", 34);
        return false;
    }
    for (std::uint8_t i = 0; i < rank; ++i) {
        if (s.shape[i] == 0) {
            diag.error("bad_sparse", "sparse '" + s.name +
                       "' has zero dimension", 34);
            return false;
        }
    }
    const std::uint64_t nnz = s.nnz;
    const std::uint64_t dims0 = s.shape[0];
    const std::uint64_t dims1 = s.shape[1];
    if (s.format == 1 || s.format == 2) {
        if (rank != 2) {
            diag.error("bad_sparse", "sparse '" + s.name +
                       "' CSR/CSC requires rank 2", 34);
            return false;
        }
    }
    if (s.format == 3) {
        if (rank != 2) {
            diag.error("bad_sparse", "sparse '" + s.name +
                       "' BLOCK_COO requires rank 2", 34);
            return false;
        }
        if (s.block_dim0 == 0 || s.block_dim1 == 0 ||
            s.block_dim0 > 65536u || s.block_dim1 > 65536u) {
            diag.error("bad_sparse", "sparse '" + s.name +
                       "' block dimensions invalid", 34);
            return false;
        }
    } else if (s.block_dim0 != 0 || s.block_dim1 != 0) {
        diag.error("bad_sparse", "sparse '" + s.name +
                   "' block dims must be 0 for non-block format", 34);
        return false;
    }

    std::uint64_t expect_index = 0;
    const unsigned __int128 nnz_w = static_cast<unsigned __int128>(nnz) * w;
    if (s.format == 0) {
        expect_index = static_cast<std::uint64_t>(nnz_w * rank);
    } else if (s.format == 1) {
        expect_index = static_cast<std::uint64_t>(
            (static_cast<unsigned __int128>(dims0) + 1 + nnz) * w);
    } else if (s.format == 2) {
        expect_index = static_cast<std::uint64_t>(
            (static_cast<unsigned __int128>(dims1) + 1 + nnz) * w);
    } else {
        expect_index = static_cast<std::uint64_t>(nnz_w * 2);
    }
    if (s.index_bytes.size() != expect_index) {
        diag.error("bad_sparse", "sparse '" + s.name +
                   "' index_size mismatch", 34);
        return false;
    }
    std::uint64_t expect_value = 0;
    if (s.format == 3) {
        std::uint64_t block_elems = 0;
        std::uint64_t block_bytes = 0;
        if (!checkedMul64(s.block_dim0, s.block_dim1, block_elems) ||
            !sparseValuesSize(s.dtype, block_elems, block_bytes, diag)) {
            diag.error("limit_exceeded", "sparse '" + s.name +
                       "' block size overflow", 34);
            return false;
        }
        if (!checkedMul64(nnz, block_bytes, expect_value)) {
            diag.error("limit_exceeded", "sparse '" + s.name +
                       "' value size overflow", 34);
            return false;
        }
    } else {
        if (!sparseValuesSize(s.dtype, nnz, expect_value, diag)) return false;
    }
    if (s.value_bytes.size() != expect_value) {
        diag.error("bad_sparse", "sparse '" + s.name +
                   "' value_size mismatch", 34);
        return false;
    }

    const bool sorted = (s.flags & 1u) != 0;
    const bool unique = (s.flags & 2u) != 0;
    const std::uint8_t* ib = s.index_bytes.data();
    auto coordAt = [&](std::size_t idx) -> std::uint64_t {
        return readLeWidth(ib + idx * w, w);
    };
    if (s.format == 0) {
        std::uint64_t prev[8] = {0, 0, 0, 0, 0, 0, 0, 0};
        bool have_prev = false;
        for (std::uint64_t r = 0; r < nnz; ++r) {
            std::uint64_t cur[8] = {0, 0, 0, 0, 0, 0, 0, 0};
            for (std::uint8_t k = 0; k < rank; ++k) {
                cur[k] = coordAt(r * rank + k);
                if (cur[k] >= s.shape[k]) {
                    diag.error("bad_sparse", "sparse '" + s.name +
                               "' COO coordinate out of range", 34);
                    return false;
                }
            }
            if (have_prev) {
                int cmp = 0;
                for (std::uint8_t k = 0; k < rank; ++k) {
                    if (cur[k] < prev[k]) { cmp = -1; break; }
                    if (cur[k] > prev[k]) { cmp = 1; break; }
                }
                if (sorted && cmp < 0) {
                    diag.error("bad_sparse", "sparse '" + s.name +
                               "' COO indices not sorted", 34);
                    return false;
                }
                if (unique && cmp == 0) {
                    diag.error("bad_sparse", "sparse '" + s.name +
                               "' duplicate COO coordinate", 34);
                    return false;
                }
            }
            for (std::uint8_t k = 0; k < rank; ++k) prev[k] = cur[k];
            have_prev = true;
        }
    } else if (s.format == 1 || s.format == 2) {
        const std::uint64_t major = s.format == 1 ? dims0 : dims1;
        const std::uint64_t minor = s.format == 1 ? dims1 : dims0;
        const std::uint64_t offs_count = major + 1;
        const std::uint64_t start = coordAt(0);
        if (start != 0) {
            diag.error("bad_sparse", "sparse '" + s.name +
                       "' CSR/CSC offsets must start at 0", 34);
            return false;
        }
        std::uint64_t prev_off = 0;
        for (std::uint64_t r = 0; r < offs_count; ++r) {
            const std::uint64_t off = coordAt(r);
            if (off < prev_off || off > nnz) {
                diag.error("bad_sparse", "sparse '" + s.name +
                           "' CSR/CSC offsets not monotonic/in range", 34);
                return false;
            }
            prev_off = off;
        }
        if (prev_off != nnz) {
            diag.error("bad_sparse", "sparse '" + s.name +
                       "' CSR/CSC final offset must equal nnz", 34);
            return false;
        }
        for (std::uint64_t r = 0; r < major; ++r) {
            std::uint64_t lo = coordAt(r);
            std::uint64_t hi = coordAt(r + 1);
            std::uint64_t prev_c = 0;
            bool have_c = false;
            for (std::uint64_t p = lo; p < hi; ++p) {
                const std::uint64_t c = coordAt(offs_count + p);
                if (c >= minor) {
                    diag.error("bad_sparse", "sparse '" + s.name +
                               "' CSR/CSC index out of range", 34);
                    return false;
                }
                if (have_c) {
                    if (c <= prev_c && (sorted || unique)) {
                        if (c == prev_c && unique) {
                            diag.error("bad_sparse", "sparse '" + s.name +
                                       "' duplicate CSR/CSC index", 34);
                            return false;
                        }
                        if (c < prev_c && sorted) {
                            diag.error("bad_sparse", "sparse '" + s.name +
                                       "' CSR/CSC row not sorted", 34);
                            return false;
                        }
                    }
                }
                prev_c = c;
                have_c = true;
            }
        }
    } else {
        const std::uint64_t grid_rows =
            (dims0 + s.block_dim0 - 1) / s.block_dim0;
        const std::uint64_t grid_cols =
            (dims1 + s.block_dim1 - 1) / s.block_dim1;
        std::uint64_t prev0 = 0, prev1 = 0;
        bool have_prev = false;
        for (std::uint64_t b = 0; b < nnz; ++b) {
            const std::uint64_t br = coordAt(2 * b);
            const std::uint64_t bc = coordAt(2 * b + 1);
            if (br >= grid_rows || bc >= grid_cols) {
                diag.error("bad_sparse", "sparse '" + s.name +
                           "' block coordinate out of range", 34);
                return false;
            }
            if (have_prev && (sorted || unique)) {
                if (br < prev0 || (br == prev0 && bc < prev1)) {
                    if (sorted) {
                        diag.error("bad_sparse", "sparse '" + s.name +
                                   "' block indices not sorted", 34);
                        return false;
                    }
                } else if (br == prev0 && bc == prev1 && unique) {
                    diag.error("bad_sparse", "sparse '" + s.name +
                               "' duplicate block coordinate", 34);
                    return false;
                }
            }
            prev0 = br;
            prev1 = bc;
            have_prev = true;
        }
    }
    return true;
}

} // namespace

bool emitV3Sparse(const std::vector<V3SparseTensor>& sparse,
                  Diagnostics& diagnostics, StringInterner& interner,
                  SparseEmissionOutput& out) {
    out = SparseEmissionOutput();
    if (sparse.empty()) return true;
    if (!interner.finalized()) {
        diagnostics.error("internal", "string interner not finalized", 34);
        return false;
    }
    if (sparse.size() > 0x1000000u) {
        diagnostics.error("limit_exceeded", "sparse entry count exceeds 2^24",
                          34);
        return false;
    }
    std::set<std::string> names;
    for (const V3SparseTensor& s : sparse) {
        if (s.name.empty()) {
            diagnostics.error("bad_sparse", "sparse name must be non-empty", 34);
            return false;
        }
        if (!names.insert(s.name).second) {
            diagnostics.error("bad_sparse", "duplicate sparse name '" +
                              s.name + "'", 34);
            return false;
        }
        if (!checkSparseIndices(s, diagnostics)) return false;
    }

    std::vector<std::uint8_t> dir;
    dir.reserve(kV3SparseDirHeaderSize + sparse.size() * kV3SparseDescSize);
    dir.insert(dir.end(), {'Q', 'S', 'P', 'R'});
    detail::appendU16(dir, 1);
    detail::appendU16(dir, 0); // header flags filled after format scan
    std::uint32_t header_flags = 0;
    for (const V3SparseTensor& s : sparse) {
        header_flags |= (1u << s.format);
        if (s.format == 0) header_flags |= 1u;
    }
    // bit0 COO, bit1 CSR, bit2 CSC, bit3 BLOCK
    std::uint16_t fmt_flags = 0;
    bool f0 = false, f1 = false, f2 = false, f3 = false;
    for (const V3SparseTensor& s : sparse) {
        if (s.format == 0) f0 = true;
        if (s.format == 1) f1 = true;
        if (s.format == 2) f2 = true;
        if (s.format == 3) f3 = true;
    }
    if (f0) fmt_flags |= 1u << 0;
    if (f1) fmt_flags |= 1u << 1;
    if (f2) fmt_flags |= 1u << 2;
    if (f3) fmt_flags |= 1u << 3;
    detail::writeU16(dir, 6, fmt_flags);
    detail::appendU32(dir, static_cast<std::uint32_t>(sparse.size()));
    detail::appendU32(dir, kV3SparseDirHeaderSize);
    const std::size_t index_size_off = dir.size();
    detail::appendU64(dir, 0); // index_data_size placeholder
    const std::size_t value_size_off = dir.size();
    detail::appendU64(dir, 0); // value_data_size placeholder
    (void)header_flags;

    std::vector<std::uint8_t> index_blob;
    std::vector<std::uint8_t> value_blob;
    std::uint64_t index_cursor = 0;
    std::uint64_t value_cursor = 0;
    for (std::size_t i = 0; i < sparse.size(); ++i) {
        const V3SparseTensor& s = sparse[i];
        const std::uint32_t name_id = interner.idOf(s.name);
        if (name_id == UINT32_MAX) {
            diagnostics.error("bad_sparse", "sparse name not interned", 34);
            return false;
        }
        std::uint64_t io = 0, vo = 0;
        if (!pushAlignedBlob(index_blob, index_cursor, s.index_bytes, io,
                             diagnostics, "sparse '" + s.name + "' index")) {
            return false;
        }
        if (!pushAlignedBlob(value_blob, value_cursor, s.value_bytes, vo,
                             diagnostics, "sparse '" + s.name + "' value")) {
            return false;
        }
        const std::uint32_t icrc = s.index_bytes.empty() ? 0 :
            crc32c(s.index_bytes.data(), s.index_bytes.size());
        const std::uint32_t vcrc = s.value_bytes.empty() ? 0 :
            crc32c(s.value_bytes.data(), s.value_bytes.size());
        detail::appendU32(dir, static_cast<std::uint32_t>(i));
        detail::appendU32(dir, name_id);
        detail::appendU16(dir, s.dtype);
        dir.push_back(static_cast<std::uint8_t>(s.shape.size()));
        dir.push_back(s.format);
        detail::appendU32(dir, s.flags);
        for (int k = 0; k < 8; ++k) {
            detail::appendU64(dir, k < static_cast<int>(s.shape.size())
                                      ? s.shape[static_cast<std::size_t>(k)]
                                      : 0);
        }
        detail::appendU32(dir, 35);
        detail::appendU32(dir, 36);
        detail::appendU64(dir, io);
        detail::appendU64(dir, s.index_bytes.size());
        detail::appendU64(dir, vo);
        detail::appendU64(dir, s.value_bytes.size());
        detail::appendU64(dir, s.nnz);
        detail::appendU32(dir, s.format == 3 ? s.block_dim0 : 0);
        detail::appendU32(dir, s.format == 3 ? s.block_dim1 : 0);
        detail::appendU32(dir, s.index_width);
        detail::appendU32(dir, icrc);
        detail::appendU32(dir, vcrc);
        detail::appendU32(dir, 0);
        detail::appendU64(dir, 0);
        if (dir.size() != kV3SparseDirHeaderSize +
                              (i + 1) * kV3SparseDescSize) {
            diagnostics.error("internal", "sparse descriptor size mismatch",
                              34);
            return false;
        }
    }
    detail::writeU64(dir, index_size_off, index_blob.size());
    detail::writeU64(dir, value_size_off, value_blob.size());
    out.emitted = true;
    out.dir_payload = std::move(dir);
    out.index_payload = std::move(index_blob);
    out.value_payload = std::move(value_blob);
    out.entry_count = static_cast<std::uint32_t>(sparse.size());
    out.header_flags = fmt_flags;
    return true;
}

bool emitV3MoE(const V3MoEConfig& config,
               const std::vector<PlacedV3Tensor>* placed_tensors,
               Diagnostics& diagnostics, MoEEmissionOutput& out) {
    out = MoEEmissionOutput();
    const bool explicit_tables = !config.layers.empty() ||
                                 !config.experts.empty();
    if (!config.enabled && !explicit_tables) return true;

    if ((config.flags & ~0x000Fu) != 0) {
        diagnostics.error("bad_moe", "MoEConfig reserved flag bits set", 40);
        return false;
    }
    if ((config.flags & 1u) == 0) {
        diagnostics.error("bad_moe", "MoEConfig topk_enabled flag must be 1",
                          40);
        return false;
    }
    if (config.hidden_size == 0 || config.expert_hidden_size == 0) {
        diagnostics.error("bad_moe", "MoE hidden sizes must be > 0", 40);
        return false;
    }
    if (config.top_k < 1 || config.top_k > 64) {
        diagnostics.error("bad_moe", "MoE top_k must be 1..64", 40);
        return false;
    }
    if (!std::isfinite(config.capacity_factor) ||
        !(config.capacity_factor > 0.0f) ||
        !std::isfinite(config.aux_loss_coeff) ||
        config.aux_loss_coeff < 0.0f ||
        !std::isfinite(config.jitter_eps) || config.jitter_eps < 0.0f) {
        diagnostics.error("bad_moe", "MoE float parameters invalid", 40);
        return false;
    }
    if (!dtypeIsQuantizable(config.router_dtype) &&
        config.router_dtype != kV3DtypeF32 &&
        config.router_dtype != kV3DtypeF16 &&
        config.router_dtype != kV3DtypeBF16) {
        diagnostics.error("bad_moe", "MoE router_dtype unsupported", 40);
        return false;
    }
    if (config.norm_topk_prob > 1) {
        diagnostics.error("bad_moe", "MoE norm_topk_prob must be 0 or 1", 40);
        return false;
    }
    if (!config.layers.empty() && config.layers.size() > 4096u) {
        diagnostics.error("limit_exceeded", "MoE layer count exceeds 4096",
                          41);
        return false;
    }

    std::vector<V3MoELayer> layers = config.layers;
    std::vector<V3MoEExpert> experts = config.experts;
    std::uint32_t layer_hint = config.layer_count;
    if (layer_hint == 0 && !layers.empty())
        layer_hint = static_cast<std::uint32_t>(layers.size());
    if (layer_hint == 0 && placed_tensors == nullptr &&
        config.experts_per_layer == 0) {
        layer_hint = 1;
    }
    if (layers.empty() && !experts.empty()) {
        std::vector<std::uint32_t> lids;
        for (const V3MoEExpert& e : experts) lids.push_back(e.layer_id);
        std::sort(lids.begin(), lids.end());
        lids.erase(std::unique(lids.begin(), lids.end()), lids.end());
        for (std::uint32_t lid : lids) {
            V3MoELayer l;
            l.layer_id = lid;
            l.activation_op = 10;
            for (const V3MoEExpert& e : experts)
                if (e.layer_id == lid) ++l.expert_count;
            layers.push_back(l);
        }
    }
    if (layers.empty() && layer_hint > 0) {
        const std::uint32_t per_layer =
            config.experts_per_layer > 0 ? config.experts_per_layer : 1;
        for (std::uint32_t i = 0; i < layer_hint; ++i) {
            V3MoELayer l;
            l.layer_id = i;
            l.expert_count = per_layer;
            l.activation_op = 10;
            if (config.shared_expert_count > 0) l.flags |= 1u;
            layers.push_back(l);
        }
    }
    if (layers.size() > 4096u) {
        diagnostics.error("limit_exceeded", "MoE layer count exceeds 4096",
                          41);
        return false;
    }
    if (layers.empty()) {
        diagnostics.error("bad_moe", "MoE has no layers", 41);
        return false;
    }
    // Canonical layer order.
    std::sort(layers.begin(), layers.end(),
              [](const V3MoELayer& a, const V3MoELayer& b) {
                  return a.layer_id < b.layer_id;
              });
    for (std::size_t i = 0; i < layers.size(); ++i) {
        V3MoELayer& l = layers[i];
        if (l.layer_id >= 65536u) {
            diagnostics.error("bad_moe", "MoE layer_id must be < 2^16", 41);
            return false;
        }
        if (i > 0 && layers[i - 1].layer_id == l.layer_id) {
            diagnostics.error("bad_moe", "duplicate MoE layer_id", 41);
            return false;
        }
        if (l.expert_count == 0) {
            diagnostics.error("bad_moe", "MoE layer expert_count must be > 0",
                              41);
            return false;
        }
        if ((l.flags & ~0x7u) != 0) {
            diagnostics.error("bad_moe", "MoE layer reserved flags set", 41);
            return false;
        }
        if (l.top_k > 64 || (l.top_k != 0 && l.top_k > l.expert_count)) {
            diagnostics.error("bad_moe", "MoE layer top_k invalid", 41);
            return false;
        }
        const std::uint32_t effective_k = l.top_k == 0 ? config.top_k : l.top_k;
        if (effective_k > l.expert_count) {
            diagnostics.error("bad_moe", "MoE top_k exceeds layer experts",
                              41);
            return false;
        }
        if (l.activation_op != 0 && (l.activation_op < 1 ||
                                     l.activation_op > 23)) {
            diagnostics.error("bad_moe", "MoE activation_op invalid", 41);
            return false;
        }
    }

    // Synthesize experts when explicit table is empty.
    if (experts.empty()) {
        for (const V3MoELayer& l : layers) {
            for (std::uint32_t j = 0; j < l.expert_count; ++j) {
                V3MoEExpert e;
                e.layer_id = l.layer_id;
                e.local_index = j;
                e.expert_id = static_cast<std::uint32_t>(experts.size());
                if ((l.flags & 1u) != 0 && j == l.expert_count - 1)
                    e.flags |= 2u; // shared expert marker
                experts.push_back(e);
            }
        }
    }
    std::sort(experts.begin(), experts.end(),
              [](const V3MoEExpert& a, const V3MoEExpert& b) {
                  if (a.layer_id != b.layer_id)
                      return a.layer_id < b.layer_id;
                  return a.local_index < b.local_index;
              });
    if (experts.size() > (1u << 20)) {
        diagnostics.error("limit_exceeded", "MoE expert total exceeds 2^20",
                          42);
        return false;
    }
    std::set<std::uint32_t> expert_ids;
    for (std::size_t i = 0; i < experts.size(); ++i) {
        V3MoEExpert& e = experts[i];
        if (e.expert_id > 0xFFFFFFFFu) return false;
        if (!expert_ids.insert(e.expert_id).second) {
            diagnostics.error("bad_moe", "duplicate MoE expert_id", 42);
            return false;
        }
        if (i > 0 && e.expert_id <= experts[i - 1].expert_id) {
            diagnostics.error("bad_moe",
                              "MoE expert IDs must ascend in layer order", 42);
            return false;
        }
        if (e.local_index >= 0xFFFFFFFFu) return false;
        if ((e.flags & ~0x7u) != 0) {
            diagnostics.error("bad_moe", "MoE expert reserved flags set", 42);
            return false;
        }
    }
    // Compute contiguous layer slices and validate counts.
    std::uint32_t cursor = 0;
    for (V3MoELayer& l : layers) {
        std::uint32_t count = 0;
        for (const V3MoEExpert& e : experts)
            if (e.layer_id == l.layer_id) ++count;
        l.expert_count = count;
        if (count == 0) {
            diagnostics.error("bad_moe", "MoE layer has no expert records", 41);
            return false;
        }
        l.expert_count = count;
        if ((l.top_k == 0 ? config.top_k : l.top_k) > count) {
            diagnostics.error("bad_moe", "MoE top_k exceeds layer experts", 41);
            return false;
        }
        // store expert_off isn't in input struct; computed below.
        cursor += count;
    }
    if (cursor != experts.size()) {
        diagnostics.error("bad_moe", "MoE expert table does not match layers",
                          42);
        return false;
    }
    // Validate local_index ranges and per-layer uniqueness.
    for (const V3MoELayer& l : layers) {
        std::set<std::uint32_t> locals;
        for (const V3MoEExpert& e : experts) {
            if (e.layer_id != l.layer_id) continue;
            if (e.local_index >= l.expert_count || !locals.insert(e.local_index).second) {
                diagnostics.error("bad_moe", "MoE expert local_index invalid",
                                  42);
                return false;
            }
        }
    }

    auto tensorValid = [&](std::uint32_t id) -> bool {
        return id != UINT32_MAX && placed_tensors != nullptr &&
               id < placed_tensors->size();
    };
    auto requireTensor = [&](std::uint32_t id, const std::string& what) -> bool {
        if (id == UINT32_MAX) return true;
        if (placed_tensors != nullptr && id >= placed_tensors->size()) {
            diagnostics.error("bad_moe", "MoE " + what +
                              " tensor ID out of range", 42);
            return false;
        }
        return true;
    };
    for (const V3MoELayer& l : layers) {
        if (!requireTensor(l.router_tensor, "router")) return false;
        if (!requireTensor(l.shared_tensor, "shared")) return false;
    }
    for (const V3MoEExpert& e : experts) {
        if (!requireTensor(e.w1_tensor, "w1") ||
            !requireTensor(e.w2_tensor, "w2") ||
            !requireTensor(e.w3_tensor, "w3") ||
            !requireTensor(e.bias_tensor, "bias")) return false;
        if ((e.flags & 1u) != 0 && placed_tensors != nullptr &&
            (e.w1_tensor == UINT32_MAX || e.w2_tensor == UINT32_MAX)) {
            diagnostics.error("bad_moe", "active MoE expert requires w1/w2",
                              42);
            return false;
        }
        if (placed_tensors != nullptr) {
            const std::uint32_t ids[4] = {e.w1_tensor, e.w2_tensor,
                                          e.w3_tensor, e.bias_tensor};
            for (std::uint32_t id : ids) {
                if (id == UINT32_MAX) continue;
                const PlacedV3Tensor& t = (*placed_tensors)[id];
                if ((t.storage_flags & kV3TensorFlagMoEWeight) != 0) {
                    if (t.expert_id != e.expert_id ||
                        t.moe_layer_id != e.layer_id) {
                        diagnostics.error("bad_moe",
                            "MoE tensor expert/layer metadata mismatch", 42);
                        return false;
                    }
                }
            }
        }
    }

    // Tensor map validation and canonical sort.
    std::vector<V3MoETensorMap> maps = config.tensor_map;
    std::sort(maps.begin(), maps.end(),
              [](const V3MoETensorMap& a, const V3MoETensorMap& b) {
                  if (a.expert_id != b.expert_id)
                      return a.expert_id < b.expert_id;
                  return a.slot < b.slot;
              });
    for (std::size_t i = 0; i < maps.size(); ++i) {
        const V3MoETensorMap& m = maps[i];
        if (i > 0 && maps[i - 1].expert_id == m.expert_id &&
            maps[i - 1].slot == m.slot) {
            diagnostics.error("bad_moe", "duplicate MoE map (expert,slot)",
                              43);
            return false;
        }
        if (!expert_ids.count(m.expert_id)) {
            diagnostics.error("bad_moe", "MoE map expert_id invalid", 43);
            return false;
        }
        if (m.slot > 7) {
            diagnostics.error("bad_moe", "MoE map slot out of range", 43);
            return false;
        }
        if (placed_tensors != nullptr && m.tensor_id >= placed_tensors->size()) {
            diagnostics.error("bad_moe", "MoE map tensor_id invalid", 43);
            return false;
        }
        if ((m.flags & ~1u) != 0) {
            diagnostics.error("bad_moe", "MoE map reserved flags set", 43);
            return false;
        }
    }
    if (maps.size() > (1u << 23) ||
        maps.size() > 8ull * experts.size()) {
        diagnostics.error("limit_exceeded", "MoE tensor map too large", 43);
        return false;
    }

    std::vector<std::uint8_t> cfgp;
    cfgp.reserve(kV3MoEConfigSize);
    cfgp.insert(cfgp.end(), {'Q', 'M', 'O', 'C'});
    detail::appendU16(cfgp, 1);
    detail::appendU16(cfgp, config.flags);
    detail::appendU32(cfgp, static_cast<std::uint32_t>(layers.size()));
    detail::appendU32(cfgp, static_cast<std::uint32_t>(experts.size()));
    detail::appendU32(cfgp, config.top_k);
    auto appendF32 = [&](float f) {
        std::uint32_t bits = 0;
        std::memcpy(&bits, &f, sizeof(bits));
        detail::appendU32(cfgp, bits);
    };
    appendF32(config.capacity_factor);
    appendF32(config.aux_loss_coeff);
    appendF32(config.jitter_eps);
    detail::appendU32(cfgp, config.router_dtype);
    detail::appendU32(cfgp, config.hidden_size);
    detail::appendU32(cfgp, config.expert_hidden_size);
    detail::appendU32(cfgp, config.max_tokens_per_expert);
    detail::appendU32(cfgp, config.shared_expert_count);
    detail::appendU32(cfgp, config.norm_topk_prob);
    detail::appendU32(cfgp, 0);
    detail::appendU32(cfgp, 0);
    if (cfgp.size() != kV3MoEConfigSize) {
        diagnostics.error("internal", "MoE config record size mismatch", 40);
        return false;
    }

    std::vector<std::uint8_t> layerp;
    layerp.reserve(layers.size() * kV3MoELayerRecSize);
    std::uint32_t layer_off = 0;
    for (const V3MoELayer& l : layers) {
        const std::uint32_t ex_count =
            l.expert_count;
        detail::appendU32(layerp, l.layer_id);
        detail::appendU32(layerp, l.router_tensor);
        detail::appendU32(layerp, layer_off);
        detail::appendU32(layerp, ex_count);
        detail::appendU32(layerp, l.shared_tensor);
        detail::appendU32(layerp, l.top_k);
        detail::appendU32(layerp, l.activation_op);
        detail::appendU32(layerp, l.flags);
        for (int i = 0; i < 4; ++i) detail::appendU64(layerp, 0);
        layer_off += ex_count;
        if (layerp.size() % kV3MoELayerRecSize != 0) {
            diagnostics.error("internal", "MoE layer record size mismatch", 41);
            return false;
        }
    }
    std::vector<std::uint8_t> expertp;
    expertp.reserve(experts.size() * kV3MoEExpertRecSize);
    for (const V3MoEExpert& e : experts) {
        detail::appendU32(expertp, e.expert_id);
        detail::appendU32(expertp, e.layer_id);
        detail::appendU32(expertp, e.local_index);
        detail::appendU32(expertp, e.w1_tensor);
        detail::appendU32(expertp, e.w2_tensor);
        detail::appendU32(expertp, e.w3_tensor);
        detail::appendU32(expertp, e.bias_tensor);
        detail::appendU32(expertp, e.flags);
        for (int i = 0; i < 8; ++i) detail::appendU64(expertp, 0);
        if (expertp.size() % kV3MoEExpertRecSize != 0) {
            diagnostics.error("internal", "MoE expert record size mismatch", 42);
            return false;
        }
    }
    std::vector<std::uint8_t> mapp;
    mapp.reserve(maps.size() * kV3MoETensorMapRecSize);
    for (const V3MoETensorMap& m : maps) {
        detail::appendU32(mapp, m.expert_id);
        detail::appendU32(mapp, m.slot);
        detail::appendU32(mapp, m.tensor_id);
        detail::appendU32(mapp, m.tensor_section);
        detail::appendU64(mapp, m.data_offset);
        detail::appendU32(mapp, m.flags);
        detail::appendU32(mapp, 0);
        if (mapp.size() % kV3MoETensorMapRecSize != 0) {
            diagnostics.error("internal", "MoE map record size mismatch", 43);
            return false;
        }
    }
    out.emitted = true;
    out.has_map = !maps.empty();
    out.config_payload = std::move(cfgp);
    out.layers_payload = std::move(layerp);
    out.experts_payload = std::move(expertp);
    out.map_payload = std::move(mapp);
    out.layer_count = static_cast<std::uint32_t>(layers.size());
    out.expert_count = static_cast<std::uint32_t>(experts.size());
    out.map_count = static_cast<std::uint32_t>(maps.size());
    out.top_k = config.top_k;
    out.shared_expert_count = config.shared_expert_count;
    (void)tensorValid;
    return true;
}

} // namespace backend
} // namespace compiler
} // namespace qwan
