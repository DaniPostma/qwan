#pragma once

// Executor for plans that name a directory. Deliberately tiny and auditable:
// it creates the directory the user named and drops one starter file whose kind
// is inferred from the request. It never edits or deletes existing files.
//
// Safety rules (all enforced here, not at the call site):
//   - absolute paths only
//   - no "..", no "/", no system trees
//   - existing files are skipped, never overwritten

#include <algorithm>
#include <cctype>
#include <filesystem>
#include <fstream>
#include <string>
#include <system_error>
#include <utility>
#include <vector>

namespace qwan {

struct WrittenFile {
    std::string path;
    std::size_t bytes = 0;
};

struct ActionResult {
    bool ok = false;
    bool refused = false;       // target rejected before touching the disk
    std::string reason;         // why it was refused / why writing failed
    std::vector<WrittenFile> written;
    std::vector<std::string> skipped;  // files that already existed
};

inline std::string ascii_lower(std::string s) {
    std::transform(s.begin(), s.end(), s.begin(),
                   [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
    return s;
}

inline bool action_safe_target(const std::string& path) {
    if (path.size() < 2 || path[0] != '/') return false;
    if (path == "/") return false;
    if (path.find("..") != std::string::npos) return false;
    static const char* denied[] = {"/proc", "/sys", "/dev", "/boot", "/etc", "/usr", "/bin", "/sbin"};
    for (const char* d : denied) {
        if (path.rfind(d, 0) == 0) return false;
    }
    return true;
}

inline bool mentions_any(const std::string& low, std::initializer_list<const char*> words) {
    for (const char* w : words) {
        if (low.find(w) != std::string::npos) return true;
    }
    return false;
}

inline const char* tkinter_stub() {
    return R"PY("""Starter desktop app scaffolded by qwan-llm."""

import tkinter as tk


def main() -> None:
    root = tk.Tk()
    root.title("Hello from QWAN")
    root.geometry("480x320")
    tk.Label(root, text="It runs.", font=("Helvetica", 18)).pack(pady=40)
    tk.Button(root, text="Close", command=root.destroy).pack()
    root.mainloop()


if __name__ == "__main__":
    main()
)PY";
}

inline const char* html_stub() {
    return R"HTML(<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>Scaffolded by QWAN</title>
    <style>
      body { font-family: system-ui, sans-serif; margin: 4rem auto; max-width: 40rem; }
    </style>
  </head>
  <body>
    <h1>It runs.</h1>
    <p>Starter page scaffolded by qwan-llm.</p>
  </body>
</html>
)HTML";
}

inline const char* python_stub() {
    return R"PY("""Starter module scaffolded by qwan-llm."""


def main() -> None:
    print("It runs.")


if __name__ == "__main__":
    main()
)PY";
}

inline const char* css_stub() {
    return R"CSS(:root { color-scheme: light dark; }
body {
  font-family: system-ui, sans-serif;
  margin: 0;
  display: grid;
  place-items: center;
  min-height: 100vh;
}
main { max-width: 40rem; padding: 2rem; }
)CSS";
}

inline const char* tkinter_readme() {
    return R"MD(# Desktop app

Scaffolded by qwan-llm.

## Run

    python3 app.py

Pure standard library — no dependencies to install.
)MD";
}

inline const char* web_readme() {
    return R"MD(# Website

Scaffolded by qwan-llm.

## Run

Open `index.html` in a browser, or serve the folder:

    python3 -m http.server 8000
)MD";
}

inline const char* python_readme() {
    return R"MD(# Project

Scaffolded by qwan-llm.

## Run

    python3 main.py
)MD";
}

// Files the request actually asks for. One kind of project, several files.
inline std::vector<std::pair<std::string, const char*>> planned_files(const std::string& prompt) {
    const std::string low = ascii_lower(prompt);
    if (mentions_any(low, {"tkinter", "gui", "desktop", "qt"})) {
        return {{"app.py", tkinter_stub()}, {"README.md", tkinter_readme()}};
    }
    if (mentions_any(low, {"website", "webpage", "html", "landing page", "web app"})) {
        return {{"index.html", html_stub()}, {"style.css", css_stub()},
                {"README.md", web_readme()}};
    }
    return {{"main.py", python_stub()}, {"README.md", python_readme()}};
}

inline ActionResult scaffold(const std::string& dir, const std::string& prompt) {
    ActionResult res;
    if (!action_safe_target(dir)) {
        res.refused = true;
        res.reason = "refused unsafe or non-absolute target: " + dir;
        return res;
    }

    std::error_code ec;
    std::filesystem::create_directories(dir, ec);
    if (ec) {
        res.reason = "could not create " + dir + ": " + ec.message();
        return res;
    }

    // Every planned file is considered independently: an existing file is left
    // untouched, and the rest are still written. Re-running is therefore safe and
    // only fills gaps.
    for (const auto& [name, body] : planned_files(prompt)) {
        const std::string path = dir + "/" + name;
        if (std::filesystem::exists(path, ec) && !ec) {
            res.skipped.push_back(path);
            continue;
        }

        std::ofstream out(path, std::ios::binary | std::ios::trunc);
        if (!out.is_open()) {
            res.reason = "could not open " + path + " for writing";
            continue;
        }
        out << body;
        out.close();
        if (!out) {
            res.reason = "write failed for " + path;
            continue;
        }

        // Report what is actually on disk, not what was intended.
        const auto size = std::filesystem::file_size(path, ec);
        res.written.push_back({path, ec ? 0 : static_cast<std::size_t>(size)});
    }

    res.ok = !res.written.empty() || !res.skipped.empty();
    return res;
}

}  // namespace qwan
