// QWAN compiler frontend — source locations, spans, and diagnostics.
// C++17 standard library only.
#pragma once

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <sstream>
#include <string>
#include <vector>

namespace qwan::compiler::frontend {

// A point in a source file. 1-based line/column; offset is a 0-based byte
// offset into the source text.
struct Position {
    std::size_t offset = 0;
    std::uint32_t line = 1;
    std::uint32_t column = 1;
};

// Half-open source range [begin, end).
struct Span {
    Position begin;
    Position end;

    bool empty() const { return begin.offset >= end.offset; }

    static Span merge(const Span& a, const Span& b) {
        Span s;
        s.begin = a.begin.offset <= b.begin.offset ? a.begin : b.begin;
        s.end = a.end.offset >= b.end.offset ? a.end : b.end;
        return s;
    }
};

inline Span makeSpan(const Position& begin, const Position& end) {
    Span s;
    s.begin = begin;
    s.end = end;
    return s;
}

enum class Severity { Note, Warning, Error, Fatal };

inline const char* severityName(Severity s) {
    switch (s) {
        case Severity::Note: return "note";
        case Severity::Warning: return "warning";
        case Severity::Error: return "error";
        case Severity::Fatal: return "fatal";
    }
    return "error";
}

struct Diagnostic {
    Severity severity = Severity::Error;
    std::string code;
    std::string message;
    std::string file;
    std::uint32_t line = 0;   // 1-based, 0 when unavailable
    std::uint32_t column = 0; // 1-based, 0 when unavailable
    std::uint32_t length = 0; // caret length in source columns
    Span span;
    std::string detail; // optional secondary note
};

namespace detail {

inline std::vector<std::string> splitLines(const std::string& source) {
    std::vector<std::string> lines;
    std::string cur;
    for (std::size_t i = 0; i < source.size(); ++i) {
        char c = source[i];
        if (c == '\r') {
            if (i + 1 < source.size() && source[i + 1] == '\n') ++i;
            lines.push_back(cur);
            cur.clear();
        } else if (c == '\n') {
            lines.push_back(cur);
            cur.clear();
        } else {
            cur.push_back(c);
        }
    }
    lines.push_back(cur);
    return lines;
}

inline std::string expandTabs(const std::string& line) {
    std::string out;
    out.reserve(line.size());
    for (char c : line) {
        if (c == '\t') {
            std::size_t spaces = 4 - (out.size() % 4);
            out.append(spaces, ' ');
        } else {
            out.push_back(c);
        }
    }
    return out;
}

} // namespace detail

// Render one diagnostic with a source excerpt and caret underline.
inline std::string formatDiagnostic(const Diagnostic& d, const std::string& source,
                                    bool showSource = true) {
    std::ostringstream out;
    out << severityName(d.severity);
    if (!d.code.empty()) out << '[' << d.code << ']';
    out << ": " << d.message << '\n';
    std::string file = d.file.empty() ? std::string("<input>") : d.file;
    out << "  --> " << file;
    if (d.line > 0) {
        out << ':' << d.line;
        if (d.column > 0) out << ':' << d.column;
    }
    out << '\n';

    if (showSource && d.line > 0 && !source.empty()) {
        std::vector<std::string> lines = detail::splitLines(source);
        if (static_cast<std::size_t>(d.line - 1) < lines.size()) {
            const std::string raw = lines[static_cast<std::size_t>(d.line - 1)];
            const std::string expanded = detail::expandTabs(raw);
            std::string lineNo = std::to_string(d.line);
            std::string pad(lineNo.size(), ' ');
            out << pad << " |\n";
            out << lineNo << " | " << expanded << '\n';

            // Compute visual column after tab expansion.
            std::size_t col0 = d.column > 0 ? static_cast<std::size_t>(d.column - 1) : 0;
            std::size_t visCol = 0;
            for (std::size_t i = 0; i < col0 && i < raw.size(); ++i) {
                if (raw[i] == '\t') {
                    visCol += 4 - (visCol % 4);
                } else {
                    ++visCol;
                }
            }
            std::uint32_t len = d.length == 0 ? 1 : d.length;
            out << pad << " | " << std::string(visCol, ' ')
                << std::string(len, '^') << '\n';
        }
    }
    if (!d.detail.empty()) out << "  note: " << d.detail << '\n';
    return out.str();
}

class DiagnosticBag {
public:
    DiagnosticBag() = default;
    explicit DiagnosticBag(std::string defaultFile)
        : defaultFile_(std::move(defaultFile)) {}

    void setDefaultFile(std::string file) { defaultFile_ = std::move(file); }
    const std::string& defaultFile() const { return defaultFile_; }

    void report(Severity severity, std::string code, std::string message,
                const Span& span = Span{}, std::string file = {},
                std::string detail = {}) {
        Diagnostic d;
        d.severity = severity;
        d.code = std::move(code);
        d.message = std::move(message);
        d.file = file.empty() ? defaultFile_ : std::move(file);
        d.detail = std::move(detail);
        d.span = span;
        d.line = span.begin.line;
        d.column = span.begin.column;
        if (span.end.offset > span.begin.offset) {
            std::size_t len = span.end.offset - span.begin.offset;
            if (len > 0xFFFFFFFFu) len = 0xFFFFFFFFu;
            d.length = static_cast<std::uint32_t>(len);
            // Multi-line spans: underline to end of first line.
            if (span.end.line != span.begin.line) {
                d.length = 1;
            }
        } else {
            d.length = 1;
        }
        diagnostics_.push_back(std::move(d));
    }

    void error(std::string code, std::string message, const Span& span = Span{},
               std::string file = {}, std::string detail = {}) {
        report(Severity::Error, std::move(code), std::move(message), span,
               std::move(file), std::move(detail));
    }

    void warning(std::string code, std::string message, const Span& span = Span{},
                 std::string file = {}, std::string detail = {}) {
        report(Severity::Warning, std::move(code), std::move(message), span,
               std::move(file), std::move(detail));
    }

    void note(std::string code, std::string message, const Span& span = Span{},
              std::string file = {}, std::string detail = {}) {
        report(Severity::Note, std::move(code), std::move(message), span,
               std::move(file), std::move(detail));
    }

    bool hasErrors() const {
        for (const Diagnostic& d : diagnostics_) {
            if (d.severity == Severity::Error || d.severity == Severity::Fatal) {
                return true;
            }
        }
        return false;
    }

    std::size_t errorCount() const {
        std::size_t n = 0;
        for (const Diagnostic& d : diagnostics_) {
            if (d.severity == Severity::Error || d.severity == Severity::Fatal) ++n;
        }
        return n;
    }

    std::size_t warningCount() const {
        std::size_t n = 0;
        for (const Diagnostic& d : diagnostics_) {
            if (d.severity == Severity::Warning) ++n;
        }
        return n;
    }

    std::size_t size() const { return diagnostics_.size(); }
    bool empty() const { return diagnostics_.empty(); }
    const std::vector<Diagnostic>& all() const { return diagnostics_; }
    std::vector<Diagnostic>& all() { return diagnostics_; }

    void merge(const DiagnosticBag& other) {
        for (const Diagnostic& d : other.diagnostics_) diagnostics_.push_back(d);
    }

    void clear() { diagnostics_.clear(); }

    std::string format(const std::string& source, bool showSource = true) const {
        std::ostringstream out;
        for (const Diagnostic& d : diagnostics_) {
            out << formatDiagnostic(d, source, showSource);
        }
        return out.str();
    }

private:
    std::string defaultFile_;
    std::vector<Diagnostic> diagnostics_;
};

} // namespace qwan::compiler::frontend
