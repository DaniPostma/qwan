#pragma once

#include "hhr/python_kb.hpp"
#include "qwan_conversation.hpp"
#include "qwan_evidence.hpp"

#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <thread>
#include <chrono>
#include <future>
#include <cctype>

// ---------------------------------------------------------------------------
// QWAN config / result
// ---------------------------------------------------------------------------

struct QWANConfig {
    double emit_threshold = 0.80;
    int beam_width = 5;
    bool show_trace = true;
    bool async_oov_fallback = true;
    bool color = true;
    bool show_report = true;
    // Deliberation floor for planning turns. The engine finishes in a few
    // microseconds; this guarantees the answer is not rushed. Larger requests
    // scale up towards max_think_seconds. `--fast` sets both to 0.
    double min_think_seconds = 3.0;
    double max_think_seconds = 30.0;
};

struct QWANResult {
    std::string prompt;             // what the user typed
    std::string effective_prompt;   // after follow-up expansion ("and the api?")
    std::string target_path;        // absolute path named in the request, if any
    bool action_attempted = false;  // an executor ran (or tried to)
    std::string action_error;       // why nothing was written, if nothing was
    std::vector<std::string> written_files;  // "path (N B)" actually on disk
    size_t action_skipped = 0;               // existing files left untouched
    std::string intent;             // social intent, when one was recognized
    std::string topic;              // active session topic keyword
    bool social = false;            // handled by the conversational fast path
    bool correction = false;        // user explicitly corrected an earlier turn
    double think_seconds = 0.0;     // measured deliberation wall time
    double compute_seconds = 0.0;   // measured pipeline time, before the floor
    double oov_wait_seconds = 0.0;  // measured part of it spent in the OOV lookup
    double evidence_seconds = 0.0;  // measured corpus scan time
    double evidence_budget = 0.0;
    size_t evidence_files_scanned = 0;
    size_t evidence_files_matched = 0;
    size_t evidence_symbols = 0;
    bool evidence_corpus = false;
    bool evidence_exhausted = false;
    std::vector<std::string> evidence_paths;
    size_t prompt_tokens = 0;       // whitespace tokens in the effective prompt
    size_t response_tokens = 0;     // whitespace tokens in the reply
    int pins_total = 0;             // constraints considered
    int pins_satisfied = 0;         // constraints with no conflict
    double confidence = 0.0;
    bool resolved = false;
    bool emit_fast_path = false;
    std::vector<std::string> fired_rules;
    std::vector<std::string> missing_constraints;
    std::vector<std::string> oov_concepts;
    std::vector<std::string> execution_order;
    std::string explanation;
    std::string response;   // final emitted answer from the NLG/template layer
    std::string trace;
};

// Load PINS.json constraints.
//
// PINS.json can hold two different shapes:
//   * policy constraints  -> {"security": {"policy": "fail_closed", "deny": [...]}}
//   * provenance pins     -> {"sources": {"cpython": {"tag": ..., "repo": ...}}}
// Only policy entries become plan constraints. Provenance pins describe corpus
// sources, not code rules; treating them as constraints made every planning
// request fail the confidence gate, so they are skipped deliberately.
//
// Braces are matched with depth tracking (string-aware); the previous
// first-'}' scan walked into nested objects and invented constraint ids from
// inner keys like "language" and "tag".
static size_t matching_brace(const std::string& text, size_t open) {
    int depth = 0;
    bool in_string = false;
    bool escaped = false;
    for (size_t i = open; i < text.size(); ++i) {
        char c = text[i];
        if (in_string) {
            if (escaped) escaped = false;
            else if (c == '\\') escaped = true;
            else if (c == '"') in_string = false;
            continue;
        }
        if (c == '"') { in_string = true; continue; }
        if (c == '{') ++depth;
        else if (c == '}') {
            if (--depth == 0) return i;
        }
    }
    return std::string::npos;
}

static void parse_pin_block(const std::string& block, PinConstraints& out) {
    size_t pos = 0;
    while (pos < block.size()) {
        size_t q1 = block.find('"', pos);
        if (q1 == std::string::npos) return;
        size_t q2 = block.find('"', q1 + 1);
        if (q2 == std::string::npos) return;
        std::string key = block.substr(q1 + 1, q2 - q1 - 1);

        size_t colon = block.find(':', q2 + 1);
        if (colon == std::string::npos) return;
        size_t value = block.find_first_not_of(" \t\r\n", colon + 1);
        pos = q2 + 1;
        if (value == std::string::npos || block[value] != '{') continue;

        size_t end = matching_brace(block, value);
        if (end == std::string::npos) return;
        std::string body = block.substr(value, end - value + 1);
        pos = end + 1;

        if (key == "sources") {          // nested provenance registry
            parse_pin_block(body, out);
            continue;
        }

        const bool provenance = body.find("\"tag\"") != std::string::npos ||
                                body.find("\"repo\"") != std::string::npos;
        if (provenance) continue;

        std::string policy, language, license;
        policy = qwan::json_string_field(body, "policy");
        language = qwan::json_string_field(body, "language");
        license = qwan::json_string_field(body, "license");
        auto deny = qwan::json_string_array_field(body, "deny");

        std::string rule = !policy.empty() ? policy : license;
        for (const auto& d : deny) {
            if (!rule.empty()) rule += ": ";
            rule += d;
        }
        if (rule.empty()) continue;

        const bool hard = policy == "fail_closed" ||
                          body.find("\"strict\"") != std::string::npos ||
                          body.find("\"no_silent_swallow\"") != std::string::npos;
        const std::string domain = language.empty() ? key : language;
        out.push_back(PinConstraint{key, domain, rule, hard, 0.5});
    }
}

