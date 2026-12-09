#pragma once

// ---------------------------------------------------------------------------
// Lightweight AST / symbol scanning.
//
// This is a line-oriented scanner, not a full parser. It exists so recipes that
// need to know "what functions and classes does this file declare" can ask
// without pulling in a compiler front end. Only Python is implemented; other
// languages return an empty node list rather than guessed results.
// ---------------------------------------------------------------------------

#include <cctype>
#include <map>
#include <string>
#include <string_view>
#include <vector>

enum class Language {
    Python, Cpp, Java, JavaScript, TypeScript, Rust, Go, C, Shell, Unknown
};

enum class AstNodeKind { Function, Class, Unknown };

struct AstNode {
    AstNodeKind kind = AstNodeKind::Unknown;
    std::string name;
    int line = 0;     // 1-based
    int indent = 0;   // leading whitespace characters
};

enum class PySymbolKind { Function, Class, Method, Unknown };

struct PySymbol {
    PySymbolKind kind = PySymbolKind::Unknown;
    std::string name;
    int line = 0;
    int indent = 0;
    bool public_name = true;
};

struct PySemanticModel {
    std::map<std::string, PySymbol> symbol_table;
    std::vector<std::string> declaration_order;
};

namespace qwan_ast_detail {

inline bool is_ident_char(char c) {
    return std::isalnum(static_cast<unsigned char>(c)) || c == '_';
}

// Read the identifier after "def " / "class " up to '(' or ':'.
inline std::string read_name(std::string_view body, std::size_t from) {
    std::string name;
    while (from < body.size()) {
        char c = body[from];
        if (c == '(' || c == ':' || std::isspace(static_cast<unsigned char>(c))) break;
        if (!is_ident_char(c)) break;
        name += c;
        ++from;
    }
    return name;
}

}  // namespace qwan_ast_detail

inline std::vector<AstNode> extract_ast_nodes(const std::string& source, Language lang) {
    std::vector<AstNode> nodes;
    if (lang != Language::Python) return nodes;  // unsupported languages stay empty

    int line_no = 1;
    std::size_t pos = 0;
    while (pos <= source.size()) {
        const std::size_t nl = source.find('\n', pos);
        const std::string_view line =
            nl == std::string::npos
                ? std::string_view(source).substr(pos)
                : std::string_view(source).substr(pos, nl - pos);

        std::size_t i = 0;
        while (i < line.size() && (line[i] == ' ' || line[i] == '\t')) ++i;
        std::string_view body = line.substr(i);
        if (body.rfind("async ", 0) == 0) body.remove_prefix(6);

        if (body.rfind("def ", 0) == 0) {
            std::string name = qwan_ast_detail::read_name(body, 4);
            if (!name.empty()) {
                nodes.push_back(AstNode{AstNodeKind::Function, std::move(name), line_no,
                                        static_cast<int>(i)});
            }
        } else if (body.rfind("class ", 0) == 0) {
            std::string name = qwan_ast_detail::read_name(body, 6);
            if (!name.empty()) {
                nodes.push_back(AstNode{AstNodeKind::Class, std::move(name), line_no,
                                        static_cast<int>(i)});
            }
        }

        if (nl == std::string::npos) break;
        pos = nl + 1;
        ++line_no;
    }
    return nodes;
}

inline PySemanticModel analyze_python_semantics(const std::string& /*source*/,
                                                const std::vector<AstNode>& nodes) {
    PySemanticModel model;
    for (const auto& node : nodes) {
        if (node.kind == AstNodeKind::Unknown || node.name.empty()) continue;

        PySymbol sym;
        sym.name = node.name;
        sym.line = node.line;
        sym.indent = node.indent;
        sym.public_name = node.name[0] != '_';
        if (node.kind == AstNodeKind::Class) {
            sym.kind = PySymbolKind::Class;
        } else {
            sym.kind = node.indent > 0 ? PySymbolKind::Method : PySymbolKind::Function;
        }

        if (model.symbol_table.find(sym.name) == model.symbol_table.end()) {
            model.declaration_order.push_back(sym.name);
        }
        model.symbol_table[sym.name] = std::move(sym);
    }
    return model;
}
