// SPDX-License-Identifier: MIT
//
// QWAN qbin v3 integrity/signing section codecs (Run 3, A25).
// Implements docs/spec/qbin-v3.md sections 6, 7 and 21.

#include "integrity.hpp"

#include <algorithm>
#include <cstring>
#include <limits>
#include <utility>

namespace qbin {
namespace v3 {

namespace {

inline uint32_t rotr32(uint32_t x, uint32_t n) noexcept {
  return (x >> n) | (x << (32u - n));
}

inline void sha256_compress(uint32_t state[8], const uint8_t block[64]) noexcept {
  static const uint32_t k[64] = {
      0x428a2f98u, 0x71374491u, 0xb5c0fbcfu, 0xe9b5dba5u,
      0x3956c25bu, 0x59f111f1u, 0x923f82a4u, 0xab1c5ed5u,
      0xd807aa98u, 0x12835b01u, 0x243185beu, 0x550c7dc3u,
      0x72be5d74u, 0x80deb1feu, 0x9bdc06a7u, 0xc19bf174u,
      0xe49b69c1u, 0xefbe4786u, 0x0fc19dc6u, 0x240ca1ccu,
      0x2de92c6fu, 0x4a7484aau, 0x5cb0a9dcu, 0x76f988dau,
      0x983e5152u, 0xa831c66du, 0xb00327c8u, 0xbf597fc7u,
      0xc6e00bf3u, 0xd5a79147u, 0x06ca6351u, 0x14292967u,
      0x27b70a85u, 0x2e1b2138u, 0x4d2c6dfcu, 0x53380d13u,
      0x650a7354u, 0x766a0abbu, 0x81c2c92eu, 0x92722c85u,
      0xa2bfe8a1u, 0xa81a664bu, 0xc24b8b70u, 0xc76c51a3u,
      0xd192e819u, 0xd6990624u, 0xf40e3585u, 0x106aa070u,
      0x19a4c116u, 0x1e376c08u, 0x2748774cu, 0x34b0bcb5u,
      0x391c0cb3u, 0x4ed8aa4au, 0x5b9cca4fu, 0x682e6ff3u,
      0x748f82eeu, 0x78a5636fu, 0x84c87814u, 0x8cc70208u,
      0x90befffau, 0xa4506cebu, 0xbef9a3f7u, 0xc67178f2u};
  uint32_t w[64];
  for (int i = 0; i < 16; ++i) {
    w[i] = (static_cast<uint32_t>(block[i * 4]) << 24) |
           (static_cast<uint32_t>(block[i * 4 + 1]) << 16) |
           (static_cast<uint32_t>(block[i * 4 + 2]) << 8) |
           static_cast<uint32_t>(block[i * 4 + 3]);
  }
  for (int i = 16; i < 64; ++i) {
    const uint32_t s0 =
        rotr32(w[i - 15], 7) ^ rotr32(w[i - 15], 18) ^ (w[i - 15] >> 3);
    const uint32_t s1 =
        rotr32(w[i - 2], 17) ^ rotr32(w[i - 2], 19) ^ (w[i - 2] >> 10);
    w[i] = w[i - 16] + s0 + w[i - 7] + s1;
  }
  uint32_t a = state[0], b = state[1], c = state[2], d = state[3];
  uint32_t e = state[4], f = state[5], g = state[6], h = state[7];
  for (int i = 0; i < 64; ++i) {
    const uint32_t S1 = rotr32(e, 6) ^ rotr32(e, 11) ^ rotr32(e, 25);
    const uint32_t ch = (e & f) ^ ((~e) & g);
    const uint32_t temp1 = h + S1 + ch + k[i] + w[i];
    const uint32_t S0 = rotr32(a, 2) ^ rotr32(a, 13) ^ rotr32(a, 22);
    const uint32_t maj = (a & b) ^ (a & c) ^ (b & c);
    const uint32_t temp2 = S0 + maj;
    h = g;
    g = f;
    f = e;
    e = d + temp1;
    d = c;
    c = b;
    b = a;
    a = temp1 + temp2;
  }
  state[0] += a;
  state[1] += b;
  state[2] += c;
  state[3] += d;
  state[4] += e;
  state[5] += f;
  state[6] += g;
  state[7] += h;
}

struct Range {
  uint64_t offset = 0;
  uint64_t size = 0;
};

bool ranges_overlap(const Range& a, const Range& b) noexcept {
  if (a.size == 0 || b.size == 0) return false;
  const uint64_t a_end = a.offset + a.size;
  const uint64_t b_end = b.offset + b.size;
  return a.offset < b_end && b.offset < a_end;
}

bool checked_range(const Range& r, uint64_t limit) noexcept {
  uint64_t end = 0;
  if (!checked_add(r.offset, r.size, end)) return false;
  return end <= limit;
}

// ---------------------------------------------------------------------------
// Minimal DER helper for RSA SubjectPublicKeyInfo modulus extraction.
// ---------------------------------------------------------------------------

bool der_read_tlv(const uint8_t* data, size_t size, size_t& pos,
                  uint8_t expected_tag, size_t& content_pos,
                  size_t& content_len) noexcept {
  if (pos >= size) return false;
  if (data[pos] != expected_tag) return false;
  ++pos;
  if (pos >= size) return false;
  uint8_t len_byte = data[pos++];
  size_t len = 0;
  if ((len_byte & 0x80u) == 0) {
    len = len_byte;
  } else {
    const unsigned count = len_byte & 0x7Fu;
    if (count == 0 || count > 4 || pos + count > size) return false;
    for (unsigned i = 0; i < count; ++i) {
      len = (len << 8) | data[pos++];
    }
  }
  if (len > size - pos) return false;
  content_pos = pos;
  content_len = len;
  pos += len;
  return true;
}

// Returns true and fills modulus_byte_length when the DER encodes an RSA
// SubjectPublicKeyInfo with modulus >= 2048 bits.
bool rsa_spki_modulus_bytes(ByteView der, uint64_t& modulus_byte_length) noexcept {
  size_t pos = 0;
  size_t spki_pos = 0;
  size_t spki_len = 0;
  if (!der_read_tlv(der.data, der.size, pos, 0x30, spki_pos, spki_len)) {
    return false;
  }
  if (pos != der.size) return false;
  size_t inner = spki_pos;
  const size_t inner_end = spki_pos + spki_len;
  size_t alg_pos = 0;
  size_t alg_len = 0;
  if (!der_read_tlv(der.data, inner_end, inner, 0x30, alg_pos, alg_len)) {
    return false;
  }
  size_t bit_pos = 0;
  size_t bit_len = 0;
  if (!der_read_tlv(der.data, inner_end, inner, 0x03, bit_pos, bit_len)) {
    return false;
  }
  if (inner != inner_end || bit_len < 2) return false;
  if (der.data[bit_pos] != 0) return false;
  size_t bit_inner = bit_pos + 1;
  const size_t bit_end = bit_pos + bit_len;
  size_t rsa_pos = 0;
  size_t rsa_len = 0;
  if (!der_read_tlv(der.data, bit_end, bit_inner, 0x30, rsa_pos, rsa_len)) {
    return false;
  }
  if (bit_inner != bit_end) return false;
  size_t rsa_cur = rsa_pos;
  const size_t rsa_end = rsa_pos + rsa_len;
  size_t mod_pos = 0;
  size_t mod_len = 0;
  if (!der_read_tlv(der.data, rsa_end, rsa_cur, 0x02, mod_pos, mod_len)) {
    return false;
  }
  if (mod_len == 0) return false;
  // INTEGER contents must be minimally encoded and positive.
  if ((der.data[mod_pos] & 0x80u) != 0) return false;
  size_t significant = mod_len;
  size_t start = mod_pos;
  while (significant > 1 && der.data[start] == 0) {
    ++start;
    --significant;
  }
  const uint64_t actual_bits =
  if (significant != 0) {
    uint8_t top = der.data[start];
    uint64_t top_bits = 0;
    while (top != 0) {
      ++top_bits;
      top >>= 1;
    }
    actual_bits = (static_cast<uint64_t>(significant) - 1u) * 8u + top_bits;
  }
  if (actual_bits < 2048u) return false;
  modulus_byte_length = (actual_bits + 7u) / 8u;
  return true;
}

bool validate_key_encoding(uint16_t algorithm, ByteView key,
                           uint64_t& rsa_modulus_bytes) noexcept {
  rsa_modulus_bytes = 0;
  switch (algorithm) {
    case 1:  // ed25519 raw public key
      return key.size == 32;
    case 2:  // ecdsa P-256 SEC1 uncompressed point
      return key.size == 65 && key.data != nullptr && key.data[0] == 0x04;
    case 3:  // rsa_pss_sha256 SPKI DER, modulus >= 2048 bits
      return rsa_spki_modulus_bytes(key, rsa_modulus_bytes);
    case 4:  // custom extension-defined
      return key.size > 0;
    default:
      return false;
  }
}

bool validate_signature_encoding(uint16_t algorithm, ByteView sig,
                                 uint64_t rsa_modulus_bytes) noexcept {
  switch (algorithm) {
    case 1:
      return sig.size == 64;
    case 2:
      return sig.size > 0 && sig.size <= 72;
    case 3:
      return rsa_modulus_bytes != 0 && sig.size == rsa_modulus_bytes;
    case 4:
      return sig.size > 0;
    default:
      return false;
  }
}

bool manifest_entry_structural_ok(const ManifestEntryRec& e,
                                  std::string* error) {
  if (e.segment_kind > kManifestSegmentKindMax) {
    return set_error(error, "bad_manifest", "invalid manifest segment_kind");
  }
  if ((e.flags & ~kManifestEntryFlagsKnownMask) != 0) {
    return set_error(error, "bad_manifest", "manifest entry flags reserved bits set");
  }
  if (e.record_index != 0 && (e.segment_kind < 1 || e.segment_kind > 3)) {
    return set_error(error, "bad_manifest",
                     "record_index must be zero for this segment_kind");
  }
  if (e.section_id == section_id::kIntegrityManifest ||
      e.section_id == section_id::kSignatures) {
    return set_error(error, "bad_manifest",
                     "manifest entries must not reference sections 6 or 7");
  }
  switch (e.segment_kind) {
    case kManifestKindFullSection:
      if (e.section_id == kUint32Max || e.record_index != 0) {
        return set_error(error, "bad_manifest",
                         "full-section entry requires a section id and record_index 0");
      }
      break;
    case kManifestKindTensorData:
    case kManifestKindTensorScales:
    case kManifestKindTensorZeroPoints:
      if (e.section_id == kUint32Max) {
        return set_error(error, "bad_manifest",
                         "tensor region entry requires an owning section id");
      }
      break;
    case kManifestKindArbitraryBlob:
      if (e.section_id == kUint32Max || e.record_index != 0) {
        return set_error(error, "bad_manifest",
                         "arbitrary blob entry requires a section id and record_index 0");
      }
      break;
    case kManifestKindFileAnchor:
      if (e.section_id != kUint32Max || e.record_index != 0) {
        return set_error(error, "bad_manifest",
                         "file anchor entry requires UINT32_MAX section_id");
      }
      break;
    case kManifestKindWholeFileContent:
      if (e.section_id != kUint32Max || e.record_index != 0 || e.offset != 0) {
        return set_error(error, "bad_manifest",
                         "whole-file entry requires section_id UINT32_MAX, record_index 0, offset 0");
      }
      break;
    default:
      return set_error(error, "bad_manifest", "invalid manifest segment_kind");
  }
  return true;
}

bool entry_order_less(const ManifestEntryRec& a, const ManifestEntryRec& b) noexcept {
  if (a.section_id != b.section_id) return a.section_id < b.section_id;
  if (a.segment_kind != b.segment_kind) return a.segment_kind < b.segment_kind;
  if (a.record_index != b.record_index) return a.record_index < b.record_index;
  return a.offset < b.offset;
}

bool entry_tuple_equal(const ManifestEntryRec& a, const ManifestEntryRec& b) noexcept {
  return a.section_id == b.section_id && a.segment_kind == b.segment_kind &&
         a.record_index == b.record_index && a.offset == b.offset;
}

const RawSection* find_section(const ManifestVerifyContext& context,
                               uint32_t id) noexcept {
  if (context.sections == nullptr) return nullptr;
  return find_raw_section(*context.sections, id);
}

void add_issue(ManifestVerificationReport& report, const std::string& issue) {
  report.issues.push_back(issue);
}

// Extracts bytes for a manifest entry from the supplied container view.
// Prefers whole-file bytes, otherwise section payloads/anchors.
bool entry_bytes(const ManifestEntryRec& e, const ManifestVerifyContext& context,
                 ByteView& out) {
  if (!checked_range(Range{e.offset, e.size}, context.footer_offset)) {
    return false;
  }
  if (context.file.data != nullptr) {
    if (context.file.size < context.footer_offset) return false;
    return context.file.sub(static_cast<size_t>(e.offset),
                            static_cast<size_t>(e.size), out);
  }
  if (e.segment_kind == kManifestKindFullSection ||
      e.segment_kind == kManifestKindArbitraryBlob) {
    const RawSection* s = find_section(context, e.section_id);
    if (s == nullptr) return false;
    if (s->offset != 0 && s->offset != e.offset) return false;
    if (e.size > s->payload.size) return false;
    if (e.segment_kind == kManifestKindFullSection) {
      if (e.size != s->payload.size) return false;
      out = s->payload;
      return true;
    }
    const uint64_t rel = e.offset - (s->offset != 0 ? s->offset : e.offset);
    if (rel > s->payload.size || e.size > s->payload.size - rel) return false;
    return s->payload.sub(static_cast<size_t>(rel), static_cast<size_t>(e.size), out);
  }
  if (e.segment_kind == kManifestKindFileAnchor) {
    // Single-anchor fallbacks when only header/directory views are available.
    const uint64_t dir_end = 128u + static_cast<uint64_t>(context.directory.size);
    if (e.offset == 0 && e.size == 128u && context.header.size == 128) {
      out = context.header;
      return true;
    }
    if (e.offset == 128u && e.size == context.directory.size &&
        context.directory.size != 0) {
      out = context.directory;
      return true;
    }
    if (e.offset == 0 && e.size == dir_end && context.header.size == 128 &&
        context.directory.size != 0 && dir_end == 128u + context.directory.size) {
      // Returned via caller-specific path; cannot represent concatenation as
      // a single ByteView without storage, handled by caller.
      return false;
    }
  }
  return false;
}

bool anchor_range_allowed(const ManifestEntryRec& e,
                          const ManifestVerifyContext& context,
                          bool& needs_concatenation, ByteView& single) {
  needs_concatenation = false;
  const uint64_t header_end = 128u;
  const uint64_t dir_end = 128u + static_cast<uint64_t>(context.directory.size);
  const uint64_t footer_end = context.file_size;
  const uint64_t footer_start = context.footer_offset;
  const uint64_t entry_end = e.offset + e.size;
  if (footer_end < footer_start || footer_start < header_end) return false;
  // 1. header alone
  if (e.offset == 0 && entry_end == header_end) {
    if (context.header.size != 128) return false;
    single = context.header;
    return true;
  }
  // 2. directory alone (directory at 128)
  if (e.offset == 128u && entry_end == dir_end && dir_end > 128u) {
    if (context.directory.size == 0) return false;
    single = context.directory;
    return true;
  }
  // 3. footer alone
  if (e.offset == footer_start && entry_end == footer_end && footer_end > footer_start) {
    single = ByteView();
    return context.file.data != nullptr && context.file.size >= footer_end;
  }
  // 4. header + directory contiguous
  if (e.offset == 0 && entry_end == dir_end && dir_end > header_end) {
    if (context.header.size != 128 || context.directory.size == 0) return false;
    needs_concatenation = true;
    return true;
  }
  // 5. directory + footer (only if no gap)
  if (dir_end == footer_start && e.offset == 128u && entry_end == footer_end &&
      footer_end > dir_end) {
    needs_concatenation = true;
    return true;
  }
  // 6. header + directory + footer (only if no gap after directory)
  if (dir_end == footer_start && e.offset == 0 && entry_end == footer_end &&
      footer_end > dir_end) {
    needs_concatenation = true;
    return true;
  }
  // 7. contiguous combinations of any of the three anchors when adjacent
  // (covers e.g. directory entry size zero or empty anchors).
  struct Span { uint64_t b; uint64_t e; };
  Span spans[3] = {{0, header_end}, {128u, dir_end}, {footer_start, footer_end}};
  int first = -1, last = -1;
  for (int i = 0; i < 3; ++i) {
    if (spans[i].e <= spans[i].b) continue;
    if (e.offset <= spans[i].b && entry_end >= spans[i].e) {
      if (first < 0) first = i;
      last = i;
    }
  }
  if (first < 0 || spans[first].b != e.offset || spans[last].e != entry_end) {
    return false;
  }
  for (int i = first + 1; i <= last; ++i) {
    if (spans[i - 1].e != spans[i].b) return false;
  }
  needs_concatenation = true;
  return true;
}

}  // namespace

// ---------------------------------------------------------------------------
// SHA-256
// ---------------------------------------------------------------------------

void Sha256::reset() noexcept {
  state_[0] = 0x6a09e667u;
  state_[1] = 0xbb67ae85u;
  state_[2] = 0x3c6ef372u;
  state_[3] = 0xa54ff53au;
  state_[4] = 0x510e527fu;
  state_[5] = 0x9b05688cu;
  state_[6] = 0x1f83d9abu;
  state_[7] = 0x5be0cd19u;
  total_bytes_ = 0;
  buffer_len_ = 0;
  std::memset(buffer_, 0, sizeof(buffer_));
}

void Sha256::transform(const uint8_t block[64]) noexcept {
  sha256_compress(state_, block);
}

void Sha256::update(const void* data, size_t size) noexcept {
  if (size == 0 || data == nullptr) return;
  const uint8_t* p = static_cast<const uint8_t*>(data);
  total_bytes_ += static_cast<uint64_t>(size);
  if (buffer_len_ != 0) {
    const size_t need = 64 - buffer_len_;
    const size_t take = size < need ? size : need;
    std::memcpy(buffer_ + buffer_len_, p, take);
    buffer_len_ += take;
    p += take;
    size -= take;
    if (buffer_len_ == 64) {
      transform(buffer_);
      buffer_len_ = 0;
    }
  }
  while (size >= 64) {
    transform(p);
    p += 64;
    size -= 64;
  }
  if (size != 0) {
    std::memcpy(buffer_, p, size);
    buffer_len_ = size;
  }
}

Sha256Digest Sha256::finish() noexcept {
  const uint64_t total_bits = total_bytes_ * 8u;
  const size_t pad_len = (buffer_len_ < 56) ? (56 - buffer_len_)
                                            : (120 - buffer_len_);
  uint8_t pad[128];
  std::memset(pad, 0, sizeof(pad));
  pad[0] = 0x80;
  for (size_t i = 0; i < 8; ++i) {
    pad[pad_len + i] =
        static_cast<uint8_t>((total_bits >> (56 - 8 * i)) & 0xFFu);
  }
  update(pad, pad_len + 8);
  Sha256Digest d;
  for (int i = 0; i < 8; ++i) {
    d.bytes[static_cast<size_t>(i) * 4] =
        static_cast<uint8_t>((state_[i] >> 24) & 0xFFu);
    d.bytes[static_cast<size_t>(i) * 4 + 1] =
        static_cast<uint8_t>((state_[i] >> 16) & 0xFFu);
    d.bytes[static_cast<size_t>(i) * 4 + 2] =
        static_cast<uint8_t>((state_[i] >> 8) & 0xFFu);
    d.bytes[static_cast<size_t>(i) * 4 + 3] =
        static_cast<uint8_t>(state_[i] & 0xFFu);
  }
  return d;
}

Sha256Digest sha256_bytes(const void* data, size_t size) noexcept {
  Sha256 sha;
  sha.update(data, size);
  return sha.finish();
}

std::string sha256_hex(const Sha256Digest& digest) {
  static const char* kHex = "0123456789abcdef";
  std::string out;
  out.reserve(64);
  for (uint8_t b : digest.bytes) {
    out.push_back(kHex[(b >> 4) & 0x0Fu]);
    out.push_back(kHex[b & 0x0Fu]);
  }
  return out;
}

// ---------------------------------------------------------------------------
// IntegrityManifest (section 6)
// ---------------------------------------------------------------------------

ManifestEntryRec make_manifest_entry(uint32_t section_id, uint16_t segment_kind,
                                     uint16_t flags, uint32_t record_index,
                                     uint64_t file_offset, ByteView bytes) {
  ManifestEntryRec e;
  e.section_id = section_id;
  e.segment_kind = segment_kind;
  e.flags = flags;
  e.record_index = record_index;
  e.offset = file_offset;
  e.size = static_cast<uint64_t>(bytes.size);
  e.section_crc32c = crc32c_bytes(bytes);
  e.sha256 = sha256_bytes(bytes);
  return e;
}

bool build_integrity_manifest(const IntegrityManifest& manifest,
                              std::vector<uint8_t>& payload,
                              std::string* error) {
  if ((manifest.flags & ~kManifestFlagsKnownMask) != 0) {
    return set_error(error, "bad_manifest", "manifest flags reserved bits set");
  }
  if (manifest.entries.size() > (1u << 24)) {
    return set_error(error, "limit_exceeded", "manifest entry count exceeds limit");
  }
  for (const ManifestEntryRec& e : manifest.entries) {
    if (!manifest_entry_structural_ok(e, error)) return false;
    if (e.size != 0 && e.offset > kUint64Max - e.size) {
      return set_error(error, "overflow", "manifest entry range overflows");
    }
  }
  for (size_t i = 1; i < manifest.entries.size(); ++i) {
    const ManifestEntryRec& prev = manifest.entries[i - 1];
    const ManifestEntryRec& cur = manifest.entries[i];
    if (!entry_order_less(prev, cur)) {
      return set_error(error, "bad_manifest",
                       "manifest entries must be strictly sorted by (section_id, segment_kind, record_index, offset)");
    }
  }
  // Whole-section + subrange conflict and overlap check.
  for (size_t i = 0; i < manifest.entries.size(); ++i) {
    const ManifestEntryRec& a = manifest.entries[i];
    for (size_t j = i + 1; j < manifest.entries.size(); ++j) {
      const ManifestEntryRec& b = manifest.entries[j];
      const bool a_full = a.segment_kind == kManifestKindFullSection;
      const bool b_full = b.segment_kind == kManifestKindFullSection;
      if ((a_full || b_full) && a.section_id == b.section_id) {
        return set_error(error, "bad_manifest",
                         "whole-section and subrange entries for the same section are forbidden");
      }
      if (ranges_overlap(Range{a.offset, a.size}, Range{b.offset, b.size})) {
        return set_error(error, "bad_manifest", "manifest hashed ranges overlap");
      }
    }
  }
  ByteWriter w(kManifestHeaderSize + manifest.entries.size() * kManifestEntrySize);
  w.bytes(reinterpret_cast<const uint8_t*>("QIMH"), 4);
  w.u16(1);
  w.u16(manifest.flags);
  w.u32(static_cast<uint32_t>(manifest.entries.size()));
  w.u16(kManifestHashAlgSha256);
  w.u16(0);
  w.u32(manifest.directory_crc32c);
  w.u32(0);
  w.u32(manifest.file_crc32c);
  w.u32(0);
  w.u64(manifest.created_unix);
  w.u64(0);
  for (const ManifestEntryRec& e : manifest.entries) {
    w.u32(e.section_id);
    w.u16(e.segment_kind);
    w.u16(e.flags);
    w.u32(e.record_index);
    w.u32(0);
    w.u64(e.offset);
    w.u64(e.size);
    w.u32(e.section_crc32c);
    w.u32(0);
    w.bytes(e.sha256.bytes.data(), 32);
    w.zeros(24);
  }
  payload = w.take();
  return true;
}

bool parse_integrity_manifest(ByteView payload, IntegrityManifest& out,
                              std::string* error) {
  if (payload.size < kManifestHeaderSize) {
    return set_error(error, "truncated", "manifest shorter than 48-byte header");
  }
  if (std::memcmp(payload.data, "QIMH", 4) != 0) {
    return set_error(error, "bad_magic", "manifest magic is not QIMH");
  }
  const uint8_t* p = payload.data;
  if (load_u16(p + 4) != 1) {
    return set_error(error, "unsupported_version", "unsupported manifest version");
  }
  IntegrityManifest m;
  m.flags = load_u16(p + 6);
  if ((m.flags & ~kManifestFlagsKnownMask) != 0) {
    return set_error(error, "unsupported_feature", "manifest reserved flag bits set");
  }
  const uint32_t count = load_u32(p + 8);
  if (count > (1u << 24)) {
    return set_error(error, "limit_exceeded", "manifest entry count exceeds limit");
  }
  if (load_u16(p + 12) != kManifestHashAlgSha256) {
    return set_error(error, "unsupported_feature", "manifest hash_alg must be 1 (SHA-256)");
  }
  if (load_u16(p + 14) != 0 || load_u32(p + 20) != 0 ||
      load_u32(p + 28) != 0 || load_u64(p + 40) != 0) {
    return set_error(error, "invalid_reserved", "manifest header reserved fields must be zero");
  }
  m.directory_crc32c = load_u32(p + 16);
  m.file_crc32c = load_u32(p + 24);
  m.created_unix = load_u64(p + 32);
  uint64_t table_bytes = 0;
  if (!checked_mul(count, static_cast<uint64_t>(kManifestEntrySize), table_bytes)) {
    return set_error(error, "overflow", "manifest entry table size overflows");
  }
  uint64_t expected = 0;
  if (!checked_add(kManifestHeaderSize, table_bytes, expected)) {
    return set_error(error, "overflow", "manifest payload size overflows");
  }
  if (expected != payload.size) {
    return set_error(error, "bad_record_size",
                     "manifest payload size does not match entry_count");
  }
  m.entries.reserve(count);
  for (uint32_t i = 0; i < count; ++i) {
    const uint8_t* r = p + kManifestEntriesOffset + static_cast<size_t>(i) * kManifestEntrySize;
    ManifestEntryRec e;
    e.section_id = load_u32(r + 0);
    e.segment_kind = load_u16(r + 4);
    e.flags = load_u16(r + 6);
    e.record_index = load_u32(r + 8);
    if (load_u32(r + 12) != 0 || load_u32(r + 36) != 0 ||
        !all_zero(r + 72, 24)) {
      return set_error(error, "invalid_reserved", "manifest entry reserved fields must be zero");
    }
    e.offset = load_u64(r + 16);
    e.size = load_u64(r + 24);
    e.section_crc32c = load_u32(r + 32);
    std::memcpy(e.sha256.bytes.data(), r + 40, 32);
    if (!manifest_entry_structural_ok(e, error)) return false;
    if (e.size != 0 && e.offset > kUint64Max - e.size) {
      return set_error(error, "overflow", "manifest entry range overflows");
    }
    if (i > 0) {
      if (!entry_order_less(m.entries.back(), e)) {
        return set_error(error, "bad_manifest",
                         "manifest entries must be strictly sorted by (section_id, segment_kind, record_index, offset)");
      }
    }
    m.entries.push_back(e);
  }
  // Whole-section + subrange conflict and overlap check.
  for (size_t i = 0; i < m.entries.size(); ++i) {
    const ManifestEntryRec& a = m.entries[i];
    for (size_t j = i + 1; j < m.entries.size(); ++j) {
      const ManifestEntryRec& b = m.entries[j];
      const bool a_full = a.segment_kind == kManifestKindFullSection;
      const bool b_full = b.segment_kind == kManifestKindFullSection;
      if ((a_full || b_full) && a.section_id == b.section_id) {
        return set_error(error, "bad_manifest",
                         "whole-section and subrange entries for the same section are forbidden");
      }
      if (ranges_overlap(Range{a.offset, a.size}, Range{b.offset, b.size})) {
        return set_error(error, "bad_manifest", "manifest hashed ranges overlap");
      }
    }
  }
  out = std::move(m);
  return true;
}

bool verify_integrity_manifest(ByteView manifest_payload,
                               const ManifestVerifyContext& context,
                               bool require_full_coverage,
                               ManifestVerificationReport& report,
                               std::string* error) {
  report = ManifestVerificationReport();
  IntegrityManifest manifest;
  if (!parse_integrity_manifest(manifest_payload, manifest, error)) {
    return false;
  }
  bool header_ok = true;
  if (context.header.size != 128) {
    header_ok = false;
    add_issue(report, "container header view is not 128 bytes");
  }
  if (manifest.directory_crc32c != context.actual_directory_crc32c) {
    header_ok = false;
    add_issue(report, "manifest directory_crc32c does not match container directory CRC");
  }
  if (manifest.file_crc32c != context.actual_file_crc32c) {
    header_ok = false;
    add_issue(report, "manifest file_crc32c does not match container footer file CRC");
  }
  report.header_ok = header_ok;

  bool ranges_ok = true;
  bool anchors_ok = true;
  bool hashes_ok = true;
  const uint64_t limit = context.footer_offset;
  if (context.file_size != 0 && context.footer_offset > context.file_size) {
    ranges_ok = false;
    add_issue(report, "footer_offset exceeds file_size");
  }
  for (const ManifestEntryRec& e : manifest.entries) {
    ++report.entries_checked;
    const Range range{e.offset, e.size};
    if (!checked_range(range, limit)) {
      ranges_ok = false;
      add_issue(report, "manifest entry range lies outside [0, footer_offset)");
      continue;
    }
    if (e.segment_kind == kManifestKindFullSection) {
      const RawSection* s = find_section(context, e.section_id);
      if (s == nullptr) {
        ranges_ok = false;
        add_issue(report, "manifest entry references missing section");
      } else {
        if (e.size != s->payload.size) {
          ranges_ok = false;
          add_issue(report, "manifest full-section size does not match directory");
        }
        if (s->offset != 0 && e.offset != s->offset) {
          ranges_ok = false;
          add_issue(report, "manifest full-section offset does not match directory");
        }
      }
    } else if (e.segment_kind >= kManifestKindTensorData &&
               e.segment_kind <= kManifestKindTensorZeroPoints) {
      if (context.tensor_resolver == nullptr || !*context.tensor_resolver) {
        if ((e.flags & kManifestEntryFlagOptional) == 0) {
          ranges_ok = false;
          add_issue(report, "tensor-region entry cannot be verified without a tensor resolver");
        }
      } else {
        ManifestTensorRegion region;
        if (!(*context.tensor_resolver)(e.record_index, e.segment_kind, region)) {
          ranges_ok = false;
          add_issue(report, "tensor resolver rejected manifest tensor region");
        } else if (region.section_id != e.section_id) {
          ranges_ok = false;
          add_issue(report, "manifest tensor entry section_id does not match resolver");
        } else {
          const RawSection* s = find_section(context, e.section_id);
          if (s == nullptr) {
            ranges_ok = false;
            add_issue(report, "manifest tensor entry owning section missing");
          } else if (e.size != region.size) {
            ranges_ok = false;
            add_issue(report, "manifest tensor entry size mismatch");
          } else if (s->offset != 0) {
            uint64_t abs_off = 0;
            if (!checked_add(s->offset, region.offset_in_section, abs_off) ||
                abs_off != e.offset) {
              ranges_ok = false;
              add_issue(report, "manifest tensor entry absolute offset mismatch");
            }
          }
        }
      }
    } else if (e.segment_kind == kManifestKindArbitraryBlob) {
      const RawSection* s = find_section(context, e.section_id);
      if (s == nullptr) {
        ranges_ok = false;
        add_issue(report, "manifest arbitrary blob entry references missing section");
      } else if (s->offset != 0) {
        const uint64_t sec_end = s->offset + s->payload.size;
        if (e.offset < s->offset || e.offset + e.size > sec_end) {
          ranges_ok = false;
          add_issue(report, "manifest arbitrary blob range lies outside section payload");
        }
      } else if (e.size > s->payload.size) {
        ranges_ok = false;
        add_issue(report, "manifest arbitrary blob range lies outside section payload");
      }
    } else if (e.segment_kind == kManifestKindFileAnchor) {
      bool needs_concat = false;
      ByteView single;
      if (!anchor_range_allowed(e, context, needs_concat, single)) {
        anchors_ok = false;
        add_issue(report, "manifest file anchor entry describes an invalid anchor range");
      }
    } else if (e.segment_kind == kManifestKindWholeFileContent) {
      if (e.size != context.footer_offset) {
        anchors_ok = false;
        add_issue(report, "manifest whole-file entry size must equal footer_offset");
      }
    }

    // Hash verification when bytes are available in a straightforward view.
    ByteView data;
    bool available = false;
    bool needs_concat = false;
    ByteView single;
    if (e.segment_kind == kManifestKindFileAnchor) {
      bool concat = false;
      ByteView anchored;
      if (anchor_range_allowed(e, context, concat, anchored)) {
        if (context.file.data != nullptr && context.file.size >= context.footer_offset) {
          available = context.file.sub(static_cast<size_t>(e.offset),
                                       static_cast<size_t>(e.size), data);
        } else if (!concat && anchored.data != nullptr) {
          data = anchored;
          available = true;
        }
      }
    } else if (e.segment_kind == kManifestKindWholeFileContent ||
               e.segment_kind == kManifestKindTensorData ||
               e.segment_kind == kManifestKindTensorScales ||
               e.segment_kind == kManifestKindTensorZeroPoints) {
      if (context.file.data != nullptr) {
        available = entry_bytes(e, context, data);
      } else if (e.segment_kind >= kManifestKindTensorData &&
                 e.segment_kind <= kManifestKindTensorZeroPoints &&
                 context.tensor_resolver != nullptr && *context.tensor_resolver) {
        ManifestTensorRegion region;
        if ((*context.tensor_resolver)(e.record_index, e.segment_kind, region) &&
            region.offset_in_section <= region.size) {
          const RawSection* s = find_section(context, region.section_id);
          if (s != nullptr && region.offset_in_section <= s->payload.size &&
              region.size <= s->payload.size - region.offset_in_section) {
            available = s->payload.sub(
                static_cast<size_t>(region.offset_in_section),
                static_cast<size_t>(region.size), data);
          }
        }
      }
    } else {
      if (context.file.data != nullptr) {
        available = entry_bytes(e, context, data);
      } else {
        const RawSection* s = find_section(context, e.section_id);
        if (s != nullptr) {
          uint64_t rel = 0;
          if (s->offset != 0 && e.offset >= s->offset) rel = e.offset - s->offset;
          if (rel <= s->payload.size && e.size <= s->payload.size - rel) {
            if (e.segment_kind == kManifestKindFullSection && rel != 0) {
              available = false;
            } else {
              available = s->payload.sub(static_cast<size_t>(rel),
                                          static_cast<size_t>(e.size), data);
            }
          }
        }
      }
    }
    if (available) {
      const uint32_t crc = crc32c_bytes(data);
      if (crc != e.section_crc32c) {
        hashes_ok = false;
        add_issue(report, "manifest entry CRC32C mismatch");
      }
      const Sha256Digest digest = sha256_bytes(data);
      if (digest != e.sha256) {
        hashes_ok = false;
        add_issue(report, "manifest entry SHA-256 mismatch");
      }
    } else if ((e.flags & kManifestEntryFlagOptional) == 0) {
      hashes_ok = false;
      add_issue(report, "manifest mandatory entry bytes unavailable for hashing");
    }
  }

  // Coverage rules.
  bool coverage_ok = true;
  const bool need_all = require_full_coverage ||
                        (manifest.flags & kManifestFlagCoversAllSections) != 0;
  if (need_all && context.sections != nullptr) {
    for (const RawSection& s : *context.sections) {
      if (s.id == section_id::kIntegrityManifest ||
          s.id == section_id::kSignatures) {
        continue;
      }
      bool covered = false;
      for (const ManifestEntryRec& e : manifest.entries) {
        if (e.segment_kind == kManifestKindFullSection &&
            e.section_id == s.id) {
          covered = true;
          break;
        }
      }
      if (!covered) {
        coverage_ok = false;
        add_issue(report, "manifest does not cover a directory section");
      }
    }
  }
  const bool need_anchors = require_full_coverage ||
                            (manifest.flags & kManifestFlagCoversFileAnchor) != 0;
  if (need_anchors) {
    bool header_cov = false, dir_cov = false, footer_cov = false;
    for (const ManifestEntryRec& e : manifest.entries) {
      if (e.segment_kind != kManifestKindFileAnchor) continue;
      const uint64_t end = e.offset + e.size;
      if (e.offset == 0 && end >= 128u) header_cov = true;
      const uint64_t dir_end = 128u + static_cast<uint64_t>(context.directory.size);
      if (e.offset <= 128u && end >= dir_end && context.directory.size != 0) {
        dir_cov = true;
      }
      if (e.offset <= context.footer_offset && end >= context.file_size &&
          context.file_size > context.footer_offset) {
        footer_cov = true;
      }
    }
    if (!header_cov || !dir_cov || !footer_cov) {
      coverage_ok = false;
      add_issue(report, "manifest does not cover all file anchors");
    }
  }
  // Any anchor-related structural violation also fails coverage.
  if (!anchors_ok) coverage_ok = false;

  report.ranges_ok = ranges_ok;
  report.anchors_ok = anchors_ok;
  report.hashes_ok = hashes_ok;
  report.coverage_ok = coverage_ok;
  report.ok = header_ok && ranges_ok && anchors_ok && hashes_ok && coverage_ok;
  return true;
}

// ---------------------------------------------------------------------------
// Signatures (section 7)
// ---------------------------------------------------------------------------

const char* verification_status_name(VerificationStatus status) noexcept {
  switch (status) {
    case VerificationStatus::kVerified: return "verified";
    case VerificationStatus::kInvalid: return "invalid";
    case VerificationStatus::kUnsupported: return "unsupported";
    case VerificationStatus::kNoVerifier: return "no_verifier";
    case VerificationStatus::kUntrustedKey: return "untrusted_key";
    default: return "unknown";
  }
}

namespace {

bool validate_key_record(const SignatureKeyRec& k, std::string* error,
                         uint64_t* modulus_bytes_out = nullptr) {
  if (k.key_id == 0) {
    return set_error(error, "bad_signature", "signature key_id must be nonzero");
  }
  if (k.algorithm < 1 || k.algorithm > kSignatureAlgorithmMax) {
    return set_error(error, "unsupported_feature", "unsupported signature key algorithm");
  }
  if ((k.flags & ~kSignatureKeyFlagsKnownMask) != 0) {
    return set_error(error, "invalid_reserved", "signature key flags reserved bits set");
  }
  if (k.pubkey_bytes.empty()) {
    return set_error(error, "bad_signature", "public key blob must be nonempty");
  }
  if (k.valid_until_unix != 0 &&
      k.valid_until_unix <= k.valid_from_unix) {
    return set_error(error, "bad_signature",
                     "key valid_until_unix must be greater than valid_from_unix");
  }
  uint64_t modulus = 0;
  if (!validate_key_encoding(k.algorithm, ByteView(k.pubkey_bytes), modulus)) {
    return set_error(error, "bad_signature",
                     "public key bytes do not match algorithm encoding");
  }
  if (modulus_bytes_out != nullptr) *modulus_bytes_out = modulus;
  return true;
}

bool validate_signature_record(const SignatureRec& s, size_t index,
                               const std::vector<SignatureKeyRec>& keys,
                               std::string* error) {
  if (s.sig_id != static_cast<uint32_t>(index)) {
    return set_error(error, "bad_signature", "signature sig_id must equal record index");
  }
  if (s.algorithm < 1 || s.algorithm > kSignatureAlgorithmMax) {
    return set_error(error, "unsupported_feature", "unsupported signature algorithm");
  }
  if (s.target_kind != kSignatureTargetManifestDigest &&
      s.target_kind != kSignatureTargetContainerAnchor &&
      s.target_kind != kSignatureTargetReservedWholeFile &&
      s.target_kind != kSignatureTargetCustomRange) {
    return set_error(error, "unsupported_feature", "unsupported signature target_kind");
  }
  if (s.target_kind == kSignatureTargetReservedWholeFile) {
    return set_error(error, "unsupported_feature",
                     "target_kind 2 (whole-file) is reserved and unsupported in v3.0");
  }
  if ((s.flags & ~kSignatureFlagsKnownMask) != 0) {
    return set_error(error, "invalid_reserved", "signature flags reserved bits set");
  }
  if (s.key_id == 0 || s.key_id > keys.size()) {
    return set_error(error, "bad_signature", "signature references unknown key_id");
  }
  const SignatureKeyRec& key = keys[s.key_id - 1];
  if (key.key_id != s.key_id) {
    return set_error(error, "bad_signature", "signature key_id does not match key table");
  }
  if (s.algorithm != key.algorithm) {
    return set_error(error, "bad_signature", "signature algorithm does not match key algorithm");
  }
  if (s.target_kind == kSignatureTargetCustomRange) {
    if (s.covered_offset == 0 || s.covered_size == 0) {
      return set_error(error, "bad_signature",
                       "custom-range signature needs nonzero covered_offset/covered_size");
    }
  } else if (s.covered_offset != 0 || s.covered_size != 0) {
    return set_error(error, "bad_signature",
                     "covered_offset/covered_size must be zero for non-custom-range signatures");
  }
  uint64_t modulus = 0;
  if (!validate_key_encoding(key.algorithm, ByteView(key.pubkey_bytes), modulus)) {
    return set_error(error, "bad_signature", "invalid public key encoding");
  }
  if (!validate_signature_encoding(s.algorithm, ByteView(s.signature_bytes), modulus)) {
    return set_error(error, "bad_signature",
                     "signature bytes do not match algorithm encoding");
  }
  return true;
}

}  // namespace

bool build_signatures_section(const SignaturesSection& section,
                              std::vector<uint8_t>& payload,
                              std::string* error) {
  if ((section.flags & ~kSignaturesFlagsKnownMask) != 0) {
    return set_error(error, "invalid_reserved", "signatures header reserved flags set");
  }
  if (section.keys.empty() || section.keys.size() > kSignatureMaxKeys) {
    return set_error(error, section.keys.size() > kSignatureMaxKeys
                                 ? "limit_exceeded"
                                 : "bad_signature",
                     "signature key_count must be 1..1024");
  }
  if (section.signatures.empty() ||
      section.signatures.size() > kSignatureMaxSignatures) {
    return set_error(error, section.signatures.size() > kSignatureMaxSignatures
                                 ? "limit_exceeded"
                                 : "bad_signature",
                     "signature sig_count must be 1..4096");
  }
  for (size_t i = 0; i < section.keys.size(); ++i) {
    const SignatureKeyRec& k = section.keys[i];
    if (k.key_id != static_cast<uint32_t>(i + 1)) {
      return set_error(error, "bad_signature",
                       "signature key records must have key_id 1..key_count sorted");
    }
    if (!validate_key_record(k, error)) return false;
  }
  for (size_t i = 0; i < section.signatures.size(); ++i) {
    if (!validate_signature_record(section.signatures[i], i, section.keys, error)) {
      return false;
    }
  }
  // Compute table offsets.
  uint64_t sigs_offset = 0;
  if (!align_up(64u + static_cast<uint64_t>(section.keys.size()) * kSignatureKeySize,
                8u, sigs_offset)) {
    return set_error(error, "overflow", "signature table offset overflow");
  }
  uint64_t blob_base = 0;
  if (!align_up(sigs_offset +
                    static_cast<uint64_t>(section.signatures.size()) *
                        kSignatureRecordSize,
                8u, blob_base)) {
    return set_error(error, "overflow", "signature blob base overflow");
  }
  std::vector<SignatureKeyRec> keys = section.keys;
  std::vector<SignatureRec> sigs = section.signatures;
  uint64_t cursor = blob_base;
  for (SignatureKeyRec& k : keys) {
    cursor = (cursor + 7u) & ~uint64_t{7u};
    k.pubkey_offset = cursor;
    k.pubkey_size = static_cast<uint64_t>(k.pubkey_bytes.size());
    if (!checked_add(cursor, k.pubkey_size, cursor)) {
      return set_error(error, "overflow", "signature key blob layout overflow");
    }
  }
  for (SignatureRec& s : sigs) {
    cursor = (cursor + 7u) & ~uint64_t{7u};
    s.sig_offset = cursor;
    s.sig_size = static_cast<uint64_t>(s.signature_bytes.size());
    if (!checked_add(cursor, s.sig_size, cursor)) {
      return set_error(error, "overflow", "signature blob layout overflow");
    }
  }
  if (cursor > static_cast<uint64_t>(std::numeric_limits<size_t>::max())) {
    return set_error(error, "limit_exceeded", "signatures section too large");
  }
  ByteWriter w(static_cast<size_t>(cursor));
  w.bytes(reinterpret_cast<const uint8_t*>("QSIG"), 4);
  w.u16(1);
  w.u16(section.flags);
  w.u32(static_cast<uint32_t>(keys.size()));
  w.u32(static_cast<uint32_t>(sigs.size()));
  w.bytes(section.signed_digest.bytes.data(), 32);
  w.u64(64);
  w.u64(sigs_offset);
  for (const SignatureKeyRec& k : keys) {
    w.u32(k.key_id);
    w.u16(k.algorithm);
    w.u16(k.flags);
    w.u64(k.pubkey_offset);
    w.u64(k.pubkey_size);
    w.u64(k.created_unix);
    w.u64(k.valid_from_unix);
    w.u64(k.valid_until_unix);
    w.u32(k.subject_str);
    w.u32(0);
    w.u64(0);
  }
  w.jump_to(static_cast<size_t>(sigs_offset));
  for (const SignatureRec& s : sigs) {
    w.u32(s.sig_id);
    w.u16(s.algorithm);
    w.u16(s.target_kind);
    w.u32(s.key_id);
    w.u16(s.flags);
    w.u16(0);
    w.u64(s.sig_offset);
    w.u64(s.sig_size);
    w.u64(s.covered_offset);
    w.u64(s.covered_size);
    w.u64(s.created_unix);
    w.u64(0);
  }
  w.jump_to(static_cast<size_t>(blob_base));
  for (const SignatureKeyRec& k : keys) {
    w.jump_to(static_cast<size_t>(k.pubkey_offset));
    w.bytes(k.pubkey_bytes.data(), k.pubkey_bytes.size());
  }
  for (const SignatureRec& s : sigs) {
    w.jump_to(static_cast<size_t>(s.sig_offset));
    w.bytes(s.signature_bytes.data(), s.signature_bytes.size());
  }
  payload = w.take();
  return true;
}

bool parse_signatures_section(ByteView payload, SignaturesSection& out,
                              std::string* error) {
  if (payload.size < kSignaturesHeaderSize) {
    return set_error(error, "truncated", "signatures payload shorter than header");
  }
  const uint8_t* p = payload.data;
  if (std::memcmp(p, "QSIG", 4) != 0) {
    return set_error(error, "bad_magic", "signatures magic is not QSIG");
  }
  if (load_u16(p + 4) != 1) {
    return set_error(error, "unsupported_version", "unsupported signatures version");
  }
  SignaturesSection s;
  s.flags = load_u16(p + 6);
  if ((s.flags & ~kSignaturesFlagsKnownMask) != 0) {
    return set_error(error, "unsupported_feature", "signatures reserved flag bits set");
  }
  const uint32_t key_count = load_u32(p + 8);
  const uint32_t sig_count = load_u32(p + 12);
  if (key_count < 1 || key_count > kSignatureMaxKeys) {
    return set_error(error, key_count > kSignatureMaxKeys ? "limit_exceeded"
                                                          : "bad_signature",
                     "signature key_count must be 1..1024");
  }
  if (sig_count < 1 || sig_count > kSignatureMaxSignatures) {
    return set_error(error, sig_count > kSignatureMaxSignatures ? "limit_exceeded"
                                                                : "bad_signature",
                     "signature sig_count must be 1..4096");
  }
  std::memcpy(s.signed_digest.bytes.data(), p + 16, 32);
  const uint64_t keys_offset = load_u64(p + 48);
  const uint64_t sigs_offset = load_u64(p + 56);
  if (keys_offset != 64) {
    return set_error(error, "bad_signature", "signatures keys_offset must be 64");
  }
  uint64_t expected_sigs = 0;
  if (!align_up(64u + static_cast<uint64_t>(key_count) * kSignatureKeySize, 8u,
                expected_sigs) ||
      sigs_offset != expected_sigs) {
    return set_error(error, "bad_signature",
                     "signatures sigs_offset must be align8(64 + key_count*64)");
  }
  uint64_t blob_base = 0;
  if (!align_up(sigs_offset + static_cast<uint64_t>(sig_count) * kSignatureRecordSize,
                8u, blob_base) ||
      blob_base > payload.size) {
    return set_error(error, "truncated", "signatures payload truncated before blobs");
  }
  // Key table.
  s.keys.resize(key_count);
  for (uint32_t i = 0; i < key_count; ++i) {
    const uint8_t* r = p + 64 + static_cast<size_t>(i) * kSignatureKeySize;
    SignatureKeyRec& k = s.keys[i];
    k.key_id = load_u32(r + 0);
    k.algorithm = load_u16(r + 4);
    k.flags = load_u16(r + 6);
    k.pubkey_offset = load_u64(r + 8);
    k.pubkey_size = load_u64(r + 16);
    k.created_unix = load_u64(r + 24);
    k.valid_from_unix = load_u64(r + 32);
    k.valid_until_unix = load_u64(r + 40);
    k.subject_str = load_u32(r + 48);
    if (load_u32(r + 52) != 0 || load_u64(r + 56) != 0) {
      return set_error(error, "invalid_reserved", "signature key reserved fields must be zero");
    }
    if (k.key_id != i + 1) {
      return set_error(error, "bad_signature",
                       "signature key_id must be sorted 1..key_count");
    }
    if (k.pubkey_offset < blob_base || (k.pubkey_offset % 8u) != 0 ||
        k.pubkey_size == 0) {
      return set_error(error, "bad_signature", "invalid signature key blob offset/size");
    }
    uint64_t end = 0;
    if (!checked_add(k.pubkey_offset, k.pubkey_size, end) || end > payload.size) {
      return set_error(error, "bad_signature", "signature key blob out of bounds");
    }
    if ((k.flags & ~kSignatureKeyFlagsKnownMask) != 0) {
      return set_error(error, "invalid_reserved", "signature key flags reserved bits set");
    }
  }
  // Signature table.
  s.signatures.resize(sig_count);
  for (uint32_t i = 0; i < sig_count; ++i) {
    const uint8_t* r = p + static_cast<size_t>(sigs_offset) +
                       static_cast<size_t>(i) * kSignatureRecordSize;
    SignatureRec& sig = s.signatures[i];
    sig.sig_id = load_u32(r + 0);
    sig.algorithm = load_u16(r + 4);
    sig.target_kind = load_u16(r + 6);
    sig.key_id = load_u32(r + 8);
    sig.flags = load_u16(r + 12);
    if (load_u16(r + 14) != 0 || load_u64(r + 56) != 0) {
      return set_error(error, "invalid_reserved", "signature record reserved fields must be zero");
    }
    sig.sig_offset = load_u64(r + 16);
    sig.sig_size = load_u64(r + 24);
    sig.covered_offset = load_u64(r + 32);
    sig.covered_size = load_u64(r + 40);
    sig.created_unix = load_u64(r + 48);
    if (sig.sig_offset < blob_base || (sig.sig_offset % 8u) != 0 ||
        sig.sig_size == 0) {
      return set_error(error, "bad_signature", "invalid signature blob offset/size");
    }
    uint64_t end = 0;
    if (!checked_add(sig.sig_offset, sig.sig_size, end) || end > payload.size) {
      return set_error(error, "bad_signature", "signature blob out of bounds");
    }
  }
  // Validate blob non-overlap and collect bytes.
  struct BlobRef { uint64_t off; uint64_t size; bool is_key; size_t idx; };
  std::vector<BlobRef> blobs;
  blobs.reserve(s.keys.size() + s.signatures.size());
  for (size_t i = 0; i < s.keys.size(); ++i) {
    blobs.push_back({s.keys[i].pubkey_offset, s.keys[i].pubkey_size, true, i});
  }
  for (size_t i = 0; i < s.signatures.size(); ++i) {
    blobs.push_back({s.signatures[i].sig_offset, s.signatures[i].sig_size, false, i});
  }
  std::sort(blobs.begin(), blobs.end(), [](const BlobRef& a, const BlobRef& b) {
    if (a.off != b.off) return a.off < b.off;
    return a.size < b.size;
  });
  uint64_t covered_until = blob_base;
  for (size_t i = 0; i < blobs.size(); ++i) {
    if (blobs[i].off < covered_until) {
      return set_error(error, "bad_signature", "signature blobs overlap");
    }
    if (!all_zero(p + static_cast<size_t>(covered_until),
                  static_cast<size_t>(blobs[i].off - covered_until))) {
      return set_error(error, "invalid_reserved", "signature blob padding must be zero");
    }
    covered_until = blobs[i].off + blobs[i].size;
  }
  if (!all_zero(p + static_cast<size_t>(covered_until),
                payload.size - static_cast<size_t>(covered_until))) {
    return set_error(error, "invalid_reserved", "trailing signature bytes must be zero padding");
  }
  for (const BlobRef& b : blobs) {
    ByteView view;
    if (!payload.sub(static_cast<size_t>(b.off), static_cast<size_t>(b.size), view)) {
      return set_error(error, "bad_signature", "signature blob out of bounds");
    }
    if (b.is_key) {
      s.keys[b.idx].pubkey_bytes.assign(view.data, view.data + view.size);
    } else {
      s.signatures[b.idx].signature_bytes.assign(view.data, view.data + view.size);
    }
  }
  // Structural validation of key/signature records.
  for (const SignatureKeyRec& k : s.keys) {
    if (!validate_key_record(k, error)) return false;
  }
  for (size_t i = 0; i < s.signatures.size(); ++i) {
    if (!validate_signature_record(s.signatures[i], i, s.keys, error)) {
      return false;
    }
  }
  out = std::move(s);
  return true;
}

bool compute_signatures_signed_digest(uint16_t flags,
                                      ByteView manifest_payload,
                                      ByteView header,
                                      ByteView directory,
                                      Sha256Digest& out_digest,
                                      std::string* error) {
  if ((flags & ~kSignaturesFlagsKnownMask) != 0) {
    return set_error(error, "invalid_reserved", "signatures flags reserved bits set");
  }
  if ((flags & kSignaturesFlagManifestBound) != 0) {
    if (manifest_payload.empty()) {
      return set_error(error, "bad_signature",
                       "manifest_bound requires a nonempty section 6 payload");
    }
    out_digest = sha256_bytes(manifest_payload);
    return true;
  }
  if (header.size != 128) {
    return set_error(error, "bad_signature",
                     "signed container header must be 128 bytes");
  }
  Sha256 sha;
  sha.update(header);
  sha.update(directory);
  out_digest = sha.finish();
  return true;
}

bool build_signature_message(const SignaturesSection& section,
                             const SignatureRec& record,
                             const SignatureVerifyContext& context,
                             std::vector<uint8_t>& message,
                             std::string* error) {
  message.clear();
  switch (record.target_kind) {
    case kSignatureTargetManifestDigest:
      message.assign(section.signed_digest.bytes.begin(),
                     section.signed_digest.bytes.end());
      return true;
    case kSignatureTargetContainerAnchor:
      if (context.header.size != 128) {
        return set_error(error, "bad_signature",
                         "container anchor message requires a 128-byte header");
      }
      message.reserve(context.header.size + context.directory.size);
      message.insert(message.end(), context.header.begin(), context.header.end());
      message.insert(message.end(), context.directory.begin(), context.directory.end());
      return true;
    case kSignatureTargetReservedWholeFile:
      return set_error(error, "unsupported_feature",
                       "target_kind 2 is reserved and unsupported in v3.0");
    case kSignatureTargetCustomRange: {
      if (record.covered_size == 0) {
        return set_error(error, "bad_signature",
                         "custom-range signature requires nonzero covered_size");
      }
      uint64_t end = 0;
      if (!checked_add(record.covered_offset, record.covered_size, end)) {
        return set_error(error, "overflow", "custom-range signature range overflows");
      }
      const uint64_t file_size = context.file_size != 0
                                     ? context.file_size
                                     : static_cast<uint64_t>(context.file.size);
      if (end > file_size) {
        return set_error(error, "bad_signature",
                         "custom-range signature range exceeds file size");
      }
      if (context.file.data == nullptr || context.file.size < end) {
        return set_error(error, "bad_signature",
                         "custom-range signature requires whole-file bytes");
      }
      // Must not overlap header, directory, or section 7 payload.
      const uint64_t dir_start = 128u;
      const uint64_t dir_end = dir_start + static_cast<uint64_t>(context.directory.size);
      if (ranges_overlap(Range{record.covered_offset, record.covered_size},
                         Range{0, 128}) ||
          ranges_overlap(Range{record.covered_offset, record.covered_size},
                         Range{dir_start, dir_end - dir_start}) ||
          ranges_overlap(Range{record.covered_offset, record.covered_size},
                         Range{context.section7_offset, context.section7_size})) {
        return set_error(error, "bad_signature",
                         "custom-range signature overlaps header/directory/section 7");
      }
      ByteView slice;
      if (!context.file.sub(static_cast<size_t>(record.covered_offset),
                            static_cast<size_t>(record.covered_size), slice)) {
        return set_error(error, "bad_signature", "custom-range signature out of bounds");
      }
      message.assign(slice.begin(), slice.end());
      return true;
    }
    default:
      return set_error(error, "unsupported_feature",
                       "unsupported signature target_kind");
  }
}

bool verify_signatures_section(ByteView payload,
                               const SignatureVerifyContext& context,
                               SignatureVerifier* verifier,
                               SignatureVerificationReport& report,
                               std::string* error) {
  report = SignatureVerificationReport();
  SignaturesSection section;
  if (!parse_signatures_section(payload, section, error)) {
    return false;
  }
  // Binding digest.
  Sha256Digest expected{};
  bool digest_computed = compute_signatures_signed_digest(
      section.flags, context.manifest_payload, context.header, context.directory,
      expected, nullptr);
  const bool digest_ok = digest_computed && expected == section.signed_digest;
  report.digest_ok = digest_ok;
  if (context.have_directory_count &&
      context.directory_sig_count != section.signatures.size()) {
    report.binding_ok = false;
  } else {
    report.binding_ok = digest_ok;
  }
  // Binding-target presence requirements.
  bool has_kind0 = false, has_kind1 = false;
  for (const SignatureRec& sig : section.signatures) {
    if (sig.target_kind == kSignatureTargetManifestDigest) has_kind0 = true;
    if (sig.target_kind == kSignatureTargetContainerAnchor) has_kind1 = true;
  }
  const bool manifest_bound = (section.flags & kSignaturesFlagManifestBound) != 0;
  const bool anchor_bound = (section.flags & kSignaturesFlagFileAnchorBound) != 0;
  if (manifest_bound && !has_kind0) report.binding_ok = false;
  if (anchor_bound && !has_kind1) report.binding_ok = false;
  if (manifest_bound && context.have_manifest_section &&
      context.manifest_payload.empty()) {
    report.binding_ok = false;
  }
  if (context.directory_sig_count != 0 && context.have_directory_count &&
      context.directory_sig_count != section.signatures.size()) {
    report.binding_ok = false;
  }
  // Trust policy + per-signature verification.
  const bool require_trusted =
      (section.flags & kSignaturesFlagRequireTrustedKeys) != 0;
  bool trusted_ok = true;
  report.results.reserve(section.signatures.size());
  for (size_t i = 0; i < section.signatures.size(); ++i) {
    const SignatureRec& sig = section.signatures[i];
    const SignatureKeyRec& key = section.keys[sig.key_id - 1];
    SignatureVerificationResult res;
    res.sig_id = sig.sig_id;
    res.key_id = sig.key_id;
    res.algorithm = sig.algorithm;
    res.target_kind = sig.target_kind;

    std::vector<uint8_t> message;
    std::string msg_error;
    const bool message_ok = build_signature_message(
        section, sig, context, message, &msg_error);
    if (!message_ok) {
      if (sig.target_kind == kSignatureTargetReservedWholeFile) {
        res.status = VerificationStatus::kUnsupported;
        res.detail = msg_error;
        report.has_unsupported = true;
      } else {
        res.status = VerificationStatus::kInvalid;
        res.detail = msg_error;
        report.has_invalid = true;
      }
      report.results.push_back(std::move(res));
      continue;
    }

    bool untrusted = false;
    if (require_trusted) {
      const bool key_marked_trusted =
          (key.flags & kSignatureKeyFlagTrusted) != 0;
      const bool external_trusted =
          context.trusted_keys != nullptr &&
          context.trusted_keys->is_trusted(key);
      if ((sig.flags & kSignatureFlagRequired) != 0) {
        if (!key_marked_trusted || !external_trusted) untrusted = true;
      } else if (!key_marked_trusted || !external_trusted) {
        // Optional signatures with untrusted keys are not trusted either.
        untrusted = true;
      }
    }
    if (untrusted) {
      res.status = VerificationStatus::kUntrustedKey;
      res.detail = "signature key is not trusted by policy/trust store";
      report.has_untrusted = true;
      trusted_ok = false;
      report.results.push_back(std::move(res));
      continue;
    }

    if (verifier == nullptr) {
      res.status = VerificationStatus::kNoVerifier;
      res.detail = "no signature verifier supplied";
      report.has_no_verifier = true;
      report.results.push_back(std::move(res));
      continue;
    }
    SignatureVerifyRequest req;
    req.algorithm = sig.algorithm;
    req.target_kind = sig.target_kind;
    req.signature_flags = sig.flags;
    req.key_flags = key.flags;
    req.key_id = key.key_id;
    req.created_unix = sig.created_unix;
    req.key_bytes = ByteView(key.pubkey_bytes);
    req.message = ByteView(message);
    req.signature = ByteView(sig.signature_bytes);
    req.signed_digest = &section.signed_digest;
    const VerificationStatus status = verifier->verify(req);
    res.status = status;
    switch (status) {
      case VerificationStatus::kVerified:
        res.detail = "cryptographic verification succeeded";
        report.any_verified = true;
        break;
      case VerificationStatus::kUnsupported:
        res.detail = "algorithm/target unsupported by verifier";
        report.has_unsupported = true;
        break;
      case VerificationStatus::kInvalid:
        res.detail = "signature verification failed";
        report.has_invalid = true;
        break;
      case VerificationStatus::kNoVerifier:
        res.detail = "verifier reported no backend";
        report.has_no_verifier = true;
        break;
      case VerificationStatus::kUntrustedKey:
        res.detail = "verifier rejected key trust";
        report.has_untrusted = true;
        trusted_ok = false;
        break;
    }
    report.results.push_back(std::move(res));
  }
  report.trusted_ok = trusted_ok;
  report.all_verified = report.binding_ok && digest_ok && trusted_ok &&
                        report.any_verified && !report.has_invalid &&
                        !report.has_unsupported && !report.has_no_verifier &&
                        !report.has_untrusted &&
                        report.results.size() == section.signatures.size();
  if (report.all_verified) {
    for (const SignatureVerificationResult& r : report.results) {
      if (r.status != VerificationStatus::kVerified) {
        report.all_verified = false;
        break;
      }
    }
  }
  return true;
}

}  // namespace v3
}  // namespace qbin
