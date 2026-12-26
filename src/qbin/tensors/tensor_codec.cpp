#include "tensor_codec.hpp"

#include <algorithm>
#include <cstring>
#include <limits>
#include <stdexcept>
#include <utility>

namespace qbin::tensors {
namespace {

constexpr uint8_t kMagic[8] = {'Q', 'W', 'T', 'N', 'S', '2', '\0', '\0'};

bool set_error(std::string* error, const std::string& message) {
    if (error) *error = message;
    return false;
}

void put_u16_le(uint8_t* p, uint16_t v) noexcept {
    p[0] = static_cast<uint8_t>(v & 0xFFu);
    p[1] = static_cast<uint8_t>((v >> 8) & 0xFFu);
}

void put_u32_le(uint8_t* p, uint32_t v) noexcept {
    p[0] = static_cast<uint8_t>(v & 0xFFu);
    p[1] = static_cast<uint8_t>((v >> 8) & 0xFFu);
    p[2] = static_cast<uint8_t>((v >> 16) & 0xFFu);
    p[3] = static_cast<uint8_t>((v >> 24) & 0xFFu);
}

void put_u64_le(uint8_t* p, uint64_t v) noexcept {
    for (int i = 0; i < 8; ++i) {
        p[i] = static_cast<uint8_t>((v >> (8 * i)) & 0xFFu);
    }
}

uint16_t load_u16_le(const uint8_t* p) noexcept {
    return static_cast<uint16_t>(static_cast<uint16_t>(p[0]) |
                                 (static_cast<uint16_t>(p[1]) << 8));
}

uint32_t load_u32_le(const uint8_t* p) noexcept {
    return static_cast<uint32_t>(p[0]) |
           (static_cast<uint32_t>(p[1]) << 8) |
           (static_cast<uint32_t>(p[2]) << 16) |
           (static_cast<uint32_t>(p[3]) << 24);
}

uint64_t load_u64_le(const uint8_t* p) noexcept {
    uint64_t v = 0;
    for (int i = 0; i < 8; ++i) {
        v |= static_cast<uint64_t>(p[i]) << (8 * i);
    }
    return v;
}

struct Prepared {
    TensorBlock desc;
    TensorPayloadLayout layout;
    const uint8_t* data = nullptr;
    const uint8_t* scales = nullptr;
    const uint8_t* zero_points = nullptr;
    uint64_t name_meta_offset = 0;
    uint32_t data_crc = 0;
};

}  // namespace

void append_uvarint(std::vector<uint8_t>& out, uint64_t value) {
    do {
        uint8_t b = static_cast<uint8_t>(value & 0x7Fu);
        value >>= 7;
        if (value != 0) b |= 0x80u;
        out.push_back(b);
    } while (value != 0);
}

bool read_uvarint(const uint8_t*& cursor, const uint8_t* end, uint64_t& value) noexcept {
    if (!cursor || !end || cursor > end) return false;
    uint64_t result = 0;
    for (int i = 0; i < 10; ++i) {
        if (cursor >= end) return false;
        const uint8_t b = *cursor++;
        if (i == 9) {
            if ((b & 0x80u) != 0) return false;
            if (b == 0 || b > 1) return false;
            result |= static_cast<uint64_t>(b) << 63;
            value = result;
            return true;
        }
        result |= static_cast<uint64_t>(b & 0x7Fu) << (7 * i);
        if ((b & 0x80u) == 0) {
            if (i > 0 && b == 0) return false;  // overlong
            value = result;
            return true;
        }
    }
    return false;
}

const TensorBlock* DecodedTensorSection::find_block(uint32_t id) const noexcept {
    for (const TensorBlock& b : blocks) {
        if (b.id == id) return &b;
    }
    return nullptr;
}

const TensorView* DecodedTensorSection::find_view(uint32_t id) const noexcept {
    for (const TensorView& v : views) {
        if (v.id() == id) return &v;
    }
    return nullptr;
}

std::vector<uint8_t> encode_tensor_section(const std::vector<TensorInput>& inputs_in,
                                           uint32_t alignment) {
    if (!is_power_of_two_u64(alignment) || alignment < kTensorMinAlignment) {
        throw std::invalid_argument("encode_tensor_section: alignment must be a power of two >= 32");
    }
    if (inputs_in.size() > static_cast<size_t>(std::numeric_limits<uint32_t>::max())) {
        throw std::invalid_argument("encode_tensor_section: too many tensors");
    }

    std::vector<TensorInput> sorted = inputs_in;
    std::sort(sorted.begin(), sorted.end(),
              [](const TensorInput& a, const TensorInput& b) { return a.desc.id < b.desc.id; });

    std::vector<Prepared> items;
    items.reserve(sorted.size());
    for (size_t i = 0; i < sorted.size(); ++i) {
        const TensorInput& in = sorted[i];
        if (i > 0 && in.desc.id == sorted[i - 1].desc.id) {
            throw std::invalid_argument("encode_tensor_section: duplicate tensor id");
        }
        Prepared item;
        item.desc = in.desc;
        std::string error;
        if (!compute_tensor_payload_layout(item.desc, item.layout, &error)) {
            throw std::invalid_argument("encode_tensor_section: tensor '" + item.desc.name +
                                        "': " + error);
        }
        auto check_size = [&](uint64_t given, uint64_t expected, const char* field) {
            if (given != 0 && given != expected) {
                throw std::invalid_argument(std::string("encode_tensor_section: ") + field +
                                            " mismatch for tensor '" + item.desc.name + "'");
            }
        };
        check_size(item.desc.data_size, item.layout.data_size, "data_size");
        check_size(item.desc.scales_size, item.layout.scales_size, "scales_size");
        check_size(item.desc.zero_points_size, item.layout.zero_points_size,
                   "zero_points_size");
        if (item.layout.data_size > static_cast<uint64_t>(std::numeric_limits<size_t>::max()) ||
            item.layout.scales_size > static_cast<uint64_t>(std::numeric_limits<size_t>::max()) ||
            item.layout.zero_points_size > static_cast<uint64_t>(std::numeric_limits<size_t>::max())) {
            throw std::overflow_error("encode_tensor_section: payload too large");
        }
        if (item.layout.data_size != 0 && !in.data) {
            throw std::invalid_argument("encode_tensor_section: null data pointer");
        }
        if (item.layout.scales_size != 0 && !in.scales) {
            throw std::invalid_argument("encode_tensor_section: null scales pointer");
        }
        if (item.layout.zero_points_size != 0 && !in.zero_points) {
            throw std::invalid_argument("encode_tensor_section: null zero_points pointer");
        }
        item.desc.data_size = item.layout.data_size;
        item.desc.scales_size = item.layout.scales_size;
        item.desc.zero_points_size = item.layout.zero_points_size;
        item.data = in.data;
        item.scales = in.scales;
        item.zero_points = in.zero_points;
        item.data_crc = crc32c(in.data, static_cast<size_t>(item.layout.data_size));
        items.push_back(std::move(item));
    }

    // Metadata: canonical uvarint length-prefixed names in ascending id order.
    std::vector<uint8_t> meta;
    for (Prepared& item : items) {
        append_uvarint(meta, static_cast<uint64_t>(item.desc.name.size()));
        item.name_meta_offset = static_cast<uint64_t>(meta.size());
        meta.insert(meta.end(), item.desc.name.begin(), item.desc.name.end());
    }

    const uint64_t meta_offset = align_up_u64(kTensorSectionHeaderSize, 8);
    const uint64_t meta_size = static_cast<uint64_t>(meta.size());
    const uint64_t table_offset =
        align_up_checked(checked_add_u64(meta_offset, meta_size, "encode: table offset"),
                         8, "encode: table offset");
    const uint64_t table_size =
        checked_mul_u64(static_cast<uint64_t>(items.size()),
                        kTensorSectionDescriptorSize, "encode: table size");
    uint64_t cursor = checked_add_u64(table_offset, table_size, "encode: payload start");

    for (Prepared& item : items) {
        const uint64_t effective_alignment =
            std::max<uint64_t>(alignment, item.desc.alignment);
        if (effective_alignment > static_cast<uint64_t>(std::numeric_limits<uint32_t>::max())) {
            throw std::overflow_error("encode_tensor_section: alignment too large");
        }
        item.desc.alignment = static_cast<uint32_t>(effective_alignment);

        if (item.layout.data_size != 0) {
            item.desc.data_offset =
                align_up_checked(cursor, effective_alignment, "encode: data offset");
            cursor = checked_add_u64(item.desc.data_offset, item.layout.data_size,
                                     "encode: data end");
        } else {
            item.desc.data_offset = 0;
        }
        if (item.layout.scales_size != 0) {
            item.desc.scales_offset =
                align_up_checked(cursor, effective_alignment, "encode: scales offset");
            cursor = checked_add_u64(item.desc.scales_offset, item.layout.scales_size,
                                     "encode: scales end");
        } else {
            item.desc.scales_offset = 0;
        }
        if (item.layout.zero_points_size != 0) {
            item.desc.zero_points_offset =
                align_up_checked(cursor, effective_alignment, "encode: zero_points offset");
            cursor = checked_add_u64(item.desc.zero_points_offset, item.layout.zero_points_size,
                                     "encode: zero_points end");
        } else {
            item.desc.zero_points_offset = 0;
        }
    }
    if (cursor > static_cast<uint64_t>(std::numeric_limits<size_t>::max())) {
        throw std::overflow_error("encode_tensor_section: section too large");
    }

    std::vector<uint8_t> buffer(static_cast<size_t>(cursor), 0);
    if (meta_size != 0) {
        std::memcpy(buffer.data() + static_cast<size_t>(meta_offset), meta.data(),
                    static_cast<size_t>(meta_size));
    }

    for (size_t i = 0; i < items.size(); ++i) {
        const Prepared& item = items[i];
        uint8_t* p = buffer.data() + static_cast<size_t>(table_offset) +
                     i * kTensorSectionDescriptorSize;
        put_u32_le(p + 0, item.desc.id);
        p[4] = static_cast<uint8_t>(item.desc.dtype);
        p[5] = static_cast<uint8_t>(item.desc.scheme);
        p[6] = static_cast<uint8_t>(item.desc.quant_axis);
        p[7] = item.desc.shape.rank();
        put_u32_le(p + 8, item.desc.flags);
        put_u32_le(p + 12, item.desc.alignment);
        put_u64_le(p + 16, item.desc.data_offset);
        put_u64_le(p + 24, item.desc.data_size);
        put_u64_le(p + 32, item.desc.scales_offset);
        put_u64_le(p + 40, item.desc.scales_size);
        put_u64_le(p + 48, item.desc.zero_points_offset);
        put_u64_le(p + 56, item.desc.zero_points_size);
        put_u64_le(p + 64, meta_offset + item.name_meta_offset);
        put_u32_le(p + 72, static_cast<uint32_t>(item.desc.name.size()));
        put_u32_le(p + 76, item.data_crc);
        const auto dims = item.desc.shape.dims();
        for (size_t d = 0; d < kMaxRank; ++d) {
            put_u64_le(p + 80 + d * 8, dims[d]);
        }

        if (item.layout.data_size != 0) {
            std::memcpy(buffer.data() + static_cast<size_t>(item.desc.data_offset),
                        item.data, static_cast<size_t>(item.layout.data_size));
        }
        if (item.layout.scales_size != 0) {
            std::memcpy(buffer.data() + static_cast<size_t>(item.desc.scales_offset),
                        item.scales, static_cast<size_t>(item.layout.scales_size));
        }
        if (item.layout.zero_points_size != 0) {
            std::memcpy(buffer.data() + static_cast<size_t>(item.desc.zero_points_offset),
                        item.zero_points, static_cast<size_t>(item.layout.zero_points_size));
        }
    }

    uint8_t* hdr = buffer.data();
    std::memcpy(hdr, kMagic, sizeof(kMagic));
    put_u16_le(hdr + 8, static_cast<uint16_t>(kTensorSectionVersionMajor));
    put_u16_le(hdr + 10, static_cast<uint16_t>(kTensorSectionVersionMinor));
    put_u32_le(hdr + 12, kTensorSectionHeaderSize);
    put_u32_le(hdr + 16, kTensorSectionFlagLittleEndian);
    put_u32_le(hdr + 20, alignment);
    put_u64_le(hdr + 24, cursor);
    put_u64_le(hdr + 32, meta_offset);
    put_u64_le(hdr + 40, meta_size);
    put_u64_le(hdr + 48, table_offset);
    put_u64_le(hdr + 56, table_size);
    put_u32_le(hdr + 64, static_cast<uint32_t>(items.size()));
    put_u32_le(hdr + 68, 0);

    const uint32_t meta_crc =
        crc32c(meta_size == 0 ? nullptr : buffer.data() + static_cast<size_t>(meta_offset),
               static_cast<size_t>(meta_size));
    const uint32_t table_crc =
        crc32c(table_size == 0 ? nullptr : buffer.data() + static_cast<size_t>(table_offset),
               static_cast<size_t>(table_size));
    put_u32_le(hdr + 72, meta_crc);
    put_u32_le(hdr + 76, table_crc);
    const uint32_t header_crc = crc32c(hdr, kTensorSectionHeaderSize);
    put_u32_le(hdr + 68, header_crc);
    return buffer;
}

std::vector<uint8_t> encode_tensor_section(const std::vector<Tensor>& tensors,
                                           uint32_t alignment) {
    std::vector<TensorInput> inputs;
    inputs.reserve(tensors.size());
    for (const Tensor& tensor : tensors) {
        TensorInput in;
        in.desc = tensor.descriptor();
        in.data = tensor.data().empty() ? nullptr : tensor.data().data();
        in.scales = tensor.scales().empty() ? nullptr : tensor.scales().data();
        in.zero_points = tensor.zero_points().empty() ? nullptr : tensor.zero_points().data();
        inputs.push_back(std::move(in));
    }
    return encode_tensor_section(inputs, alignment);
}

bool decode_tensor_section(const uint8_t* data,
                           size_t size,
                           DecodedTensorSection& out,
                           std::string* error) {
    out = DecodedTensorSection();
    if (!data || size < kTensorSectionHeaderSize) {
        return set_error(error, "tensor section: truncated header");
    }
    const uint8_t* hdr = data;
    if (std::memcmp(hdr, kMagic, sizeof(kMagic)) != 0) {
        return set_error(error, "tensor section: bad magic");
    }
    const uint32_t version_major = load_u16_le(hdr + 8);
    const uint32_t version_minor = load_u16_le(hdr + 10);
    const uint32_t header_size = load_u32_le(hdr + 12);
    const uint32_t flags = load_u32_le(hdr + 16);
    const uint32_t alignment = load_u32_le(hdr + 20);
    const uint64_t section_size = load_u64_le(hdr + 24);
    const uint64_t meta_offset = load_u64_le(hdr + 32);
    const uint64_t meta_size = load_u64_le(hdr + 40);
    const uint64_t table_offset = load_u64_le(hdr + 48);
    const uint64_t table_size = load_u64_le(hdr + 56);
    const uint32_t tensor_count = load_u32_le(hdr + 64);
    const uint32_t header_crc = load_u32_le(hdr + 68);
    const uint32_t meta_crc = load_u32_le(hdr + 72);
    const uint32_t table_crc = load_u32_le(hdr + 76);

    if (version_major != kTensorSectionVersionMajor || version_minor > kTensorSectionVersionMinor) {
        return set_error(error, "tensor section: unsupported version");
    }
    if (header_size != kTensorSectionHeaderSize) {
        return set_error(error, "tensor section: bad header size");
    }
    if (flags != kTensorSectionFlagLittleEndian) {
        return set_error(error, "tensor section: unknown or missing flags");
    }
    if (!is_power_of_two_u64(alignment) || alignment < kTensorMinAlignment) {
        return set_error(error, "tensor section: invalid alignment");
    }
    if (section_size != static_cast<uint64_t>(size)) {
        return set_error(error, "tensor section: section size mismatch");
    }
    if (meta_offset < kTensorSectionHeaderSize || meta_offset > section_size ||
        meta_size > section_size - meta_offset) {
        return set_error(error, "tensor section: metadata out of bounds");
    }
    if (table_offset < kTensorSectionHeaderSize || table_offset > section_size ||
        table_size > section_size - table_offset) {
        return set_error(error, "tensor section: descriptor table out of bounds");
    }
    if ((meta_offset & 7u) != 0 || (table_offset & 7u) != 0) {
        return set_error(error, "tensor section: metadata/table not 8-byte aligned");
    }
    if (table_offset < meta_offset || meta_size > table_offset - meta_offset) {
        return set_error(error, "tensor section: metadata/table overlap");
    }
    const uint64_t expected_table_size =
        static_cast<uint64_t>(tensor_count) * kTensorSectionDescriptorSize;
    if (table_size != expected_table_size) {
        return set_error(error, "tensor section: table size does not match tensor_count");
    }

    uint8_t header_copy[kTensorSectionHeaderSize];
    std::memcpy(header_copy, hdr, sizeof(header_copy));
    std::memset(header_copy + 68, 0, 4);
    if (crc32c(header_copy, sizeof(header_copy)) != header_crc) {
        return set_error(error, "tensor section: header CRC mismatch");
    }
    if (crc32c(meta_size == 0 ? nullptr : data + static_cast<size_t>(meta_offset),
               static_cast<size_t>(meta_size)) != meta_crc) {
        return set_error(error, "tensor section: metadata CRC mismatch");
    }
    if (crc32c(table_size == 0 ? nullptr : data + static_cast<size_t>(table_offset),
               static_cast<size_t>(table_size)) != table_crc) {
        return set_error(error, "tensor section: table CRC mismatch");
    }

    struct MetaEntry {
        uint64_t name_offset = 0;
        uint32_t name_len = 0;
        std::string name;
    };
    std::vector<MetaEntry> entries;
    entries.reserve(tensor_count);
    const uint8_t* meta_begin = data + static_cast<size_t>(meta_offset);
    const uint8_t* meta_end = meta_begin + static_cast<size_t>(meta_size);
    const uint8_t* cursor = meta_begin;
    for (uint32_t i = 0; i < tensor_count; ++i) {
        uint64_t name_len = 0;
        if (!read_uvarint(cursor, meta_end, name_len)) {
            return set_error(error, "tensor section: invalid name length varint");
        }
        if (name_len > static_cast<uint64_t>(std::numeric_limits<uint32_t>::max())) {
            return set_error(error, "tensor section: tensor name too long");
        }
        if (name_len > static_cast<uint64_t>(meta_end - cursor)) {
            return set_error(error, "tensor section: name extends past metadata");
        }
        MetaEntry entry;
        entry.name_offset = static_cast<uint64_t>(cursor - data);
        entry.name_len = static_cast<uint32_t>(name_len);
        entry.name.assign(reinterpret_cast<const char*>(cursor), static_cast<size_t>(name_len));
        cursor += name_len;
        entries.push_back(std::move(entry));
    }
    if (cursor != meta_end) {
        return set_error(error, "tensor section: trailing metadata bytes");
    }

    const uint64_t table_end = table_offset + table_size;
    struct Interval {
        uint64_t begin;
        uint64_t end;
    };
    std::vector<Interval> intervals;
    std::vector<TensorBlock> blocks;
    blocks.reserve(tensor_count);

    bool have_prev_id = false;
    uint64_t prev_id = 0;
    for (uint32_t i = 0; i < tensor_count; ++i) {
        const uint8_t* p = data + static_cast<size_t>(table_offset) +
                           static_cast<size_t>(i) * kTensorSectionDescriptorSize;
        TensorBlock block;
        block.id = load_u32_le(p + 0);
        if (have_prev_id && block.id <= prev_id) {
            return set_error(error, "tensor section: tensor ids not strictly ascending");
        }
        have_prev_id = true;
        prev_id = block.id;
        block.dtype = static_cast<DType>(p[4]);
        block.scheme = static_cast<QuantScheme>(p[5]);
        block.quant_axis = p[6];
        const uint8_t rank = p[7];
        if (rank > kMaxRank) {
            return set_error(error, "tensor section: tensor rank exceeds 8");
        }
        block.flags = load_u32_le(p + 8);
        block.alignment = load_u32_le(p + 12);
        block.data_offset = load_u64_le(p + 16);
        block.data_size = load_u64_le(p + 24);
        block.scales_offset = load_u64_le(p + 32);
        block.scales_size = load_u64_le(p + 40);
        block.zero_points_offset = load_u64_le(p + 48);
        block.zero_points_size = load_u64_le(p + 56);
        const uint64_t name_offset = load_u64_le(p + 64);
        const uint32_t name_len = load_u32_le(p + 72);
        const uint32_t data_crc = load_u32_le(p + 76);
        uint64_t dims[kMaxRank];
        for (size_t d = 0; d < kMaxRank; ++d) {
            dims[d] = load_u64_le(p + 80 + d * 8);
        }
        for (size_t d = rank; d < kMaxRank; ++d) {
            if (dims[d] != 0) {
                return set_error(error, "tensor section: nonzero padding dims");
            }
        }
        block.shape = Shape(dims, rank);
        if (name_offset != entries[i].name_offset || name_len != entries[i].name_len) {
            return set_error(error, "tensor section: descriptor/name metadata mismatch");
        }
        block.name = entries[i].name;

        std::string verr;
        TensorPayloadLayout layout;
        if (!compute_tensor_payload_layout(block, layout, &verr)) {
            return set_error(error, "tensor section: descriptor " + std::to_string(i) +
                                        ": " + verr);
        }
        if (block.data_size != layout.data_size ||
            block.scales_size != layout.scales_size ||
            block.zero_points_size != layout.zero_points_size) {
            return set_error(error, "tensor section: descriptor payload sizes mismatch");
        }
        if (!validate_tensor_block(block, &verr)) {
            return set_error(error, "tensor section: descriptor " + std::to_string(i) +
                                        ": " + verr);
        }
        if (block.alignment < alignment) {
            return set_error(error, "tensor section: descriptor alignment below section alignment");
        }

        auto check_region = [&](uint64_t offset, uint64_t region_size, const char* name) -> bool {
            if (region_size == 0) return true;
            if (offset < table_end) {
                return set_error(error, std::string("tensor section: ") + name +
                                            " overlaps header/table");
            }
            if (offset > section_size || region_size > section_size - offset) {
                return set_error(error, std::string("tensor section: ") + name + " out of bounds");
            }
            intervals.push_back(Interval{offset, offset + region_size});
            return true;
        };
        if (!check_region(block.data_offset, block.data_size, "data")) return false;
        if (!check_region(block.scales_offset, block.scales_size, "scales")) return false;
        if (!check_region(block.zero_points_offset, block.zero_points_size, "zero_points")) {
            return false;
        }
        const uint32_t computed_crc =
            crc32c(block.data_size == 0 ? nullptr
                                        : data + static_cast<size_t>(block.data_offset),
                   static_cast<size_t>(block.data_size));
        if (computed_crc != data_crc) {
            return set_error(error, "tensor section: data CRC mismatch");
        }
        blocks.push_back(std::move(block));
    }

    std::sort(intervals.begin(), intervals.end(),
              [](const Interval& a, const Interval& b) {
                  if (a.begin != b.begin) return a.begin < b.begin;
                  return a.end < b.end;
              });
    for (size_t i = 1; i < intervals.size(); ++i) {
        if (intervals[i].begin < intervals[i - 1].end) {
            return set_error(error, "tensor section: overlapping payload regions");
        }
    }

    std::vector<TensorView> views;
    views.reserve(blocks.size());
    for (const TensorBlock& block : blocks) {
        TensorView view;
        std::string verr;
        if (!TensorView::create(block, data, size, view, &verr)) {
            return set_error(error, "tensor section: " + verr);
        }
        views.push_back(std::move(view));
    }

    out.version_major = version_major;
    out.version_minor = version_minor;
    out.flags = flags;
    out.alignment = alignment;
    out.blocks = std::move(blocks);
    out.views = std::move(views);
    return true;
}

bool decode_tensor_section(const std::vector<uint8_t>& buffer,
                           DecodedTensorSection& out,
                           std::string* error) {
    return decode_tensor_section(buffer.empty() ? nullptr : buffer.data(), buffer.size(), out,
                                 error);
}

}  // namespace qbin::tensors
