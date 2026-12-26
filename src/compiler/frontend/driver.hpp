// QWAN compiler frontend — driver: lexing, parsing, import resolution and
// semantic analysis entry points. C++17 standard library only.
#pragma once

#include "ast.hpp"
#include "sema.hpp"
#include "source.hpp"

#include <cstddef>
#include <functional>
#include <memory>
#include <string>
#include <vector>

namespace qwan::compiler::frontend {

struct ParsedModule;
using ParsedModulePtr = std::shared_ptr<ParsedModule>;

// Optional host-provided file reader (path -> contents). When set it is tried
// before the local filesystem.
using FileReader = std::function<bool(const std::string&, std::string&)>;

// One resolved (or failed) import edge of a parsed module.
struct ParsedImport {
    std::string requestedPath;
    std::string resolvedPath;  // lexically normalized path when found
    std::string canonicalPath; // same normalized path (kept for tooling)
    std::string alias;
    Span span;
    ParsedModulePtr module; // null when missing, cyclic, or over limits
    bool found = false;
    bool cycle = false;
};

// Result of lexing + parsing a single source file plus its import tree.
struct ParsedModule {
    std::string path;          // display path / file name
    std::string canonicalPath; // normalized path used for cycle detection
    std::string source;
    Program program;
    DiagnosticBag diagnostics; // lex/parse/import diagnostics for this file
    std::vector<ParsedImport> imports;
    bool readOk = true;

    // Options forwarded to semantic analysis by analyze_module().
    std::string schemaPath;
    std::string settingsPath;
    bool loadSettings = true;
    bool requireSettingsSchema = false;
    std::string modelName;
    bool requireModel = true;
    bool allowAbsolutePaths = false;
    FileReader fileReader;

    bool hasParseErrors() const { return diagnostics.hasErrors(); }
    // True when this module and all transitively imported modules parsed
    // without errors.
    bool ok() const;
};

struct ParseOptions {
    std::vector<std::string> includeDirs;
    bool resolveImports = true;
    bool allowAbsolutePaths = false;
    std::size_t maxImportDepth = 32;
    std::size_t maxFiles = 256;
    bool strictSyntax = true;
    bool allowTopLevelOps = true;
    FileReader fileReader;

    // Settings / model selection forwarded to analyze_module().
    std::string schemaPath;
    std::string settingsPath;
    bool loadSettings = true;
    bool requireSettingsSchema = false;
    std::string modelName;
    bool requireModel = true;
};

// Parse a source string. Relative imports resolve against the directory of
// `fileName` (when it names a path) and then against `includeDirs`.
ParsedModule parse_string(const std::string& source,
                          const std::string& fileName = "<input>",
                          const ParseOptions& options = ParseOptions());

// Read and parse a file from disk (or `options.fileReader`), resolving its
// import tree.
ParsedModule parse_file(const std::string& path,
                        const ParseOptions& options = ParseOptions());

// Parse + resolve imports + run semantic analysis. Parse diagnostics from the
// module and all imported modules are merged with semantic diagnostics.
CheckedModule analyze_module(const ParsedModule& module);
CheckedModule analyze_module(const ParsedModule& module,
                             const ParseOptions& options);

// Format all diagnostics of a module tree with source excerpts.
std::string formatModuleDiagnostics(const ParsedModule& module);

// Path helpers exposed for tooling and tests.
std::string normalizePath(const std::string& path);
std::string directoryOf(const std::string& path);
std::string joinPaths(const std::string& dir, const std::string& rel);
bool isAbsolutePath(const std::string& path);

} // namespace qwan::compiler::frontend
