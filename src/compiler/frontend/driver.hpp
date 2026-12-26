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

// One resolved (or failed) import edge of a parsed module.
struct ParsedImport {
    std::string requestedPath;
    std::string resolvedPath; // lexically normalized path when found
    std::string alias;
    Span span;
    ParsedModulePtr module; // null when missing or cyclic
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

    bool hasParseErrors() const { return diagnostics.hasErrors(); }
    // True when this module and all transitively imported modules parsed
    // without errors.
    bool ok() const;
};

// Optional host-provided file reader (path -> contents). When set, it is used
// before the local filesystem, which lets tests run against an in-memory map.
using FileReader = std::function<bool(const std::string&, std::string&)>;

struct ParseOptions {
    std::vector<std::string> includeDirs;
    bool resolveImports = true;
    bool allowAbsolutePaths = true;
    std::size_t maxImportDepth = 64;
    FileReader fileReader;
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

// Format all diagnostics of a module tree with source excerpts.
std::string formatModuleDiagnostics(const ParsedModule& module);

// Path helpers exposed for tooling and tests.
std::string normalizePath(const std::string& path);
std::string directoryOf(const std::string& path);
std::string joinPaths(const std::string& dir, const std::string& rel);
bool isAbsolutePath(const std::string& path);

} // namespace qwan::compiler::frontend
