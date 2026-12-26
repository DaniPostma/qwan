// SPDX-License-Identifier: MIT
//
// QWAN qbin v2 I/O — streaming writer implementation (A03).

#include "writer.hpp"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <limits>
#include <new>
#include <memory>
#include <string>
#include <utility>
#include <vector>

namespace qbin {
namespace io {
namespace {

// ---------------------------------------------------------------------------
// Output sinks
// ---------------------------------------------------------------------------

class Sink {
 public:
  virtual ~Sink() = default;
  virtual void write_at(uint64_t offset, ByteSpan data) = 0;
  virtual uint32_t crc32c_range(uint64_t offset, uint64_t len) = 0;
  // Commits (`ok == true`) or aborts (`ok == false`) the target. Must be
  // idempotent; destructors call finish(false) when still open.
  virtual void finish(bool ok) = 0;
  virtual ByteSpan memory_span() const = 0;
};

class MemorySink : public Sink {
 public:
  void write_at(uint64_t offset, ByteSpan data) override {
    if (data.empty()) return;
    if (offset > static_cast<uint64_t>(std::numeric_limits<std::size_t>::max()) ||
        data.size() >
            std::numeric_limits<std::size_t>::max() -
                static_cast<std::size_t>(offset)) {
      fail(ErrorCode::LimitExceeded, "memory sink offset/size overflow");
    }
    const std::size_t off = static_cast<std::size_t>(offset);
    const std::size_t end = off + data.size();
    if (buf_.size() < end) buf_.resize(end, 0);
    std::memcpy(buf_.data() + off, data.data(), data.size());
  }

  uint32_t crc32c_range(uint64_t offset, uint64_t len) override {
    if (offset > static_cast<uint64_t>(buf_.size()) ||
        len > static_cast<uint64_t>(buf_.size()) - offset) {
      fail(ErrorCode::BoundsError, "crc range outside memory sink");
    }
    return crc32c(buf_.data() + static_cast<std::size_t>(offset),
                  static_cast<std::size_t>(len));
  }

  void finish(bool /*ok*/) override {}
  ByteSpan memory_span() const override { return ByteSpan(buf_); }

 private:
  std::vector<uint8_t> buf_;
};

uint64_t unique_temp_counter() {
  static std::atomic<uint64_t> counter{0};
  return counter.fetch_add(1, std::memory_order_relaxed);
}

std::string make_temp_path(const std::string& target) {
  const uint64_t tick = static_cast<uint64_t>(
      std::chrono::steady_clock::now().time_since_epoch().count());
  return target + ".qbin-tmp-" + std::to_string(tick) + "-" +
         std::to_string(unique_temp_counter());
}

class FileSink : public Sink {
 public:
  FileSink(const std::string& path, bool atomic) : path_(path), atomic_(atomic) {
    actual_path_ = atomic_ ? make_temp_path(path_) : path_;
    out_.open(actual_path_, std::ios::binary | std::ios::trunc);
    if (!out_.is_open()) {
      if (atomic_) std::remove(actual_path_.c_str());
      fail(ErrorCode::IoError, "cannot open output file: " + actual_path_);
    }
  }

  ~FileSink() override {
    if (!finished_ && out_.is_open()) {
      out_.close();
      out_.clear();
      if (atomic_) {
        std::remove(actual_path_.c_str());
      } else {
        std::remove(actual_path_.c_str());
      }
    }
  }

  void write_at(uint64_t offset, ByteSpan data) override {
    if (finished_) {
      fail(ErrorCode::InvalidState, "write to finished file sink");
    }
    if (data.empty()) return;
    if (offset >
        static_cast<uint64_t>(std::numeric_limits<std::streamoff>::max())) {
      fail(ErrorCode::LimitExceeded, "file offset exceeds streamoff range");
    }
    constexpr std::size_t kChunk = 1u << 30;
    std::size_t written = 0;
    while (written < data.size()) {
      const std::size_t n = std::min(kChunk, data.size() - written);
      const uint64_t pos = offset + static_cast<uint64_t>(written);
      if (pos >
          static_cast<uint64_t>(std::numeric_limits<std::streamoff>::max())) {
        fail(ErrorCode::LimitExceeded, "file offset exceeds streamoff range");
      }
      out_.clear();
      out_.seekp(static_cast<std::streamoff>(pos), std::ios::beg);
      if (!out_) {
        fail(ErrorCode::IoError, "seek failed on output file: " + actual_path_);
      }
      out_.write(reinterpret_cast<const char*>(data.data() + written),
                 static_cast<std::streamsize>(n));
      if (!out_) {
        fail(ErrorCode::IoError, "write failed on output file: " + actual_path_);
      }
      written += n;
    }
  }

