// SPDX-License-Identifier: MIT
//
// QWAN qbin v3 integrity and signing sections (Run 3, A25).
//
// Normative layouts follow docs/spec/qbin-v3.md section 21:
//   * section 6 IntegrityManifest: ManifestHeader 48 B + ManifestEntryRec
//     96 B each (magic "QIMH");
//   * section 7 Signatures: SignaturesHeader 64 B + SignatureKeyRec 64 B +
//     SignatureRec 64 B + 8-byte-aligned key/signature blobs (magic "QSIG").
//
// SHA-256 (FIPS 180-4), CRC32C and CRC32 are implemented here. Cryptographic
// signature algorithms are never implemented or assumed: verification is
// delegated to a real SignatureVerifier supplied by the caller. A missing
// verifier, unsupported algorithm or untrusted key never yields Verified.

#ifndef QWAN_QBIN_V3_INTEGRITY_HPP
#define QWAN_QBIN_V3_INTEGRITY_HPP

#include "wire.hpp"

#include <array>
#include <cstdint>
#include <functional>
#include <string>
#include <vector>

namespace qbin {
namespace v3 {

// ---------------------------------------------------------------------------
// SHA-256 (FIPS 180-4)
// ---------------------------------------------------------------------------

struct Sha256Digest {
  std::array<uint8_t, 32> bytes{};

  bool operator==(const Sha256Digest& other) const noexcept {
    return bytes == other.bytes;
  }
  bool operator!=(const Sha256Digest& other) const noexcept {
    return !(*this == other);
  }
};

class Sha256 {
 public:
  Sha256() noexcept { reset(); }
  void reset() noexcept;
  void update(const void* data, size_t size) noexcept;
  void update(ByteView view) noexcept { update(view.data, view.size); }
  Sha256Digest finish() noexcept;

