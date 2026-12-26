// Corpus ingestion helpers: single-document upsert tracking and deterministic
// filesystem corpus scans feeding a HybridIndex.
#pragma once

#include <cstdint>
#include <set>
#include <string>
#include <vector>

#include "common.hpp"
#include "hybrid_index.hpp"

namespace qwan::ingest {

enum class IngestOutcome : uint32_t {
    inserted = 0,
    updated = 1,
    unchanged = 2,
};

struct DocumentIngestResult {
    IngestOutcome outcome = IngestOutcome::unchanged;
    uint32_t doc_id = 0;
};

struct DirectoryIngestOptions {
    bool recursive = true;
    bool prune_missing = false;
    bool skip_hidden = true;
    bool follow_symlinks = false;
    bool relative_paths = true;
    bool derive_title_from_first_line = true;
    uint64_t max_file_bytes = 4ULL * 1024ULL * 1024ULL;
    std::string default_kind = "corpus";
    std::string external_id_prefix;
    std::vector<std::string> extensions;  // lowercase with dot, e.g. ".md"
};

struct DirectoryIngestReport {
    Status status;
    uint32_t files_seen = 0;
    uint32_t inserted = 0;
    uint32_t updated = 0;
    uint32_t unchanged = 0;
    uint32_t skipped = 0;
    uint32_t failed = 0;
    uint32_t removed = 0;
    uint64_t bytes_read = 0;
    std::vector<std::string> errors;
};

class CorpusIngestor {
   public:
    explicit CorpusIngestor(HybridIndex& index) : index_(index) {}

    // Upsert with change detection: identical documents are left untouched and
    // do not bump the index generation.
    Status ingest_document(const DocumentInput& input, DocumentIngestResult* result = nullptr);

    Status ingest_directory(const std::string& root, const DirectoryIngestOptions& options,
                            DirectoryIngestReport& report);

    Status ingest_files(const std::vector<std::string>& paths,
                        const DirectoryIngestOptions& options,
                        DirectoryIngestReport& report);

    // Removes live documents whose external_id starts with `external_id_prefix`
    // and is absent from `keep_ids`.
    Status prune_documents(const std::string& external_id_prefix,
                           const std::set<std::string>& keep_ids, uint32_t* removed = nullptr);

    static Status read_file(const std::string& path, uint64_t max_bytes, std::string& out);

   private:
    HybridIndex& index_;
};

}  // namespace qwan::ingest
