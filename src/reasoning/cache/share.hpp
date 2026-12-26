#pragma once

// Portable trace bundle export/import ("qwan.trace.bundle/1"), with optional
// sanitization, validation, content-ID verification/recomputation, duplicate
// suppression, budget limits and TraceStore integration.

#include <cstddef>
#include <cstdint>
#include <filesystem>
#include <string>
#include <vector>

#include "common.hpp"
#include "json.hpp"
#include "store.hpp"
#include "trace.hpp"

namespace qwan {
namespace reasoning {
namespace cache {

struct TraceBundle {
    std::uint32_t format_version = kBundleSchemaVersion;
    std::string producer;
    std::uint64_t exported_unix = 0;
    std::vector<Trace> traces;

    Json to_json(bool include_ids = true) const;
    std::string to_json_string(bool pretty = true, bool include_ids = true) const;
};

struct ShareOptions {
    bool sanitize = true;
    bool validate = true;
    bool verify_ids = true;
    bool recompute_ids = true;
    bool deduplicate = true;
    bool reject_on_error = true;
    bool include_extensions = true;
    std::size_t max_traces = 10000;
    TraceLimits limits;
    SanitizeOptions sanitize_options;
    ValidationOptions validation_options;
    BudgetLimits budget;
};

struct ImportReport {
    bool ok = true;
    std::size_t bundles_read = 0;
    std::size_t imported = 0;
    std::size_t skipped_duplicates = 0;
    std::size_t rejected = 0;
    std::uint64_t bytes_in = 0;
    std::uint64_t bytes_out = 0;
    std::vector<std::string> warnings;
    std::vector<std::string> errors;
    std::vector<std::string> imported_ids;

    Json to_json() const;
    std::string to_json_string(bool pretty = true) const;
};

TraceBundle make_bundle(const std::vector<Trace>& traces,
                        const std::string& producer = "qwan.reasoning.cache");

bool parse_bundle_json(const Json& value,
                       const ShareOptions& options = ShareOptions(),
                       TraceBundle& out, ImportReport* report = nullptr);

bool trace_bundle_from_json_string(std::string_view text,
                                   const ShareOptions& options,
                                   TraceBundle& out,
                                   ImportReport* report = nullptr,
                                   std::string* error = nullptr);

bool export_bundle_file(const TraceBundle& bundle,
                        const std::filesystem::path& path,
                        bool pretty = true, std::string* error = nullptr);

bool import_bundle_file(const std::filesystem::path& path,
                        const ShareOptions& options, TraceBundle& out,
                        ImportReport* report = nullptr,
                        std::string* error = nullptr);

// TraceStore export/import helpers. Export respects StoreFilter; imported
// traces are inserted with PutOptions configured from ShareOptions.
bool export_store_to_file(TraceStore& store, const StoreFilter& filter,
                          const std::filesystem::path& path,
                          bool pretty = true, ImportReport* report = nullptr,
                          std::string* error = nullptr);

bool import_traces_to_store(TraceStore& store, const TraceBundle& bundle,
                            const PutOptions& put_options,
                            ImportReport* report = nullptr,
                            std::string* error = nullptr);

}  // namespace cache
}  // namespace reasoning
}  // namespace qwan