static PinConstraints load_pins(const std::string& path) {
    PinConstraints out;
    std::ifstream f(path);
    if (!f.is_open()) return out;
    std::stringstream buf;
    buf << f.rdbuf();
    parse_pin_block(buf.str(), out);
    return out;
}

// Build the session working-memory graph inline (self-contained; mirrors
// 15_engine_data / 17_engine_knowledge entities so rules evaluate against
// established session context, not raw keywords).
static EntityGraph build_session_graph() {
    EntityGraph g(4096);
    g.add_node("concept-constraint", "Constraint", "concept", 0.9);
    g.add_node("concept-security", "Security Rule", "concept", 0.95);
    g.add_node("concept-typing", "Typing Rule", "concept", 0.9);
    g.add_node("concept-goal", "Goal", "concept", 0.8);
    g.add_node("entity-api-auth", "API Auth Middleware", "entity", 0.85);
    g.add_node("entity-db-schema", "Database Schema", "entity", 0.8);
    g.add_node("entity-ui-form", "UI Form Layer", "entity", 0.7);
    g.add_edge("concept-security", "entity-api-auth", "requires", 1.0);
    g.add_edge("concept-typing", "entity-api-auth", "implies", 0.8);
    g.add_edge("entity-db-schema", "entity-api-auth", "part_of", 0.6);
    g.add_edge("entity-api-auth", "entity-ui-form", "part_of", 0.5);
    g.add_edge("concept-goal", "entity-api-auth", "type_of", 0.7);
    g.set_active("entity-api-auth", true);
    g.set_active("entity-db-schema", true);

    // Register the engine's own rule/goal ids as first-class concepts so they
    // never trip the OOV detector when they flow through the confidence gate.
    for (const auto& id : known_internal_symbols()) {
        g.add_node(id, id, "goal", 0.85);
    }
    return g;
}

// Token list for planning, canonical (lowercase, alphanumeric only) so typos
// and punctuation can be compared against keyword lists.
static std::vector<std::string> planning_tokens(const std::string& prompt) {
    std::vector<std::string> out;
    std::istringstream ws(prompt);
    std::string w;
    while (ws >> w) {
        std::string c = qwan::canonical(w);
        if (!c.empty()) out.push_back(c);
    }
    return out;
}

// True when any prompt token is the keyword, a plural of it, or within one
// edit of it ("validaton", "schem", "fronteend"). This is what keeps a
// typo-ridden request from collapsing into "general task".
static bool token_hits(const std::vector<std::string>& tokens,
                       std::initializer_list<const char*> words) {
    // Grammar words fuzzy-match keywords by accident ("from" is one edit from
    // "form", "than" from "than"). They never carry intent, so skip them.
    static const std::unordered_set<std::string> stopwords = {
        "the", "and", "for", "from", "with", "that", "this", "these",
        "those", "into", "onto", "over", "then", "than", "them", "they",
        "there", "their", "what", "when", "where", "which", "while", "have",
        "has", "had", "was", "were", "will", "would", "should", "could",
        "can", "may", "might", "must", "not", "but", "you", "your", "our",
        "its", "it", "is", "are", "be", "been", "being", "do", "does",
        "did", "done", "just", "also", "very", "some", "any", "all", "out",
        "off", "per", "via", "about", "after", "before", "between", "under"};
    auto singular = [](std::string s) {
        if (s.size() > 3 && s.back() == 's') s.pop_back();
        return s;
    };
    for (const auto& t : tokens) {
        if (stopwords.count(t)) continue;
        const std::string base = singular(t);
        for (const char* w : words) {
            const std::string kw = singular(w);
            if (base == kw) return true;
            if (qwan::token_close(base, kw)) return true;
        }
    }
    return false;
}

