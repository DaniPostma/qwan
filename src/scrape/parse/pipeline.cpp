#include "pipeline.hpp"

#include <chrono>
#include <utility>

namespace qwan::scrape {
namespace {

std::int64_t unix_now() {
    using namespace std::chrono;
    return duration_cast<seconds>(system_clock::now().time_since_epoch()).count();
}

std::string content_type_from_fetch(const fetch::FetchResult& result) {
    std::string header = fetch::find_header(result.headers, "content-type");
    if (!header.empty()) return header;
    if (result.content_type.media_type.empty()) return "";
    std::string out = result.content_type.media_type;
    if (!result.content_type.charset.empty()) {
        out += "; charset=" + result.content_type.charset;
    }
    return out;
}

std::string make_document_id(const std::string& url,
                             const std::string& content_sha256) {
    std::string basis = !url.empty() ? url : content_sha256;
    std::string hash = sha256_hex(basis);
    return "doc_" + hash.substr(0, 16);
}

}  // namespace

ScrapePipeline::ScrapePipeline(PipelineConfig config,
                               fetch::TlsBackend* tls_backend)
    : config_(std::move(config)),
      fetcher_(config_.fetch, tls_backend),
      deduplicator_(config_.dedup) {}

PipelineResult ScrapePipeline::run(const std::string& url) {
    PipelineResult result;
    result.url = url;
    fetch::FetchResult fetched = fetcher_.fetch(url);
    result.fetch = fetched;
    result.fetch_error = fetched.error;
    if (!fetched.is_success()) {
        result.ok = false;
        result.fetched = false;
        result.error = fetched.error.message.empty()
                           ? ("HTTP request failed (status " +
                              std::to_string(fetched.status_code) + ")")
                           : fetched.error.message;
        if (fetched.status_code > 0) {
            result.document.http_status = fetched.status_code;
            result.document.requested_url = url;
            result.document.final_url = fetched.final_url;
        }
        return result;
    }
    result.fetched = true;
    std::string content_type = content_type_from_fetch(fetched);
    std::string final_url = fetched.final_url.empty() ? url : fetched.final_url;
    result = process_impl(fetched.body, content_type, final_url, final_url, url,
                          fetched.status_code, true, true, &fetched);
    result.fetched = true;
    result.fetch = fetched;
    return result;
}

PipelineResult ScrapePipeline::process_bytes(const uint8_t* data, std::size_t size,
                                             const std::string& content_type,
                                             const std::string& url,
                                             int http_status,
                                             bool add_to_dedup) {
    std::string bytes;
    if (data != nullptr && size > 0) {
        bytes.assign(reinterpret_cast<const char*>(data), size);
    }
    return process_bytes(bytes, content_type, url, http_status, add_to_dedup);
}

PipelineResult ScrapePipeline::process_bytes(const std::string& bytes,
                                             const std::string& content_type,
                                             const std::string& url,
                                             int http_status,
                                             bool add_to_dedup) {
    return process_impl(bytes, content_type, url, url, url, http_status, false,
                        add_to_dedup, nullptr);
}

PipelineResult ScrapePipeline::process_impl(
    const std::string& bytes, const std::string& content_type,
    const std::string& url, const std::string& fetched_url,
    const std::string& requested_url, int http_status, bool from_fetch,
    bool add_to_dedup, const fetch::FetchResult* fetch_result) {
    PipelineResult result;
    result.url = url;
    result.fetched = from_fetch;
    result.document.http_status = http_status;
    result.document.requested_url = requested_url;
    result.document.final_url = fetched_url;
    result.document.content_type = content_type;

    std::string content_sha256 =
        sha256_hex(reinterpret_cast<const uint8_t*>(bytes.data()), bytes.size());
    result.document.content_sha256 = content_sha256;

    if (fetch_result != nullptr) {
        result.document.body_decompressed = fetch_result->body_decompressed;
        result.document.body_truncated = fetch_result->body_truncated;
        result.document.redirect_chain = fetch_result->redirect_chain;
        result.document.fetched_at =
            config_.set_timestamps ? unix_now() : 0;
    } else {
        result.document.fetched_at = config_.set_timestamps ? unix_now() : 0;
    }
    result.document.id = make_document_id(url, content_sha256);

    ExtractedContent extracted =
        extract_content(bytes, content_type, fetched_url.empty() ? url : fetched_url,
                        config_.extract);
    result.extracted = extracted;
    if (!extracted.ok) {
        result.ok = false;
        result.extracted_ok = false;
        result.error = extracted.error.empty() ? "content extraction failed"
                                               : extracted.error;
        result.document.format = extracted.format;
        result.document.title = extracted.title;
        result.document.warnings = extracted.warnings;
        result.document.format_error =
            extracted.format_error.empty() ? extracted.error
                                           : extracted.format_error;
        result.document.text = extracted.text;
        result.document.truncated = extracted.truncated;
        finalize_document(result.document, config_.chunk);
        return result;
    }
    result.ok = true;
    result.extracted_ok = true;

    StructuredDocument& doc = result.document;
    doc.format = extracted.format;
    doc.title = extracted.title;
    doc.description = extracted.description;
    doc.author = extracted.author;
    doc.site_name = extracted.site_name;
    doc.language = extracted.language;
    doc.published_at = extracted.published_at;
    doc.canonical_url = extracted.canonical_url;
    doc.source_url = !fetched_url.empty() ? fetched_url : url;
    doc.text = extracted.text;
    doc.full_text = extracted.full_text;
    doc.has_full_text = config_.store_full_text &&
                        extracted.full_text != extracted.text &&
                        !extracted.full_text.empty();
    doc.encoding = extracted.encoding;
    doc.encoding_source = extracted.encoding_source;
    doc.encoding_fallback = extracted.encoding_fallback;
    doc.encoding_replacements = extracted.encoding_replacements;
    doc.truncated = extracted.truncated || doc.body_truncated;
    doc.metadata = extracted.metadata;
    doc.headings = extracted.headings;
    doc.links = extracted.links;
    doc.warnings = extracted.warnings;
    doc.format_error = extracted.format_error;

    finalize_document(doc, config_.chunk);

    QualityContext qctx;
    qctx.title = doc.title;
    qctx.description = doc.description;
    qctx.language = doc.language;
    qctx.format = doc.format;
    qctx.is_html = doc.format == "html";
    qctx.link_text_chars = extracted.link_text_chars;
    if (extracted.full_text.size() > extracted.text.size()) {
        // Report only the part of full text dropped by main-content
        // selection; this is not strictly boilerplate but is a useful proxy.
        qctx.boilerplate_chars = extracted.full_text.size() - extracted.text.size();
    }
    QualityReport q = score_quality(doc.text, qctx, config_.quality);
    result.quality = q;
    doc.quality = q;
    doc.has_quality = true;
    result.quality_passed = !config_.compute_quality || q.passed;

    bool duplicate = false;
    if (config_.dedup_enabled && result.quality_passed) {
        TextFingerprint fp = compute_fingerprint(doc.text, config_.dedup);
        DedupDecision decision = deduplicator_.check(fp);
        if (decision.duplicate) {
            duplicate = true;
            result.dedup = decision;
            result.duplicate = true;
        } else if (add_to_dedup) {
            deduplicator_.add(doc.id, fp);
        }
    }

    result.duplicate = duplicate;
    result.kept = result.quality_passed && !duplicate;
    if (duplicate) {
        result.error = "duplicate document (" + result.dedup.reason + ")";
    } else if (!result.quality_passed) {
        result.error = "document failed quality threshold";
    }
    return result;
}

}  // namespace qwan::scrape
