#include "driver.hpp"

#include "lexer.hpp"
#include "parser.hpp"

#include <algorithm>
#include <fstream>
#include <map>
#include <set>
#include <sstream>
#include <utility>

namespace qwan::compiler::frontend {

// ---- path helpers ---------------------------------------------------------

bool isAbsolutePath(const std::string& path) {
    if (path.empty()) return false;
    if (path[0] == '/' || path[0] == '\\') return true;
    return path.size() >= 2 && path[1] == ':';
}

std::string normalizePath(const std::string& path) {
    if (path.empty()) return path;
    std::string p = path;
    for (char& c : p) {
        if (c == '\\') c = '/';
    }
    const bool absolute = p[0] == '/';
    std::vector<std::string> parts;
    std::size_t i = 0;
    while (i < p.size()) {
        while (i < p.size() && p[i] == '/') ++i;
        if (i >= p.size()) break;
        std::size_t j = i;
        while (j < p.size() && p[j] != '/') ++j;
        std::string seg = p.substr(i, j - i);
        i = j;
        if (seg == ".") continue;
        if (seg == "..") {
            if (!parts.empty() && parts.back() != "..") {
                parts.pop_back();
            } else if (!absolute) {
                parts.push_back("..");
            }
        } else {
            parts.push_back(std::move(seg));
        }
    }
    std::string out = absolute ? "/" : std::string();
    for (std::size_t k = 0; k < parts.size(); ++k) {
        if (k) out += '/';
        out += parts[k];
    }
    if (out.empty()) out = absolute ? "/" : ".";
    return out;
}

std::string directoryOf(const std::string& path) {
    if (path.empty()) return {};
    std::string p = path;
    for (char& c : p) {
        if (c == '\\') c = '/';
    }
    std::size_t pos = p.find_last_of('/');
    if (pos == std::string::npos) return {};
    if (pos == 0) return "/";
    return p.substr(0, pos);
}

std::string joinPaths(const std::string& dir, const std::string& rel) {
    if (rel.empty()) return dir;
    if (isAbsolutePath(rel) || dir.empty()) return rel;
    if (dir == "/") return "/" + rel;
    return dir + "/" + rel;
}

// ---- parsing context ------------------------------------------------------

namespace {

struct ParseContext {
    const ParseOptions* options = nullptr;
    std::vector<std::string> stack; // normalized paths currently being parsed
    std::map<std::string, ParsedModulePtr> cache;
};

bool readableFileName(const std::string& path) {
    return !path.empty() && path[0] != '<';
}

bool readFileContents(const std::string& path, const ParseOptions& options,
                      std::string& contents) {
    if (options.fileReader) {
        return options.fileReader(path, contents);
    }
    std::ifstream in(path, std::ios::binary);
    if (!in) return false;
    std::ostringstream out;
    out << in.rdbuf();
    if (in.bad()) return false;
    contents = out.str();
    return true;
}

bool looksLikeUrl(const std::string& spec) {
    // Any colon outside a drive-letter prefix is treated as a scheme.
    for (std::size_t i = 0; i < spec.size(); ++i) {
        if (spec[i] == ':') {
            if (i == 1 && ((spec[0] >= 'a' && spec[0] <= 'z') ||
                           (spec[0] >= 'A' && spec[0] <= 'Z'))) {
                continue; // Windows drive letter
            }
            return true;
        }
    }
    return false;
}

std::vector<std::string> importCandidates(const std::string& request,
                                          const std::string& baseDir,
                                          const ParseOptions& options) {
    std::vector<std::string> out;
    auto add = [&](const std::string& p) {
        if (p.empty()) return;
        if (std::find(out.begin(), out.end(), p) == out.end()) out.push_back(p);
    };
    auto addVariants = [&](const std::string& base) {
        add(base);
        std::size_t slash = base.find_last_of('/');
        std::string leaf =
            slash == std::string::npos ? base : base.substr(slash + 1);
        if (leaf.find('.') == std::string::npos) {
            add(base + ".qms");
        }
    };

    if (isAbsolutePath(request) || request[0] == '/') {
        addVariants(request);
        return out;
    }
    if (!baseDir.empty()) addVariants(joinPaths(baseDir, request));
    for (const std::string& dir : options.includeDirs) {
        if (!dir.empty()) addVariants(joinPaths(dir, request));
    }
    if (baseDir.empty() && options.includeDirs.empty()) {
        addVariants(request);
    }
    return out;
}

ParsedModulePtr parseInternal(const std::string& source,
                              const std::string& displayPath,
                              const std::string& canonicalPath,
                              ParseContext& ctx, std::size_t depth);

ParsedModulePtr parseInternal(const std::string& source,
                              const std::string& displayPath,
                              const std::string& canonicalPath,
                              ParseContext& ctx, std::size_t depth) {
    auto mod = std::make_shared<ParsedModule>();
    mod->path = displayPath;
    mod->canonicalPath = canonicalPath;
    mod->source = source;
    mod->diagnostics.setDefaultFile(displayPath);

    LexResult lexed = Lexer::lex(source, displayPath);
    mod->diagnostics.merge(lexed.diagnostics);

    Parser parser(std::move(lexed.tokens), displayPath, mod->diagnostics);
    mod->program = parser.parseProgram();

    const ParseOptions& options = *ctx.options;
    if (!options.resolveImports) return mod;

    std::string basePath = canonicalPath.empty() ? displayPath : canonicalPath;
    std::string baseDir;
    if (readableFileName(basePath)) baseDir = directoryOf(basePath);

    for (ImportDecl& decl : mod->program.imports) {
        ParsedImport pi;
        pi.requestedPath = decl.path;
        pi.alias = decl.alias;
        pi.span = decl.span;

        if (decl.path.empty()) {
            mod->diagnostics.error(
                "DRIVER003", "import path must not be empty", decl.span,
                displayPath);
            mod->imports.push_back(std::move(pi));
            continue;
        }
        if (looksLikeUrl(decl.path)) {
            mod->diagnostics.error(
                "DRIVER003",
                "import path '" + decl.path +
                    "' must be a relative file path, not a URL",
                decl.span, displayPath);
            mod->imports.push_back(std::move(pi));
            continue;
        }
        if (isAbsolutePath(decl.path) && !options.allowAbsolutePaths) {
            mod->diagnostics.error(
                "DRIVER003",
                "absolute import path '" + decl.path +
                    "' is not allowed by the current options",
                decl.span, displayPath);
            mod->imports.push_back(std::move(pi));
            continue;
        }
        if (depth >= options.maxImportDepth) {
            mod->diagnostics.error(
                "DRIVER004",
                "import depth limit (" +
                    std::to_string(options.maxImportDepth) +
                    ") exceeded while resolving '" + decl.path + "'",
                decl.span, displayPath);
            mod->imports.push_back(std::move(pi));
            continue;
        }

        std::vector<std::string> candidates =
            importCandidates(decl.path, baseDir, options);
        std::string resolved;
        std::string contents;
        bool fromCache = false;
        ParsedModulePtr cached;
        for (const std::string& candidate : candidates) {
            std::string norm = normalizePath(candidate);
            auto cit = ctx.cache.find(norm);
            if (cit != ctx.cache.end()) {
                resolved = norm;
                cached = cit->second;
                fromCache = true;
                break;
            }
            if (readFileContents(candidate, options, contents)) {
                resolved = norm;
                fromCache = false;
                break;
            }
        }
        if (resolved.empty()) {
            mod->diagnostics.error(
                "DRIVER001", "cannot resolve import '" + decl.path + "'",
                decl.span, displayPath,
                baseDir.empty() ? std::string()
                                : "searched relative to '" + baseDir + "'");
            mod->imports.push_back(std::move(pi));
            continue;
        }

        pi.resolvedPath = resolved;
        decl.resolvedPath = resolved;
        pi.found = true;

        bool inStack =
            std::find(ctx.stack.begin(), ctx.stack.end(), resolved) !=
            ctx.stack.end();
        if (inStack) {
            pi.cycle = true;
            mod->diagnostics.error(
                "DRIVER002",
                "import cycle detected: '" + decl.path +
                    "' is already being parsed",
                decl.span, displayPath);
            mod->imports.push_back(std::move(pi));
            continue;
        }

        if (fromCache) {
            pi.module = cached;
        } else {
            ctx.stack.push_back(resolved);
            ParsedModulePtr child =
                parseInternal(contents, resolved, resolved, ctx, depth + 1);
            ctx.stack.pop_back();
            ctx.cache[resolved] = child;
            pi.module = child;
        }
        mod->imports.push_back(std::move(pi));
    }

    return mod;
}

void collectParseDiagnostics(const ParsedModule& module, DiagnosticBag& out,
                             std::set<const ParsedModule*>& visited) {
    if (!visited.insert(&module).second) return;
    out.merge(module.diagnostics);
    for (const ParsedImport& imp : module.imports) {
        if (imp.module) collectParseDiagnostics(*imp.module, out, visited);
    }
}

void appendImported(const ParsedModule& module,
                    std::vector<ImportedModule>& out) {
    for (const ParsedImport& imp : module.imports) {
        ImportedModule im;
        im.program = imp.module ? &imp.module->program : nullptr;
        im.path = imp.resolvedPath.empty() ? imp.requestedPath
                                           : imp.resolvedPath;
        im.alias = imp.alias;
        im.span = imp.span;
        if (imp.module) appendImported(*imp.module, im.imports);
        out.push_back(std::move(im));
    }
}

void collectFormatting(const ParsedModule& module,
                       std::set<const ParsedModule*>& visited,
                       std::string& out) {
    if (!visited.insert(&module).second) return;
    for (const Diagnostic& d : module.diagnostics.all()) {
        out += formatDiagnostic(d, module.source);
    }
    for (const ParsedImport& imp : module.imports) {
        if (imp.module) collectFormatting(*imp.module, visited, out);
    }
}

} // namespace

// ---- public driver API ----------------------------------------------------

bool ParsedModule::ok() const {
    if (diagnostics.hasErrors()) return false;
    for (const ParsedImport& imp : imports) {
        if (imp.found && !imp.cycle) {
            if (!imp.module || !imp.module->ok()) return false;
        } else if (!imp.found) {
            return false;
        }
    }
    return true;
}

ParsedModule parse_string(const std::string& source,
                          const std::string& fileName,
                          const ParseOptions& options) {
    ParseContext ctx;
    ctx.options = &options;
    std::string display = fileName.empty() ? std::string("<input>") : fileName;
    std::string canonical;
    if (readableFileName(display)) {
        canonical = normalizePath(display);
        ctx.stack.push_back(canonical);
    }
    ParsedModulePtr mod =
        parseInternal(source, display, canonical, ctx, 0);
    if (!canonical.empty()) ctx.stack.pop_back();
    return std::move(*mod);
}

ParsedModule parse_file(const std::string& path,
                        const ParseOptions& options) {
    ParseContext ctx;
    ctx.options = &options;
    std::string canonical = normalizePath(path);
    std::string source;
    if (!readFileContents(path, options, source)) {
        ParsedModule failed;
        failed.path = path;
        failed.canonicalPath = canonical;
        failed.readOk = false;
        failed.diagnostics.setDefaultFile(path);
        failed.diagnostics.error(
            "DRIVER005", "cannot read source file '" + path + "'", Span{},
            path);
        return failed;
    }
    ctx.stack.push_back(canonical);
    ParsedModulePtr mod = parseInternal(source, path, canonical, ctx, 0);
    ctx.stack.pop_back();
    return std::move(*mod);
}

CheckedModule analyze_module(const ParsedModule& module) {
    DiagnosticBag parseDiagnostics;
    std::set<const ParsedModule*> visited;
    collectParseDiagnostics(module, parseDiagnostics, visited);

    if (parseDiagnostics.hasErrors()) {
        CheckedModule early;
        early.version = module.program.version;
        early.hasModel = module.program.hasModel;
        early.hasTrain = module.program.hasTrain;
        if (module.program.hasModel) {
            early.modelName = module.program.model.name;
        }
        early.diagnostics = std::move(parseDiagnostics);
        return early;
    }

    SemanticOptions options;
    options.requireModel = true;
    appendImported(module, options.imports);

    CheckedModule checked = analyze(module.program, options);
    for (Diagnostic& d : checked.diagnostics.all()) {
        if (d.file.empty()) {
            d.file = module.path.empty() ? std::string("<input>") : module.path;
        }
    }

    DiagnosticBag merged;
    merged.merge(parseDiagnostics);
    merged.merge(checked.diagnostics);
    checked.diagnostics = std::move(merged);
    return checked;
}

std::string formatModuleDiagnostics(const ParsedModule& module) {
    std::string out;
    std::set<const ParsedModule*> visited;
    collectFormatting(module, visited, out);
    return out;
}

} // namespace qwan::compiler::frontend