 private:
  void transform(const uint8_t block[64]) noexcept;
  uint32_t state_[8];
  uint64_t total_bytes_;
  uint8_t buffer_[64];
  size_t buffer_len_;
};

Sha256Digest sha256_bytes(const void* data, size_t size) noexcept;
inline Sha256Digest sha256_bytes(ByteView v) noexcept {
  return sha256_bytes(v.data, v.size);
}
std::string sha256_hex(const Sha256Digest& digest);

// ---------------------------------------------------------------------------
// IntegrityManifest (section 6)
// ---------------------------------------------------------------------------

constexpr uint32_t kManifestHeaderSize = 48;
constexpr uint32_t kManifestEntrySize = 96;
constexpr uint32_t kManifestEntriesOffset = 48;
constexpr uint16_t kManifestHashAlgSha256 = 1;
constexpr uint16_t kManifestFlagCoversAllSections = 1u << 0;
constexpr uint16_t kManifestFlagCoversFileAnchor = 1u << 1;
constexpr uint16_t kManifestFlagCanonicalRanges = 1u << 2;
constexpr uint16_t kManifestFlagVerifiedByWriter = 1u << 3;
constexpr uint16_t kManifestFlagsKnownMask = 0x000Fu;

constexpr uint16_t kManifestKindFullSection = 0;
constexpr uint16_t kManifestKindTensorData = 1;
constexpr uint16_t kManifestKindTensorScales = 2;
constexpr uint16_t kManifestKindTensorZeroPoints = 3;
constexpr uint16_t kManifestKindArbitraryBlob = 4;
constexpr uint16_t kManifestKindFileAnchor = 5;
constexpr uint16_t kManifestKindWholeFileContent = 6;
constexpr uint16_t kManifestSegmentKindMax = 6;

constexpr uint16_t kManifestEntryFlagOptional = 1u << 0;
constexpr uint16_t kManifestEntryFlagAnchor = 1u << 1;
constexpr uint16_t kManifestEntryFlagsKnownMask = 0x0003u;

struct ManifestEntryRec {
  uint32_t section_id = 0;       // directory section id or UINT32_MAX
  uint16_t segment_kind = 0;     // 0..6
  uint16_t flags = 0;            // bit0 optional, bit1 anchor
  uint32_t record_index = 0;     // tensor id for kinds 1-3, else 0
  uint64_t offset = 0;           // absolute file offset of hashed range
  uint64_t size = 0;             // hashed range length
  uint32_t section_crc32c = 0;   // CRC32C over hashed range
  Sha256Digest sha256{};
};

struct IntegrityManifest {
  uint16_t flags = 0;
  uint32_t directory_crc32c = 0;
  uint32_t file_crc32c = 0;
  uint64_t created_unix = 0;
  std::vector<ManifestEntryRec> entries;
};

struct IntegrityManifestHeaderValues {
  uint16_t flags = 0;
  uint32_t directory_crc32c = 0;
  uint32_t file_crc32c = 0;
  uint64_t created_unix = 0;
};

// Builds an entry record from actual bytes at an absolute file offset.
ManifestEntryRec make_manifest_entry(uint32_t section_id, uint16_t segment_kind,
                                     uint16_t flags, uint32_t record_index,
                                     uint64_t file_offset, ByteView bytes);

// Serializes and structurally validates a manifest. Entries are sorted by
// ascending (section_id, segment_kind, record_index, offset) as required by
// section 21.1. `directory_crc32c` / `file_crc32c` are copied into the header.
bool build_integrity_manifest(const IntegrityManifest& manifest,
                              std::vector<uint8_t>& payload,
                              std::string* error = nullptr);

// Parses a manifest payload and validates header/entry structure, ordering,
// reserved bits, and non-overlapping hashed ranges.
bool parse_integrity_manifest(ByteView payload, IntegrityManifest& out,
                              std::string* error = nullptr);

// Optional resolver for tenant-owned tensor region entries (segment kinds 1-3).
// Callback returns true and fills the expected owning section and section-
// relative offset/size for (tensor_id, segment_kind) when known.
struct ManifestTensorRegion {
  uint32_t section_id = 0;
  uint64_t offset_in_section = 0;
  uint64_t size = 0;
};
using ManifestTensorRegionResolver =
    std::function<bool(uint32_t tensor_id, uint16_t segment_kind,
                       ManifestTensorRegion& out)>;

struct ManifestVerifyContext {
  const std::vector<RawSection>* sections = nullptr;
  // Full file bytes may be empty when only section payloads are verifiable.
  ByteView file;
  uint64_t footer_offset = 0;
  uint64_t file_size = 0;
  ByteView header;     // [0, 128)
  ByteView directory;  // directory bytes at directory_offset
  uint64_t directory_offset = 128;
  uint32_t actual_directory_crc32c = 0;
  uint32_t actual_file_crc32c = 0;
  const ManifestTensorRegionResolver* tensor_resolver = nullptr;
};

struct ManifestVerificationReport {
  bool ok = false;
  bool header_ok = false;
  bool coverage_ok = false;
  bool anchors_ok = false;
  bool ranges_ok = false;
  bool hashes_ok = false;
  size_t entries_checked = 0;
  std::vector<std::string> issues;
};

// Validates every manifest entry against the supplied container view. A parse
// failure returns false and sets `error`; semantic mismatches return true with
// `report.ok == false` and details in `report.issues`.
bool verify_integrity_manifest(ByteView manifest_payload,
                               const ManifestVerifyContext& context,
                               bool require_full_coverage,
                               ManifestVerificationReport& report,
                               std::string* error = nullptr);

// ---------------------------------------------------------------------------
// Signatures (section 7)
// ---------------------------------------------------------------------------

constexpr uint32_t kSignaturesHeaderSize = 64;
constexpr uint32_t kSignatureKeySize = 64;
constexpr uint32_t kSignatureRecordSize = 64;
constexpr uint32_t kSignatureMaxKeys = 1024;
constexpr uint32_t kSignatureMaxSignatures = 4096;

constexpr uint16_t kSignaturesFlagManifestBound = 1u << 0;
constexpr uint16_t kSignaturesFlagFileAnchorBound = 1u << 1;
constexpr uint16_t kSignaturesFlagRequireTrustedKeys = 1u << 2;
constexpr uint16_t kSignaturesFlagsKnownMask = 0x0007u;

constexpr uint16_t kSignatureKeyFlagTrusted = 1u << 0;
constexpr uint16_t kSignatureKeyFlagEmbedded = 1u << 1;
constexpr uint16_t kSignatureKeyFlagSelfSigned = 1u << 2;
constexpr uint16_t kSignatureKeyFlagExpiredOk = 1u << 3;
constexpr uint16_t kSignatureKeyFlagsKnownMask = 0x000Fu;

constexpr uint16_t kSignatureFlagRequired = 1u << 0;
constexpr uint16_t kSignatureFlagVerifiedCached = 1u << 1;
constexpr uint16_t kSignatureFlagsKnownMask = 0x0003u;

constexpr uint16_t kSignatureTargetManifestDigest = 0;
constexpr uint16_t kSignatureTargetContainerAnchor = 1;
constexpr uint16_t kSignatureTargetReservedWholeFile = 2;
constexpr uint16_t kSignatureTargetCustomRange = 3;

enum class SignatureAlgorithm : uint16_t {
  kEd25519 = 1,
  kEcdsaP256Sha256 = 2,
  kRsaPssSha256 = 3,
  kCustom = 4,
};

constexpr uint16_t kSignatureAlgorithmMax = 4;

struct SignatureKeyRec {
  uint32_t key_id = 0;          // 1..key_count, sorted ascending
  uint16_t algorithm = 0;       // 1..4
  uint16_t flags = 0;           // bit0 trusted, bit1 embedded, bit2 self_signed,
                                // bit3 expired_ok_metadata
  uint64_t pubkey_offset = 0;   // section-relative, multiple of 8
  uint64_t pubkey_size = 0;     // > 0
  uint64_t created_unix = 0;
  uint64_t valid_from_unix = 0;
  uint64_t valid_until_unix = 0;
  uint32_t subject_str = 0;     // string id or 0
  std::vector<uint8_t> pubkey_bytes;
};

struct SignatureRec {
  uint32_t sig_id = 0;          // dense record index
  uint16_t algorithm = 0;       // matches referenced key
  uint16_t target_kind = 0;     // 0 manifest digest, 1 anchor, 3 custom range
  uint32_t key_id = 0;
  uint16_t flags = 0;           // bit0 required, bit1 verified_cached
  uint64_t sig_offset = 0;      // section-relative, multiple of 8
  uint64_t sig_size = 0;        // > 0
  uint64_t covered_offset = 0;  // kind 3 only
  uint64_t covered_size = 0;    // kind 3 only
  uint64_t created_unix = 0;
  std::vector<uint8_t> signature_bytes;
};

struct SignaturesSection {
  uint16_t flags = 0;
  Sha256Digest signed_digest{};
  std::vector<SignatureKeyRec> keys;
  std::vector<SignatureRec> signatures;
};

// Builds section 7 payload. Blobs are placed after the key/signature tables at
// 8-byte alignment; `.pubkey_offset`/`.sig_offset` inputs are recomputed.
bool build_signatures_section(const SignaturesSection& section,
                              std::vector<uint8_t>& payload,
                              std::string* error = nullptr);

bool parse_signatures_section(ByteView payload, SignaturesSection& out,
                              std::string* error = nullptr);

enum class VerificationStatus : uint32_t {
  kVerified = 0,
  kInvalid = 1,
  kUnsupported = 2,
  kNoVerifier = 3,
  kUntrustedKey = 4,
};

const char* verification_status_name(VerificationStatus status) noexcept;

struct SignatureVerifyRequest {
  uint16_t algorithm = 0;
  uint16_t target_kind = 0;
  uint16_t signature_flags = 0;
  uint16_t key_flags = 0;
  uint32_t key_id = 0;
  uint64_t created_unix = 0;
  ByteView key_bytes;
  ByteView message;
  ByteView signature;
  const Sha256Digest* signed_digest = nullptr;
};

// Implementations perform actual cryptography (e.g. Ed25519 via an external
// library). Returning kUnsupported for unknown/custom algorithms is expected.
class SignatureVerifier {
 public:
  virtual ~SignatureVerifier() = default;
  virtual VerificationStatus verify(const SignatureVerifyRequest& request) = 0;
};

// External trust policy consulted when require_trusted_keys is set.
class TrustedSignatureKeys {
 public:
  virtual ~TrustedSignatureKeys() = default;
  virtual bool is_trusted(const SignatureKeyRec& key) const = 0;
};

struct SignatureVerifyContext {
  bool have_directory_count = false;
  uint32_t directory_sig_count = 0;
  bool have_manifest_section = false;
  ByteView manifest_payload;       // section 6 payload
  ByteView header;                 // 128-byte v3 header
  ByteView directory;              // directory bytes
  bool have_file = false;
  ByteView file;                   // whole container bytes for kind 3
  uint64_t file_size = 0;
  uint64_t section7_offset = 0;    // absolute offset of section 7 payload
  uint64_t section7_size = 0;
  bool check_signed_digest = true;
  const TrustedSignatureKeys* trusted_keys = nullptr;
  const StringIdValidator* string_validator = nullptr;
};

struct SignatureVerificationResult {
  uint32_t sig_id = 0;
  uint32_t key_id = 0;
  uint16_t algorithm = 0;
  uint16_t target_kind = 0;
  VerificationStatus status = VerificationStatus::kNoVerifier;
  std::string detail;
};

struct SignatureVerificationReport {
  bool binding_ok = false;
  bool digest_ok = false;
  bool trusted_ok = false;
  bool all_verified = false;
  bool any_verified = false;
  bool has_invalid = false;
  bool has_unsupported = false;
  bool has_no_verifier = false;
  bool has_untrusted = false;
  std::vector<SignatureVerificationResult> results;
};

// Parses/validates section structure, binding digest, target ranges, trust
// policy, then invokes `verifier` for each signature. `verifier` may be null;
// that produces kNoVerifier and never a positive verification result.
bool verify_signatures_section(ByteView payload,
                               const SignatureVerifyContext& context,
                               SignatureVerifier* verifier,
                               SignatureVerificationReport& report,
                               std::string* error = nullptr);

// Builds the exact bytes signed by a signature record:
//   target_kind 0: the 32-byte section signed_digest
//   target_kind 1: header[0..128) || directory
//   target_kind 3: file[covered_offset .. covered_offset + covered_size)
// Also validates covered range rules for kind 3.
bool build_signature_message(const SignaturesSection& section,
                             const SignatureRec& record,
                             const SignatureVerifyContext& context,
                             std::vector<uint8_t>& message,
                             std::string* error = nullptr);

// Computes the expected section `signed_digest` from binding flags.
// manifest_bound: SHA-256(manifest_payload), else SHA-256(header || directory).
bool compute_signatures_signed_digest(uint16_t flags,
                                      ByteView manifest_payload,
                                      ByteView header,
                                      ByteView directory,
                                      Sha256Digest& out_digest,
                                      std::string* error = nullptr);

}  // namespace v3
}  // namespace qbin

#endif  // QWAN_QBIN_V3_INTEGRITY_HPP
