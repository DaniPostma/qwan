#include "share.hpp"

#include <algorithm>
#include <set>

#include "hash.hpp"

namespace qwan {
namespace reasoning {
namespace cache {

namespace {

const char* kBundleSchema = "qwan.trace.bundle/1";

std::string field_string(const Json& object, const char* key,
                         const std::string& fallback = std::string()) {
    const Json* value = object.find(key);
    if (value == nullptr || !value->is_string()) return fallback;
    return value->as_string();
}

std::uint64_t field_uint(const Json& object, const char* key,
                         std::uint64_t fallback) {
    const Json* value = object.find(key);
    if (value == nullptr || !value->is_number()) return fallback;
    return value->as_uint64(fallback);
}

}  // namespace

Json TraceBundle::to_json(bool include_ids) const {
    Json root = Json::object();
    root.set("schema", Json::string(kBundleSchema));
    root.set("format_version", Json::uinteger(format_version));
    root.set("producer", Json::string(producer));
    root.set("exported_unix", Json::uinteger(exported_unix));
    Json items = Json::array();
    for (const auto& trace : traces) {
        items.push_back(trace_to_json(trace, include_ids));
    }
    root.set("count", Json::uinteger(traces.size()));
    root.set("traces", std::move(items));
    return root;
}

std::string TraceBundle::to_json_string(bool pretty, bool include_ids) const {
    return to_json(include_ids).dump(pretty ? 2 : -1);
}

Json ImportReport::to_json() const {
    Json out = Json::object();
    out.set("schema", Json::string("qwan.reasoning.import/1"));
    out.set("ok", Json::boolean(ok));
    out.set("bundles_read", Json::uinteger(bundles_read));
    out.set("imported", Json::uinteger(imported));
    out.set("skipped_duplicates", Json::uinteger(skipped_duplicates));
    out.set("rejected", Json::uinteger(rejected));
    out.set("bytes_in", Json::uinteger(bytes_in));
    out.set("bytes_out", Json::uinteger(bytes_out));
    Json warnings = Json::array();
    for (const auto& warning : this->warnings) warnings.push_back(Json::string(warning));
    out.set("warnings", std::move(warnings));
    Json errors = Json::array();
    for (const auto& error : this->errors) errors.push_back(Json::string(error));
    out.set("errors", std::move(errors));
    Json ids = Json::array();
    for (const auto& id : imported_ids) ids.push_back(Json::string(id));
    out.set("imported_ids", std::move(ids));
    return out;
}

std::string ImportReport::to_json_string(bool pretty) const {
    return to_json().dump(pretty ? 2 : -1);
}

TraceBundle make_bundle(const std::vector<Trace>& traces,
                        const std::string& producer) {
    TraceBundle bundle;
    bundle.format_version = kBundleSchemaVersion;
    bundle.producer = producer;
    bundle.traces = traces;
    return bundle;
}

bool parse_bundle_json(const Json& value, const ShareOptions& options,
                       TraceBundle& out, ImportReport* report_out) {
    ImportReport report;
    report.bundles_read = 1;
    out = TraceBundle();
    out.producer = "unknown";
    if (!value.is_object()) {
        report.ok = false;
        report.errors.push_back("bundle root is not an object");
        if (report_out != nullptr) *report_out = report;
        return false;
    }
    const std::string schema = field_string(value, "schema");
    if (!schema.empty() && schema != kBundleSchema) {
        report.ok = false;
        report.errors.push_back("unsupported bundle schema: " + schema);
        if (report_out != nullptr) *report_out = report;
        return false;
    }
    out.format_version = static_cast<std::uint32_t>(
        field_uint(value, "format_version", kBundleSchemaVersion));
    if (out.format_version != kBundleSchemaVersion) {
        report.ok = false;
        report.errors.push_back("unsupported bundle format_version");
        if (report_out != nullptr) *report_out = report;
        return false;
    }
    out.producer = field_string(value, "producer", "unknown");
    out.exported_unix = field_uint(value, "exported_unix", 0u);
    const Json* traces = value.find("traces");
    if (traces == nullptr || !traces->is_array()) {
        report.ok = false;
        report.errors.push_back("bundle has no traces array");
        if (report_out != nullptr) *report_out = report;
        return false;
    }
    if (traces->as_array().size() > options.max_traces) {
        report.ok = false;
        report.errors.push_back("bundle exceeds max_traces (" +
                                std::to_string(options.max_traces) + ")");
        if (report_out != nullptr) *report_out = report;
        return false;
    }

    BudgetTracker budget(options.budget);
    std::set<std::string> seen_ids;
    for (std::size_t i = 0; i < traces->as_array().size(); ++i) {
        const Json& item = traces->as_array()[i];
        Trace trace;
        std::string parse_error;
        bool ok = trace_from_json(item, trace, &parse_error);
        if (ok) {
            if (!options.include_extensions) trace.extensions.clear();
            if (options.sanitize) {
                SanitizeOptions sanitize = options.sanitize_options;
                sanitize.limits = options.limits;
                SanitizeStats stats;
                trace = sanitize_and_seal_trace(std::move(trace), sanitize, &stats);
            } else if (trace.format_version == 0) {
                trace.format_version = kTraceFormatVersion;
            }
            if (trace.revision == 0) trace.revision = 1;

            if (options.verify_ids) {
                const std::string computed = compute_trace_id(trace);
                if (trace.id.empty()) {
                    if (options.recompute_ids) {
                        trace.id = computed;
                    } else {
                        ok = false;
                        parse_error = "trace has no id and recompute_ids is false";
                    }
                } else if (trace.id != computed) {
                    if (options.recompute_ids) {
                        report.warnings.push_back(
                            "trace " + std::to_string(i) +
                            " id recomputed from content");
                        trace.id = computed;
                    } else {
                        ok = false;
                        parse_error = "trace " + std::to_string(i) +
                                      " content id mismatch";
                    }
                }
            } else if (options.recompute_ids) {
                seal_trace(trace);
            }

            if (ok && options.validate) {
                ValidationOptions validation = options.validation_options;
                validation.verify_id = options.verify_ids || options.recompute_ids;
                validation.limits = options.limits;
                const ValidationReport validation_report =
                    validate_trace(trace, validation);
                if (!validation_report.valid) {
                    ok = false;
                    parse_error = validation_report.issues.empty()
                                      ? "validation failed"
                                      : validation_report.issues.front().code +
                                            ": " +
                                            validation_report.issues.front().message;
                }
            }
        }

        if (!ok) {
            ++report.rejected;
            report.errors.push_back("trace " + std::to_string(i) + ": " +
                                    (parse_error.empty() ? "parse error"
                                                         : parse_error));
            if (options.reject_on_error) {
                report.ok = false;
                if (report_out != nullptr) *report_out = report;
                return false;
            }
            continue;
        }

        const std::uint64_t trace_bytes = trace_content_bytes(trace);
        if (!budget.consume_bytes(trace_bytes) ||
            !budget.consume_events(trace.events.size())) {
            ++report.rejected;
            const std::string budget_error = "bundle import budget exceeded";
            report.errors.push_back(budget_error);
            if (options.reject_on_error) {
                report.ok = false;
                if (report_out != nullptr) *report_out = report;
                return false;
            }
            continue;
        }

        if (options.deduplicate && !trace.id.empty() &&
            !seen_ids.insert(trace.id).second) {
            ++report.skipped_duplicates;
            continue;
        }
        report.imported_ids.push_back(trace.id);
        out.traces.push_back(std::move(trace));
        ++report.imported;
        report.bytes_in += trace_bytes;
        report.bytes_out += trace_bytes;
    }
    if (report_out != nullptr) *report_out = report;
    return report.ok;
}

bool trace_bundle_from_json_string(std::string_view text,
                                   const ShareOptions& options,
                                   TraceBundle& out, ImportReport* report,
                                   std::string* error) {
    Json parsed;
    JsonParseError parse_error;
    if (!parse_json(std::string(text), parsed, &parse_error)) {
        if (report != nullptr) {
            ImportReport failed;
            failed.ok = false;
            failed.errors.push_back(
                "JSON parse error at line " + std::to_string(parse_error.line) +
                ", column " + std::to_string(parse_error.column) + ": " +
                parse_error.message);
            *report = failed;
        }
        if (error != nullptr) *error = "JSON parse error";
        return false;
    }
    const bool ok = parse_bundle_json(parsed, options, out, report);
    if (!ok && error != nullptr) {
        *error = "bundle import failed";
        if (report != nullptr && !report->errors.empty()) {
            *error = report->errors.front();
        }
    }
    return ok;
}

bool export_bundle_file(const TraceBundle& bundle,
                        const std::filesystem::path& path, bool pretty,
                        std::string* error) {
    return atomic_write_file(path, bundle.to_json_string(pretty, true), error);
}

bool import_bundle_file(const std::filesystem::path& path,
                        const ShareOptions& options, TraceBundle& out,
                        ImportReport* report, std::string* error) {
    std::string text;
    if (!read_text_file(path, text, error)) return false;
    return trace_bundle_from_json_string(text, options, out, report, error);
}

bool export_store_to_file(TraceStore& store, const StoreFilter& filter,
                          const std::filesystem::path& path, bool pretty,
                          ImportReport* report_out, std::string* error) {
    ImportReport report;
    TraceBundle bundle;
    bundle.producer = "qwan.reasoning.cache.store";
    const auto records = store.list(filter);
    for (const auto& record : records) {
        Trace trace;
        if (!store.get(record.id, trace, error)) {
            report.ok = false;
            report.errors.push_back("failed to read trace " + record.id);
            if (report_out != nullptr) *report_out = report;
            return false;
        }
        report.imported_ids.push_back(trace.id);
        ++report.imported;
        report.bytes_out += trace_content_bytes(trace);
        bundle.traces.push_back(std::move(trace));
    }
    if (!export_bundle_file(bundle, path, pretty, error)) {
        report.ok = false;
        report.errors.push_back(error != nullptr ? *error : "write failed");
        if (report_out != nullptr) *report_out = report;
        return false;
    }
    ++store.accounting().export_count;
    if (report_out != nullptr) *report_out = report;
    return true;
}

bool import_traces_to_store(TraceStore& store, const TraceBundle& bundle,
                            const PutOptions& put_options,
                            ImportReport* report_out, std::string* error) {
    ImportReport report;
    for (const auto& trace : bundle.traces) {
        StoreWriteResult result =
            store.put_trace(trace, put_options);
        if (!result.ok) {
            report.ok = false;
            report.errors.push_back(result.error.empty()
                                        ? "store put failed"
                                        : result.error);
            if (error != nullptr) *error = report.errors.back();
            if (report_out != nullptr) *report_out = report;
            return false;
        }
        ++report.imported;
        report.imported_ids.push_back(result.id);
        report.bytes_out += trace_content_bytes(trace);
    }
    ++store.accounting().import_count;
    if (report_out != nullptr) *report_out = report;
    return true;
}

}  // namespace cache
}  // namespace reasoning
}  // namespace qwan
