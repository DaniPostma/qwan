#pragma once

// ---------------------------------------------------------------------------
// Python source semantics shared by the transform recipes.
//
// The transform scaffolds (01-12) call is_python_path() before rewriting any
// source. This header exists so every one of those units can include the same
// definition instead of each carrying its own copy.
// ---------------------------------------------------------------------------

#include <algorithm>
#include <cctype>
#include <string>
#include <string_view>

// True for Python source paths: `.py` and `.pyi`, case-insensitive.
// Query strings and trailing whitespace are not stripped — recipes receive
// repository-relative paths, not URLs.
inline bool is_python_path(std::string_view rel_path) {
    auto ends_with_ci = [](std::string_view s, std::string_view suffix) {
        if (s.size() < suffix.size()) return false;
        const std::size_t off = s.size() - suffix.size();
        for (std::size_t i = 0; i < suffix.size(); ++i) {
            unsigned char a = static_cast<unsigned char>(s[off + i]);
            unsigned char b = static_cast<unsigned char>(suffix[i]);
            if (std::tolower(a) != std::tolower(b)) return false;
        }
        return true;
    };
    return ends_with_ci(rel_path, ".py") || ends_with_ci(rel_path, ".pyi");
}

// True when the file name looks like a test module, which several recipes use
// to decide whether to inject imports or fixtures.
inline bool is_python_test_path(std::string_view rel_path) {
    if (!is_python_path(rel_path)) return false;
    std::string_view name = rel_path;
    const std::size_t slash = name.find_last_of('/');
    if (slash != std::string_view::npos) name.remove_prefix(slash + 1);
    return name.rfind("test_", 0) == 0 ||
           (name.size() > 8 && name.substr(name.size() - 8) == "_test.py");
}
