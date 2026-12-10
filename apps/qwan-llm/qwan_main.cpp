#include "qwan_actions.hpp"
#include "qwan_engine.hpp"

#include <algorithm>
#include <cctype>
#include <chrono>
#include <cstdlib>
#include <filesystem>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <string>
#include <thread>
#include <vector>

#if defined(__linux__) || defined(__unix__) || defined(__APPLE__)
#include <unistd.h>
#endif

namespace {

struct Options {
    std::string pins_path;
    std::string prompt;
    bool no_color = false;
    bool force_trace = false;
    bool quiet = false;
    bool fast = false;
    bool no_report = false;
    bool no_memory = false;
    bool show_help = false;
    bool show_version = false;
    bool apply = false;  // execute the plan's file actions, not just describe them
};

std::string trim(const std::string& s) {
    size_t a = s.find_first_not_of(" \t\r\n");
    if (a == std::string::npos) return "";
    size_t b = s.find_last_not_of(" \t\r\n");
    return s.substr(a, b - a + 1);
}

std::string paint(const std::string& code, const std::string& text, bool on) {
    if (!on) return text;
    return "\033[" + code + "m" + text + "\033[0m";
}

bool stdout_is_tty() {
#if defined(__linux__) || defined(__unix__) || defined(__APPLE__)
    return isatty(1) != 0;
#else
    return true;
#endif
}

// Session store: $QWAN_SESSION, else $XDG_STATE_HOME/qwan-llm/session.jsonl,
// else ~/.local/state/qwan-llm/session.jsonl. Empty string disables persistence.
std::string session_store_path(bool disabled) {
    if (disabled) return "";
    if (const char* env = std::getenv("QWAN_SESSION")) {
        if (*env) return env;
    }
    std::string base;
    if (const char* state = std::getenv("XDG_STATE_HOME")) {
        if (*state) base = std::string(state) + "/qwan-llm";
    }
    if (base.empty()) {
        const char* home = std::getenv("HOME");
        if (!home || !*home) return "";
        base = std::string(home) + "/.local/state/qwan-llm";
    }
    std::error_code ec;
    std::filesystem::create_directories(base, ec);
    if (ec) return "";
    return base + "/session.jsonl";
}

bool stdin_is_tty() {
#if defined(__linux__) || defined(__unix__) || defined(__APPLE__)
    return isatty(0) != 0;
#else
    return true;
#endif
}

void print_banner(const qwan::Conversation& conv, bool color) {
    const std::string rule = "──────────────────────────────────────────────────────────────";
    std::cout << paint("1;35", rule, color) << "\n";
    std::cout << paint("1;35", "  QWAN-LLM", color)
              << paint("0", "  ·  plan first, then code", color) << "\n";
    std::cout << paint("1;35", rule, color) << "\n";

    if (conv.memory().turn_count() > 0) {
        std::ostringstream mem;
        mem << "  memory: " << conv.memory().turn_count() << " turns restored from "
            << conv.memory().store_path();
        std::cout << paint("2", mem.str(), color) << "\n";
    }
    if (conv.dataset_found()) {
        std::ostringstream line;
        line << "  dataset: " << conv.root() << "  (" << conv.bank().size()
             << " patterns · " << conv.alias_count() << " shorthand aliases)";
        std::cout << paint("2", line.str(), color) << "\n";
    } else {
        std::cout << paint("2", "  dataset: not found — using built-in replies", color) << "\n";
    }
    std::cout << paint("2", "  type a request, or :help for commands", color) << "\n\n";
}

void print_help(bool color) {
    std::cout << paint("1", "Usage", color) << "\n";
    std::cout << "  qwan-llm                      interactive session\n";
    std::cout << "  qwan-llm \"add auth to the api\"  one-shot request\n";
    std::cout << "  echo \"fix the login bug\" | qwan-llm\n";
    std::cout << "  qwan-llm --fast ...           skip the 3s deliberation floor\n";
    std::cout << "  qwan-llm --trace ...          reasoning trace on stderr\n";
    std::cout << "  qwan-llm --no-report ...      reply only, no task report\n";
    std::cout << "  qwan-llm --apply \"make a tkinter app in /tmp/app\"\n";
    std::cout << "                                run the plan's file work (creates the directory)\n";
    std::cout << "\n" << paint("1", "Commands", color) << "\n";
    std::cout << "  :help              this list\n";
    std::cout << "  :trace on|off      show the reasoning trace (stderr)\n";
    std::cout << "  :pins <path>       load a different PINS.json\n";
    std::cout << "  :threshold <0-1>   confidence gate cut-off\n";
    std::cout << "  :patterns          show the loaded conversational patterns\n";
    std::cout << "  :topic             active topic carried across turns\n";
    std::cout << "  :recap             salience-filtered session summary\n";
    std::cout << "  :reset             clear session memory\n";
    std::cout << "  :quit              exit\n";
    std::cout << "\nAnything else is plain language: \"add validation to the signup form\".\n";
}

void print_patterns(const qwan::Conversation& conv, bool color) {
    if (!conv.bank().loaded()) {
        std::cout << paint("2", "  no pattern dataset loaded; built-in replies active", color) << "\n";
        return;
    }
    std::cout << "  source: " << conv.bank().source_dir() << "\n";
    for (const auto& intent : conv.bank().intents()) {
        std::cout << "  " << intent << ": " << conv.bank().count_for(intent) << "\n";
    }
    std::cout << "  total: " << conv.bank().size() << "\n";
    const qwan::RecallRules& rules = conv.memory().rules();
    std::cout << "  recall rules: "
              << (rules.loaded ? "dataset/personality/memory/recall_rules.json" : "built-in defaults")
              << "\n";
    std::cout << "  session: " << conv.memory().turn_count() << " turns"
              << (conv.memory().store_path().empty()
                      ? " (persistence off)"
                      : " @ " + conv.memory().store_path())
              << "\n";
}

// Deliberation floor. The pipeline finishes in microseconds; a planning answer
// that arrives instantly reads as careless. The floor scales with the size of
// the request: 3s for a normal turn, up to 30s for a giant one. Social turns are
// excluded on purpose — a greeting should answer like a person.
//
// These are wall-clock numbers, measured. The engine's own compute time is
// reported separately next to them.
double deliberation_target(const QWANResult& r, const QWANConfig& cfg) {
    if (r.social) return 0.0;
    if (cfg.min_think_seconds <= 0.0) return 0.0;
    const double tokens = static_cast<double>(r.prompt_tokens + r.response_tokens);
    double extra = (tokens - 40.0) / 25.0;   // ~1s per extra 25 tokens
    if (extra < 0.0) extra = 0.0;
    double target = cfg.min_think_seconds + extra;
    if (target > cfg.max_think_seconds) target = cfg.max_think_seconds;
    return target;
}

size_t count_tokens(const std::string& text) {
    size_t n = 0;
    bool in_token = false;
    for (char c : text) {
        if (std::isspace(static_cast<unsigned char>(c))) {
            in_token = false;
        } else if (!in_token) {
            in_token = true;
            ++n;
        }
    }
    return n;
}

void finish_turn(QWANResult& r, const QWANConfig& cfg, qwan::Conversation& conv,
                 std::chrono::steady_clock::time_point start) {
    r.prompt_tokens = count_tokens(r.effective_prompt.empty() ? r.prompt
                                                              : r.effective_prompt);
    r.response_tokens = count_tokens(r.response);

    const double plan_seconds = std::chrono::duration<double>(
        std::chrono::steady_clock::now() - start).count();
    const double target = deliberation_target(r, cfg);
    double budget = target - plan_seconds;
    if (budget < 0.0) budget = 0.0;

    // Spend the window doing real work: rank the corpus index against the plan
    // and read matching source for declarations. No sleep, no padding.
    if (budget > 0.0) {
        const bool tty = stdout_is_tty();
        if (tty) std::cout << "  " << paint("2", "analysing…", cfg.color) << std::flush;
        qwan::EvidenceReport ev = qwan::gather_evidence(
            conv.root(), qwan::evidence_keywords(r.fired_rules), budget);
        if (tty) std::cout << "\r\033[K" << std::flush;
        r.evidence_corpus = ev.corpus_found;
        r.evidence_exhausted = ev.exhausted_before_budget;
        r.evidence_files_scanned = ev.files_scanned;
        r.evidence_files_matched = ev.files_matched;
        r.evidence_symbols = ev.symbol_hits;
        r.evidence_seconds = ev.seconds;
        r.evidence_budget = budget;
        r.evidence_paths = ev.sample_paths;
    }

    r.compute_seconds = plan_seconds + r.evidence_seconds;
    r.think_seconds = r.compute_seconds;

    const size_t tokens = r.prompt_tokens + r.response_tokens;
    auto rate = [](size_t t, double s) -> std::string {
        if (s <= 0.0) return "-";
        std::ostringstream o;
        o << static_cast<long long>(t / s);
        return o.str();
    };

    std::ostringstream tr;
    tr.setf(std::ios::fixed);
    tr << "  wall=" << std::setprecision(2) << r.think_seconds
       << "s · plan=" << std::setprecision(4) << plan_seconds
       << "s · corpus=" << r.evidence_seconds << "s (budget " << budget << "s)";
    if (r.oov_wait_seconds > 0.0005) {
        tr << " · OOV wait " << std::setprecision(4) << r.oov_wait_seconds << "s";
    }
    if (!r.evidence_corpus && budget > 0.0) {
        tr << " · no corpus found: no analysis run";
    }
    tr << "\n";
    tr << "  tokens=" << tokens << " (prompt " << r.prompt_tokens
       << " + reply " << r.response_tokens << ")"
       << " · " << rate(tokens, plan_seconds) << " tok/s plan"
       << " · " << rate(tokens, r.think_seconds) << " tok/s wall\n";
    r.trace += tr.str();
}

// Execute the file work a plan calls for. Conversational turns are skipped: a
// greeting must never touch the disk.
void apply_plan(QWANResult& r) {
    const bool conversational = r.fired_rules.size() == 1 &&
        (r.fired_rules[0] == "goal-social" || r.fired_rules[0] == "goal-greeting");
    if (conversational) return;

    r.action_attempted = true;
    if (r.target_path.empty()) {
        r.action_error = "the request named no directory to create";
        return;
    }

    qwan::ActionResult a = qwan::scaffold(r.target_path, r.effective_prompt);
    if (a.refused) {
        r.action_error = a.reason;
        return;
    }
    for (const auto& w : a.written) {
        r.written_files.push_back(w.path + " (" + std::to_string(w.bytes) + " B)");
    }
    r.action_skipped = a.skipped.size();
    if (r.written_files.empty() && !a.skipped.empty()) {
        r.action_error = "already existed, left untouched: " + a.skipped.front();
    } else if (r.written_files.empty() && !a.reason.empty()) {
        r.action_error = a.reason;
    }
}

void print_action(const qwan::ActionResult& a, bool color) {
    for (const auto& w : a.written) {
        std::cout << paint("1;32", "  + " + w.path, color) << "  (" << w.bytes << " B)\n";
    }
    for (const auto& s : a.skipped) {
        std::cout << paint("2", "  = " + s + " (already existed)", color) << "\n";
    }
    if (a.refused || (!a.ok && !a.reason.empty())) {
        std::cout << paint("1;31", "  ! " + a.reason, color) << "\n";
    }
}

// Feed the engine once and print the reply. In one-shot mode stdout carries the
// reply (and the task report); the trace stays on stderr.
int run_once(const std::string& prompt, const PinConstraints& pins,
             QWANConfig& cfg, qwan::Conversation& conv, bool apply) {
    const auto start = std::chrono::steady_clock::now();
    QWANResult r = qwan_reason(prompt, pins, cfg, &conv);
    if (apply) apply_plan(r);
    conv.memory().save();
    finish_turn(r, cfg, conv, start);
    qwan_print_trace(r, cfg);
    qwan_print_answer(r, cfg);
    qwan_print_report(r, cfg, &conv);
    return 0;
}

}  // namespace