  uint32_t crc32c_range(uint64_t offset, uint64_t len) override {
    out_.flush();
    if (!out_) {
      fail(ErrorCode::IoError, "flush failed on output file: " + actual_path_);
    }
    std::ifstream in(actual_path_, std::ios::binary);
    if (!in.is_open()) {
      fail(ErrorCode::IoError, "cannot reopen output file for checksum: " +
                                   actual_path_);
    }
    if (offset >
        static_cast<uint64_t>(std::numeric_limits<std::streamoff>::max())) {
      fail(ErrorCode::LimitExceeded, "checksum offset exceeds streamoff range");
    }
    in.seekg(static_cast<std::streamoff>(offset), std::ios::beg);
    if (!in) fail(ErrorCode::IoError, "seek failed while checksumming output");
    Crc32c crc;
    uint8_t buffer[64 * 1024];
    uint64_t remaining = len;
    while (remaining > 0) {
      const std::size_t want = static_cast<std::size_t>(
          std::min<uint64_t>(remaining, sizeof(buffer)));
      in.read(reinterpret_cast<char*>(buffer),
              static_cast<std::streamsize>(want));
      const std::streamsize got = in.gcount();
      if (got <= 0 || static_cast<std::size_t>(got) != want) {
        fail(ErrorCode::IoError, "short read while checksumming output file");
      }
      crc.update(buffer, want);
      remaining -= want;
    }
    return crc.value();
  }

  void finish(bool ok) override {
    if (finished_) return;
    finished_ = true;
    if (out_.is_open()) {
      out_.flush();
      const bool flush_ok = static_cast<bool>(out_);
      out_.close();
      if (!flush_ok && ok) {
        if (atomic_) std::remove(actual_path_.c_str());
        fail(ErrorCode::IoError, "flush failed before committing file: " +
                                     actual_path_);
      }
    }
    if (ok) {
      if (atomic_) {
        if (std::rename(actual_path_.c_str(), path_.c_str()) != 0) {
          std::remove(actual_path_.c_str());
          fail(ErrorCode::IoError, "atomic rename failed: " + actual_path_ +
                                       " -> " + path_);
        }
      }
    } else {
      std::remove(actual_path_.c_str());
    }
  }

  ByteSpan memory_span() const override {
    fail(ErrorCode::InvalidState, "file sink has no memory image");
  }

 private:
  std::string path_;
  std::string actual_path_;
  bool atomic_ = true;
  bool finished_ = false;
  std::ofstream out_;
};

void write_bytes_file(const std::string& path, ByteSpan bytes, bool atomic) {
  const std::string actual = atomic ? make_temp_path(path) : path;
  {
    std::ofstream out(actual, std::ios::binary | std::ios::trunc);
    if (!out.is_open()) {
      if (atomic) std::remove(actual.c_str());
      fail(ErrorCode::IoError, "cannot open file for writing: " + actual);
    }
    if (!bytes.empty()) {
      out.write(reinterpret_cast<const char*>(bytes.data()),
                static_cast<std::streamsize>(bytes.size()));
    }
    out.flush();
    if (!out) {
      out.close();
      if (atomic) std::remove(actual.c_str());
      fail(ErrorCode::IoError, "write failed for file: " + actual);
    }
    out.close();
    if (!out) {
      if (atomic) std::remove(actual.c_str());
      fail(ErrorCode::IoError, "close failed for file: " + actual);
    }
  }
  if (atomic) {
    if (std::rename(actual.c_str(), path.c_str()) != 0) {
      std::remove(actual.c_str());
      fail(ErrorCode::IoError, "atomic rename failed: " + actual + " -> " + path);
    }
  }
}

}  // namespace

// ---------------------------------------------------------------------------
// Impl
// ---------------------------------------------------------------------------

struct QbinWriter::Impl {
  enum class Target { None, Memory, File };
  enum class Phase { Idle, Open, Streaming, Finalized };

  struct RuntimeSection {
    SectionSpec spec;
    std::vector<uint8_t> payload;
    bool has_payload = false;
    uint64_t offset = 0;
    uint64_t size = 0;
    uint32_t crc32c = 0;
    uint32_t crc32 = 0;
  };

  ~Impl() { abort_sink(); }

  [[noreturn]] void fail_now(ErrorCode code, const std::string& message) {
    status = Status::Error(code, message);
    throw QbinException(code, message);
  }

