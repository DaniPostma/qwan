// SPDX-License-Identifier: MIT
//
// QWAN qbin v2 I/O — random-access reader implementation (A03).
//
// Physical backing:
//   * open_file(): POSIX mmap (PROT_READ, MAP_PRIVATE) when available; falls
//     back to reading the whole file into an owned buffer.
//   * open_memory(): borrows the caller's span (caller keeps it alive).
//   * open_owned_memory(): takes ownership of a moved vector.
// The file is never opened for writing and mapped bytes are never modified.

#include "reader.hpp"

#include <algorithm>
#include <cstdint>
#include <fstream>
#include <limits>
#include <new>
#include <memory>
#include <mutex>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

#if defined(__unix__) || defined(__APPLE__) || defined(__linux__)
#define QWAN_IO_HAVE_MMAP 1
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>
#else
#define QWAN_IO_HAVE_MMAP 0
#endif

namespace qbin {
namespace io {
namespace {

void read_file_buffered(const std::string& path, std::vector<uint8_t>& out) {
  std::ifstream in(path, std::ios::binary | std::ios::ate);
  if (!in.is_open()) {
    fail(ErrorCode::IoError, "cannot open qbin file: " + path);
  }
  const std::streamoff end = in.tellg();
  if (end < 0) {
    fail(ErrorCode::IoError, "cannot determine size of qbin file: " + path);
  }
  const uint64_t sz = static_cast<uint64_t>(end);
  if (sz > static_cast<uint64_t>(std::numeric_limits<std::size_t>::max())) {
    fail(ErrorCode::LimitExceeded, "qbin file is too large to map/read: " + path);
  }
  in.seekg(0, std::ios::beg);
  if (!in) {
    fail(ErrorCode::IoError, "cannot seek qbin file: " + path);
  }
  out.resize(static_cast<std::size_t>(sz));
  uint64_t done = 0;
  const uint64_t kChunk = 1ull << 30;
  while (done < sz) {
    const std::size_t n = static_cast<std::size_t>(
        std::min<uint64_t>(kChunk, sz - done));
    in.read(reinterpret_cast<char*>(out.data() + done),
            static_cast<std::streamsize>(n));
    if (in.gcount() != static_cast<std::streamsize>(n)) {
      fail(ErrorCode::IoError, "short read while loading qbin file: " + path);
    }
    done += n;
  }
}

}  // namespace

// ---------------------------------------------------------------------------
// Impl
// ---------------------------------------------------------------------------

struct QbinReader::Impl {
  enum class Backing { None, Borrowed, Owned, Mapped };

  Backing backing = Backing::None;
  bool opened = false;
  std::vector<uint8_t> owned;
  void* mapping = nullptr;
  std::size_t mapping_size = 0;
  const uint8_t* base = nullptr;
  std::size_t size = 0;

  Header header;
  Footer footer;
  std::vector<SectionEntry> entries;
  std::unordered_map<uint32_t, std::size_t> by_id;
  ReaderOptions options;

  mutable std::mutex mutex;
  mutable std::vector<uint8_t> verified;
  mutable bool file_crc_checked = false;

  ~Impl() { close_storage(); }

  void close_storage() noexcept {
#if QWAN_IO_HAVE_MMAP
    if (mapping != nullptr) {
      ::munmap(mapping, mapping_size);
      mapping = nullptr;
    }
#endif
    mapping_size = 0;
    owned.clear();
    owned.shrink_to_fit();
    base = nullptr;
    size = 0;
    opened = false;
  }

