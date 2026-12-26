#pragma once

// End-to-end scrape pipeline: HTTP(S) fetch -> format dispatch/extraction ->
// quality scoring -> exact/near dedup -> structured document + chunks.
// Also exposes an offline process_bytes entry point for bytes already obtained
// by another fetcher/queue and for A31 ingestion tests.

#include "../fetch/fetcher.hpp"
#include "dedup.hpp"
#include "document.hpp"
#include "extract.hpp"
#include "quality.hpp"

#include <cstddef>
#include <cstdint>
#include <memory>
#include <string>

namespace qwan::scrape {

struct PipelineConfig {
    fetch::FetchOptions fetch;
    ExtractOptions extract;
    QualityConfig quality;
    DedupConfig dedup;
    ChunkOptions chunk;

    bool compute_quality = true;
    bool require_quality_pass = true;
    bool dedup_enabled = true;
    bool set_timestamps = true;
    bool store_full_text = true;
};

struct PipelineResult {
    bool ok = false;            // extraction succeeded and a document exists
    bool fetched = false;       // network fetch succeeded (always false offline)
    bool extracted_ok = false;
    bool quality_passed = false;
    bool duplicate = false;
    bool kept = false;          // extracted, quality-passed, not duplicate

    fetch::FetchResult fetch;
    fetch::FetchError fetch_error;
    ExtractedContent extracted;
    StructuredDocument document;
    DedupDecision dedup;
    QualityReport quality;
    std::string error;
    std::string url;
};

class ScrapePipeline {
 public:
    explicit ScrapePipeline(PipelineConfig config = PipelineConfig(),
                            fetch::TlsBackend* tls_backend = nullptr);

    // Fetches a URL and runs the full pipeline. Inserts kept documents into
    // the internal dedup index.
    PipelineResult run(const std::string& url);

    // Offline processing of already-fetched bytes. `url` is used for link
    // resolution, format hints, and document identity.
    PipelineResult process_bytes(const uint8_t* data, std::size_t size,
                                 const std::string& content_type,
                                 const std::string& url = "",
                                 int http_status = 200,
                                 bool add_to_dedup = true);
    PipelineResult process_bytes(const std::string& bytes,
                                 const std::string& content_type,
                                 const std::string& url = "",
                                 int http_status = 200,
                                 bool add_to_dedup = true);

    Deduplicator& deduplicator() { return deduplicator_; }
    const Deduplicator& deduplicator() const { return deduplicator_; }
    const PipelineConfig& config() const { return config_; }
    void set_config(const PipelineConfig& config) {
        config_ = config;
        deduplicator_ = Deduplicator(config_.dedup);
    }
    void reset_dedup() { deduplicator_ = Deduplicator(config_.dedup); }

 private:
    PipelineResult process_impl(const std::string& bytes,
                                const std::string& content_type,
                                const std::string& url,
                                const std::string& fetched_url,
                                const std::string& requested_url,
                                int http_status, bool from_fetch,
                                bool add_to_dedup,
                                const fetch::FetchResult* fetch_result);

    PipelineConfig config_;
    fetch::Fetcher fetcher_;
    Deduplicator deduplicator_;
};

}  // namespace qwan::scrape
