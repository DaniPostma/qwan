// QWAN compiler frontend — source locations, spans, and diagnostics.
// Model-spec language v2 (plus declarative v2 extension blocks).
// C++17 standard library only.
#pragma once

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <sstream>
#include <string>
#include <utility>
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

inline bool isErrorSeverity(Severity s) {
    return s == Severity::Error || s == Severity::Fatal;
}

struct DiagnosticNote {
    std::string file;
    std::uint32_t line = 0;
    std::uint32_t column = 0;
    std::string message;
    Span span;
};

struct Diagnostic {
    Severity severity = Severity::Error;
    std::string code;
    std::string message;
    std::string hint;
    std::string file;
    std::uint32_t line = 0;   // 1-based, 0 when unavailable
    std::uint32_t column = 0; // 1-based, 0 when unavailable
    std::uint32_t length = 0; // caret length in source columns
    std::uint32_t endLine = 0;
    std::uint32_t endColumn = 0;
    Span span;
    std::string detail; // optional secondary note (legacy field)
    std::vector<DiagnosticNote> notes;

    bool isError() const { return isErrorSeverity(severity); }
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

inline std::string jsonEscape(const std::string& s) {
    std::string out;
    out.reserve(s.size() + 8);
    for (unsigned char c : s) {
        switch (c) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\b': out += "\\b"; break;
            case '\f': out += "\\f"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (c < 0x20) {
                    static const char* hex = "0123456789abcdef";
                    out += "\\u00";
                    out.push_back(hex[(c >> 4) & 0xF]);
                    out.push_back(hex[c & 0xF]);
                } else {
                    out.push_back(static_cast<char>(c));
                }
                break;
        }
    }
    return out;
}

} // namespace detail