  void abort_sink() noexcept {
    if (sink) {
      try {
        sink->finish(false);
      } catch (...) {
        // Destructor/abort path must not throw.
      }
      sink.reset();
      mem = nullptr;
    }
  }

  void reset() {
    abort_sink();
    target = Target::None;
    phase = Phase::Idle;
    config = WriterConfig{};
    file_path.clear();
    file_atomic = true;
    sections.clear();
    next_to_write = 0;
    layout_committed = false;
    first_section_offset = 0;
    written_end = 0;
    open_index = -1;
    open_offset = 0;
    open_size = 0;
    open_crc32c.reset();
    open_crc32.reset();
    status = Status::Ok();
  }

  void validate_config(WriterConfig& cfg) {
    if (cfg.version_major != 2 || cfg.version_minor != 0) {
      fail_now(ErrorCode::UnsupportedVersion,
               "writer supports only qbin v2.0 (requested " +
                   std::to_string(cfg.version_major) + "." +
                   std::to_string(cfg.version_minor) + ")");
    }
    if ((cfg.flags & ~kHeaderFlagsKnownMask) != 0) {
      fail_now(ErrorCode::InvalidArgument,
               "unknown reserved bit set in header flags");
    }
    cfg.flags |= kHeaderFlagsRequiredMask;
    if ((cfg.feature_bits & ~kFeatureBitsKnownMask) != 0) {
      fail_now(ErrorCode::InvalidArgument,
               "reserved feature_bits (bits 8..63) must be zero");
    }
  }

  void validate_section_spec(SectionSpec& spec) {
    if (phase != Phase::Open) {
      fail_now(ErrorCode::InvalidState,
               "sections must be declared before payload writing starts");
    }
    if (spec.id == 0) {
      fail_now(ErrorCode::InvalidArgument, "section id 0 is reserved");
    }
    if (spec.kind == 0) {
      spec.kind = kind_for_section_id(spec.id);
    }
    if (!is_known_section_kind(spec.kind)) {
      fail_now(ErrorCode::InvalidArgument,
               "unknown section kind " + std::to_string(spec.kind));
    }
    const uint16_t expected_kind = kind_for_section_id(spec.id);
    if (expected_kind != 0 && spec.kind != expected_kind) {
      fail_now(ErrorCode::InvalidArgument,
               "section " + std::to_string(spec.id) + " requires kind " +
                   std::to_string(expected_kind));
    }
    if ((spec.flags & ~kSectionFlagsKnownMask) != 0) {
      fail_now(ErrorCode::InvalidArgument,
               "unknown section flag bits (only REQUIRED/BLOB may be set)");
    }
    if (!is_power_of_two(spec.alignment) ||
        spec.alignment < kMinSectionAlignment || spec.alignment > (1u << 31)) {
      fail_now(ErrorCode::AlignmentError,
               "section alignment must be a power of two in [64, 2^31]");
    }
    if (spec.payload_version == 0) {
      fail_now(ErrorCode::InvalidArgument, "payload_version must be >= 1");
    }
    const uint32_t max_version = max_payload_version_for_id(spec.id);
    if (max_version != 0 && spec.payload_version > max_version) {
      fail_now(ErrorCode::UnsupportedVersion,
               "payload_version exceeds v2.0 schema for section " +
                   std::to_string(spec.id));
    }
    if (sections.size() >= kMaxSections) {
      fail_now(ErrorCode::LimitExceeded,
               "section count exceeds 4096 (kMaxSections)");
    }
    if (!sections.empty()) {
      const uint32_t last_id = sections.back().spec.id;
      if (spec.id == last_id) {
        fail_now(ErrorCode::DuplicateSection,
                 "duplicate section id " + std::to_string(spec.id));
      }
      if (spec.id < last_id) {
        fail_now(ErrorCode::InvalidArgument,
                 "sections must be added in strictly ascending id order (" +
                     std::to_string(spec.id) + " after " +
                     std::to_string(last_id) + ")");
      }
    }
  }

  void commit_layout() {
    if (layout_committed) return;
    if (sections.size() > kMaxSections) {
      fail_now(ErrorCode::LimitExceeded, "too many sections");
    }
    const uint64_t directory_size =
        static_cast<uint64_t>(sections.size()) * kDirectoryEntrySize;
    first_section_offset = align64(kHeaderSize + directory_size);
    layout_committed = true;
    written_end = first_section_offset;
  }

