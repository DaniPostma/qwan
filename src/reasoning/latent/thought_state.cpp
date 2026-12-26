#include "thought_state.hpp"

#include <cstring>
#include <fstream>
#include <limits>
#include <utility>

namespace qwan {
namespace reasoning {
namespace latent {

namespace {

void put_u32(std::vector<uint8_t>& out, uint32_t v) {
    out.push_back(static_cast<uint8_t>(v & 0xFFu));
    out.push_back(static_cast<uint8_t>((v >> 8) & 0xFFu));
    out.push_back(static_cast<uint8_t>((v >> 16) & 0xFFu));
    out.push_back(static_cast<uint8_t>((v >> 24) & 0xFFu));
}

void put_u64(std::vector<uint8_t>& out, uint64_t v) {
    for (int i = 0; i < 8; ++i) {
        out.push_back(static_cast<uint8_t>((v >> (i * 8)) & 0xFFu));
    }
}

void put_f32(std::vector<uint8_t>& out, float v) {
    uint32_t bits = 0;
    std::memcpy(&bits, &v, sizeof(bits));
    put_u32(out, bits);
}

bool get_u32(const uint8_t* data, size_t size, size_t& pos, uint32_t& out) {
    if (pos + 4 > size) return false;
    out = static_cast<uint32_t>(data[pos]) |
          (static_cast<uint32_t>(data[pos + 1]) << 8) |
          (static_cast<uint32_t>(data[pos + 2]) << 16) |
          (static_cast<uint32_t>(data[pos + 3]) << 24);
    pos += 4;
    return true;
}

bool get_u64(const uint8_t* data, size_t size, size_t& pos, uint64_t& out) {
    if (pos + 8 > size) return false;
    out = 0;
    for (int i = 0; i < 8; ++i) {
        out |= static_cast<uint64_t>(data[pos + i]) << (i * 8);
    }
    pos += 8;
    return true;
}

bool get_f32(const uint8_t* data, size_t size, size_t& pos, float& out) {
    uint32_t bits = 0;
    if (!get_u32(data, size, pos, bits)) return false;
    std::memcpy(&out, &bits, sizeof(out));
    return true;
}

void set_err(std::string* err, const char* msg) {
    if (err) *err = msg;
}

}  // namespace

uint32_t thought_state_crc32(const uint8_t* data, size_t size) {
    uint32_t crc = 0xFFFFFFFFu;
    for (size_t i = 0; i < size; ++i) {
        crc ^= data[i];
        for (int b = 0; b < 8; ++b) {
            const uint32_t mask = (crc & 1u) ? 0xFFFFFFFFu : 0u;
            crc = (crc >> 1) ^ (0xEDB88320u & mask);
        }
    }
    return crc ^ 0xFFFFFFFFu;
}

bool serialize_thought_state(const ThoughtState& state,
                             std::vector<uint8_t>& out,
                             std::string* err) {
    const size_t expected_latent =
        static_cast<size_t>(state.dim) * state.slots;
    if (state.dim == 0 || state.slots == 0) {
        set_err(err, "thought state has zero dim or slots");
        return false;
    }
    if (state.latent.size() != expected_latent) {
        set_err(err, "thought state latent size mismatch");
        return false;
    }
    if (state.readout.size() > std::numeric_limits<uint32_t>::max() ||
        expected_latent > std::numeric_limits<uint32_t>::max()) {
        set_err(err, "thought state too large");
        return false;
    }

    out.clear();
    out.reserve(kThoughtStateHeaderBytes + (state.latent.size() + state.readout.size()) * 4 + 4);

    out.push_back('Q');
    out.push_back('W');
    out.push_back('L');
    out.push_back('T');
    put_u32(out, kThoughtStateFormatVersion);
    put_u32(out, 0u);  // flags

    put_u64(out, state.query_hash);
    put_u64(out, state.config_hash);
    put_u32(out, state.dim);
    put_u32(out, state.slots);
    put_u32(out, state.steps);
    put_u32(out, static_cast<uint32_t>(state.halt_reason));
    put_f32(out, state.difficulty);
    put_f32(out, state.last_delta);
    put_u32(out, static_cast<uint32_t>(state.latent.size()));
    put_u32(out, static_cast<uint32_t>(state.readout.size()));

    for (float v : state.latent) put_f32(out, v);
    for (float v : state.readout) put_f32(out, v);

    const uint32_t crc = thought_state_crc32(out.data(), out.size());
    put_u32(out, crc);
    return true;
}

Status deserialize_thought_state(const uint8_t* data, size_t size,
                                 ThoughtState& out,
                                 std::string* err) {
    if (data == nullptr || size < kThoughtStateHeaderBytes + 4) {
        set_err(err, "thought state buffer too small");
        return Status::CorruptData;
    }
    if (data[0] != 'Q' || data[1] != 'W' || data[2] != 'L' || data[3] != 'T') {
        set_err(err, "thought state bad magic");
        return Status::CorruptData;
    }

    const uint32_t expected_crc = thought_state_crc32(data, size - 4);
    size_t crc_pos = size - 4;
    uint32_t stored_crc = 0;
    if (!get_u32(data, size, crc_pos, stored_crc) || stored_crc != expected_crc) {
        set_err(err, "thought state crc mismatch");
        return Status::CorruptData;
    }

    size_t pos = 4;
    uint32_t version = 0;
    uint32_t flags = 0;
    if (!get_u32(data, size - 4, pos, version) ||
        !get_u32(data, size - 4, pos, flags)) {
        set_err(err, "thought state truncated header");
        return Status::CorruptData;
    }
    (void)flags;
    if (version != kThoughtStateFormatVersion) {
        set_err(err, "thought state unsupported version");
        return Status::CorruptData;
    }

    ThoughtState tmp;
    uint32_t halt = 0;
    uint32_t latent_count = 0;
    uint32_t readout_count = 0;
    if (!get_u64(data, size - 4, pos, tmp.query_hash) ||
        !get_u64(data, size - 4, pos, tmp.config_hash) ||
        !get_u32(data, size - 4, pos, tmp.dim) ||
        !get_u32(data, size - 4, pos, tmp.slots) ||
        !get_u32(data, size - 4, pos, tmp.steps) ||
        !get_u32(data, size - 4, pos, halt) ||
        !get_f32(data, size - 4, pos, tmp.difficulty) ||
        !get_f32(data, size - 4, pos, tmp.last_delta) ||
        !get_u32(data, size - 4, pos, latent_count) ||
        !get_u32(data, size - 4, pos, readout_count)) {
        set_err(err, "thought state truncated header");
        return Status::CorruptData;
    }

    if (tmp.dim == 0 || tmp.slots == 0 ||
        static_cast<size_t>(tmp.dim) * tmp.slots != latent_count) {
        set_err(err, "thought state invalid shape");
        return Status::CorruptData;
    }
    if (halt > static_cast<uint32_t>(HaltReason::Cancelled)) {
        set_err(err, "thought state invalid halt reason");
        return Status::CorruptData;
    }
    tmp.halt_reason = static_cast<HaltReason>(halt);

    const size_t payload_bytes =
        (static_cast<size_t>(latent_count) + readout_count) * 4;
    if (pos + payload_bytes != size - 4) {
        set_err(err, "thought state length mismatch");
        return Status::CorruptData;
    }

    tmp.latent.resize(latent_count);
    tmp.readout.resize(readout_count);
    for (uint32_t i = 0; i < latent_count; ++i) {
        if (!get_f32(data, size - 4, pos, tmp.latent[i])) {
            set_err(err, "thought state truncated latent");
            return Status::CorruptData;
        }
    }
    for (uint32_t i = 0; i < readout_count; ++i) {
        if (!get_f32(data, size - 4, pos, tmp.readout[i])) {
            set_err(err, "thought state truncated readout");
            return Status::CorruptData;
        }
    }
    out = std::move(tmp);
    return Status::Ok;
}

Status deserialize_thought_state(const std::vector<uint8_t>& bytes,
                                 ThoughtState& out,
                                 std::string* err) {
    return deserialize_thought_state(bytes.data(), bytes.size(), out, err);
}

Status save_thought_state(const std::string& path, const ThoughtState& state,
                          std::string* err) {
    std::vector<uint8_t> bytes;
    if (!serialize_thought_state(state, bytes, err)) {
        return Status::InvalidArgument;
    }
    std::ofstream file(path, std::ios::binary | std::ios::trunc);
    if (!file.is_open()) {
        set_err(err, "cannot open thought state file for writing");
        return Status::IoError;
    }
    file.write(reinterpret_cast<const char*>(bytes.data()),
               static_cast<std::streamsize>(bytes.size()));
    if (!file.good()) {
        set_err(err, "failed writing thought state file");
        return Status::IoError;
    }
    file.close();
    if (file.fail()) {
        set_err(err, "failed closing thought state file");
        return Status::IoError;
    }
    return Status::Ok;
}

Status load_thought_state(const std::string& path, ThoughtState& out,
                          std::string* err) {
    std::ifstream file(path, std::ios::binary | std::ios::ate);
    if (!file.is_open()) {
        set_err(err, "cannot open thought state file for reading");
        return Status::IoError;
    }
    const std::streamoff end = file.tellg();
    if (end < 0) {
        set_err(err, "cannot determine thought state file size");
        return Status::IoError;
    }
    const size_t size = static_cast<size_t>(end);
    file.seekg(0, std::ios::beg);
    std::vector<uint8_t> bytes(size);
    if (size > 0) {
        file.read(reinterpret_cast<char*>(bytes.data()),
                  static_cast<std::streamsize>(size));
        if (!file.good() && !file.eof()) {
            set_err(err, "failed reading thought state file");
            return Status::IoError;
        }
        if (static_cast<size_t>(file.gcount()) != size) {
            set_err(err, "short read on thought state file");
            return Status::IoError;
        }
    }
    return deserialize_thought_state(bytes, out, err);
}

}  // namespace latent
}  // namespace reasoning
}  // namespace qwan
