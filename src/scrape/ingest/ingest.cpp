#include "ingest.hpp"

#include <algorithm>
#include <cctype>
#include <filesystem>
#include <fstream>
#include <system_error>
#include <utility>

namespace qwan::ingest {

namespace {

namespace fs = std::filesystem;

std::string lower_ascii(std::string s) {
    for (char& c : s) {
        if (c >= 'A' && c <= 'Z') c = static_cast<char>(c - 'A' + 'a');
    }
    return s;
}

bool starts_with(const std::string& value, const std::string& prefix) {
    return value.size() >= prefix.size() &&
           value.compare(0, prefix.size(), prefix) == 0;
}

bool has_hidden_component(const std::string& relative) {
    size_t start = 0;
    while (start <= relative.size()) {
        size_t end = relative.find('/', start);
        if (end == std::string::npos) end = relative.size();
        if (end > start && relative[start] == '.') return true;
        if (end >= relative.size()) break;
        start = end + 1;
    }
    return false;
}

bool extension_allowed(const std::string& path,
                       const std::vector<std::string>& extensions) {
    if (extensions.empty()) return true;
    fs::path p(path);
    std::string ext = lower_ascii(p.extension().generic_string());
    for (const std::string& allowed : extensions) {
        if (ext == lower_ascii(allowed)) return true;
    }
    return false;
}

std::string derive_title(const std::string& content, const std::string& fallback) {
    size_t pos = 0;
    while (pos < content.size()) {
        size_t end = content.find('\n', pos);
        if (end == std::string::npos) end = content.size();
        size_t b = pos;
        size_t e = end;
        while (b < e && (content[b] == ' ' || content[b] == '\t' || content[b] == '\r')) ++b;
        while (e > b && (content[e - 1] == ' ' || content[e - 1] == '\t' || content[e - 1] == '\r')) --e;
        if (e > b) {
            std::string line = content.substr(b, e - b);
            if (line.size() > 160) line.resize(160);
            return line;
        }
        pos = end + 1;
    }
    fs::path p(fallback);
    std::string name = p.filename().generic_string();
    if (name.empty()) name = fallback;
    if (name.size() > 160) name.resize(160);
    return name;
}

bool looks_binary(const std::string& content) {
    const size_t n = content.size() < 4096 ? content.size() : 4096;
    for (size_t i = 0; i < n; ++i) {
        if (content[i] == '\0') return true;
    }
    return false;
}

void process_file(CorpusIngestor& ingestor, const fs::path& file, const std::string& external_id,
                  const std::string& path_label, const DirectoryIngestOptions& options,
                  DirectoryIngestReport& report) {
    report.files_seen++;

    std::error_code ec;
    const fs::file_status st = fs::symlink_status(file, ec);
    if (ec) {
        report.failed++;
        report.errors.push_back(external_id + ": " + ec.message());
        return;
    }
    if (fs::is_symlink(st) && !options.follow_symlinks) {
        report.skipped++;
        return;
    }
    if (!fs::is_regular_file(st)) {
        report.skipped++;
        return;
    }
    if (!extension_allowed(path_label, options.extensions)) {
        report.skipped++;
        return;
    }
    const uintmax_t size = fs::file_size(file, ec);
    if (ec) {
        report.failed++;
        report.errors.push_back(external_id + ": " + ec.message());
        return;
    }
    if (size > options.max_file_bytes) {
        report.failed++;
        report.errors.push_back(external_id + ": file exceeds max_file_bytes");
        return;
    }

    std::string content;
    const Status read = CorpusIngestor::read_file(file.generic_string(), options.max_file_bytes,
                                                  content);
    if (!read.ok()) {
        report.failed++;
        report.errors.push_back(external_id + ": " + read.message);
        return;
    }
    if (looks_binary(content)) {
        report.skipped++;
        return;
    }
    report.bytes_read += static_cast<uint64_t>(content.size());

    DocumentInput input;
    input.external_id = external_id;
    input.path = path_label;
    input.kind = options.default_kind;
    input.title = options.derive_title_from_first_line
                      ? derive_title(content, path_label)
                      : derive_title(std::string(), path_label);
    input.content = std::move(content);
    input.flags = kDocFlagIsCorpus;

    DocumentIngestResult result;
    const Status status = ingestor.ingest_document(input, &result);
    if (!status.ok()) {
        report.failed++;
        report.errors.push_back(external_id + ": " + status.message);
        return;
    }
    switch (result.outcome) {
        case IngestOutcome::inserted: report.inserted++; break;
        case IngestOutcome::updated: report.updated++; break;
        case IngestOutcome::unchanged: report.unchanged++; break;
    }
}

}  // namespace

Status CorpusIngestor::ingest_document(const DocumentInput& input,
                                       DocumentIngestResult* result) {
    if (input.external_id.empty()) {
        return Status::failure(ErrorCode::invalid_argument, "document external_id must be non-empty");
    }
    const DocumentRecord* existing = index_.find_document(input.external_id);
    if (existing == nullptr) {
        uint32_t doc_id = 0;
        Status status = index_.add_document(input, &doc_id);
        if (!status.ok()) return status;
        if (result != nullptr) {
            result->outcome = IngestOutcome::inserted;
            result->doc_id = doc_id;
        }
        return Status::success();
    }

    const uint64_t content_hash = fnv1a64(input.content.data(), input.content.size());
    const uint32_t expected_flags =
        input.flags | (existing->chunk_ids.empty() ? 0u : kDocFlagHasEmbedding);
    const bool unchanged = existing->content_hash == content_hash &&
                           existing->path == input.path && existing->kind == input.kind &&
                           existing->title == input.title &&
                           existing->metadata == input.metadata &&
                           existing->flags == expected_flags;
    if (unchanged) {
        if (result != nullptr) {
            result->outcome = IngestOutcome::unchanged;
            result->doc_id = existing->doc_id;
        }
        return Status::success();
    }

    const uint32_t doc_id = existing->doc_id;
    Status status = index_.update_document(input.external_id, input);
    if (!status.ok()) return status;
    if (result != nullptr) {
        result->outcome = IngestOutcome::updated;
        result->doc_id = doc_id;
    }
    return Status::success();
}

Status CorpusIngestor::ingest_directory(const std::string& root,
                                        const DirectoryIngestOptions& options,
                                        DirectoryIngestReport& report) {
    report = DirectoryIngestReport{};
    std::error_code ec;
    const fs::path root_path(root);
    const fs::file_status root_status = fs::status(root_path, ec);
    if (ec || !fs::is_directory(root_status)) {
        report.status = Status::failure(ErrorCode::io_error, "corpus root is not a directory");
        return report.status;
    }

    std::vector<std::pair<std::string, fs::path>> files;
    const fs::directory_options dir_opts = fs::directory_options::skip_permission_denied;
    if (options.recursive) {
        fs::recursive_directory_iterator it(root_path, dir_opts, ec);
        const fs::recursive_directory_iterator end;
        if (ec) {
            report.status = Status::failure(ErrorCode::io_error, "cannot open corpus directory: " + ec.message());
            return report.status;
        }
        while (it != end) {
            const fs::directory_entry& entry = *it;
            std::error_code entry_ec;
            if (entry.is_regular_file(entry_ec) && !entry_ec) {
                const fs::path rel = entry.path().lexically_relative(root_path);
                files.emplace_back(rel.generic_string(), entry.path());
            }
            it.increment(ec);
            if (ec) {
                // Skip problematic entries but continue deterministic scan.
                ec.clear();
            }
        }
    } else {
        fs::directory_iterator it(root_path, dir_opts, ec);
        const fs::directory_iterator end;
        if (ec) {
            report.status = Status::failure(ErrorCode::io_error, "cannot open corpus directory: " + ec.message());
            return report.status;
        }
        while (it != end) {
            const fs::directory_entry& entry = *it;
            std::error_code entry_ec;
            if (entry.is_regular_file(entry_ec) && !entry_ec) {
                const fs::path rel = entry.path().lexically_relative(root_path);
                files.emplace_back(rel.generic_string(), entry.path());
            }
            it.increment(ec);
            if (ec) ec.clear();
        }
    }

    const ByteLess less;
    std::sort(files.begin(), files.end(),
              [&less](const std::pair<std::string, fs::path>& a,
                      const std::pair<std::string, fs::path>& b) {
                  if (less(a.first, b.first)) return true;
                  if (less(b.first, a.first)) return false;
                  return a.second.generic_string() < b.second.generic_string();
              });

    std::set<std::string> seen_ids;
    for (const auto& item : files) {
        const std::string& rel = item.first;
        if (options.skip_hidden && has_hidden_component(rel)) continue;
        const std::string external_id = options.external_id_prefix + rel;
        seen_ids.insert(external_id);
        const std::string path_label = options.relative_paths ? rel : item.second.generic_string();
        process_file(*this, item.second, external_id, path_label, options, report);
    }

    if (options.prune_missing) {
        uint32_t removed = 0;
        Status status = prune_documents(options.external_id_prefix, seen_ids, &removed);
        if (!status.ok()) {
            report.status = status;
            return status;
        }
        report.removed += removed;
    }
    report.status = Status::success();
    return report.status;
}

Status CorpusIngestor::ingest_files(const std::vector<std::string>& paths,
                                    const DirectoryIngestOptions& options,
                                    DirectoryIngestReport& report) {
    report = DirectoryIngestReport{};
    std::vector<std::string> ordered = paths;
    const ByteLess less;
    std::sort(ordered.begin(), ordered.end(),
              [&less](const std::string& a, const std::string& b) { return less(a, b); });

    std::set<std::string> seen_ids;
    for (const std::string& raw : ordered) {
        if (raw.empty()) continue;
        const fs::path p(raw);
        const std::string label = p.lexically_normal().generic_string();
        const std::string external_id = options.external_id_prefix + label;
        seen_ids.insert(external_id);
        process_file(*this, p, external_id, label, options, report);
    }

    if (options.prune_missing) {
        uint32_t removed = 0;
        Status status = prune_documents(options.external_id_prefix, seen_ids, &removed);
        if (!status.ok()) {
            report.status = status;
            return status;
        }
        report.removed += removed;
    }
    report.status = Status::success();
    return report.status;
}

Status CorpusIngestor::prune_documents(const std::string& external_id_prefix,
                                       const std::set<std::string>& keep_ids,
                                       uint32_t* removed) {
    std::vector<std::string> to_remove;
    for (const DocumentRecord& doc : index_.documents()) {
        if (!doc.alive) continue;
        if (!starts_with(doc.external_id, external_id_prefix)) continue;
        if (keep_ids.find(doc.external_id) != keep_ids.end()) continue;
        to_remove.push_back(doc.external_id);
    }
    const ByteLess less;
    std::sort(to_remove.begin(), to_remove.end(),
              [&less](const std::string& a, const std::string& b) { return less(a, b); });

    uint32_t count = 0;
    for (const std::string& id : to_remove) {
        bool was_removed = false;
        Status status = index_.remove_document(id, &was_removed);
        if (!status.ok()) return status;
        if (was_removed) ++count;
    }
    if (removed != nullptr) *removed = count;
    return Status::success();
}

Status CorpusIngestor::read_file(const std::string& path, uint64_t max_bytes,
                                 std::string& out) {
    out.clear();
    std::ifstream in(path, std::ios::binary | std::ios::ate);
    if (!in) {
        return Status::failure(ErrorCode::io_error, "cannot open file: " + path);
    }
    const std::streamoff end_pos = in.tellg();
    if (end_pos < 0) {
        return Status::failure(ErrorCode::io_error, "cannot determine file size: " + path);
    }
    const uint64_t size = static_cast<uint64_t>(end_pos);
    if (size > max_bytes) {
        return Status::failure(ErrorCode::budget_exceeded, "file exceeds max_bytes: " + path);
    }
    in.seekg(0, std::ios::beg);
    if (!in) {
        return Status::failure(ErrorCode::io_error, "cannot seek file: " + path);
    }
    out.resize(static_cast<size_t>(size));
    if (size > 0) {
        in.read(out.data(), static_cast<std::streamsize>(size));
        if (!in || static_cast<uint64_t>(in.gcount()) != size) {
            out.clear();
            return Status::failure(ErrorCode::io_error, "short read: " + path);
        }
    }
    return Status::success();
}

}  // namespace qwan::ingest