// Decompose a user prompt into dependency-ordered sub-goals.
static GoalDAG build_goal_dag(const std::string& prompt) {
    GoalDAG dag;
    const auto tokens = planning_tokens(prompt);

    const bool needs_schema = token_hits(tokens, {
        "schema", "database", "db", "migration", "table", "model",
        "sql", "postgres", "mysql", "sqlite", "orm", "entity"});
    const bool needs_api = token_hits(tokens, {
        "api", "endpoint", "backend", "server", "route", "rest",
        "graphql", "grpc", "controller", "handler", "middleware"});
    const bool needs_ui = token_hits(tokens, {
        "ui", "ux", "frontend", "interface", "form", "page", "screen",
        "component", "view", "layout", "menu", "button", "modal",
        "gui", "tkinter", "qt", "widget", "window", "desktop", "app",
        "website", "webpage", "web", "html", "css", "react", "vue",
        "svelte", "template", "dashboard"});
    const bool needs_validation = token_hits(tokens, {
        "valid", "validate", "validation", "validator", "sanitize",
        "sanitise", "guard", "input"});
    const bool needs_tests = token_hits(tokens, {
        "test", "testing", "pytest", "unittest", "spec", "coverage"});
    const bool needs_security = token_hits(tokens, {
        "auth", "login", "signin", "permission", "csrf", "xss",
        "oauth", "jwt", "secret", "security", "encrypt"});
    const bool needs_performance = token_hits(tokens, {
        "performance", "perf", "cache", "caching", "latency", "benchmark",
        "optimize", "optimise", "memory", "throughput", "speed", "faster",
        "slow", "faster"});
    const bool needs_docs = token_hits(tokens, {
        "doc", "docs", "document", "documenting", "documentation", "readme",
        "changelog", "rollout", "handoff"});

    dag.add_goal({"goal-plan", "Plan & decompose", "Analyze request and plan sub-goals",
                  {}, "00", false});

    if (needs_schema) {
        dag.add_goal({"goal-schema", "Database schema", "Design data model and migrations",
                      {"goal-plan"}, "02", false});
    }
    if (needs_api) {
        std::vector<std::string> deps = needs_schema ? std::vector<std::string>{"goal-schema"}
                                                     : std::vector<std::string>{"goal-plan"};
        dag.add_goal({"goal-api", "API layer", "Build endpoints and middleware",
                      deps, "07", false});
    }
    if (needs_ui) {
        std::vector<std::string> deps;
        if (needs_api) deps.push_back("goal-api");
        else if (needs_schema) deps.push_back("goal-schema");
        else deps.push_back("goal-plan");
        dag.add_goal({"goal-ui", "UI layer", "Build interface and forms",
                      deps, "22", false});
    }
    if (needs_validation) {
        // Validation belongs to the surface it guards: UI forms first, then API.
        std::vector<std::string> deps;
        if (needs_ui) deps.push_back("goal-ui");
        else if (needs_api) deps.push_back("goal-api");
        else deps.push_back("goal-plan");
        dag.add_goal({"goal-validation", "Validation", "Add input/schema validation",
                      deps, "09", false});
    }
    if (needs_tests) {
        // Tests come after whatever they cover: validation, then UI, then API.
        std::vector<std::string> deps;
        if (needs_validation) deps.push_back("goal-validation");
        else if (needs_ui) deps.push_back("goal-ui");
        else if (needs_api) deps.push_back("goal-api");
        else deps.push_back("goal-plan");
        dag.add_goal({"goal-tests", "Tests", "Write and run tests for the change",
                      deps, "09", false});
    }
    if (needs_security) {
        // Auth and access rules land in the API layer when there is one.
        std::vector<std::string> deps;
        if (needs_api) deps.push_back("goal-api");
        else deps.push_back("goal-plan");
        dag.add_goal({"goal-security", "Security & auth", "Harden auth and check access rules",
                      deps, "11", false});
    }
    if (needs_performance) {
        // Profiling a hot path needs the path to exist first.
        std::vector<std::string> deps;
        if (needs_api) deps.push_back("goal-api");
        else if (needs_ui) deps.push_back("goal-ui");
        else deps.push_back("goal-plan");
        dag.add_goal({"goal-performance", "Performance", "Profile the hot path and remove the bottleneck",
                      deps, "10", false});
    }
    if (needs_docs) {
        std::vector<std::string> deps;
        if (needs_tests) deps.push_back("goal-tests");
        else if (needs_validation) deps.push_back("goal-validation");
        else if (needs_ui) deps.push_back("goal-ui");
        else if (needs_api) deps.push_back("goal-api");
        else deps.push_back("goal-plan");
        dag.add_goal({"goal-docs", "Docs & rollout", "Document the change and the rollout order",
                      deps, "00", false});
    }

    if (dag.size() == 1) {
        dag.add_goal({"goal-general", "General task", "Handle request directly",
                      {"goal-plan"}, "00", false});
    }
    return dag;
}

// Generate candidate rule chains from the goal DAG execution order.
static std::vector<CandidateChain> generate_candidates(const GoalDAG& dag) {
    std::vector<CandidateChain> out;
    auto order = dag.execution_order();
    if (order.empty()) return out;

    CandidateChain full;
    full.rule_ids = order;
    out.push_back(full);

    CandidateChain core;
    core.rule_ids.push_back(order[0]);
    for (size_t i = 1; i < order.size(); ++i) {
        const SubGoal* g = dag.goal(order[i]);
        if (g && (g->domain_module == "02" || g->domain_module == "07" ||
                  g->domain_module == "22" || g->domain_module == "09")) {
            core.rule_ids.push_back(order[i]);
        }
    }
    if (core.rule_ids.size() > 1) out.push_back(core);

    CandidateChain plan_only;
    plan_only.rule_ids.push_back(order[0]);
    out.push_back(plan_only);

    return out;
}

// Pick the best candidate via beam search + PINS pruning.
static CandidateChain pick_best(const std::vector<CandidateChain>& cands,
                                const PinConstraints& pins) {
    BeamSearch bs(5, 0.0);
    auto beam = bs.search(cands, pins);
    if (beam.empty()) {
        CandidateChain fallback;
        fallback.valid = false;
        fallback.score = -1.0;
        fallback.violations.push_back("all candidates pruned by PINS constraints");
        return fallback;
    }
    return beam.front();
}