  void initialize(const ReaderOptions& opts) {
    options = opts;
    VerifyOptions vo;
    vo.supported_major = 2;
    vo.supported_minor = opts.max_minor;
    vo.negotiate = opts.negotiate;
    const bool defer = !opts.verify_on_open || opts.lazy_section_checks;
    vo.check_section_crcs = !defer;
    vo.check_file_crc = !defer;
    vo.check_gaps_zero = opts.check_gaps_zero;
    vo.check_string_pool = opts.check_string_pool;
    vo.strict_string_pool_layout = opts.strict_string_pool_layout;

    const VerifyReport report = verify_bytes(ByteSpan(base, size), vo);
    if (!report.ok()) {
      const Diagnostic* d = report.first_error();
      const ErrorCode code = d ? d->code : ErrorCode::MalformedFile;
      std::string message = "qbin validation failed";
      if (d) {
        message += " at " + d->field + ": " + d->message;
      }
      throw QbinException(code, message);
    }

    header = decode_header(base);
    footer = decode_footer(base + size - kFooterSize);
    entries.clear();
    entries.resize(header.section_count);
    by_id.clear();
    by_id.reserve(static_cast<std::size_t>(header.section_count) * 2 + 1);
    for (uint32_t i = 0; i < header.section_count; ++i) {
      entries[i] = decode_section_entry(
          base + kHeaderSize + static_cast<std::size_t>(i) * kDirectoryEntrySize);
      by_id.emplace(entries[i].id, static_cast<std::size_t>(i));
    }
    verified.assign(entries.size(), defer ? 0u : 1u);
    file_crc_checked = !defer;
    opened = true;
  }

  std::size_t find_index(uint32_t id) const noexcept {
    const auto it = by_id.find(id);
    if (it == by_id.end()) return static_cast<std::size_t>(-1);
    return it->second;
  }

  // Requires mutex held.
  void ensure_verified_locked(std::size_t index) const {
    if (verified[index] != 0) return;
    const SectionEntry& e = entries[index];
    const uint8_t* payload = base + e.offset;
    const std::size_t n = static_cast<std::size_t>(e.size);
    const uint32_t actual_crc32c = crc32c(payload, n);
    if (actual_crc32c != e.crc32c) {
      fail(ErrorCode::ChecksumMismatch,
           "section " + std::to_string(e.id) +
               " CRC32C mismatch (stored " + std::to_string(e.crc32c) +
               ", computed " + std::to_string(actual_crc32c) + ")");
    }
    const uint32_t actual_crc32 = crc32(payload, n);
    if (actual_crc32 != e.crc32) {
      fail(ErrorCode::ChecksumMismatch,
           "section " + std::to_string(e.id) +
               " CRC32 mismatch (stored " + std::to_string(e.crc32) +
               ", computed " + std::to_string(actual_crc32) + ")");
    }
    verified[index] = 1;
  }

  void ensure_section_verified(std::size_t index) const {
    if (verified[index] != 0) return;
    std::lock_guard<std::mutex> lock(mutex);
    ensure_verified_locked(index);
  }

  void verify_all() const {
    if (!opened) {
      fail(ErrorCode::InvalidState, "reader is not open");
    }
    std::lock_guard<std::mutex> lock(mutex);
    for (std::size_t i = 0; i < entries.size(); ++i) {
      ensure_verified_locked(i);
    }
    if (!file_crc_checked) {
      const uint64_t footer_offset =
          static_cast<uint64_t>(size) - kFooterSize;
      const uint32_t actual =
          crc32c(base, static_cast<std::size_t>(footer_offset));
      if (actual != footer.file_crc32c) {
        fail(ErrorCode::ChecksumMismatch,
             "file CRC32C mismatch (stored " +
                 std::to_string(footer.file_crc32c) + ", computed " +
                 std::to_string(actual) + ")");
      }
      file_crc_checked = true;
    }
  }

