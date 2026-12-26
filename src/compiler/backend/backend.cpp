#include "backend.hpp"

#include <cstdio>
#include <fstream>
#include <sstream>

#include "manifest.hpp"
#include "qbin_emitter.hpp"

namespace qwan {
namespace compiler {
namespace backend {

std::string Diagnostic::toString() const {
    const char* sev = "info";
    if (severity == Severity::Warning) sev = "warning";
    if (severity == Severity::Error) sev = "error";
    std::ostringstream os;
    os << sev << " [" << code << "]";
    if (section_id != 0) os << " section=" << section_id;
    os << ": " << message;
    return os.str();
}

void Diagnostics::add(Severity severity, const std::string& code,
                      const std::string& message, std::uint32_t section_id) {
    Diagnostic d;
    d.severity = severity;
    d.code = code;
    d.message = message;
    d.section_id = section_id;
    entries_.push_back(std::move(d));
}

void Diagnostics::info(const std::string& code, const std::string& message,
                       std::uint32_t section_id) {
    add(Severity::Info, code, message, section_id);
}

void Diagnostics::warning(const std::string& code, const std::string& message,
                          std::uint32_t section_id) {
    add(Severity::Warning, code, message, section_id);
}

void Diagnostics::error(const std::string& code, const std::string& message,
                        std::uint32_t section_id) {
    add(Severity::Error, code, message, section_id);
}

bool Diagnostics::hasErrors() const {
    for (const Diagnostic& d : entries_) {
        if (d.severity == Severity::Error) return true;
    }
    return false;
}

bool Diagnostics::hasWarnings() const {
    for (const Diagnostic& d : entries_) {
        if (d.severity == Severity::Warning) return true;
    }
    return false;
}

std::size_t Diagnostics::errorCount() const {
    std::size_t n = 0;
    for (const Diagnostic& d : entries_) {
        if (d.severity == Severity::Error) ++n;
    }
    return n;
}

std::string Diagnostics::format() const {
    std::ostringstream os;
    for (const Diagnostic& d : entries_) {
        os << d.toString() << "\n";
    }
    return os.str();
}

std::string BuildResult::error() const {
    for (const Diagnostic& d : diagnostics.entries()) {
        if (d.severity == Severity::Error) return d.toString();
    }
    return std::string();
}

bool writeFileAtomic(const std::string& path,
                     const std::vector<std::uint8_t>& bytes,
                     Diagnostics& diagnostics) {
    if (path.empty()) {
        diagnostics.error("io_error", "output path is empty");
        return false;
    }
    const std::string tmp = path + ".tmp";
    {
        std::ofstream out(tmp, std::ios::binary | std::ios::trunc);
        if (!out) {
            diagnostics.error("io_error", "cannot open temporary output '" + tmp + "'");
            return false;
        }
        if (!bytes.empty()) {
            out.write(reinterpret_cast<const char*>(bytes.data()),
                      static_cast<std::streamsize>(bytes.size()));
        }
        out.flush();
        if (!out.good()) {
            out.close();
            std::remove(tmp.c_str());
            diagnostics.error("io_error", "failed writing temporary output '" + tmp + "'");
            return false;
        }
    }
    if (std::rename(tmp.c_str(), path.c_str()) != 0) {
        std::remove(tmp.c_str());
        diagnostics.error("io_error",
                          "failed atomic rename '" + tmp + "' -> '" + path + "'");
        return false;
    }
    return true;
}

BuildResult compile(const EmitterModel& model, const BuildOptions& options) {
    BuildResult result;
    result.output_path = options.output_path;

    EmitOutput emitted;
    if (!emitQbin(model, options, result.diagnostics, emitted)) {
        result.ok = false;
        return result;
    }
    result.bytes = std::move(emitted.bytes);
    result.manifest = std::move(emitted.manifest);

    if (options.write_file && !options.output_path.empty()) {
        if (!writeFileAtomic(options.output_path, result.bytes,
                             result.diagnostics)) {
            result.ok = false;
            return result;
        }
    }
    if (!options.manifest_path.empty()) {
        const std::string json = manifestToJson(result.manifest, true);
        std::vector<std::uint8_t> mbytes(json.begin(), json.end());
        if (!writeFileAtomic(options.manifest_path, mbytes,
                             result.diagnostics)) {
            result.ok = false;
            return result;
        }
    }
    result.ok = !result.diagnostics.hasErrors();
    return result;
}

BuildResult compile(const EmitterModel& model, const BuildOptions& options,
                    std::vector<std::uint8_t>& out_bytes) {
    BuildResult result = compile(model, options);
    if (result.ok) out_bytes = result.bytes;
    return result;
}

BuildResult compile(const EmitterModel& model) {
    BuildOptions options;
    options.write_file = false;
    return compile(model, options);
}

} // namespace backend
} // namespace compiler
} // namespace qwan