// Render one diagnostic with a source excerpt and caret underline.
inline std::string formatDiagnostic(const Diagnostic& d, const std::string& source,
                                    bool showSource = true) {
    std::ostringstream out;
    std::string file = d.file.empty() ? std::string("<input>") : d.file;
    out << file;
    if (d.line > 0) {
        out << ':' << d.line;
        if (d.column > 0) out << ':' << d.column;
    }
    out << ": " << severityName(d.severity);
    if (!d.code.empty()) out << '[' << d.code << ']';
    out << ": " << d.message << '\n';
    if (!d.hint.empty()) {
        out << "  hint: " << d.hint << '\n';
    }
    if (!d.detail.empty()) {
        out << "  note: " << d.detail << '\n';
    }
    for (const DiagnosticNote& n : d.notes) {
        out << "  note: " << n.message;
        if (!n.file.empty() && n.line > 0) {
            out << " [" << n.file << ':' << n.line;
            if (n.column > 0) out << ':' << n.column;
            out << ']';
        }
        out << '\n';
    }

    if (showSource && d.line > 0 && !source.empty()) {
        std::vector<std::string> lines = detail::splitLines(source);
        if (static_cast<std::size_t>(d.line - 1) < lines.size()) {
            const std::string raw = lines[static_cast<std::size_t>(d.line - 1)];
            const std::string expanded = detail::expandTabs(raw);
            std::string lineNo = std::to_string(d.line);
            std::string pad(lineNo.size(), ' ');
            out << pad << " |\n";
            out << lineNo << " | " << expanded << '\n';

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
    return out.str();
}

// Machine-readable JSONL record per docs/spec/model-spec-language.md §10.2.
inline std::string formatDiagnosticJson(const Diagnostic& d) {
    std::ostringstream out;
    out << "{\"severity\":\"" << severityName(d.severity)
        << "\",\"code\":\"" << detail::jsonEscape(d.code)
        << "\",\"file\":\"" << detail::jsonEscape(d.file.empty() ? "<input>" : d.file)
        << "\",\"line\":" << (d.line == 0 ? 1 : d.line)
        << ",\"column\":" << (d.column == 0 ? 1 : d.column)
        << ",\"message\":\"" << detail::jsonEscape(d.message) << '"';
    if (!d.hint.empty()) {
        out << ",\"hint\":\"" << detail::jsonEscape(d.hint) << '"';
    }
    if (d.endLine > 0) out << ",\"end_line\":" << d.endLine;
    if (d.endColumn > 0) out << ",\"end_column\":" << d.endColumn;
    if (!d.notes.empty() || !d.detail.empty()) {
        out << ",\"notes\":[";
        bool first = true;
        if (!d.detail.empty()) {
            out << "{\"file\":\"" << detail::jsonEscape(d.file)
                << "\",\"line\":" << d.line << ",\"column\":" << d.column
                << ",\"message\":\"" << detail::jsonEscape(d.detail) << "\"}";
            first = false;
        }
        for (const DiagnosticNote& n : d.notes) {
            if (!first) out << ',';
            first = false;
            out << "{\"file\":\"" << detail::jsonEscape(n.file)
                << "\",\"line\":" << n.line << ",\"column\":" << n.column
                << ",\"message\":\"" << detail::jsonEscape(n.message) << "\"}";
        }
        out << ']';
    }
    out << '}';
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
                std::string hint = {}, std::string detail = {}) {
        Diagnostic d;
        d.severity = severity;
        d.code = std::move(code);
        d.message = std::move(message);
        d.file = file.empty() ? defaultFile_ : std::move(file);
        d.hint = std::move(hint);
        d.detail = std::move(detail);
        d.span = span;
        d.line = span.begin.line;
        d.column = span.begin.column;
        d.endLine = span.end.line;
        d.endColumn = span.end.column;
        if (span.end.offset > span.begin.offset) {
            std::size_t len = span.end.offset - span.begin.offset;
            if (len > 0xFFFFFFFFu) len = 0xFFFFFFFFu;
            d.length = static_cast<std::uint32_t>(len);
            if (span.end.line != span.begin.line) d.length = 1;
        } else {
            d.length = 1;
        }
        diagnostics_.push_back(std::move(d));
    }

    void error(std::string code, std::string message, const Span& span = Span{},
               std::string file = {}, std::string hint = {},
               std::string detail = {}) {
        report(Severity::Error, std::move(code), std::move(message), span,
               std::move(file), std::move(hint), std::move(detail));
    }

    void fatal(std::string code, std::string message, const Span& span = Span{},
               std::string file = {}, std::string hint = {},
               std::string detail = {}) {
        report(Severity::Fatal, std::move(code), std::move(message), span,
               std::move(file), std::move(hint), std::move(detail));
    }

    void warning(std::string code, std::string message, const Span& span = Span{},
                 std::string file = {}, std::string hint = {},
                 std::string detail = {}) {
        report(Severity::Warning, std::move(code), std::move(message), span,
               std::move(file), std::move(hint), std::move(detail));
    }

    void note(std::string code, std::string message, const Span& span = Span{},
              std::string file = {}, std::string hint = {},
              std::string detail = {}) {
        report(Severity::Note, std::move(code), std::move(message), span,
               std::move(file), std::move(hint), std::move(detail));
    }

    bool hasErrors() const {
        for (const Diagnostic& d : diagnostics_) {
            if (d.isError()) return true;
        }
        return false;
    }

    std::size_t errorCount() const {
        std::size_t n = 0;
        for (const Diagnostic& d : diagnostics_) {
            if (d.isError()) ++n;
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

    // Deterministic ordering: file, line, column, code, message.
    void sortDeterministic() {
        std::stable_sort(diagnostics_.begin(), diagnostics_.end(),
                         [](const Diagnostic& a, const Diagnostic& b) {
                             if (a.file != b.file) return a.file < b.file;
                             if (a.line != b.line) return a.line < b.line;
                             if (a.column != b.column) return a.column < b.column;
                             if (a.code != b.code) return a.code < b.code;
                             return a.message < b.message;
                         });
    }

    std::string format(const std::string& source, bool showSource = true) const {
        std::ostringstream out;
        for (const Diagnostic& d : diagnostics_) {
            out << formatDiagnostic(d, source, showSource);
        }
        return out.str();
    }

    std::string formatJsonLines() const {
        std::ostringstream out;
        for (const Diagnostic& d : diagnostics_) {
            out << formatDiagnosticJson(d) << '\n';
        }
        return out.str();
    }

private:
    std::string defaultFile_;
    std::vector<Diagnostic> diagnostics_;
};

} // namespace qwan::compiler::frontend