  bool fully_verified() const {
    if (!opened) return false;
    std::lock_guard<std::mutex> lock(mutex);
    if (!file_crc_checked) return false;
    for (uint8_t v : verified) {
      if (v == 0) return false;
    }
    return true;
  }
};

// ---------------------------------------------------------------------------
// Construction / movement
// ---------------------------------------------------------------------------

QbinReader::QbinReader() = default;
QbinReader::~QbinReader() = default;
QbinReader::QbinReader(QbinReader&&) noexcept = default;
QbinReader& QbinReader::operator=(QbinReader&&) noexcept = default;
QbinReader::QbinReader(std::unique_ptr<Impl> impl) : impl_(std::move(impl)) {}

QbinReader QbinReader::open_memory(ByteSpan data, const ReaderOptions& options) {
  if (data.data() == nullptr && !data.empty()) {
    fail(ErrorCode::InvalidArgument, "open_memory with null non-empty span");
  }
  std::unique_ptr<Impl> im(new Impl());
  im->backing = Impl::Backing::Borrowed;
  im->base = data.data();
  im->size = data.size();
  im->initialize(options);
  return QbinReader(std::move(im));
}

QbinReader QbinReader::open_owned_memory(std::vector<uint8_t> data,
                                        const ReaderOptions& options) {
  std::unique_ptr<Impl> im(new Impl());
  im->backing = Impl::Backing::Owned;
  im->owned = std::move(data);
  im->base = im->owned.data();
  im->size = im->owned.size();
  im->initialize(options);
  return QbinReader(std::move(im));
}

QbinReader QbinReader::open_file(const std::string& path,
                                 const ReaderOptions& options) {
  std::unique_ptr<Impl> im(new Impl());
  bool mapped = false;
#if QWAN_IO_HAVE_MMAP
  {
    const int fd = ::open(path.c_str(), O_RDONLY);
    if (fd >= 0) {
      struct stat st;
      if (::fstat(fd, &st) == 0 && st.st_size > 0) {
        const uint64_t file_size = static_cast<uint64_t>(st.st_size);
        if (file_size <=
            static_cast<uint64_t>(std::numeric_limits<std::size_t>::max())) {
          const std::size_t map_size = static_cast<std::size_t>(file_size);
          void* map = ::mmap(nullptr, map_size, PROT_READ, MAP_PRIVATE, fd, 0);
          if (map != MAP_FAILED) {
            im->backing = Impl::Backing::Mapped;
            im->mapping = map;
            im->mapping_size = map_size;
            im->base = static_cast<const uint8_t*>(map);
            im->size = map_size;
            mapped = true;
          }
        }
      }
      ::close(fd);
    } else {
      fail(ErrorCode::IoError, "cannot open qbin file: " + path);
    }
  }
#endif
  if (!mapped) {
    // Buffered fallback (also used on non-MMAP platforms and if mmap failed).
    read_file_buffered(path, im->owned);
    if (im->owned.empty()) {
      fail(ErrorCode::MalformedFile, "qbin file is empty: " + path);
    }
    im->backing = Impl::Backing::Owned;
    im->base = im->owned.data();
    im->size = im->owned.size();
  }
  im->initialize(options);
  return QbinReader(std::move(im));
}

// ---------------------------------------------------------------------------
// Accessors
// ---------------------------------------------------------------------------

bool QbinReader::is_open() const noexcept {
  return impl_ && impl_->opened;
}

const Header& QbinReader::header() const {
  if (!impl_ || !impl_->opened) {
    fail(ErrorCode::InvalidState, "reader is not open");
  }
  return impl_->header;
}

uint16_t QbinReader::version_major() const { return header().version_major; }
uint16_t QbinReader::version_minor() const { return header().version_minor; }
uint16_t QbinReader::negotiated_minor() const noexcept {
  return (impl_ && impl_->opened) ? impl_->header.version_minor : 0;
}

ByteSpan QbinReader::raw_bytes() const noexcept {
  if (!impl_ || !impl_->opened || impl_->base == nullptr) return ByteSpan();
  return ByteSpan(impl_->base, impl_->size);
}

uint64_t QbinReader::file_size() const noexcept {
  return (impl_ && impl_->opened) ? static_cast<uint64_t>(impl_->size) : 0;
}

uint32_t QbinReader::section_count() const noexcept {
  return (impl_ && impl_->opened)
             ? static_cast<uint32_t>(impl_->entries.size())
             : 0;
}

Span<const SectionEntry> QbinReader::sections() const {
  if (!impl_ || !impl_->opened) {
    fail(ErrorCode::InvalidState, "reader is not open");
  }
  return Span<const SectionEntry>(impl_->entries);
}

QbinReader::const_iterator QbinReader::begin() const {
  if (!impl_ || !impl_->opened) {
    fail(ErrorCode::InvalidState, "reader is not open");
  }
  return impl_->entries.begin();
}

QbinReader::const_iterator QbinReader::end() const {
  if (!impl_ || !impl_->opened) {
    fail(ErrorCode::InvalidState, "reader is not open");
  }
  return impl_->entries.end();
}

const SectionEntry* QbinReader::find_section(uint32_t id) const noexcept {
  if (!impl_ || !impl_->opened) return nullptr;
  const std::size_t idx = impl_->find_index(id);
  if (idx == static_cast<std::size_t>(-1)) return nullptr;
  return &impl_->entries[idx];
}

const SectionEntry* QbinReader::find_section(uint32_t id,
                                             uint16_t kind) const noexcept {
  const SectionEntry* e = find_section(id);
  if (e == nullptr || e->kind != kind) return nullptr;
  return e;
}

bool QbinReader::has_section(uint32_t id) const noexcept {
  return find_section(id) != nullptr;
}

const SectionEntry& QbinReader::get_section(uint32_t id) const {
  if (!impl_ || !impl_->opened) {
    fail(ErrorCode::InvalidState, "reader is not open");
  }
  const SectionEntry* e = find_section(id);
  if (e == nullptr) {
    fail(ErrorCode::NotFound,
         "section id " + std::to_string(id) + " not present");
  }
  return *e;
}

const SectionEntry& QbinReader::get_section(uint32_t id, uint16_t kind) const {
  if (!impl_ || !impl_->opened) {
    fail(ErrorCode::InvalidState, "reader is not open");
  }
  const SectionEntry* e = find_section(id);
  if (e == nullptr) {
    fail(ErrorCode::NotFound,
         "section id " + std::to_string(id) + " not present");
  }
  if (e->kind != kind) {
    fail(ErrorCode::NotFound,
         "section id " + std::to_string(id) + " has kind " +
             std::to_string(e->kind) + ", expected " + std::to_string(kind));
  }
  return *e;
}

ByteSpan QbinReader::section_payload(uint32_t id) const {
  if (!impl_ || !impl_->opened) {
    fail(ErrorCode::InvalidState, "reader is not open");
  }
  Impl& d = *impl_;
  const std::size_t idx = d.find_index(id);
  if (idx == static_cast<std::size_t>(-1)) {
    fail(ErrorCode::NotFound,
         "section id " + std::to_string(id) + " not present");
  }
  d.ensure_section_verified(idx);
  const SectionEntry& e = d.entries[idx];
  return ByteSpan(d.base + e.offset, static_cast<std::size_t>(e.size));
}

ByteSpan QbinReader::section_payload(uint32_t id, uint16_t kind) const {
  if (!impl_ || !impl_->opened) {
    fail(ErrorCode::InvalidState, "reader is not open");
  }
  const SectionEntry* e = find_section(id);
  if (e == nullptr) {
    fail(ErrorCode::NotFound,
         "section id " + std::to_string(id) + " not present");
  }
  if (e->kind != kind) {
    fail(ErrorCode::NotFound,
         "section id " + std::to_string(id) + " has kind " +
             std::to_string(e->kind) + ", expected " + std::to_string(kind));
  }
  return section_payload(id);
}

SectionCursor QbinReader::open_section(uint32_t id,
                                       const StreamLimits& limits) const {
  return SectionCursor(section_payload(id), limits);
}

SectionCursor QbinReader::open_section(uint32_t id, uint16_t kind,
                                       const StreamLimits& limits) const {
  return SectionCursor(section_payload(id, kind), limits);
}

ByteSpan QbinReader::read_bytes(uint64_t file_offset, uint64_t length) const {
  if (!impl_ || !impl_->opened) {
    fail(ErrorCode::InvalidState, "reader is not open");
  }
  const uint64_t total = static_cast<uint64_t>(impl_->size);
  if (file_offset > total || length > total - file_offset) {
    fail(ErrorCode::BoundsError,
         "read_bytes [" + std::to_string(file_offset) + ", +" +
             std::to_string(length) + ") outside file of size " +
             std::to_string(total));
  }
  return ByteSpan(impl_->base + file_offset, static_cast<std::size_t>(length));
}

void QbinReader::verify_all_sections() const {
  if (!impl_ || !impl_->opened) {
    fail(ErrorCode::InvalidState, "reader is not open");
  }
  impl_->verify_all();
}

bool QbinReader::fully_verified() const noexcept {
  if (!impl_ || !impl_->opened) return false;
  try {
    return impl_->fully_verified();
  } catch (...) {
    return false;
  }
}

}  // namespace io
}  // namespace qbin
