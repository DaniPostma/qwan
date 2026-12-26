#include "sparse_moe_v3.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>
#include <string>
#include <unordered_map>
#include <unordered_set>

namespace qbin {
namespace tensors {
namespace v3 {

namespace {

constexpr uint32_t kMagicMoeConfig = make_magic('Q', 'M', 'O', 'C');

inline uint64_t grid_extent(uint64_t dim, uint64_t block) noexcept {
    return dim / block + ((dim % block) != 0 ? 1 : 0);
}

bool append_aligned(std::vector<uint8_t>& blob, const uint8_t* src, uint64_t size,
                    uint64_t alignment, uint64_t& out_offset) {
    const uint64_t cur = blob.size();
    uint64_t padded = 0;
    if (!checked_align_up(cur, alignment, padded)) return false;
    if (padded > std::numeric_limits<size_t>::max()) return false;
    blob.resize(static_cast<size_t>(padded), 0);
    out_offset = padded;
    if (size > 0) {
        if (!src) return false;
        if (size > std::numeric_limits<size_t>::max() - blob.size()) return false;
        blob.insert(blob.end(), src, src + static_cast<size_t>(size));
    }
    return true;
}

int lex_compare_u64(const uint64_t* a, const uint64_t* b, uint32_t n) noexcept {
    for (uint32_t i = 0; i < n; ++i) {
        if (a[i] < b[i]) return -1;
        if (a[i] > b[i]) return 1;
    }
    return 0;
}

uint32_t dir_flag_for_format(uint8_t fmt) noexcept {
    switch (fmt) {
        case sparse_format::kCoo: return sparse_dir_flag::kHasCoo;
        case sparse_format::kCsr: return sparse_dir_flag::kHasCsr;
        case sparse_format::kCsc: return sparse_dir_flag::kHasCsc;
        case sparse_format::kBlockCoo: return sparse_dir_flag::kHasBlock;
        default: return 0;
    }
}

}  // namespace

uint64_t read_index_width(const uint8_t* p, uint32_t width) noexcept {
    uint64_t v = 0;
    switch (width) {
        case 1: return p[0];
        case 2: return rd16(p);
        case 4: return rd32(p);
        case 8: return rd64(p);
        default:
            for (uint32_t i = 0; i < width && i < 8; ++i)
                v |= static_cast<uint64_t>(p[i]) << (8 * i);
            return v;
    }
}

void write_index_width(uint8_t* p, uint32_t width, uint64_t value) noexcept {
    switch (width) {
        case 1: p[0] = static_cast<uint8_t>(value); return;
        case 2: wr16(p, static_cast<uint16_t>(value)); return;
        case 4: wr32(p, static_cast<uint32_t>(value)); return;
        case 8: wr64(p, value); return;
        default:
            for (uint32_t i = 0; i < width && i < 8; ++i)
                p[i] = static_cast<uint8_t>((value >> (8 * i)) & 0xFFu);
            return;
    }
}

// ---------------------------------------------------------------------------
// Sparse directory records
// ---------------------------------------------------------------------------

void encode_sparse_dir_header(const SparseDirHeaderV3& h, uint8_t* rec) noexcept {
    std::memset(rec, 0, kSparseHeaderSize);
    wr32(rec + 0, kMagicSparseDir);
    wr16(rec + 4, h.version);
    wr16(rec + 6, h.flags);
    wr32(rec + 8, h.entry_count);
    wr32(rec + 12, h.header_size);
    wr64(rec + 16, h.index_data_size);
    wr64(rec + 24, h.value_data_size);
}

bool decode_sparse_dir_header(const uint8_t* rec, SparseDirHeaderV3& h) noexcept {
    if (!rec) return false;
    if (rd32(rec + 0) != kMagicSparseDir) return false;
    h = SparseDirHeaderV3();
    h.version = rd16(rec + 4);
    h.flags = rd16(rec + 6);
    h.entry_count = rd32(rec + 8);
    h.header_size = rd32(rec + 12);
    h.index_data_size = rd64(rec + 16);
    h.value_data_size = rd64(rec + 24);
    return true;
}

void encode_sparse_desc(const SparseDescV3& d, uint8_t* rec) noexcept {
    std::memset(rec, 0, kSparseDescSize);
    wr32(rec + 0, d.id);
    wr32(rec + 4, d.name_str);
    wr16(rec + 8, d.dtype);
    rec[10] = d.rank;
    rec[11] = d.format;
    wr32(rec + 12, d.flags);
    for (int i = 0; i < 8; ++i) wr64(rec + 16 + i * 8, d.dims[i]);
    wr32(rec + 80, d.index_section);
    wr32(rec + 84, d.value_section);
    wr64(rec + 88, d.index_offset);
    wr64(rec + 96, d.index_size);
    wr64(rec + 104, d.value_offset);
    wr64(rec + 112, d.value_size);
    wr64(rec + 120, d.nnz);
    wr32(rec + 128, d.block_dim0);
    wr32(rec + 132, d.block_dim1);
    wr32(rec + 136, d.index_width);
    wr32(rec + 140, d.index_crc32c);
    wr32(rec + 144, d.value_crc32c);
    // 148..151 reserved0 and 152..159 reserved1 remain zero.
}

bool decode_sparse_desc(const uint8_t* rec, SparseDescV3& d) noexcept {
    if (!rec) return false;
    if (rd32(rec + 148) != 0 || rd64(rec + 152) != 0) return false;
    d = SparseDescV3();
    d.id = rd32(rec + 0);
    d.name_str = rd32(rec + 4);
    d.dtype = rd16(rec + 8);
    d.rank = rec[10];
    d.format = rec[11];
    d.flags = rd32(rec + 12);
    for (int i = 0; i < 8; ++i) d.dims[i] = rd64(rec + 16 + i * 8);
    d.index_section = rd32(rec + 80);
    d.value_section = rd32(rec + 84);
    d.index_offset = rd64(rec + 88);
    d.index_size = rd64(rec + 96);
    d.value_offset = rd64(rec + 104);
    d.value_size = rd64(rec + 112);
    d.nnz = rd64(rec + 120);
    d.block_dim0 = rd32(rec + 128);
    d.block_dim1 = rd32(rec + 132);
    d.index_width = rd32(rec + 136);
    d.index_crc32c = rd32(rec + 140);
    d.value_crc32c = rd32(rec + 144);
    return true;
}

V3Status compute_sparse_layout(const SparseDescV3& d, SparseLayoutV3& out) {
    out = SparseLayoutV3();
    uint32_t bits = 0;
    bool is_float = false, is_signed = false;
    const char* dname = nullptr;
    if (!dtype_info(d.dtype, bits, is_float, is_signed, dname))
        return V3Status::error("bad_sparse", "invalid sparse value dtype");
    if (d.index_width != 1 && d.index_width != 2 && d.index_width != 4 &&
        d.index_width != 8)
        return V3Status::error("bad_sparse", "index_width must be 1, 2, 4 or 8");
    if (d.format > sparse_format::kMaxValid)
        return V3Status::error("bad_sparse", "invalid sparse format");
    if (d.nnz > kUint32Max)
        return V3Status::error("bad_sparse", "sparse nnz exceeds 2^32-1");
    if (d.rank < 2 || d.rank > 8)
        return V3Status::error("bad_sparse", "sparse rank must be 2..8");

    out.index_width = d.index_width;
    out.value_elem_bytes = static_cast<uint32_t>((bits + 7) / 8);
    out.blocks = d.nnz;

    bool ok = false;
    uint64_t coord_bytes = 0;
    switch (d.format) {
        case sparse_format::kCoo: {
            uint64_t rec_bytes = 0;
            if (!checked_mul(d.rank, d.index_width, rec_bytes) ||
                !checked_mul(rec_bytes, d.nnz, out.index_bytes))
                return V3Status::error("bad_sparse", "COO index size overflow");
            out.value_elements = d.nnz;
            out.value_bytes = dtype_element_bytes(d.dtype, d.nnz, ok);
            if (!ok) return V3Status::error("bad_sparse", "COO value size overflow");
            break;
        }
        case sparse_format::kCsr:
        case sparse_format::kCsc: {
            if (d.rank != 2)
                return V3Status::error("bad_sparse", "CSR/CSC rank must be 2");
            const uint64_t outer = (d.format == sparse_format::kCsr) ? d.dims[0]
                                                                    : d.dims[1];
            uint64_t offsets = 0;
            if (!checked_add(outer, 1, offsets) ||
                !checked_add(offsets, d.nnz, coord_bytes) ||
                !checked_mul(coord_bytes, d.index_width, out.index_bytes))
                return V3Status::error("bad_sparse", "CSR/CSC index size overflow");
            out.value_elements = d.nnz;
            out.value_bytes = dtype_element_bytes(d.dtype, d.nnz, ok);
            if (!ok)
                return V3Status::error("bad_sparse", "CSR/CSC value size overflow");
            break;
        }
        case sparse_format::kBlockCoo: {
            if (d.rank != 2)
                return V3Status::error("bad_sparse", "BLOCK_COO rank must be 2");
            if (d.block_dim0 == 0 || d.block_dim1 == 0)
                return V3Status::error("bad_sparse", "BLOCK_COO block dims must be > 0");
            if (!checked_mul(d.nnz, static_cast<uint64_t>(2) * d.index_width,
                             out.index_bytes))
                return V3Status::error("bad_sparse", "BLOCK_COO index size overflow");
            if (!checked_mul(d.block_dim0, d.block_dim1, out.block_elements))
                return V3Status::error("bad_sparse", "BLOCK_COO block element overflow");
            ok = false;
            out.block_bytes = dtype_element_bytes(d.dtype, out.block_elements, ok);
            if (!ok)
                return V3Status::error("bad_sparse", "BLOCK_COO block byte overflow");
            if (!checked_mul(d.nnz, out.block_bytes, out.value_bytes))
                return V3Status::error("bad_sparse", "BLOCK_COO value size overflow");
            if (!checked_mul(d.nnz, out.block_elements, out.value_elements))
                return V3Status::error("bad_sparse", "BLOCK_COO value element overflow");
            break;
        }
        default:
            return V3Status::error("bad_sparse", "invalid sparse format");
    }
    // Keep `coord_bytes` referenced for compilers that warn on set-but-unused
    // paths in the CSR/CSC branch.
    (void)coord_bytes;
    return V3Status::ok();
}

V3Status validate_sparse_descriptor(const SparseDescV3& d) {
    if (d.name_str == 0)
        return V3Status::error("bad_sparse", "sparse name_str must be non-empty");
    if (d.format > sparse_format::kMaxValid)
        return V3Status::error("bad_sparse", "invalid sparse format");
    if (d.rank < 2 || d.rank > 8)
        return V3Status::error("bad_sparse", "sparse rank must be 2..8");
    if ((d.format == sparse_format::kCsr || d.format == sparse_format::kCsc ||
         d.format == sparse_format::kBlockCoo) &&
        d.rank != 2)
        return V3Status::error("bad_sparse", "format requires rank 2");
    if ((d.flags & ~sparse_flag::kKnownMask) != 0)
        return V3Status::error("bad_sparse", "sparse flags contain reserved bits");
    uint32_t bits = 0;
    bool is_float = false, is_signed = false;
    const char* dname = nullptr;
    if (!dtype_info(d.dtype, bits, is_float, is_signed, dname))
        return V3Status::error("bad_sparse", "invalid sparse dtype");
    for (uint8_t i = 0; i < 8; ++i) {
        if (i < d.rank && d.dims[i] == 0)
            return V3Status::error("bad_sparse", "sparse dims must be > 0");
        if (i >= d.rank && d.dims[i] != 0)
            return V3Status::error("bad_sparse", "unused sparse dims must be zero");
    }
    if (d.index_section != section_id::kSparseIndexData)
        return V3Status::error("bad_sparse", "index_section must be 35");
    if (d.value_section != section_id::kSparseValueData)
        return V3Status::error("bad_sparse", "value_section must be 36");
    if ((d.index_offset % 64) != 0 || (d.value_offset % 64) != 0)
        return V3Status::error("bad_sparse", "sparse blobs must be 64-byte aligned");
    if (d.index_width != 1 && d.index_width != 2 && d.index_width != 4 &&
        d.index_width != 8)
        return V3Status::error("bad_sparse", "index_width must be 1, 2, 4 or 8");
    if (d.nnz > kUint32Max)
        return V3Status::error("bad_sparse", "sparse nnz exceeds 2^32-1");
    if (d.format == sparse_format::kBlockCoo) {
        if (d.block_dim0 == 0 || d.block_dim0 > 65536u || d.block_dim1 == 0 ||
            d.block_dim1 > 65536u)
            return V3Status::error("bad_sparse", "block dims must be in 1..65536");
    } else {
        if (d.block_dim0 != 0 || d.block_dim1 != 0)
            return V3Status::error("bad_sparse", "block dims must be 0 for non-block format");
    }
    SparseLayoutV3 layout;
    V3Status st = compute_sparse_layout(d, layout);
    if (!st) return st;
    if (d.index_size != layout.index_bytes)
        return V3Status::error("bad_sparse", "index_size does not match layout");
    if (d.value_size != layout.value_bytes)
        return V3Status::error("bad_sparse", "value_size does not match layout");
    return V3Status::ok();
}

V3Status validate_sparse_contents(const SparseDescV3& d,
                                  const uint8_t* index_data, uint64_t index_size,
                                  const uint8_t* value_data, uint64_t value_size,
                                  bool deep_crc) {
    V3Status st = validate_sparse_descriptor(d);
    if (!st) return st;
    if (index_size != d.index_size || value_size != d.value_size)
        return V3Status::error("bad_sparse", "sparse blob sizes do not match descriptor");
    if (index_size > 0 && !index_data)
        return V3Status::error("bad_sparse", "null sparse index blob");
    if (value_size > 0 && !value_data)
        return V3Status::error("bad_sparse", "null sparse value blob");
    const uint8_t* empty = reinterpret_cast<const uint8_t*>("");
    const uint8_t* idx_bytes = index_data ? index_data : empty;
    const uint8_t* val_bytes = value_data ? value_data : empty;

    if (deep_crc) {
        if (crc32c(idx_bytes, static_cast<size_t>(index_size)) != d.index_crc32c)
            return V3Status::error("bad_integrity", "sparse index CRC32C mismatch");
        if (crc32c(val_bytes, static_cast<size_t>(value_size)) != d.value_crc32c)
            return V3Status::error("bad_integrity", "sparse value CRC32C mismatch");
    }

    const uint32_t width = d.index_width;
    const bool sorted = (d.flags & sparse_flag::kSortedIndices) != 0;
    const bool unique = (d.flags & sparse_flag::kUniqueIndices) != 0;
    const uint64_t nnz = d.nnz;

    if (d.format == sparse_format::kCoo) {
        const uint32_t rank = d.rank;
        const uint64_t rec_bytes = static_cast<uint64_t>(rank) * width;
        uint64_t prev[8] = {0, 0, 0, 0, 0, 0, 0, 0};
        std::unordered_set<std::string> seen;
        if (!sorted && unique) seen.reserve(static_cast<size_t>(nnz < 1024 ? nnz : 1024));
        for (uint64_t i = 0; i < nnz; ++i) {
            const uint8_t* rec = idx_bytes + i * rec_bytes;
            uint64_t coord[8] = {0, 0, 0, 0, 0, 0, 0, 0};
            for (uint32_t k = 0; k < rank; ++k) {
                coord[k] = read_index_width(rec + k * width, width);
                if (coord[k] >= d.dims[k])
                    return V3Status::error("bad_sparse", "COO coordinate out of range");
            }
            if (sorted && i > 0) {
                const int cmp = lex_compare_u64(prev, coord, rank);
                if (cmp > 0)
                    return V3Status::error("bad_sparse", "COO indices not sorted");
                if (cmp == 0 && unique)
                    return V3Status::error("bad_sparse", "duplicate COO index");
            } else if (!sorted && unique) {
                std::string key(reinterpret_cast<const char*>(rec),
                                static_cast<size_t>(rec_bytes));
                if (!seen.insert(key).second)
                    return V3Status::error("bad_sparse", "duplicate COO index");
            }
            for (uint32_t k = 0; k < rank; ++k) prev[k] = coord[k];
        }
    } else if (d.format == sparse_format::kCsr || d.format == sparse_format::kCsc) {
        const bool csr = d.format == sparse_format::kCsr;
        const uint64_t outer = csr ? d.dims[0] : d.dims[1];
        const uint64_t inner = csr ? d.dims[1] : d.dims[0];
        uint64_t entries = 0;
        if (!checked_add(outer, 1, entries))
            return V3Status::error("bad_sparse", "offset table overflow");
        const uint64_t offsets_bytes = entries * width;
        if (offsets_bytes > index_size)
            return V3Status::error("bad_sparse", "offset table out of bounds");
        uint64_t prev_off = read_index_width(idx_bytes, width);
        if (prev_off != 0)
            return V3Status::error("bad_sparse", "first row/column offset must be 0");
        for (uint64_t i = 1; i <= outer; ++i) {
            const uint64_t off = read_index_width(idx_bytes + i * width, width);
            if (off < prev_off)
                return V3Status::error("bad_sparse", "row/column offsets decrease");
            prev_off = off;
        }
        if (prev_off != nnz)
            return V3Status::error("bad_sparse", "last row/column offset must equal nnz");
        const uint8_t* coords = idx_bytes + offsets_bytes;
        for (uint64_t j = 0; j < outer; ++j) {
            const uint64_t begin = read_index_width(idx_bytes + j * width, width);
            const uint64_t end = read_index_width(idx_bytes + (j + 1) * width, width);
            if (begin > end || end > nnz)
                return V3Status::error("bad_sparse", "CSR/CSC offset out of range");
            std::unordered_set<uint64_t> seen;
            if (!sorted && unique)
                seen.reserve(static_cast<size_t>((end - begin) < 1024 ? (end - begin) : 1024));
            uint64_t prev_coord = 0;
            for (uint64_t k = begin; k < end; ++k) {
                const uint64_t c = read_index_width(coords + k * width, width);
                if (c >= inner)
                    return V3Status::error("bad_sparse", "CSR/CSC index out of range");
                if (sorted && k > begin) {
                    if (c < prev_coord)
                        return V3Status::error("bad_sparse", "CSR/CSC indices not sorted");
                    if (c == prev_coord && unique)
                        return V3Status::error("bad_sparse", "duplicate CSR/CSC index");
                } else if (!sorted && unique) {
                    if (!seen.insert(c).second)
                        return V3Status::error("bad_sparse", "duplicate CSR/CSC index");
                }
                prev_coord = c;
            }
        }
    } else {  // BLOCK_COO
        const uint64_t grid_rows = grid_extent(d.dims[0], d.block_dim0);
        const uint64_t grid_cols = grid_extent(d.dims[1], d.block_dim1);
        const uint64_t rec_bytes = static_cast<uint64_t>(2) * width;
        uint64_t prev[2] = {0, 0};
        std::unordered_set<std::string> seen;
        if (!sorted && unique) seen.reserve(static_cast<size_t>(nnz < 1024 ? nnz : 1024));
        for (uint64_t i = 0; i < nnz; ++i) {
            const uint8_t* rec = idx_bytes + i * rec_bytes;
            uint64_t coord[2] = {0, 0};
            coord[0] = read_index_width(rec, width);
            coord[1] = read_index_width(rec + width, width);
            if (coord[0] >= grid_rows || coord[1] >= grid_cols)
                return V3Status::error("bad_sparse", "BLOCK_COO coordinate out of range");
            if (sorted && i > 0) {
                const int cmp = lex_compare_u64(prev, coord, 2);
                if (cmp > 0)
                    return V3Status::error("bad_sparse", "BLOCK_COO indices not sorted");
                if (cmp == 0 && unique)
                    return V3Status::error("bad_sparse", "duplicate BLOCK_COO index");
            } else if (!sorted && unique) {
                std::string key(reinterpret_cast<const char*>(rec),
                                static_cast<size_t>(rec_bytes));
                if (!seen.insert(key).second)
                    return V3Status::error("bad_sparse", "duplicate BLOCK_COO index");
            }
            prev[0] = coord[0];
            prev[1] = coord[1];
        }
    }
    return V3Status::ok();
}

V3Status encode_sparse_bundle(std::vector<SparseRecordV3>& records,
                              std::vector<uint8_t>& directory_payload,
                              std::vector<uint8_t>& index_payload,
                              std::vector<uint8_t>& value_payload,
                              uint32_t index_section_id,
                              uint32_t value_section_id) {
    if (index_section_id != section_id::kSparseIndexData ||
        value_section_id != section_id::kSparseValueData)
        return V3Status::error("bad_sparse", "sparse index/value section IDs must be 35/36");
    if (records.size() > (1u << 24))
        return V3Status::error("limit_exceeded", "sparse entries exceed 2^24");
    std::stable_sort(records.begin(), records.end(),
                     [](const SparseRecordV3& a, const SparseRecordV3& b) {
                         return a.desc.name_str < b.desc.name_str;
                     });
    for (size_t i = 1; i < records.size(); ++i) {
        if (records[i].desc.name_str == records[i - 1].desc.name_str)
            return V3Status::error("bad_sparse", "duplicate sparse name_str");
    }
    index_payload.clear();
    value_payload.clear();
    uint16_t format_flags = 0;
    for (size_t i = 0; i < records.size(); ++i) {
        SparseRecordV3& rec = records[i];
        SparseDescV3& d = rec.desc;
        d.id = static_cast<uint32_t>(i);
        d.index_section = index_section_id;
        d.value_section = value_section_id;
        if (d.name_str == 0)
            return V3Status::error("bad_sparse", "sparse record requires non-empty name_str");
        SparseLayoutV3 layout;
        // Validate structure and compute sizes after normalising format fields.
        V3Status st = compute_sparse_layout(d, layout);
        if (!st) return st;
        if (d.index_width != 1 && d.index_width != 2 && d.index_width != 4 &&
            d.index_width != 8)
            return V3Status::error("bad_sparse", "index_width must be 1, 2, 4 or 8");
        if (rec.indices.size() != layout.index_bytes)
            return V3Status::error("bad_sparse", "sparse index buffer size mismatch");
        if (rec.values.size() != layout.value_bytes)
            return V3Status::error("bad_sparse", "sparse value buffer size mismatch");
        uint64_t off = 0;
        if (!append_aligned(index_payload, rec.indices.data(), rec.indices.size(), 64, off))
            return V3Status::error("bad_sparse", "failed to place sparse index blob");
        d.index_offset = off;
        d.index_size = rec.indices.size();
        const uint8_t* empty = reinterpret_cast<const uint8_t*>("");
        d.index_crc32c = crc32c(rec.indices.empty() ? empty : rec.indices.data(),
                                rec.indices.size());
        if (!append_aligned(value_payload, rec.values.data(), rec.values.size(), 64, off))
            return V3Status::error("bad_sparse", "failed to place sparse value blob");
        d.value_offset = off;
        d.value_size = rec.values.size();
        d.value_crc32c = crc32c(rec.values.empty() ? empty : rec.values.data(),
                                rec.values.size());
        st = validate_sparse_contents(d, rec.indices.empty() ? nullptr : rec.indices.data(),
                                      rec.indices.size(),
                                      rec.values.empty() ? nullptr : rec.values.data(),
                                      rec.values.size(), false);
        if (!st) return st;
        format_flags |= static_cast<uint16_t>(dir_flag_for_format(d.format));
    }

    SparseDirHeaderV3 hdr;
    hdr.version = kSparseVersion;
    hdr.flags = format_flags;
    hdr.entry_count = static_cast<uint32_t>(records.size());
    hdr.header_size = kSparseHeaderSize;
    hdr.index_data_size = index_payload.size();
    hdr.value_data_size = value_payload.size();

    uint64_t total = 0;
    if (!checked_add(kSparseHeaderSize,
                     static_cast<uint64_t>(records.size()) * kSparseDescSize, total) ||
        total > std::numeric_limits<size_t>::max())
        return V3Status::error("bad_sparse", "sparse directory too large");
    directory_payload.assign(static_cast<size_t>(total), 0);
    encode_sparse_dir_header(hdr, directory_payload.data());
    uint8_t* table = directory_payload.data() + kSparseHeaderSize;
    for (size_t i = 0; i < records.size(); ++i)
        encode_sparse_desc(records[i].desc, table + i * kSparseDescSize);
    return V3Status::ok();
}

V3Status decode_sparse_directory(const uint8_t* payload, size_t size,
                                 std::vector<SparseDescV3>& descriptors,
                                 uint64_t expected_index_size,
                                 uint64_t expected_value_size,
                                 SparseDirHeaderV3* out_header) {
    descriptors.clear();
    if (!payload || size < kSparseHeaderSize)
        return V3Status::error("bad_sparse", "sparse directory header truncated");
    SparseDirHeaderV3 hdr;
    if (!decode_sparse_dir_header(payload, hdr))
        return V3Status::error("bad_sparse", "invalid sparse directory magic");
    if (hdr.version != kSparseVersion)
        return V3Status::error("unsupported_feature", "unsupported sparse dir version");
    if ((hdr.flags & ~sparse_dir_flag::kKnownMask) != 0)
        return V3Status::error("bad_sparse", "sparse dir flags contain reserved bits");
    if (hdr.header_size != kSparseHeaderSize)
        return V3Status::error("bad_sparse", "sparse header_size must be 32");
    if (hdr.entry_count > (1u << 24))
        return V3Status::error("limit_exceeded", "sparse entries exceed 2^24");
    uint64_t table_bytes = 0;
    if (!checked_mul(hdr.entry_count, kSparseDescSize, table_bytes))
        return V3Status::error("overflow", "sparse descriptor table size overflow");
    uint64_t total = 0;
    if (!checked_add(kSparseHeaderSize, table_bytes, total) || total != size)
        return V3Status::error("bad_sparse", "sparse directory payload size mismatch");
    if (expected_index_size != kUint64Max && hdr.index_data_size != expected_index_size)
        return V3Status::error("bad_sparse", "sparse index_data_size mismatch");
    if (expected_value_size != kUint64Max && hdr.value_data_size != expected_value_size)
        return V3Status::error("bad_sparse", "sparse value_data_size mismatch");

    descriptors.reserve(hdr.entry_count);
    uint16_t seen_formats = 0;
    std::unordered_set<uint32_t> names;
    names.reserve(hdr.entry_count < 1024 ? hdr.entry_count : 1024);
    for (uint32_t i = 0; i < hdr.entry_count; ++i) {
        SparseDescV3 d;
        if (!decode_sparse_desc(payload + kSparseHeaderSize +
                                    static_cast<size_t>(i) * kSparseDescSize,
                                d))
            return V3Status::error("bad_sparse", "sparse descriptor reserved fields nonzero");
        if (d.id != i)
            return V3Status::error("bad_sparse", "sparse descriptor id must equal index");
        V3Status st = validate_sparse_descriptor(d);
        if (!st) return st;
        if (!names.insert(d.name_str).second)
            return V3Status::error("bad_sparse", "duplicate sparse name_str");
        if (d.index_crc32c == 0 && d.index_size != 0) {
            // CRC may legitimately be zero very rarely, so this is not rejected.
        }
        if (d.index_offset + d.index_size > hdr.index_data_size ||
            d.value_offset + d.value_size > hdr.value_data_size)
            return V3Status::error("bad_sparse", "sparse blob exceeds data size");
        seen_formats |= static_cast<uint16_t>(dir_flag_for_format(d.format));
        descriptors.push_back(d);
    }
    if (seen_formats != hdr.flags)
        return V3Status::error("bad_sparse", "sparse dir format flags inconsistent");
    if (out_header) *out_header = hdr;
    return V3Status::ok();
}

V3Status pack_sparse_coo(uint32_t index_width, uint16_t value_dtype,
                         uint64_t row_count, uint64_t col_count,
                         const std::vector<uint32_t>& rows,
                         const std::vector<uint32_t>& cols,
                         const std::vector<int32_t>& values,
                         SparseRecordV3& out) {
    if (index_width != 1 && index_width != 2 && index_width != 4 &&
        index_width != 8)
        return V3Status::error("bad_sparse", "index_width must be 1, 2, 4 or 8");
    if (row_count == 0 || col_count == 0)
        return V3Status::error("bad_sparse", "COO dims must be > 0");
    if (rows.size() != cols.size() || rows.size() != values.size())
        return V3Status::error("bad_sparse", "COO row/col/value lengths differ");
    if (rows.size() > kUint32Max)
        return V3Status::error("limit_exceeded", "COO nnz exceeds 2^32-1");
    uint64_t max_coord = 0;
    if (index_width < 8) {
        max_coord = (1ull << (8 * index_width)) - 1ull;
    } else {
        max_coord = kUint64Max;
    }
    if (row_count - 1 > max_coord || col_count - 1 > max_coord)
        return V3Status::error("bad_sparse", "dimension cannot be encoded in index_width");

    SparseRecordV3 rec;
    SparseDescV3& d = rec.desc;
    std::memset(d.dims, 0, sizeof(d.dims));
    d.dtype = value_dtype;
    d.rank = 2;
    d.format = sparse_format::kCoo;
    d.flags = 0;
    d.dims[0] = row_count;
    d.dims[1] = col_count;
    d.index_width = index_width;
    d.nnz = rows.size();
    rec.indices.resize(rows.size() * 2 * index_width);
    for (size_t i = 0; i < rows.size(); ++i) {
        if (rows[i] >= row_count || cols[i] >= col_count)
            return V3Status::error("bad_sparse", "COO coordinate out of range");
        uint8_t* p = rec.indices.data() + i * 2 * index_width;
        write_index_width(p, index_width, rows[i]);
        write_index_width(p + index_width, index_width, cols[i]);
    }
    V3Status st = pack_integer_values(value_dtype, values.data(), values.size(), rec.values);
    if (!st) return st;
    SparseLayoutV3 layout;
    st = compute_sparse_layout(d, layout);
    if (!st) return st;
    d.index_size = layout.index_bytes;
    d.value_size = layout.value_bytes;
    const uint8_t* empty = reinterpret_cast<const uint8_t*>("");
    d.index_crc32c = crc32c(rec.indices.empty() ? empty : rec.indices.data(),
                            rec.indices.size());
    d.value_crc32c = crc32c(rec.values.empty() ? empty : rec.values.data(),
                            rec.values.size());
    out = std::move(rec);
    return V3Status::ok();
}

// ---------------------------------------------------------------------------
// MoE record codecs
// ---------------------------------------------------------------------------

void encode_moe_config(const MoEConfigRecV3& c, uint8_t* rec) noexcept {
    std::memset(rec, 0, kMoeConfigSize);
    wr32(rec + 0, kMagicMoeConfig);
    wr16(rec + 4, c.version);
    wr16(rec + 6, c.flags);
    wr32(rec + 8, c.layer_count);
    wr32(rec + 12, c.expert_count_total);
    wr32(rec + 16, c.top_k);
    wr_f32(rec + 20, c.capacity_factor);
    wr_f32(rec + 24, c.aux_loss_coeff);
    wr_f32(rec + 28, c.jitter_eps);
    wr32(rec + 32, c.router_dtype);
    wr32(rec + 36, c.hidden_size);
    wr32(rec + 40, c.expert_hidden_size);
    wr32(rec + 44, c.max_tokens_per_expert);
    wr32(rec + 48, c.shared_expert_count);
    wr32(rec + 52, c.norm_topk_prob);
    // 56..63 reserved0/reserved1 zero.
}

bool decode_moe_config(const uint8_t* rec, MoEConfigRecV3& c) noexcept {
    if (!rec) return false;
    if (rd32(rec + 0) != kMagicMoeConfig) return false;
    if (rd32(rec + 56) != 0 || rd32(rec + 60) != 0) return false;
    c = MoEConfigRecV3();
    c.version = rd16(rec + 4);
    c.flags = rd16(rec + 6);
    c.layer_count = rd32(rec + 8);
    c.expert_count_total = rd32(rec + 12);
    c.top_k = rd32(rec + 16);
    c.capacity_factor = rd_f32(rec + 20);
    c.aux_loss_coeff = rd_f32(rec + 24);
    c.jitter_eps = rd_f32(rec + 28);
    c.router_dtype = rd32(rec + 32);
    c.hidden_size = rd32(rec + 36);
    c.expert_hidden_size = rd32(rec + 40);
    c.max_tokens_per_expert = rd32(rec + 44);
    c.shared_expert_count = rd32(rec + 48);
    c.norm_topk_prob = rd32(rec + 52);
    return true;
}

void encode_moe_layer(const MoELayerRecV3& l, uint8_t* rec) noexcept {
    std::memset(rec, 0, kMoeLayerSize);
    wr32(rec + 0, l.layer_id);
    wr32(rec + 4, l.router_tensor);
    wr32(rec + 8, l.expert_off);
    wr32(rec + 12, l.expert_count);
    wr32(rec + 16, l.shared_tensor);
    wr32(rec + 20, l.top_k);
    wr32(rec + 24, l.activation_op);
    wr32(rec + 28, l.flags);
}

bool decode_moe_layer(const uint8_t* rec, MoELayerRecV3& l) noexcept {
    if (!rec) return false;
    for (int i = 32; i < 64; ++i)
        if (rec[i] != 0) return false;
    l = MoELayerRecV3();
    l.layer_id = rd32(rec + 0);
    l.router_tensor = rd32(rec + 4);
    l.expert_off = rd32(rec + 8);
    l.expert_count = rd32(rec + 12);
    l.shared_tensor = rd32(rec + 16);
    l.top_k = rd32(rec + 20);
    l.activation_op = rd32(rec + 24);
    l.flags = rd32(rec + 28);
    return true;
}

void encode_moe_expert(const MoEExpertRecV3& e, uint8_t* rec) noexcept {
    std::memset(rec, 0, kMoeExpertSize);
    wr32(rec + 0, e.expert_id);
    wr32(rec + 4, e.layer_id);
    wr32(rec + 8, e.local_index);
    wr32(rec + 12, e.w1_tensor);
    wr32(rec + 16, e.w2_tensor);
    wr32(rec + 20, e.w3_tensor);
    wr32(rec + 24, e.bias_tensor);
    wr32(rec + 28, e.flags);
}

bool decode_moe_expert(const uint8_t* rec, MoEExpertRecV3& e) noexcept {
    if (!rec) return false;
    for (int i = 32; i < 96; ++i)
        if (rec[i] != 0) return false;
    e = MoEExpertRecV3();
    e.expert_id = rd32(rec + 0);
    e.layer_id = rd32(rec + 4);
    e.local_index = rd32(rec + 8);
    e.w1_tensor = rd32(rec + 12);
    e.w2_tensor = rd32(rec + 16);
    e.w3_tensor = rd32(rec + 20);
    e.bias_tensor = rd32(rec + 24);
    e.flags = rd32(rec + 28);
    return true;
}

void encode_moe_map(const MoETensorMapRecV3& m, uint8_t* rec) noexcept {
    std::memset(rec, 0, kMoeMapSize);
    wr32(rec + 0, m.expert_id);
    wr32(rec + 4, m.slot);
    wr32(rec + 8, m.tensor_id);
    wr32(rec + 12, m.tensor_section);
    wr64(rec + 16, m.data_offset);
    wr32(rec + 24, m.flags);
    // 28..31 reserved0 zero.
}

bool decode_moe_map(const uint8_t* rec, MoETensorMapRecV3& m) noexcept {
    if (!rec) return false;
    if (rd32(rec + 28) != 0) return false;
    m = MoETensorMapRecV3();
    m.expert_id = rd32(rec + 0);
    m.slot = rd32(rec + 4);
    m.tensor_id = rd32(rec + 8);
    m.tensor_section = rd32(rec + 12);
    m.data_offset = rd64(rec + 16);
    m.flags = rd32(rec + 24);
    return true;
}

V3Status validate_moe_config(const MoEConfigRecV3& c) {
    if (c.version != kMoeVersion)
        return V3Status::error("unsupported_feature", "unsupported MoE config version");
    if ((c.flags & ~moe_flag::kConfigKnownMask) != 0)
        return V3Status::error("bad_moe", "MoE config flags contain reserved bits");
    if ((c.flags & moe_flag::kTopkEnabled) == 0)
        return V3Status::error("bad_moe", "MoE topk_enabled flag must be 1");
    if (c.layer_count == 0 || c.layer_count > kMoeMaxLayers)
        return V3Status::error("bad_moe", "MoE layer_count must be 1..4096");
    if (c.expert_count_total == 0 || c.expert_count_total > kMoeMaxExpertsTotal)
        return V3Status::error("bad_moe", "MoE expert_count_total out of range");
    if (c.top_k == 0 || c.top_k > kMoeMaxTopK)
        return V3Status::error("bad_moe", "MoE top_k must be 1..64");
    if (c.top_k > c.expert_count_total)
        return V3Status::error("bad_moe", "MoE top_k exceeds total experts");
    if (!std::isfinite(c.capacity_factor) || !(c.capacity_factor > 0.0f))
        return V3Status::error("bad_moe", "MoE capacity_factor must be finite and > 0");
    if (!std::isfinite(c.aux_loss_coeff) || c.aux_loss_coeff < 0.0f)
        return V3Status::error("bad_moe", "MoE aux_loss_coeff must be finite and >= 0");
    if (!std::isfinite(c.jitter_eps) || c.jitter_eps < 0.0f)
        return V3Status::error("bad_moe", "MoE jitter_eps must be finite and >= 0");
    uint32_t bits = 0;
    bool is_float = false, is_signed = false;
    const char* dname = nullptr;
    if (!dtype_info(static_cast<uint16_t>(c.router_dtype), bits, is_float, is_signed,
                    dname))
        return V3Status::error("bad_moe", "invalid router_dtype");
    if (c.hidden_size == 0 || c.expert_hidden_size == 0)
        return V3Status::error("bad_moe", "MoE hidden sizes must be > 0");
    const bool shared = (c.flags & moe_flag::kSharedExpert) != 0;
    if (shared && c.shared_expert_count == 0)
        return V3Status::error("bad_moe", "shared_expert flag requires shared_expert_count > 0");
    if (!shared && c.shared_expert_count != 0)
        return V3Status::error("bad_moe", "shared_expert_count must be 0 when not shared");
    if (c.norm_topk_prob > 1)
        return V3Status::error("bad_moe", "norm_topk_prob must be 0 or 1");
    return V3Status::ok();
}

V3Status validate_moe_tables(const MoEConfigRecV3& c,
                             const std::vector<MoELayerRecV3>& layers,
                             const std::vector<MoEExpertRecV3>& experts,
                             const std::vector<MoETensorMapRecV3>& maps) {
    V3Status st = validate_moe_config(c);
    if (!st) return st;
    if (layers.size() != c.layer_count)
        return V3Status::error("bad_moe", "layer table count mismatch");
    if (experts.size() != c.expert_count_total)
        return V3Status::error("bad_moe", "expert table count mismatch");
    if (maps.size() > 8ull * experts.size() || maps.size() > (1ull << 23))
        return V3Status::error("limit_exceeded", "MoE tensor map records exceed limit");

    uint64_t expected_off = 0;
    uint32_t prev_layer_id = 0;
    for (size_t i = 0; i < layers.size(); ++i) {
        const MoELayerRecV3& l = layers[i];
        if (l.layer_id >= 65536u)
            return V3Status::error("bad_moe", "layer_id must be < 2^16");
        if (i > 0 && l.layer_id <= prev_layer_id)
            return V3Status::error("bad_moe", "layer records not strictly ascending");
        prev_layer_id = l.layer_id;
        if ((l.flags & ~moe_flag::kLayerKnownMask) != 0)
            return V3Status::error("bad_moe", "layer flags contain reserved bits");
        if (l.expert_count == 0)
            return V3Status::error("bad_moe", "layer expert_count must be > 0");
        if (l.expert_off != expected_off)
            return V3Status::error("bad_moe", "layer expert slices not contiguous in order");
        if (expected_off + l.expert_count > experts.size())
            return V3Status::error("bad_moe", "layer expert slice exceeds expert table");
        if (l.top_k != 0) {
            if (l.top_k > kMoeMaxTopK || l.top_k > l.expert_count)
                return V3Status::error("bad_moe", "layer top_k out of range");
        }
        if (c.top_k > l.expert_count)
            return V3Status::error("bad_moe", "config top_k exceeds layer expert_count");
        expected_off += l.expert_count;
    }
    if (expected_off != experts.size())
        return V3Status::error("bad_moe", "layer expert slices do not cover expert table");

    std::unordered_map<uint32_t, const MoEExpertRecV3*> expert_by_id;
    expert_by_id.reserve(experts.size() < 1024 ? experts.size() : 1024);
    uint32_t prev_expert_id = 0;
    bool have_prev_expert = false;
    for (size_t i = 0; i < experts.size(); ++i) {
        const MoEExpertRecV3& e = experts[i];
        if ((e.flags & ~moe_flag::kExpertKnownMask) != 0)
            return V3Status::error("bad_moe", "expert flags contain reserved bits");
        if ((e.flags & moe_flag::kExpertActive) == 0) {
            // Inactive experts are still structurally valid; allow sentinel
            // fields but require valid layer/local references below.
        }
        if (have_prev_expert && e.expert_id <= prev_expert_id)
            return V3Status::error("bad_moe", "expert IDs must be unique ascending");
        prev_expert_id = e.expert_id;
        have_prev_expert = true;
        if (e.expert_id >= kMoeMaxExpertsTotal)
            return V3Status::error("bad_moe", "expert_id exceeds 2^20-1");
        if (!expert_by_id.emplace(e.expert_id, &e).second)
            return V3Status::error("bad_moe", "duplicate expert_id");
        // Locate owning layer by contiguous slice in layer order.
        const MoELayerRecV3* owner = nullptr;
        for (const auto& l : layers) {
            if (i >= l.expert_off && i < static_cast<size_t>(l.expert_off) + l.expert_count) {
                owner = &l;
                break;
            }
        }
        if (!owner)
            return V3Status::error("bad_moe", "expert not covered by any layer slice");
        if (e.layer_id != owner->layer_id)
            return V3Status::error("bad_moe", "expert layer_id does not match owning layer");
        if (e.local_index >= owner->expert_count)
            return V3Status::error("bad_moe", "expert local_index out of layer range");
        if (e.local_index != i - owner->expert_off)
            return V3Status::error("bad_moe", "experts not sorted by layer/local_index");
        if (e.expert_id != static_cast<uint32_t>(i)) {
            // Spec assigns dense IDs in layer order unless explicit IDs are
            // used; explicit non-dense IDs are accepted as long as they are
            // ascending and unique, which was checked above.
        }
    }

    for (size_t i = 0; i < maps.size(); ++i) {
        const MoETensorMapRecV3& m = maps[i];
        if ((m.flags & ~moe_flag::kMapKnownMask) != 0)
            return V3Status::error("bad_moe", "tensor map flags contain reserved bits");
        if (m.slot > moe_slot::kMaxValid)
            return V3Status::error("bad_moe", "tensor map slot out of range");
        if (m.tensor_id == kNoTensorId)
            return V3Status::error("bad_moe", "tensor map tensor_id is sentinel");
        if (m.tensor_section == 0)
            return V3Status::error("bad_moe", "tensor map tensor_section is zero");
        if ((m.flags & moe_flag::kMapOverrideOffset) != 0) {
            if ((m.data_offset % 64) != 0)
                return V3Status::error("bad_moe", "override data_offset must be 64-byte aligned");
        } else if (m.data_offset != 0) {
            return V3Status::error("bad_moe", "data_offset must be 0 without override flag");
        }
        if (i > 0) {
            const MoETensorMapRecV3& p = maps[i - 1];
            if (m.expert_id < p.expert_id ||
                (m.expert_id == p.expert_id && m.slot <= p.slot))
                return V3Status::error("bad_moe", "tensor map not sorted or duplicate slot");
        }
        auto it = expert_by_id.find(m.expert_id);
        if (it == expert_by_id.end())
            return V3Status::error("bad_moe", "tensor map references unknown expert");
        const MoEExpertRecV3* e = it->second;
        if ((m.flags & moe_flag::kMapOverrideOffset) == 0) {
            uint32_t expected = kNoTensorId;
            const MoELayerRecV3* owner = nullptr;
            for (const auto& l : layers) {
                if (l.layer_id == e->layer_id) {
                    owner = &l;
                    break;
                }
            }
            switch (m.slot) {
                case moe_slot::kW1: expected = e->w1_tensor; break;
                case moe_slot::kW2: expected = e->w2_tensor; break;
                case moe_slot::kW3: expected = e->w3_tensor; break;
                case moe_slot::kBias: expected = e->bias_tensor; break;
                case moe_slot::kRouter:
                    if (owner) expected = owner->router_tensor;
                    break;
                case moe_slot::kShared:
                    if (owner) expected = owner->shared_tensor;
                    break;
                default: break;
            }
            if (expected != kNoTensorId && m.tensor_id != expected)
                return V3Status::error("bad_moe", "tensor map disagrees with expert/layer table");
        }
    }
    return V3Status::ok();
}

V3Status encode_moe_sections(const MoEConfigRecV3& c,
                             const std::vector<MoELayerRecV3>& layers,
                             const std::vector<MoEExpertRecV3>& experts,
                             const std::vector<MoETensorMapRecV3>& maps,
                             std::vector<uint8_t>& config_payload,
                             std::vector<uint8_t>& layer_payload,
                             std::vector<uint8_t>& expert_payload,
                             std::vector<uint8_t>& map_payload) {
    V3Status st = validate_moe_tables(c, layers, experts, maps);
    if (!st) return st;
    config_payload.assign(kMoeConfigSize, 0);
    encode_moe_config(c, config_payload.data());
    layer_payload.assign(layers.size() * kMoeLayerSize, 0);
    for (size_t i = 0; i < layers.size(); ++i)
        encode_moe_layer(layers[i], layer_payload.data() + i * kMoeLayerSize);
    expert_payload.assign(experts.size() * kMoeExpertSize, 0);
    for (size_t i = 0; i < experts.size(); ++i)
        encode_moe_expert(experts[i], expert_payload.data() + i * kMoeExpertSize);
    map_payload.assign(maps.size() * kMoeMapSize, 0);
    for (size_t i = 0; i < maps.size(); ++i)
        encode_moe_map(maps[i], map_payload.data() + i * kMoeMapSize);
    return V3Status::ok();
}

V3Status decode_moe_tables(const uint8_t* config, size_t config_size,
                           const uint8_t* layers, size_t layer_bytes,
                           uint64_t layer_count,
                           const uint8_t* experts, size_t expert_bytes,
                           uint64_t expert_count,
                           const uint8_t* maps, size_t map_bytes,
                           uint64_t map_count,
                           MoEConfigRecV3& out_config,
                           std::vector<MoELayerRecV3>& out_layers,
                           std::vector<MoEExpertRecV3>& out_experts,
                           std::vector<MoETensorMapRecV3>& out_maps) {
    out_layers.clear();
    out_experts.clear();
    out_maps.clear();
    if (!config || config_size != kMoeConfigSize)
        return V3Status::error("bad_moe", "MoE config payload must be 64 bytes");
    MoEConfigRecV3 c;
    if (!decode_moe_config(config, c))
        return V3Status::error("bad_moe", "invalid MoE config magic/reserved");
    uint64_t expected = 0;
    if (!checked_mul(layer_count, kMoeLayerSize, expected) || expected != layer_bytes)
        return V3Status::error("bad_moe", "MoE layer table byte size mismatch");
    if (!checked_mul(expert_count, kMoeExpertSize, expected) || expected != expert_bytes)
        return V3Status::error("bad_moe", "MoE expert table byte size mismatch");
    if (!checked_mul(map_count, kMoeMapSize, expected) || expected != map_bytes)
        return V3Status::error("bad_moe", "MoE tensor map byte size mismatch");
    if (layer_count > kMoeMaxLayers)
        return V3Status::error("limit_exceeded", "MoE layer count exceeds 4096");
    if (expert_count > kMoeMaxExpertsTotal)
        return V3Status::error("limit_exceeded", "MoE expert count exceeds 2^20");
    if (map_count > (1ull << 23))
        return V3Status::error("limit_exceeded", "MoE tensor map count exceeds limit");
    if (layer_count > 0 && !layers)
        return V3Status::error("bad_moe", "null MoE layer table");
    if (expert_count > 0 && !experts)
        return V3Status::error("bad_moe", "null MoE expert table");
    if (map_count > 0 && !maps)
        return V3Status::error("bad_moe", "null MoE tensor map table");
    if (c.layer_count != layer_count || c.expert_count_total != expert_count)
        return V3Status::error("bad_moe", "MoE config counts do not match section counts");

    out_layers.reserve(static_cast<size_t>(layer_count));
    for (uint64_t i = 0; i < layer_count; ++i) {
        MoELayerRecV3 l;
        if (!decode_moe_layer(layers + i * kMoeLayerSize, l))
            return V3Status::error("bad_moe", "MoE layer reserved bytes nonzero");
        out_layers.push_back(l);
    }
    out_experts.reserve(static_cast<size_t>(expert_count));
    for (uint64_t i = 0; i < expert_count; ++i) {
        MoEExpertRecV3 e;
        if (!decode_moe_expert(experts + i * kMoeExpertSize, e))
            return V3Status::error("bad_moe", "MoE expert reserved bytes nonzero");
        out_experts.push_back(e);
    }
    out_maps.reserve(static_cast<size_t>(map_count));
    for (uint64_t i = 0; i < map_count; ++i) {
        MoETensorMapRecV3 m;
        if (!decode_moe_map(maps + i * kMoeMapSize, m))
            return V3Status::error("bad_moe", "MoE tensor map reserved bytes nonzero");
        out_maps.push_back(m);
    }
    V3Status st = validate_moe_tables(c, out_layers, out_experts, out_maps);
    if (!st) return st;
    out_config = c;
    return V3Status::ok();
}

V3Status validate_moe_tensor_links(const MoEConfigRecV3& c,
                                   const std::vector<MoELayerRecV3>& layers,
                                   const std::vector<MoEExpertRecV3>& experts,
                                   const std::vector<MoETensorMapRecV3>& maps,
                                   const std::vector<TensorDescV3>& tensors,
                                   bool allow_external_weights) {
    V3Status st = validate_moe_tables(c, layers, experts, maps);
    if (!st) return st;
    std::unordered_map<uint32_t, const TensorDescV3*> by_id;
    by_id.reserve(tensors.size() < 1024 ? tensors.size() : 1024);
    for (const auto& t : tensors) {
        if (!by_id.emplace(t.tensor_id, &t).second)
            return V3Status::error("bad_tensor", "duplicate tensor_id");
    }
    auto find_tensor = [&](uint32_t id) -> const TensorDescV3* {
        auto it = by_id.find(id);
        return it == by_id.end() ? nullptr : it->second;
    };
    auto is_moe_tensor = [&](const TensorDescV3& t) {
        return (t.storage_flags & storage_flag::kMoeWeight) != 0;
    };
    auto rank_ok = [](const TensorDescV3& t) {
        return t.rank == 2 || t.rank == 3;
    };

    // Any tensor carrying moe_weight must point at an actual expert/layer.
    std::unordered_map<uint32_t, const MoEExpertRecV3*> experts_by_id;
    experts_by_id.reserve(experts.size() < 1024 ? experts.size() : 1024);
    for (const auto& e : experts) experts_by_id.emplace(e.expert_id, &e);
    for (const auto& t : tensors) {
        if (!is_moe_tensor(t)) continue;
        if (t.expert_id == kNoTensorId || t.moe_layer_id == kNoTensorId)
            return V3Status::error("bad_moe", "moe_weight tensor lacks expert/layer IDs");
        auto it = experts_by_id.find(t.expert_id);
        if (it == experts_by_id.end())
            return V3Status::error("bad_moe", "moe_weight tensor references unknown expert");
        if (it->second->layer_id != t.moe_layer_id)
            return V3Status::error("bad_moe", "moe_weight tensor layer_id mismatch");
        if (!rank_ok(t))
            return V3Status::error("bad_moe", "moe_weight tensor must have rank 2 or 3");
    }

    for (const auto& l : layers) {
        if (l.router_tensor != kNoTensorId) {
            const TensorDescV3* t = find_tensor(l.router_tensor);
            if (!t) return V3Status::error("bad_moe", "layer router tensor does not exist");
            if (!rank_ok(*t))
                return V3Status::error("bad_moe", "router tensor must have rank 2 or 3");
        }
        if (l.shared_tensor != kNoTensorId) {
            const TensorDescV3* t = find_tensor(l.shared_tensor);
            if (!t) return V3Status::error("bad_moe", "layer shared tensor does not exist");
            if (!rank_ok(*t))
                return V3Status::error("bad_moe", "shared tensor must have rank 2 or 3");
        }
    }

    for (const auto& e : experts) {
        const uint32_t fields[4] = {e.w1_tensor, e.w2_tensor, e.w3_tensor, e.bias_tensor};
        const bool active = (e.flags & moe_flag::kExpertActive) != 0;
        if (active && !allow_external_weights &&
            (e.w1_tensor == kNoTensorId || e.w2_tensor == kNoTensorId))
            return V3Status::error("bad_moe",
                                   "active expert requires valid w1 and w2 tensor IDs");
        for (int k = 0; k < 4; ++k) {
            const uint32_t id = fields[k];
            if (id == kNoTensorId) continue;
            const TensorDescV3* t = find_tensor(id);
            if (!t)
                return V3Status::error("bad_moe", "expert references unknown tensor");
            if (!is_moe_tensor(*t))
                return V3Status::error("bad_moe", "expert tensor lacks moe_weight flag");
            if (t->expert_id != e.expert_id || t->moe_layer_id != e.layer_id)
                return V3Status::error("bad_moe", "expert tensor expert/layer IDs mismatch");
            if (k < 3) {
                if (!rank_ok(*t))
                    return V3Status::error("bad_moe", "expert weight tensor rank must be 2 or 3");
            } else if (t->rank < 1 || t->rank > 3) {
                return V3Status::error("bad_moe", "expert bias tensor rank must be 1..3");
            }
        }
    }

    for (const auto& m : maps) {
        const TensorDescV3* t = find_tensor(m.tensor_id);
        if (!t) return V3Status::error("bad_moe", "tensor map references unknown tensor");
        auto eit = experts_by_id.find(m.expert_id);
        if (eit == experts_by_id.end())
            return V3Status::error("bad_moe", "tensor map references unknown expert");
        const MoEExpertRecV3* e = eit->second;
        if (m.slot <= moe_slot::kBias) {
            if (!is_moe_tensor(*t))
                return V3Status::error("bad_moe", "mapped expert tensor lacks moe_weight flag");
            if (t->expert_id != m.expert_id || t->moe_layer_id != e->layer_id)
                return V3Status::error("bad_moe", "mapped tensor expert/layer IDs mismatch");
            if (!rank_ok(*t))
                return V3Status::error("bad_moe", "mapped expert tensor rank must be 2 or 3");
        } else if (m.slot == moe_slot::kRouter || m.slot == moe_slot::kShared) {
            if (!rank_ok(*t))
                return V3Status::error("bad_moe", "mapped router/shared tensor rank must be 2 or 3");
        } else if (m.slot == moe_slot::kScales) {
            if (t->scales_size == 0)
                return V3Status::error("bad_moe", "mapped scales tensor has no scale region");
        } else if (m.slot == moe_slot::kZeroPoints) {
            if (t->zero_points_size == 0)
                return V3Status::error("bad_moe", "mapped zero-points tensor has no region");
        }
    }
    return V3Status::ok();
}

}  // namespace v3
}  // namespace tensors
}  // namespace qbin