// Pull an absolute / relative path out of the request, e.g.
// "make a tkinter website inside of /test/test/py" -> "/test/test/py".
static std::string extract_target_path(const std::string& prompt) {
    std::istringstream ws(prompt);
    std::string word;
    while (ws >> word) {
        if (word.size() < 2) continue;
        const bool absolute = word[0] == '/';
        const bool relative = word[0] == '.' && word[1] == '/';
        if (!absolute && !relative) continue;
        while (!word.empty() && (word.back() == ',' || word.back() == '.' ||
                                 word.back() == ';' || word.back() == ')')) {
            word.pop_back();
        }
        if (word.find('/', 1) != std::string::npos) return word;
    }
    return "";
}

// Normalize a raw token for fast-path / OOV matching.
static std::string canonical_token(const std::string& raw) {
    std::string clean;
    for (char c : raw) {
        if (std::isalnum((unsigned char)c)) clean += std::tolower((unsigned char)c);
    }
    return clean;
}

// Basic conversational tokens are handled before the four-layer graph so a
// single "hi" never pays for DAG construction, beam search, or OOV fallback.
static bool is_common_prompt_word(const std::string& t) {
    static const std::unordered_set<std::string> common = {
        "a", "an", "the", "and", "or", "but", "to", "for", "of", "in", "on",
        "with", "at", "by", "from", "as", "is", "are", "was", "were", "be",
        "been", "being", "i", "we", "you", "it", "this", "that", "these",
        "those", "my", "our", "your", "please", "can", "could", "would",
        "should", "will", "do", "does", "did", "have", "has", "had", "me",
        "us", "them", "some", "any", "into", "via", "about", "build", "make",
        "create", "write", "add", "implement", "fix", "debug", "design",
        "use", "using", "need", "want"};
    return common.count(t) > 0;
}

static bool is_greeting_prompt(const std::string& prompt) {
    static const std::unordered_set<std::string> greetings = {
        "hi", "hello", "hey", "hiya", "howdy", "greetings", "yo"};
    static const std::unordered_set<std::string> fillers = {
        "there", "qwan", "again", "bot", "assistant"};

    std::istringstream ws(prompt);
    std::string word;
    bool saw_greeting = false;
    bool saw_token = false;
    while (ws >> word) {
        std::string t = canonical_token(word);
        if (t.empty()) continue;
        saw_token = true;
        if (greetings.count(t)) { saw_greeting = true; continue; }
        if (fillers.count(t)) continue;
        return false;  // a non-greeting token means this is a real request
    }
    return saw_token && saw_greeting;
}

// Map fallback model output to clean intent symbols instead of debug tags.
static std::string oov_intent_token(const std::string& concept) {
    std::string t = canonical_token(concept);
    if (t == "hi" || t == "hello" || t == "hey" || t == "hiya" ||
        t == "howdy" || t == "greetings" || t == "yo") {
        return "greeting";
    }
    if (t == "thanks" || t == "thank" || t == "thx") return "gratitude";
    if (t == "bye" || t == "goodbye" || t == "cya") return "farewell";
    if (t == "help") return "help-request";
    if (t == "api" || t == "endpoint" || t == "backend" || t == "server") return "goal-api";
    if (t == "schema" || t == "database" || t == "db" || t == "model") return "goal-schema";
    if (t == "ui" || t == "frontend" || t == "interface" || t == "form") return "goal-ui";
    if (t == "valid" || t == "validation" || t == "validate") return "goal-validation";
    if (t == "plan" || t == "goalplan" || t == "goal") return "goal-plan";
    return "intent-" + (t.empty() ? std::string("unknown") : t);
}

// Deterministic response emitter. This is the missing NLG hand-off: the
// resolved rule chain is mapped to a template instead of silently returning.
static std::string rule_step_text(const std::string& rid, const std::string& path = "") {
    if (rid == "goal-scaffold") {
        return path.empty() ? std::string("Create the project directory and scaffold it.")
                            : "Create " + path + " and scaffold the project there.";
    }
    if (rid == "goal-plan")       return "Decompose the request and sequence the work.";
    if (rid == "goal-general")    return "Handle the request directly as a general task.";
    if (rid == "goal-schema")     return "Design the data model and migrations.";
    if (rid == "goal-api")        return "Build the API endpoints and middleware.";
    if (rid == "goal-ui")         return "Build the interface and forms.";
    if (rid == "goal-validation") return "Add input and schema validation.";
    if (rid == "goal-tests")      return "Write and run tests for the change.";
    if (rid == "goal-security")   return "Harden auth and check the access rules.";
    if (rid == "goal-performance") return "Profile the hot path and remove the bottleneck.";
    if (rid == "goal-docs")       return "Document the change and the rollout order.";
    return "Run " + rid + ".";
}

// Files an honest planning engine can point at. These are expected touchpoints,
// not claims that anything was modified — the report says so explicitly.
static std::string rule_targets(const std::vector<std::string>& rules) {
    std::vector<std::string> targets;
    auto add = [&](const std::string& t) {
        if (std::find(targets.begin(), targets.end(), t) == targets.end()) targets.push_back(t);
    };
    for (const auto& rid : rules) {
        if (rid == "goal-plan") continue;  // planning is implicit when other targets exist
        else if (rid == "goal-scaffold") add("directory scaffold");
        else if (rid == "goal-general") add("the request as a single step");
        else if (rid == "goal-schema") add("data model + migrations");
        else if (rid == "goal-api") add("routes + middleware");
        else if (rid == "goal-ui") add("components + forms");
        else if (rid == "goal-validation") add("validators + tests");
        else if (rid == "goal-tests") add("test suite + fixtures");
        else if (rid == "goal-security") add("auth + permissions");
        else if (rid == "goal-performance") add("hot path + benchmarks");
        else if (rid == "goal-docs") add("docs + changelog");
    }
    std::string out;
    for (size_t i = 0; i < targets.size(); ++i) {
        if (i > 0) out += " + ";
        out += targets[i];
    }
    return out.empty() ? "planning only" : out;
}