  void write_gap(uint64_t from, uint64_t to) {
    if (to < from) {
      fail_now(ErrorCode::InvalidState, "internal gap underflow");
    }
    if (to == from) return;
    static const std::vector<uint8_t> zeros(64 * 1024, 0);
    uint64_t pos = from;
    while (pos < to) {
      const uint64_t remaining = to - pos;
      const std::size_t chunk = static_cast<std::size_t>(
          std::min<uint64_t>(remaining, zeros.size()));
      sink->write_at(pos, ByteSpan(zeros.data(), chunk));
      pos += chunk;
    }
  }

  uint64_t section_alignment(const SectionSpec& spec) const {
    return std::max<uint64_t>(kMinSectionAlignment, spec.alignment);
  }

  void flush_buffered_section(std::size_t idx) {
    RuntimeSection& s = sections[idx];
    if (!s.has_payload) {
      fail_now(ErrorCode::InvalidState,
               "section " + std::to_string(s.spec.id) +
                   " has no payload; stream it with begin_section/write/end");
    }
    if (s.spec.expected_size != std::numeric_limits<uint64_t>::max() &&
        s.spec.expected_size != static_cast<uint64_t>(s.payload.size())) {
      fail_now(ErrorCode::InvalidArgument,
               "section " + std::to_string(s.spec.id) +
                   " payload size does not match expected_size");
    }
    commit_layout();
    const uint64_t align = section_alignment(s.spec);
    const uint64_t offset = align_up(written_end, align);
    if (offset < written_end) {
      fail_now(ErrorCode::BufferOverflow, "section offset overflow");
    }
    write_gap(written_end, offset);
    if (!s.payload.empty()) {
      sink->write_at(offset, ByteSpan(s.payload));
    }
    const uint32_t c32c = crc32c(s.payload.data(), s.payload.size());
    const uint32_t c32 = crc32(s.payload.data(), s.payload.size());
    s.offset = offset;
    s.size = static_cast<uint64_t>(s.payload.size());
    s.crc32c = c32c;
    s.crc32 = c32;
    if (s.size > std::numeric_limits<uint64_t>::max() - offset) {
      fail_now(ErrorCode::BufferOverflow, "section end overflow");
    }
    written_end = offset + s.size;
    next_to_write = idx + 1;
    // Release buffered bytes once written (keeps peak memory lower when a
    // streaming section follows).  Payload is no longer needed after finalize.
    std::vector<uint8_t>().swap(s.payload);
    s.has_payload = false;
  }

  void flush_buffered_before(std::size_t target_idx) {
    while (next_to_write < target_idx) {
      flush_buffered_section(next_to_write);
    }
  }

  void require_open_section_close() {
    if (open_index >= 0) {
      fail_now(ErrorCode::InvalidState,
               "a streamed section is still open; call end_section() first");
    }
  }

