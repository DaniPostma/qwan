#pragma once

// ---------------------------------------------------------------------------
// Evidence gathering for the deliberation window.
//
// The 3s floor used to be a sleep, which is indefensible: it looked like
// thinking and did nothing. This turns the same window into real work —
// scan CORPUS.jsonl, rank real files against the plan's keywords, then read
// those files and collect matching declarations as evidence.
//
// It is bounded by a wall-clock budget so a huge corpus cannot hang a turn,
// and everything it reports (files scanned, symbol hits, seconds) is measured.
// ---------------------------------------------------------------------------

#include "qwan_conversation.hpp"

#include <algorithm>
#include <chrono>
#include <fstream>
#include <map>
#include <string>
#include <vector>

namespace qwan {

struct EvidenceReport {
    bool corpus_found = false;
    bool exhausted_before_budget = false;  // scanned everything and still had time left
    bool deeper_pass = false;              // pass 2 (whole corpus) was entered
    size_t index_entries = 0;
    size_t files_matched = 0;
    size_t files_scanned = 0;
    size_t symbol_hits = 0;
    double seconds = 0.0;
    double budget = 0.0;
    std::vector<std::string> sample_paths;
    std::vector<std::string> sample_symbols;
};

// Plan step -> the words worth hunting for in real source.
inline std::vector<std::string> evidence_keywords(const std::vector<std::string>& rules) {
    std::vector<std::string> out;
    auto add = [&](const char* word) {
        if (std::find(out.begin(), out.end(), word) == out.end()) out.push_back(word);
    };
    for (const auto& rid : rules) {
        if (rid == "goal-schema") { add("schema"); add("migration"); add("model"); }
        else if (rid == "goal-api") { add("route"); add("handler"); add("endpoint"); add("middleware"); }
        else if (rid == "goal-ui") { add("component"); add("form"); add("render"); add("view"); }
        else if (rid == "goal-validation") { add("valid"); add("schema"); add("parse"); }
        else if (rid == "goal-tests") { add("test"); add("assert"); add("fixture"); }
        else if (rid == "goal-security") { add("auth"); add("token"); add("permission"); }
        else if (rid == "goal-performance") { add("cache"); add("buffer"); add("perf"); }
        else if (rid == "goal-docs") { add("readme"); add("doc"); }
        else if (rid == "goal-general") { add("main"); }
        else if (rid == "goal-scaffold") { add("setup"); add("init"); }
    }
    return out;
}

namespace evidence_detail {

inline bool declare_name(const std::string& line, std::string& name_out) {
    static const char* prefixes[] = {
        "def ", "class ", "function ", "func ", "fn ", "struct ", "interface ",
        "type ", "const ", "export function ", "async def ", "public ", "impl "};
    for (const char* prefix : prefixes) {
        size_t pos = line.find(prefix);
        if (pos == std::string::npos) continue;
        size_t i = pos + std::string(prefix).size();
        std::string name;
        while (i < line.size()) {
            char c = line[i];
            if (c == ' ' || c == '(' || c == ':' || c == '<' || c == '{' || c == '=') break;
            if (!(std::isalnum(static_cast<unsigned char>(c)) || c == '_' || c == '-')) break;
            name += c;
            ++i;
        }
        if (!name.empty()) {
            name_out = name;
            return true;
        }
    }
    return false;
}

}  // namespace evidence_detail

// Rank corpus files by keyword overlap in their path, then read them (bounded
// by budget_seconds) collecting declarations whose names match a keyword.
inline EvidenceReport gather_evidence(const std::string& root,
                                      const std::vector<std::string>& keywords,
                                      double budget_seconds,
                                      size_t max_samples = 4) {
    EvidenceReport rep;
    rep.budget = budget_seconds;
    if (root.empty() || keywords.empty()) return rep;

    const auto start = std::chrono::steady_clock::now();
    auto elapsed = [&]() {
        return std::chrono::duration<double>(std::chrono::steady_clock::now() - start).count();
    };

    std::ifstream index(root + "/CORPUS.jsonl");
    if (!index.is_open()) return rep;
    rep.corpus_found = true;

    struct Candidate { int score; std::string path; };
    std::vector<Candidate> candidates;
    std::vector<std::string> others;
    std::string line;
    while (std::getline(index, line)) {
        if (line.empty()) continue;
        ++rep.index_entries;
        const std::string path = json_string_field(line, "path");
        if (path.empty()) continue;
        const std::string low = to_lower(path);
        int score = 0;
        for (const auto& kw : keywords) {
            if (kw.size() >= 3 && low.find(kw) != std::string::npos) score += 2;
        }
        if (score > 0) candidates.push_back({score, path});
        else others.push_back(path);
    }
    rep.files_matched = candidates.size();
    std::stable_sort(candidates.begin(), candidates.end(),
                     [](const Candidate& a, const Candidate& b) { return a.score > b.score; });

    // Rank sample files by how many matching declarations they contained, not
    // by the order they happened to be scanned.
    std::map<std::string, size_t> hit_count;

    auto scan_file = [&](const std::string& path) {
        std::string rel = path;
        if (rel.rfind("dataset/", 0) == 0) rel = rel.substr(8);
        std::ifstream f(root + "/" + rel);
        if (!f.is_open()) return;
        ++rep.files_scanned;

        std::string src_line;
        int line_no = 0;
        while (std::getline(f, src_line)) {
            ++line_no;
            std::string name;
            if (!evidence_detail::declare_name(src_line, name)) continue;
            const std::string low_name = to_lower(name);
            for (const auto& kw : keywords) {
                if (kw.size() >= 3 && low_name.find(kw) != std::string::npos) {
                    ++rep.symbol_hits;
                    ++hit_count[path];
                    if (rep.sample_symbols.size() < max_samples * 2) {
                        rep.sample_symbols.push_back(name + "  (" + path + ":" +
                                                     std::to_string(line_no) + ")");
                    }
                    break;
                }
            }
        }
    };

    // Pass 1: files whose path already names the concept (highest signal).
    for (const auto& cand : candidates) {
        if (budget_seconds > 0.0 && elapsed() >= budget_seconds) break;
        scan_file(cand.path);
    }

    // Pass 2: the rest of the corpus, looking for matching declarations. This is
    // what keeps the window busy with real reading instead of a sleep, and it
    // surfaces relevant files whose paths say nothing useful.
    if (budget_seconds <= 0.0 || elapsed() < budget_seconds) {
        rep.deeper_pass = false;
        for (const auto& path : others) {
            if (budget_seconds > 0.0 && elapsed() >= budget_seconds) {
                rep.deeper_pass = true;
                break;
            }
            scan_file(path);
        }
    }

    // A file whose path already names the concept outranks one that merely
    // contains a matching symbol, so "api" surfaces routers before incidental
    // handlers buried in test files.
    std::map<std::string, int> path_score;
    for (const auto& cand : candidates) path_score[cand.path] = cand.score;

    std::vector<std::pair<std::string, size_t>> ranked;
    ranked.reserve(hit_count.size());
    for (const auto& [path, hits] : hit_count) {
        // Cap the raw hit count: a single test file can contain hundreds of
        // matching symbols and would otherwise drown out the actual module.
        const size_t hit_part = std::min<size_t>(hits, 8);
        const size_t bonus = static_cast<size_t>(3 * path_score[path]);
        ranked.emplace_back(path, hit_part + bonus);
    }
    std::stable_sort(ranked.begin(), ranked.end(),
                     [](const auto& a, const auto& b) { return a.second > b.second; });
    for (const auto& [path, score] : ranked) {
        if (rep.sample_paths.size() >= max_samples) break;
        rep.sample_paths.push_back(path);
    }

    rep.seconds = elapsed();
    if (budget_seconds <= 0.0 || rep.seconds < budget_seconds) {
        rep.exhausted_before_budget = (rep.files_scanned >= rep.index_entries);
    }
    return rep;
}

}  // namespace qwan