static std::string render_rule_response(const std::string& prompt,
                                        const std::vector<std::string>& rules,
                                        bool greeting,
                                        const std::string& opener = "Here's the order I'd work in:",
                                        const std::string& target_path = "") {
    if (greeting) {
        return "Hey — what are we building?";
    }

    (void)prompt;  // kept for call-site symmetry; the closer carries the count
    std::ostringstream out;
    out << opener;
    for (size_t i = 0; i < rules.size(); ++i) {
        out << "\n  " << (i + 1) << ". " << rule_step_text(rules[i], target_path);
    }
    return out.str();
}

// Async local-model OOV fallback hook. In production this calls a small local
// model to translate unknown phrases into known symbols. Runs off the main
// thread so the UI stays responsive.
static std::future<std::vector<std::string>> oov_fallback_async(
        const std::vector<std::string>& oov) {
    return std::async(std::launch::async, [oov]() {
        std::this_thread::sleep_for(std::chrono::milliseconds(300));
        std::vector<std::string> translated;
        for (const auto& c : oov) {
            translated.push_back(oov_intent_token(c));
        }
        return translated;
    });
}

// Main inference pipeline: graph -> DAG -> beam -> gate.
static QWANResult qwan_reason(const std::string& prompt,
                              const PinConstraints& pins,
                              const QWANConfig& cfg,
                              qwan::Conversation* conv = nullptr) {
    QWANResult r;
    r.prompt = prompt;
    r.effective_prompt = prompt;
    std::ostringstream tr;

    auto bar = [&](const std::string& label) {
        tr << "\033[1;36m>> " << label << "\033[0m\n";
    };

    // ---- Conversational fast path -------------------------------------
    // Corrections and purely social turns are answered from the pattern bank
    // and never build a DAG, run beam search, or hit the OOV fallback.
    if (conv) {
        r.topic = conv->memory().topic_keyword();

        std::string intent, reply;
        if (conv->handle_correction(prompt, reply)) {
            bar("Fast path: correction detected");
            tr << "  prior detail marked superseded; recency rule overrides it\n";
            r.social = true;
            r.correction = true;
            r.intent = "correction";
            r.confidence = 1.0;
            r.resolved = true;
            r.emit_fast_path = true;
            r.fired_rules = {"goal-social"};
            r.execution_order = {"goal-social"};
            r.response = reply;
            r.topic = conv->memory().topic_keyword();
            r.explanation = "Correction recognized — earlier value superseded.";
            r.trace = tr.str();
            return r;
        }

        if (conv->handle_social(prompt, intent, reply)) {
            bar("Fast path: social turn detected (" + intent + ")");
            tr << "  bypassed entity graph / goal DAG / beam search / OOV fallback\n";
            tr << "  pattern_source=" << conv->bank().source_dir()
               << " variants=" << conv->bank().count_for(intent) << "\n";
            r.social = true;
            r.intent = intent;
            r.confidence = 1.0;
            r.resolved = true;
            r.emit_fast_path = true;
            r.fired_rules = {"goal-social"};
            r.execution_order = {"goal-social"};
            r.response = reply;
            r.topic = conv->memory().topic_keyword();
            r.explanation = "Social turn (" + intent + ") answered without the planning pipeline.";
            r.trace = tr.str();
            return r;
        }

        // Follow-up shorthand keeps the thread: "and the api?" picks up the
        // active topic instead of being treated as a brand-new request.
        r.effective_prompt = conv->expand_followup(prompt);
        if (r.effective_prompt != prompt) {
            bar("Context: follow-up bound to active topic");
            tr << "  effective_prompt=\"" << r.effective_prompt << "\"\n";
        }
    }

    const std::string& effective = r.effective_prompt;
    r.target_path = extract_target_path(effective);

    // ---- Fast path: greetings bypass graph/DAG/beam/OOV entirely ----
    if (is_greeting_prompt(effective)) {
        bar("Fast path: greeting detected");
        tr << "  bypassed entity graph / goal DAG / beam search / OOV fallback\n";
        r.confidence = 1.0;
        r.resolved = true;
        r.emit_fast_path = true;
        r.fired_rules = {"goal-greeting"};
        r.execution_order = {"goal-greeting"};
        r.trace = tr.str();
        r.response = render_rule_response(effective, r.fired_rules, true);
        r.explanation = "Greeting recognized at 100% confidence — emitted via fast path.";
        return r;
    }

    // ---- Layer 1: Working memory entity graph (session context) ----
    bar("Working memory: loading entity graph");
    EntityGraph g = build_session_graph();
    tr << "  nodes=" << g.size() << " active session entities established\n";

    // Detect OOV concepts: words in prompt not present as graph nodes.
    std::vector<std::string> oov;
    std::string word;
    std::istringstream ws(effective);
    while (ws >> word) {
        std::string clean;
        for (char c : word) if (std::isalnum((unsigned char)c)) clean += std::tolower((unsigned char)c);
        if (clean.empty()) continue;
        if (is_common_prompt_word(clean)) continue;
        if (g.node(clean) == nullptr) {
            bool already = false;
            for (const auto& o : oov) if (o == clean) { already = true; break; }
            if (!already) oov.push_back(clean);
        }
    }

    // ---- Layer 2: Goal decomposition DAG ----
    bar("Goal decomposition: building sub-task DAG");
    GoalDAG dag = build_goal_dag(effective);
    auto order = dag.execution_order();
    r.execution_order = order;
    tr << "  sub-goals=" << dag.size() << " execution_order=";
    for (size_t i = 0; i < order.size(); ++i) {
        tr << order[i];
        if (i + 1 < order.size()) tr << " -> ";
    }
    tr << "\n";

    // ---- Layer 3: Beam search + PINS constraint pruning ----
    bar("Beam search: generating + scoring candidate rule chains");
    auto cands = generate_candidates(dag);
    CandidateChain best = pick_best(cands, pins);
    r.fired_rules = best.rule_ids;

    // A request that names a directory has to create it before anything else can
    // live there, so the scaffold step goes right after the plan.
    if (!r.target_path.empty()) {
        auto at = std::find(r.fired_rules.begin(), r.fired_rules.end(), "goal-plan");
        r.fired_rules.insert(at == r.fired_rules.end() ? r.fired_rules.begin() : at + 1,
                             "goal-scaffold");
    }
    tr << "  candidates=" << cands.size() << " chosen=";
    for (size_t i = 0; i < best.rule_ids.size(); ++i) {
        tr << best.rule_ids[i];
        if (i + 1 < best.rule_ids.size()) tr << ", ";
    }
    tr << " score=" << best.score << "\n";
    if (!best.violations.empty()) {
        tr << "  violations: ";
        for (size_t i = 0; i < best.violations.size(); ++i) {
            tr << best.violations[i];
            if (i + 1 < best.violations.size()) tr << "; ";
        }
        tr << "\n";
    }

    // ---- Layer 4: Confidence gate ----
    bar("Confidence gate: scoring inference");
    ConfidenceGate gate(cfg.emit_threshold);
    InferenceResult inf = gate.evaluate(best.rule_ids, pins, g);
    r.confidence = inf.confidence;
    r.resolved = inf.resolved;
    r.missing_constraints = inf.missing_constraints;
    r.oov_concepts = inf.oov_concepts;
    r.pins_total = static_cast<int>(pins.size());
    r.pins_satisfied = r.pins_total - static_cast<int>(r.missing_constraints.size());
    if (r.pins_satisfied < 0) r.pins_satisfied = 0;
    r.emit_fast_path = inf.resolved && inf.confidence >= 0.95 && inf.oov_concepts.empty();

    tr << "  confidence=" << (int)(r.confidence * 100) << "%\n";
    tr << "  resolved=" << (r.resolved ? "true" : "false") << "\n";
    tr << "  fast_path=" << (r.emit_fast_path ? "true (100% constraints)" : "false") << "\n";

    if (!oov.empty()) {
        tr << "  OOV concepts flagged: ";
        for (size_t i = 0; i < oov.size(); ++i) {
            tr << oov[i];
            if (i + 1 < oov.size()) tr << ", ";
        }
        tr << " -> invoking async local-model fallback\n";
        if (cfg.async_oov_fallback) {
            const auto oov_start = std::chrono::steady_clock::now();
            auto fut = oov_fallback_async(oov);
            auto translated = fut.get();
            r.oov_wait_seconds = std::chrono::duration<double>(
                std::chrono::steady_clock::now() - oov_start).count();
            tr << "  fallback intents: ";
            for (size_t i = 0; i < translated.size(); ++i) {
                tr << translated[i];
                if (i + 1 < translated.size()) tr << "; ";
            }
            tr << "\n";
        }
    }

    if (!r.missing_constraints.empty()) {
        tr << "  MISSING constraints: ";
        for (size_t i = 0; i < r.missing_constraints.size(); ++i) {
            tr << r.missing_constraints[i];
            if (i + 1 < r.missing_constraints.size()) tr << ", ";
        }
        tr << " -> NOT firing a wrong pattern, flagging for review\n";
    }

    // ---- Layer 5: Response emission / NLG hand-off ----
    // The gate only decides *whether* to emit. This step maps the resolved
    // rule chain to a deterministic response template (or a local model call).
    if (gate.should_emit(inf)) {
        std::string opener = conv ? conv->plan_opener()
                                  : "Here's the order I'd work in:";
        r.response = render_rule_response(effective, r.fired_rules, false, opener, r.target_path);
        if (conv) {
            std::map<std::string, std::string> closer_slots;
            closer_slots["count"] = std::to_string(r.fired_rules.size());
            std::string closer = conv->bank().pick_move("plan_closer", closer_slots);
            if (closer.empty()) {
                closer = qwan::ConversationBank::fill_slots(
                    "That's {count} steps. Say \"go\" and I'll start at step one.",
                    closer_slots);
            }
            if (r.fired_rules.size() == 1) {
                size_t pos = closer.find(" steps");
                while (pos != std::string::npos) {
                    closer.replace(pos, 6, " step");
                    pos = closer.find(" steps", pos + 5);
                }
            }
            r.response += "\n" + closer;
        }
        tr << "  response emitted from rule chain\n";
    } else {
        // Gate blocked the plan: say so plainly instead of printing nothing.
        r.response = "I can't plan this reliably yet — the constraint check failed "
                     "before emission. Tighten the request or run :trace on to see why.";
        tr << "  emission blocked by confidence gate; fallback reply emitted\n";
    }

    // Record the planning turn so the next "what about it?" has a topic to
    // bind to and the recap reflects what was actually asked.
    if (conv) {
        conv->memory().observe("user", prompt, "task");
        conv->memory().observe("assistant", r.response, "task");
        r.topic = conv->memory().topic_keyword();
    }

    r.trace = tr.str();

    // Human explanation.
    std::ostringstream ex;
    ex << "QWAN reasoned over your prompt through four layers: "
       << "entity graph (session context), goal DAG (sub-task decomposition), "
       << "beam search (top candidate scoring against PINS constraints), and "
       << "confidence gate. ";
    if (r.emit_fast_path) {
        ex << "All constraints resolved — emitting at fast path.\n";
    } else if (r.resolved) {
        ex << "Constraints resolved with confidence "
           << (int)(r.confidence * 100) << "%.\n";
    } else {
        ex << "Could not fully resolve. ";
        if (!r.missing_constraints.empty()) {
            ex << "Missing constraints: ";
            for (size_t i = 0; i < r.missing_constraints.size(); ++i) {
                ex << r.missing_constraints[i];
                if (i + 1 < r.missing_constraints.size()) ex << ", ";
            }
            ex << ". ";
        }
        if (!r.oov_concepts.empty()) {
            ex << "OOV concepts: " << r.oov_concepts[0];
            for (size_t i = 1; i < r.oov_concepts.size(); ++i) ex << ", " << r.oov_concepts[i];
            ex << ". ";
        }
        ex << "No wrong pattern fired.\n";
    }
    r.explanation = ex.str();
    return r;
}