  void finalize_impl() {
    if (phase != Phase::Open && phase != Phase::Streaming) {
      fail_now(ErrorCode::InvalidState,
               "writer is not open or has already been finalized");
    }
    require_open_section_close();
    commit_layout();
    while (next_to_write < sections.size()) {
      flush_buffered_section(next_to_write);
    }
    const uint64_t footer_offset =
        sections.empty() ? first_section_offset : align64(written_end);
    write_gap(written_end, footer_offset);

    // Directory.
    const std::size_t dir_size = sections.size() * kDirectoryEntrySize;
    std::vector<uint8_t> directory(dir_size, 0);
    for (std::size_t i = 0; i < sections.size(); ++i) {
      const RuntimeSection& s = sections[i];
      SectionEntry e;
      e.id = s.spec.id;
      e.kind = s.spec.kind;
      e.flags = s.spec.flags;
      e.offset = s.offset;
      e.size = s.size;
      e.count = s.spec.count;
      e.crc32c = s.crc32c;
      e.crc32 = s.crc32;
      e.alignment = s.spec.alignment;
      e.payload_version = s.spec.payload_version;
      e.reserved0 = 0;
      e.reserved1 = 0;
      encode_section_entry(e, directory.data() + i * kDirectoryEntrySize);
    }
    const uint32_t directory_crc =
        crc32c(directory.data(), directory.size());

    // Header.
    Header h;
    h.version_major = config.version_major;
    h.version_minor = config.version_minor;
    h.header_size = kHeaderSize;
    h.section_count = static_cast<uint32_t>(sections.size());
    h.flags = config.flags;
    h.checksum_alg = kChecksumAlgCrc32c;
    h.directory_offset = kHeaderSize;
    h.directory_size = static_cast<uint64_t>(dir_size);
    h.directory_crc32c = directory_crc;
    h.reserved0 = 0;
    h.file_size = footer_offset + kFooterSize;
    h.footer_offset = footer_offset;
    h.created_unix = config.created_unix;
    uint64_t feature_bits = 0;
    if (config.derive_feature_bits) {
      for (const RuntimeSection& s : sections) {
        feature_bits |= feature_bit_for_kind(s.spec.kind);
      }
      feature_bits |= (config.feature_bits & kFeatureBitsKnownMask);
    } else {
      feature_bits = config.feature_bits;
    }
    h.feature_bits = feature_bits;
    h.first_section_offset = first_section_offset;
    h.reserved1 = 0;
    h.reserved2 = 0;
    h.reserved3 = 0;
    h.reserved4 = 0;
    uint8_t header_bytes[kHeaderSize];
    h.header_crc32c = encode_header(h, header_bytes);

    // Fill the gap between directory and first section with zeros, then write
    // header + directory (fixed-point patch after layout was determined).
    if (first_section_offset > h.directory_offset + dir_size) {
      write_gap(h.directory_offset + dir_size, first_section_offset);
    }
    sink->write_at(0, ByteSpan(header_bytes, kHeaderSize));
    if (!directory.empty()) {
      sink->write_at(kHeaderSize, ByteSpan(directory));
    }

    // file_crc32c covers [0, footer_offset).
    uint32_t file_crc = 0;
    try {
      file_crc = sink->crc32c_range(0, footer_offset);
    } catch (const QbinException& e) {
      fail_now(e.code(), e.what());
    } catch (const std::exception& e) {
      fail_now(ErrorCode::IoError, e.what());
    }

    // Footer.
    Footer f;
    f.footer_size = kFooterSize;
    f.checksum_alg = kChecksumAlgCrc32c;
    f.directory_offset = kHeaderSize;
    f.directory_size = static_cast<uint64_t>(dir_size);
    f.directory_crc32c = directory_crc;
    f.footer_crc32c = 0;
    f.file_size = h.file_size;
    f.file_crc32c = file_crc;
    f.reserved = 0;
    uint8_t footer_bytes[kFooterSize];
    f.footer_crc32c = encode_footer(f, footer_bytes);
    sink->write_at(footer_offset, ByteSpan(footer_bytes, kFooterSize));

    try {
      sink->finish(true);
    } catch (const QbinException& e) {
      status = Status::Error(e.code(), e.what());
      throw;
    } catch (const std::exception& e) {
      fail_now(ErrorCode::IoError, e.what());
    }
    phase = Phase::Finalized;
    status = Status::Ok();
  }