int main(int argc, char** argv) {
    Options opt;
    for (int i = 1; i < argc; ++i) {
        std::string a = argv[i];
        if (a == "--pins" && i + 1 < argc) {
            opt.pins_path = argv[++i];
        } else if (a == "--no-color") {
            opt.no_color = true;
        } else if (a == "--trace" || a == "--verbose" || a == "-v") {
            opt.force_trace = true;
        } else if (a == "--quiet" || a == "-q") {
            opt.quiet = true;
        } else if (a == "--fast") {
            opt.fast = true;
        } else if (a == "--no-report") {
            opt.no_report = true;
        } else if (a == "--no-memory") {
            opt.no_memory = true;
        } else if (a == "--apply" || a == "--yes" || a == "-y") {
            opt.apply = true;
        } else if (a == "--help" || a == "-h") {
            opt.show_help = true;
        } else if (a == "--version" || a == "-V") {
            opt.show_version = true;
        } else if (!a.empty() && a[0] == '-' && a.size() > 1) {
            std::cerr << "qwan-llm: unknown option " << a << "\n";
            return 2;
        } else if (opt.pins_path.empty() && a.size() > 5 &&
                   a.substr(a.size() - 5) == ".json" && qwan::file_exists(a)) {
            // `qwan-llm ./PINS.json` means pins, not a prompt.
            opt.pins_path = a;
        } else {
            if (!opt.prompt.empty()) opt.prompt += " ";
            opt.prompt += a;
        }
    }

    if (opt.show_version) {
        std::cout << "qwan-llm 0.2 (conversational pattern layer)\n";
        return 0;
    }

    const bool color = !opt.no_color && std::getenv("NO_COLOR") == nullptr && stdout_is_tty();
    if (opt.show_help) {
        print_help(color);
        return 0;
    }

    // ---- dataset + conversation layer ----
    qwan::Conversation conv;
    conv.init(qwan::dataset_root());

    // Restore the previous session (topic, corrections, recent turns) so the
    // conversation survives a restart. Corruption is ignored line by line.
    const std::string store = session_store_path(opt.no_memory);
    if (!store.empty()) {
        conv.memory().set_store(store);
        conv.memory().load();
    }

    // Prefer the engine's own rule pins; the dataset-root PINS.json is the
    // corpus provenance registry and carries no planning rules.
    std::string pins_path = opt.pins_path;
    if (pins_path.empty()) {
        std::string engine_pins = conv.root().empty() ? "PINS.json" : conv.root() + "/metadata/pins/python.json";
        std::string corpus_pins = conv.root().empty() ? "../PINS.json" : conv.root() + "/metadata/PINS.json";
        pins_path = qwan::file_exists(engine_pins) ? engine_pins : corpus_pins;
    }

    PinConstraints pins = load_pins(pins_path);

    QWANConfig cfg;
    cfg.color = color;
    cfg.show_trace = opt.force_trace;
    cfg.show_report = !opt.no_report;
    cfg.min_think_seconds = opt.fast ? 0.0 : 3.0;
    cfg.max_think_seconds = opt.fast ? 0.0 : 30.0;

    // ---- one-shot: `qwan-llm "add auth to the api"` ----
    std::string prompt = opt.prompt;
    if (prompt.empty() && !stdin_is_tty()) {
        // Piped input is a prompt, but REPL commands are still commands: a
        // trailing ":quit" must not become part of the text.
        std::string piped, line;
        while (std::getline(std::cin, line)) {
            line = trim(line);
            if (line.empty() || line[0] == ':') continue;
            if (!piped.empty()) piped += " ";
            piped += line;
        }
        prompt = trim(piped);
    }
    if (!prompt.empty()) {
        return run_once(prompt, pins, cfg, conv, opt.apply);
    }

    // ---- interactive ----
    if (!opt.quiet) print_banner(conv, color);

    std::string pending_target;  // set when a plan can be executed with "go"
    std::string pending_prompt;

    while (true) {
        std::cout << paint("1;34", "qwan>", color) << " " << std::flush;
        std::string line;
        if (!std::getline(std::cin, line)) {
            std::cout << "\n";
            break;
        }
        line = trim(line);
        if (line.empty()) continue;

        if (line == ":quit" || line == ":exit" || line == ":q") break;

        if (line == ":help" || line == ":h") {
            print_help(color);
            continue;
        }
        if (line == ":patterns") {
            print_patterns(conv, color);
            continue;
        }
        if (line == ":topic") {
            std::string topic = conv.memory().topic_display();
            std::cout << paint("2", "  topic: " + topic, color) << "\n";
            continue;
        }
        if (line == ":recap") {
            std::string recap = conv.memory().recap();
            if (recap.empty()) {
                std::cout << paint("2", "  nothing salient yet", color) << "\n";
            } else {
                std::cout << paint("2", recap, color);
            }
            continue;
        }
        if (line == ":reset") {
            conv.memory().reset();
            conv.memory().save();  // truncate the store, not just the in-memory turns
            std::cout << paint("2", "  session memory cleared", color) << "\n";
            continue;
        }
        if (line.rfind(":trace", 0) == 0) {
            std::string rest = trim(line.substr(6));
            if (rest.empty()) {
                std::cout << "trace=" << (cfg.show_trace ? "on" : "off") << "\n";
                continue;
            }
            std::string t = rest;
            std::transform(t.begin(), t.end(), t.begin(),
                           [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
            cfg.show_trace = (t == "on" || t == "1" || t == "true" || t == "yes");
            std::cout << "trace=" << (cfg.show_trace ? "on" : "off") << "\n";
            continue;
        }
        if (line.rfind(":pins", 0) == 0) {
            std::string rest = trim(line.substr(5));
            if (rest.empty()) {
                std::cout << "pins=" << pins_path << "\n";
                continue;
            }
            pins_path = rest;
            pins = load_pins(pins_path);
            std::cout << "loaded " << pins.size() << " constraints from " << pins_path << "\n";
            continue;
        }
        if (line.rfind(":threshold", 0) == 0) {
            std::string rest = trim(line.substr(10));
            if (rest.empty()) {
                std::cout << "threshold=" << cfg.emit_threshold << "\n";
                continue;
            }
            try {
                double v = std::stod(rest);
                if (v < 0.0 || v > 1.0) throw std::out_of_range("threshold");
                cfg.emit_threshold = v;
            } catch (...) {
                std::cout << "threshold must be a number between 0 and 1\n";
                continue;
            }
            std::cout << "threshold=" << cfg.emit_threshold << "\n";
            continue;
        }
        if (!line.empty() && line[0] == ':') {
            std::cout << "unknown command: " << line << "  (try :help)\n";
            continue;
        }

        // "go" after a plan that names a directory runs that plan's file work.
        if (!pending_target.empty() &&
            (line == "go" || line == "do it" || line == "apply" || line == "y" ||
             line == "yes")) {
            std::cout << paint("2", "  applying plan for " + pending_target, color) << "\n";
            print_action(qwan::scaffold(pending_target, pending_prompt), color);
            pending_target.clear();
            pending_prompt.clear();
            continue;
        }

        const auto start = std::chrono::steady_clock::now();
        QWANResult r = qwan_reason(line, pins, cfg, &conv);
        finish_turn(r, cfg, conv, start);
        qwan_print_trace(r, cfg);
        qwan_print_answer(r, cfg);
        qwan_print_report(r, cfg, &conv);
        conv.memory().save();

        // Remember an executable plan so "go" can carry it out.
        const bool conversational = r.fired_rules.size() == 1 &&
            (r.fired_rules[0] == "goal-social" || r.fired_rules[0] == "goal-greeting");
        if (!conversational && !r.target_path.empty()) {
            pending_target = r.target_path;
            pending_prompt = r.effective_prompt;
        }
        std::cout << "\n";
    }

    std::cout << paint("1;35", "bye", color) << "\n";
    return 0;
}