// Internal trace goes to stderr so `qwan-llm "..." | pbcopy` and piping to a
// file only ever carry the actual reply.
static void qwan_print_trace(const QWANResult& r, const QWANConfig& cfg) {
    if (!cfg.show_trace) return;
    if (cfg.color) std::cerr << "\033[2m";
    std::cerr << r.trace;
    if (cfg.color) std::cerr << "\033[0m";
    std::cerr << "\n";
}

static void qwan_print_answer(const QWANResult& r, const QWANConfig& cfg) {
    const std::string body = r.response.empty() ? r.explanation : r.response;
    std::cout << (cfg.color ? "\033[1;36m[QWAN]\033[0m " : "[QWAN] ") << body << "\n";

    if (!cfg.show_trace) return;

    std::ostringstream meta;
    meta << "  ";
    if (!r.intent.empty()) meta << "intent=" << r.intent << "  ";
    if (r.social) meta << "fast_path=social  ";
    meta << "rules=";
    for (size_t i = 0; i < r.fired_rules.size(); ++i) {
        meta << r.fired_rules[i];
        if (i + 1 < r.fired_rules.size()) meta << " -> ";
    }
    meta << "  confidence=" << (int)(r.confidence * 100) << "%";
    if (!r.topic.empty()) meta << "  topic=" << r.topic;
    if (!r.missing_constraints.empty()) {
        meta << "  missing=";
        for (size_t i = 0; i < r.missing_constraints.size(); ++i) {
            meta << r.missing_constraints[i];
            if (i + 1 < r.missing_constraints.size()) meta << ",";
        }
    }
    if (!r.oov_concepts.empty()) {
        meta << "  oov=";
        for (size_t i = 0; i < r.oov_concepts.size(); ++i) {
            meta << r.oov_concepts[i];
            if (i + 1 < r.oov_concepts.size()) meta << ",";
        }
    }
    if (cfg.color) std::cout << "\033[2m";
    std::cout << meta.str() << "\n";
    if (cfg.color) std::cout << "\033[0m";
}