  Target target = Target::None;
  Phase phase = Phase::Idle;
  std::unique_ptr<Sink> sink;
  MemorySink* mem = nullptr;
  WriterConfig config;
  std::string file_path;
  bool file_atomic = true;
  std::vector<RuntimeSection> sections;
  std::size_t next_to_write = 0;
  bool layout_committed = false;
  uint64_t first_section_offset = 0;
  uint64_t written_end = 0;
  int open_index = -1;
  uint64_t open_offset = 0;
  uint64_t open_size = 0;
  Crc32c open_crc32c;
  Crc32 open_crc32;
  Status status = Status::Ok();
};

// ---------------------------------------------------------------------------
// QbinWriter public API
// ---------------------------------------------------------------------------

QbinWriter::QbinWriter() : impl_(new Impl()) {}
QbinWriter::~QbinWriter() = default;
QbinWriter::QbinWriter(QbinWriter&&) noexcept = default;
QbinWriter& QbinWriter::operator=(QbinWriter&&) noexcept = default;

void QbinWriter::begin(const WriterConfig& config) {
  if (!impl_) fail(ErrorCode::InvalidState, "operation on moved-from QbinWriter");
  Impl& d = *impl_;
  d.reset();
  WriterConfig cfg = config;
  d.validate_config(cfg);
  try {
    auto memory = std::make_unique<MemorySink>();
    d.mem = memory.get();
    d.sink = std::move(memory);
  } catch (const std::bad_alloc&) {
    d.fail_now(ErrorCode::OutOfMemory, "cannot allocate memory sink");
  }
  d.config = cfg;
  d.target = Impl::Target::Memory;
  d.phase = Impl::Phase::Open;
}

void QbinWriter::begin(const HeaderParams& header, Version version,
                       uint32_t flags) {
  WriterConfig cfg;
  cfg.version_major = version.major;
  cfg.version_minor = version.minor;
  cfg.flags = flags;
  cfg.created_unix = header.created_unix;
  cfg.feature_bits = header.feature_bits;
  cfg.derive_feature_bits = header.derive_feature_bits;
  begin(cfg);
}

void QbinWriter::begin_file(const std::string& path, bool atomic_replace,
                            const WriterConfig& config) {
  if (!impl_) fail(ErrorCode::InvalidState, "operation on moved-from QbinWriter");
  Impl& d = *impl_;
  d.reset();
  WriterConfig cfg = config;
  d.validate_config(cfg);
  try {
    d.sink = std::make_unique<FileSink>(path, atomic_replace);
  } catch (const QbinException& e) {
    d.status = Status::Error(e.code(), e.what());
    throw;
  } catch (const std::exception& e) {
    d.fail_now(ErrorCode::IoError, e.what());
  }
  d.mem = nullptr;
  d.config = cfg;
  d.file_path = path;
  d.file_atomic = atomic_replace;
  d.target = Impl::Target::File;
  d.phase = Impl::Phase::Open;
}

void QbinWriter::begin_file(const std::string& path, bool atomic_replace,
                            const HeaderParams& header, Version version,
                            uint32_t flags) {
  WriterConfig cfg;
  cfg.version_major = version.major;
  cfg.version_minor = version.minor;
  cfg.flags = flags;
  cfg.created_unix = header.created_unix;
  cfg.feature_bits = header.feature_bits;
  cfg.derive_feature_bits = header.derive_feature_bits;
  begin_file(path, atomic_replace, cfg);
}

void QbinWriter::declare_section(const SectionSpec& spec) {
  if (!impl_) fail(ErrorCode::InvalidState, "operation on moved-from QbinWriter");
  Impl& d = *impl_;
  SectionSpec normalized = spec;
  d.validate_section_spec(normalized);
  Impl::RuntimeSection rs;
  rs.spec = normalized;
  d.sections.push_back(std::move(rs));
}

void QbinWriter::append_section(const SectionSpec& spec, ByteSpan payload) {
  if (!impl_) fail(ErrorCode::InvalidState, "operation on moved-from QbinWriter");
  Impl& d = *impl_;
  SectionSpec normalized = spec;
  d.validate_section_spec(normalized);
  if (normalized.expected_size != std::numeric_limits<uint64_t>::max() &&
      normalized.expected_size != static_cast<uint64_t>(payload.size())) {
    d.fail_now(ErrorCode::InvalidArgument,
               "section " + std::to_string(normalized.id) +
                   " payload size does not match expected_size");
  }
  Impl::RuntimeSection rs;
  rs.spec = normalized;
  try {
    rs.payload.assign(payload.begin(), payload.end());
    rs.has_payload = true;
    d.sections.push_back(std::move(rs));
  } catch (const std::bad_alloc&) {
    d.fail_now(ErrorCode::OutOfMemory, "cannot buffer section payload");
  }
}

void QbinWriter::append_blob_section(const SectionSpec& spec, ByteSpan payload) {
  SectionSpec s = spec;
  s.flags |= kSectionFlagBlob;
  s.count = 0;
  append_section(s, payload);
}

void QbinWriter::append_string_section(const SectionSpec& spec,
                                       const std::vector<std::string>& strings) {
  if (!impl_) fail(ErrorCode::InvalidState, "operation on moved-from QbinWriter");
  Impl& d = *impl_;
  SectionSpec s = spec;
  s.flags |= kSectionFlagBlob;
  s.count = 0;
  if (s.kind == 0) s.kind = kind_for_section_id(s.id);

  std::vector<std::string> sorted = strings;
  std::sort(sorted.begin(), sorted.end(),
            [](const std::string& a, const std::string& b) {
              const std::size_t n = std::min(a.size(), b.size());
              const int cmp =
                  n == 0 ? 0 : std::memcmp(a.data(), b.data(), n);
              if (cmp != 0) return cmp < 0;
              return a.size() < b.size();
            });
  sorted.erase(std::unique(sorted.begin(), sorted.end()), sorted.end());
  if (sorted.size() > std::numeric_limits<uint32_t>::max()) {
    d.fail_now(ErrorCode::LimitExceeded, "too many strings in string pool");
  }
  const uint64_t count = static_cast<uint64_t>(sorted.size());
  const uint64_t entries_bytes =
      checked_mul_u64(count, kStringPoolEntrySize, ErrorCode::LimitExceeded,
                      "string pool entries");
  const uint64_t data_offset =
      align64(kStringPoolHeaderSize + entries_bytes);

  uint64_t data_size = 0;
  for (const std::string& str : sorted) {
    if (str.size() > std::numeric_limits<uint32_t>::max() ||
        data_size > std::numeric_limits<uint32_t>::max() - str.size()) {
      d.fail_now(ErrorCode::LimitExceeded,
                 "string pool data exceeds 32-bit offset/length layout");
    }
    data_size += static_cast<uint64_t>(str.size());
  }
  const uint64_t total_size = data_offset + data_size;
  if (total_size >
      static_cast<uint64_t>(std::numeric_limits<std::size_t>::max())) {
    d.fail_now(ErrorCode::LimitExceeded, "string pool too large for host");
  }

  std::vector<uint8_t> payload(static_cast<std::size_t>(total_size), 0);
  StringPoolHeader hdr;
  hdr.magic = kStringPoolMagic;
  hdr.count = static_cast<uint32_t>(count);
  hdr.entry_size = kStringPoolEntrySize;
  hdr.flags = 0;
  hdr.data_offset = data_offset;
  hdr.data_size = data_size;
  encode_string_pool_header(hdr, payload.data());

  uint64_t off = 0;
  for (std::size_t i = 0; i < sorted.size(); ++i) {
    const std::string& str = sorted[i];
    StringPoolEntry e;
    e.offset = static_cast<uint32_t>(off);
    e.length = static_cast<uint32_t>(str.size());
    e.hash32 = crc32c(reinterpret_cast<const uint8_t*>(str.data()), str.size());
    e.reserved = 0;
    encode_string_pool_entry(e, payload.data() + kStringPoolHeaderSize +
                                     i * kStringPoolEntrySize);
    if (!str.empty()) {
      std::memcpy(payload.data() + data_offset + off, str.data(), str.size());
    }
    off += str.size();
  }
  append_section(s, ByteSpan(payload));
}

std::vector<uint64_t> QbinWriter::append_tensor_section(
    const SectionSpec& spec, const std::vector<TensorBlob>& tensors) {
  if (!impl_) fail(ErrorCode::InvalidState, "operation on moved-from QbinWriter");
  Impl& d = *impl_;
  SectionSpec s = spec;
  s.flags |= kSectionFlagBlob;
  s.count = 0;

  std::vector<uint8_t> payload;
  std::vector<uint64_t> offsets;
  offsets.reserve(tensors.size());
  for (const TensorBlob& t : tensors) {
    const uint64_t start = align64(static_cast<uint64_t>(payload.size()));
    if (start < payload.size()) {
      d.fail_now(ErrorCode::BufferOverflow, "tensor section size overflow");
    }
    if (start > payload.size()) {
      payload.resize(static_cast<std::size_t>(start), 0);
    }
    offsets.push_back(start);
    try {
      payload.insert(payload.end(), t.data.begin(), t.data.end());
    } catch (const std::bad_alloc&) {
      d.fail_now(ErrorCode::OutOfMemory, "cannot buffer tensor section");
    }
  }
  append_section(s, ByteSpan(payload));
  return offsets;
}

void QbinWriter::begin_section(uint32_t id) {
  if (!impl_) fail(ErrorCode::InvalidState, "operation on moved-from QbinWriter");
  Impl& d = *impl_;
  if (d.phase != Impl::Phase::Open && d.phase != Impl::Phase::Streaming) {
    d.fail_now(ErrorCode::InvalidState,
               "writer is not open or has already been finalized");
  }
  if (d.open_index >= 0) {
    d.fail_now(ErrorCode::InvalidState,
               "another section is currently open; call end_section() first");
  }
  d.commit_layout();
  std::size_t idx = d.sections.size();
  for (std::size_t i = 0; i < d.sections.size(); ++i) {
    if (d.sections[i].spec.id == id) {
      idx = i;
      break;
    }
  }
  if (idx == d.sections.size()) {
    d.fail_now(ErrorCode::NotFound,
               "section " + std::to_string(id) +
                   " was not declared before begin_section()");
  }
  if (idx < d.next_to_write) {
    d.fail_now(ErrorCode::InvalidState,
               "section " + std::to_string(id) + " was already written");
  }
  if (d.sections[idx].has_payload) {
    d.fail_now(ErrorCode::InvalidState,
               "section " + std::to_string(id) +
                   " already has a buffered payload");
  }
  d.flush_buffered_before(idx);
  if (d.next_to_write != idx) {
    d.fail_now(ErrorCode::InvalidState,
               "sections must be written in ascending id order");
  }
  const uint64_t align = d.section_alignment(d.sections[idx].spec);
  const uint64_t offset = align_up(d.written_end, align);
  if (offset < d.written_end) {
    d.fail_now(ErrorCode::BufferOverflow, "section offset overflow");
  }
  d.write_gap(d.written_end, offset);
  d.open_index = static_cast<int>(idx);
  d.open_offset = offset;
  d.open_size = 0;
  d.open_crc32c.reset();
  d.open_crc32.reset();
  d.phase = Impl::Phase::Streaming;
}

void QbinWriter::write_section_bytes(ByteSpan bytes) {
  if (!impl_) fail(ErrorCode::InvalidState, "operation on moved-from QbinWriter");
  Impl& d = *impl_;
  if (d.open_index < 0) {
    d.fail_now(ErrorCode::InvalidState,
               "write_section_bytes() without an open section");
  }
  if (bytes.empty()) return;
  if (bytes.size() >
      std::numeric_limits<uint64_t>::max() - d.open_size) {
    d.fail_now(ErrorCode::BufferOverflow, "section payload size overflow");
  }
  const uint64_t abs_offset = d.open_offset + d.open_size;
  if (abs_offset < d.open_offset) {
    d.fail_now(ErrorCode::BufferOverflow, "section file offset overflow");
  }
  try {
    d.sink->write_at(abs_offset, bytes);
  } catch (const QbinException& e) {
    d.status = Status::Error(e.code(), e.what());
    throw;
  }
  d.open_crc32c.update(bytes);
  d.open_crc32.update(bytes);
  d.open_size += static_cast<uint64_t>(bytes.size());
}

void QbinWriter::end_section() {
  if (!impl_) fail(ErrorCode::InvalidState, "operation on moved-from QbinWriter");
  Impl& d = *impl_;
  if (d.open_index < 0) {
    d.fail_now(ErrorCode::InvalidState, "end_section() without open section");
  }
  Impl::RuntimeSection& s = d.sections[static_cast<std::size_t>(d.open_index)];
  if (s.spec.expected_size != std::numeric_limits<uint64_t>::max() &&
      s.spec.expected_size != d.open_size) {
    d.fail_now(ErrorCode::InvalidArgument,
               "section " + std::to_string(s.spec.id) +
                   " streamed size does not match expected_size");
  }
  if (d.open_size > std::numeric_limits<uint64_t>::max() - d.open_offset) {
    d.fail_now(ErrorCode::BufferOverflow, "section end overflow");
  }
  s.offset = d.open_offset;
  s.size = d.open_size;
  s.crc32c = d.open_crc32c.value();
  s.crc32 = d.open_crc32.value();
  s.has_payload = false;
  s.payload.clear();
  d.written_end = d.open_offset + d.open_size;
  d.next_to_write = static_cast<std::size_t>(d.open_index) + 1;
  d.open_index = -1;
  d.open_size = 0;
}

void QbinWriter::finalize() {
  if (!impl_) fail(ErrorCode::InvalidState, "operation on moved-from QbinWriter");
  Impl& d = *impl_;
  try {
    d.finalize_impl();
  } catch (const QbinException& e) {
    d.status = Status::Error(e.code(), e.what());
    throw;
  } catch (const std::bad_alloc&) {
    d.fail_now(ErrorCode::OutOfMemory, "out of memory during finalize");
  } catch (const std::exception& e) {
    d.fail_now(ErrorCode::IoError, e.what());
  }
}

bool QbinWriter::finalized() const noexcept {
  return impl_ && impl_->phase == Impl::Phase::Finalized;
}

bool QbinWriter::started() const noexcept {
  return impl_ && impl_->phase != Impl::Phase::Idle;
}

const Status& QbinWriter::status() const noexcept {
  static const Status kUnknown = Status::Error(ErrorCode::InvalidState,
                                               "moved-from writer");
  if (!impl_) return kUnknown;
  return impl_->status;
}

ByteSpan QbinWriter::data() const {
  if (!impl_) fail(ErrorCode::InvalidState, "moved-from writer");
  Impl& d = *impl_;
  if (d.phase != Impl::Phase::Finalized || d.target != Impl::Target::Memory ||
      d.mem == nullptr) {
    fail(ErrorCode::InvalidState,
         "data() requires a finalized in-memory writer target");
  }
  return d.mem->memory_span();
}

void QbinWriter::save_to_file(const std::string& path, bool atomic_replace) const {
  if (!impl_) fail(ErrorCode::InvalidState, "moved-from writer");
  Impl& d = *impl_;
  if (d.phase != Impl::Phase::Finalized ||
      d.target != Impl::Target::Memory || d.mem == nullptr) {
    fail(ErrorCode::InvalidState,
         "save_to_file() requires a finalized in-memory writer target");
  }
  write_bytes_file(path, d.mem->memory_span(), atomic_replace);
}

void QbinWriter::reset() {
  if (impl_) impl_->reset();
}

}  // namespace io
}  // namespace qbin