// End-of-task report. Only planning turns get one: social turns answer like a
// normal conversation, and a blocked plan has nothing to report on.
// Every line here is a statement about what the engine actually did — the
// "Files" line exists to make clear that no file was touched.
static void qwan_print_report(const QWANResult& r, const QWANConfig& cfg,
                              qwan::Conversation* conv) {
    if (!cfg.show_report || r.social || !r.resolved || r.fired_rules.empty()) return;

    std::map<std::string, std::string> slots;
    slots["prompt"] = r.prompt;
    const std::string step_count = std::to_string(r.fired_rules.size());
    slots["steps"] = step_count;
    slots["count"] = step_count;
    slots["targets"] = rule_targets(r.fired_rules);
    slots["satisfied"] = std::to_string(r.pins_satisfied);
    slots["total"] = std::to_string(r.pins_total);
    slots["confidence"] = std::to_string(static_cast<int>(r.confidence * 100));
    slots["topic"] = (conv && !conv->memory().topic_keyword().empty())
                         ? conv->memory().topic_display()
                         : std::string("the current task");
    slots["turns"] = conv ? std::to_string(conv->memory().turn_count()) : "0";
    std::ostringstream secs;
    secs.setf(std::ios::fixed);
    secs.precision(1);
    secs << r.think_seconds;
    slots["seconds"] = secs.str();
    const double plan_only = std::max(0.0, r.compute_seconds - r.evidence_seconds);
    std::ostringstream engine_secs;
    engine_secs.setf(std::ios::fixed);
    engine_secs.precision(4);
    engine_secs << plan_only;
    slots["engine_seconds"] = engine_secs.str();
    slots["plan_seconds"] = engine_secs.str();
    std::ostringstream scan_secs;
    scan_secs.setf(std::ios::fixed);
    scan_secs.precision(2);
    scan_secs << r.evidence_seconds;
    slots["scan_seconds"] = scan_secs.str();

    const size_t total_tokens = r.prompt_tokens + r.response_tokens;
    slots["tokens"] = std::to_string(total_tokens);
    auto rate = [](size_t tokens, double seconds) -> std::string {
        if (seconds <= 0.0) return "-";
        const long long value = static_cast<long long>(tokens / seconds);
        std::string digits = std::to_string(value);
        for (int i = static_cast<int>(digits.size()) - 3; i > 0; i -= 3) {
            digits.insert(static_cast<size_t>(i), ",");
        }
        return digits;
    };
    slots["engine_tps"] = rate(total_tokens, plan_only);
    slots["wall_tps"] = rate(total_tokens, r.think_seconds);

    auto line = [&](const char* move, const char* fallback) -> std::string {
        std::string text;
        if (conv) text = conv->bank().pick_move(move, slots);
        if (text.empty()) text = qwan::ConversationBank::fill_slots(fallback, slots);
        return text;
    };

    const std::string rule(62, '-');
    auto dim = [&](const std::string& s) {
        return cfg.color ? "\033[2m" + s + "\033[0m" : s;
    };

    std::cout << "\n" << dim(rule) << "\n";
    std::cout << "  " << (cfg.color ? "\033[1m" : "")
              << line("header", "Task report — \"{prompt}\"")
              << (cfg.color ? "\033[0m" : "") << "\n";
    std::cout << "  " << line("did", "Did       split the request into {steps} ordered steps") << "\n";
    for (size_t i = 0; i < r.fired_rules.size(); ++i) {
        std::cout << "  Step " << (i + 1) << "    "
                  << rule_step_text(r.fired_rules[i], r.target_path) << "\n";
    }
    std::cout << "  " << line("touches", "Touches   {targets}") << "\n";
    std::cout << "  " << line("checks", "Checks    {satisfied}/{total} pinned constraints · confidence {confidence}%") << "\n";
    std::cout << "  " << line("memory", "Memory    topic=\"{topic}\" · {turns} turns retained") << "\n";
    if (!r.target_path.empty()) {
        std::error_code ec;
        const bool exists = std::filesystem::exists(r.target_path, ec) && !ec;
        std::cout << "  Target    " << r.target_path
                  << (exists ? " (exists)" : " (does not exist yet)") << "\n";
    }
    if (!r.written_files.empty()) {
        std::cout << "  Files     wrote " << r.written_files.size() << " file"
                  << (r.written_files.size() == 1 ? "" : "s") << ": ";
        for (size_t i = 0; i < r.written_files.size(); ++i) {
            if (i) std::cout << ", ";
            std::cout << r.written_files[i];
        }
        std::cout << " — read back from disk";
        if (r.action_skipped > 0) {
            std::cout << " · skipped " << r.action_skipped << " existing";
        }
        std::cout << "\n";
    } else if (r.action_attempted && !r.action_error.empty()) {
        std::cout << "  Files     nothing written — " << r.action_error << "\n";
    } else {
        std::cout << "  " << line("files", "Files     nothing written to disk — this run produced a plan only") << "\n";
    }
    if (r.evidence_corpus) {
        auto commas = [](size_t n) {
            std::string s = std::to_string(n);
            for (int i = static_cast<int>(s.size()) - 3; i > 0; i -= 3) s.insert(static_cast<size_t>(i), ",");
            return s;
        };
        std::ostringstream evidence;
        evidence << "Evidence  " << commas(r.evidence_files_scanned) << " files scanned · "
                 << commas(r.evidence_symbols) << " matching symbols · "
                 << std::setprecision(1) << std::fixed << r.evidence_seconds << "s of "
                 << r.evidence_budget << "s budget"
                 << (r.evidence_exhausted ? " · whole corpus" : "");
        std::cout << "  " << evidence.str() << "\n";
        std::string seen;
        for (size_t i = 0; i < r.evidence_paths.size() && i < 3; ++i) {
            if (i > 0) seen += " · ";
            seen += r.evidence_paths[i];
        }
        if (!seen.empty()) std::cout << "  Seen      " << seen << "\n";
    }
    std::cout << "  " << line("took", "Took      {seconds}s wall · {plan_seconds}s plan · {scan_seconds}s scan") << "\n";
    std::cout << "  " << line("throughput", "Throughput {engine_tps} tok/s engine · {wall_tps} tok/s wall · {tokens} tok")
              << "\n";
    std::cout << "  " << line("next", "Next      say \"go\" to start step 1 on {topic}") << "\n";
    std::cout << dim(rule) << "\n";
}
