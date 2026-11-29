// ---------------------------------------------------------------------------
// Neural embedding backend for QWAN.
//
// Loads ONNX Runtime dynamically (dlopen) and runs a real sentence embedding
// model (sentence-transformers/all-MiniLM-L6-v2, 384-d, WordPiece tokenizer,
// mean pooling over the attention mask, L2 normalization). No link-time
// dependency on ONNX Runtime is required; callers without the runtime/model
// get a clean error and may use the deterministic feature-hashing fallback.
//
// Search order for assets:
//   $QWAN_EMBED_MODEL (path to model.onnx; vocab.txt in same directory)
//   ./models/embed/all-MiniLM-L6-v2/model.onnx
//   <exe>/models/... , <exe>/../models/... , <exe>/../share/qwan/models/...
//   $HOME/.local/share/qwan/models/embed/all-MiniLM-L6-v2/model.onnx
// The ONNX Runtime library is searched via $QWAN_ORT_LIB, the project
// third_party directory, paths beside the executable, and the installed
// share/qwan/lib directory.
// ---------------------------------------------------------------------------

#include "qwan/qbin.hpp"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <cstdlib>
#include <cstring>
#include <dlfcn.h>
#include <filesystem>
#include <fstream>
#include <mutex>
#include <string>
#include <string_view>
#include <unordered_map>
#include <vector>

#if defined(__linux__) || defined(__unix__) || defined(__APPLE__)
#include <unistd.h>
#endif

#include "onnxruntime_c_api.h"

namespace fs = std::filesystem;

namespace qwan::detail {

namespace {

constexpr const char* kEmbedModelName = "all-MiniLM-L6-v2";
constexpr size_t kMaxTokens = 128;

std::string env_str(const char* name) {
    const char* v = std::getenv(name);
    return v && *v ? std::string(v) : std::string();
}

std::string self_dir() {
#if defined(__linux__)
    char buf[4096];
    ssize_t n = readlink("/proc/self/exe", buf, sizeof(buf) - 1);
    if (n > 0) {
        buf[n] = '\0';
        return fs::path(buf).parent_path().string();
    }
#endif
    return {};
}

std::string home_dir() {
#if defined(_WIN32)
    return env_str("USERPROFILE");
#else
    return env_str("HOME");
#endif
}

std::string find_embed_model() {
    std::vector<std::string> cands;
    std::string explicit_model = env_str("QWAN_EMBED_MODEL");
    if (!explicit_model.empty()) cands.push_back(explicit_model);
    std::string explicit_dir = env_str("QWAN_EMBED_DIR");
    if (!explicit_dir.empty()) cands.push_back((fs::path(explicit_dir) / "model.onnx").string());
    cands.push_back((fs::path("models") / "embed" / kEmbedModelName / "model.onnx").string());
    const std::string exe = self_dir();
    if (!exe.empty()) {
        fs::path d(exe);
        cands.push_back((d / "models" / "embed" / kEmbedModelName / "model.onnx").string());
        cands.push_back((d.parent_path() / "models" / "embed" / kEmbedModelName / "model.onnx").string());
        cands.push_back((d.parent_path().parent_path() / "models" / "embed" / kEmbedModelName / "model.onnx").string());
        cands.push_back((d.parent_path() / "share" / "qwan" / "models" / "embed" / kEmbedModelName / "model.onnx").string());
        cands.push_back((d / ".." / "share" / "qwan" / "models" / "embed" / kEmbedModelName / "model.onnx").string());
    }
    const std::string home = home_dir();
    if (!home.empty()) {
        cands.push_back((fs::path(home) / ".local" / "share" / "qwan" / "models" / "embed" /
                         kEmbedModelName / "model.onnx").string());
    }
    std::error_code ec;
    for (const auto& c : cands) {
        if (fs::exists(c, ec) && !fs::is_directory(c, ec)) {
            // Prefer a canonical path when possible.
            auto can = fs::weakly_canonical(c, ec);
            return ec ? c : can.string();
        }
    }
    return {};
}

std::string find_ort_lib() {
    std::vector<std::string> cands;
    std::string explicit_lib = env_str("QWAN_ORT_LIB");
    if (!explicit_lib.empty()) cands.push_back(explicit_lib);
    cands.push_back("third_party/onnxruntime/lib/libonnxruntime.so");
    cands.push_back("third_party/onnxruntime/lib/libonnxruntime.so.1");
    const std::string exe = self_dir();
    if (!exe.empty()) {
        fs::path d(exe);
        cands.push_back((d / "lib" / "qwan" / "libonnxruntime.so").string());
        cands.push_back((d.parent_path() / "lib" / "qwan" / "libonnxruntime.so").string());
        cands.push_back((d.parent_path() / "third_party" / "onnxruntime" / "lib" / "libonnxruntime.so").string());
        cands.push_back((d.parent_path().parent_path() / "third_party" / "onnxruntime" / "lib" /
                         "libonnxruntime.so").string());
        cands.push_back((d.parent_path() / "share" / "qwan" / "lib" / "libonnxruntime.so").string());
    }
    const std::string home = home_dir();
    if (!home.empty()) {
        cands.push_back((fs::path(home) / ".local" / "share" / "qwan" / "lib" /
                         "libonnxruntime.so").string());
    }
    cands.push_back("libonnxruntime.so");
    cands.push_back("libonnxruntime.so.1");
    std::error_code ec;
    for (const auto& c : cands) {
        if (c.find('/') != std::string::npos) {
            if (fs::exists(c, ec)) {
                auto can = fs::weakly_canonical(c, ec);
                return ec ? c : can.string();
            }
        } else {
            return c;  // let dlopen search the loader path
        }
    }
    return {};
}

std::string dirname_of(const std::string& path) {
    std::error_code ec;
    auto p = fs::path(path).parent_path();
    return p.empty() ? std::string(".") : p.string();
}

struct Embedder {
    void* lib = nullptr;
    const OrtApi* api = nullptr;
    OrtEnv* env = nullptr;
    OrtSession* session = nullptr;
    OrtSessionOptions* opts = nullptr;
    OrtMemoryInfo* mem_info = nullptr;
    std::vector<std::string> id_to_token;
    std::unordered_map<std::string, int64_t> token_to_id;
    std::vector<std::string> input_names;
    std::string output_name;
    bool ready = false;
    std::string init_error;
    std::mutex mu;

    ~Embedder() { shutdown(); }

    void shutdown() {
        if (api) {
            if (session) { api->ReleaseSession(session); session = nullptr; }
            if (opts) { api->ReleaseSessionOptions(opts); opts = nullptr; }
            if (mem_info) { api->ReleaseMemoryInfo(mem_info); mem_info = nullptr; }
            if (env) { api->ReleaseEnv(env); env = nullptr; }
        }
        if (lib) { dlclose(lib); lib = nullptr; }
        api = nullptr;
        ready = false;
    }

    static std::string status_msg(const OrtApi* api, OrtStatus* st) {
        std::string msg = st ? (api->GetErrorMessage(st) ? api->GetErrorMessage(st) : "ORT error")
                             : "ORT error";
        if (st) api->ReleaseStatus(st);
        return msg;
    }

    bool check(OrtStatus* st, const char* what) {
        if (!st) return true;
        init_error = std::string(what) + ": " + status_msg(api, st);
        return false;
    }

    bool load_vocab(const std::string& path) {
        std::ifstream f(path);
        if (!f) { init_error = "cannot read vocab.txt at " + path; return false; }
        std::string line;
        while (std::getline(f, line)) {
            if (!line.empty() && line.back() == '\r') line.pop_back();
            int64_t id = static_cast<int64_t>(id_to_token.size());
            token_to_id.emplace(line, id);
            id_to_token.push_back(line);
        }
        if (id_to_token.size() < 100) {
            init_error = "vocab.txt looks too small: " + path;
            return false;
        }
        return true;
    }

    bool init() {
        if (ready) return true;
        if (!init_error.empty()) return false;
        const std::string model = find_embed_model();
        if (model.empty()) {
            init_error = "embedding model not found (set QWAN_EMBED_MODEL or place models/embed/all-MiniLM-L6-v2/model.onnx in the project/install)";
            return false;
        }
        const std::string vocab = (fs::path(dirname_of(model)) / "vocab.txt").string();
        if (!load_vocab(vocab)) return false;

        const std::string libpath = find_ort_lib();
        if (libpath.empty()) {
            init_error = "libonnxruntime not found (set QWAN_ORT_LIB)";
            return false;
        }
        lib = dlopen(libpath.c_str(), RTLD_NOW | RTLD_LOCAL);
        if (!lib) {
            init_error = "dlopen " + libpath + " failed: " + (dlerror() ? dlerror() : "unknown");
            return false;
        }
        using get_base_fn = const OrtApiBase* (*)();
        auto get_base = reinterpret_cast<get_base_fn>(dlsym(lib, "OrtGetApiBase"));
        if (!get_base) {
            init_error = "OrtGetApiBase missing from " + libpath;
            shutdown();
            return false;
        }
        const OrtApiBase* base = get_base();
        api = base ? base->GetApi(ORT_API_VERSION) : nullptr;
        if (!api) {
            init_error = "ONNX Runtime rejected API version " + std::to_string(ORT_API_VERSION);
            shutdown();
            return false;
        }
        if (!check(api->CreateEnv(ORT_LOGGING_LEVEL_ERROR, "qwan-embed", &env), "CreateEnv")) {
            shutdown(); return false;
        }
        if (!check(api->CreateSessionOptions(&opts), "CreateSessionOptions")) { shutdown(); return false; }
        api->SetIntraOpNumThreads(opts, 2);
        api->SetSessionGraphOptimizationLevel(opts, ORT_ENABLE_ALL);
        if (!check(api->CreateSession(env, model.c_str(), opts, &session), "CreateSession")) {
            shutdown(); return false;
        }
        if (!check(api->CreateCpuMemoryInfo(OrtArenaAllocator, OrtMemTypeDefault, &mem_info),
                   "CreateCpuMemoryInfo")) {
            shutdown(); return false;
        }

        size_t n_in = 0, n_out = 0;
        if (!check(api->SessionGetInputCount(session, &n_in), "SessionGetInputCount") ||
            !check(api->SessionGetOutputCount(session, &n_out), "SessionGetOutputCount")) {
            shutdown(); return false;
        }
        OrtAllocator* alloc = nullptr;
        if (!check(api->GetAllocatorWithDefaultOptions(&alloc), "GetAllocatorWithDefaultOptions")) {
            shutdown(); return false;
        }
        for (size_t i = 0; i < n_in; ++i) {
            char* name = nullptr;
            if (!check(api->SessionGetInputName(session, i, alloc, &name), "SessionGetInputName")) {
                shutdown(); return false;
            }
            input_names.emplace_back(name ? name : "");
            if (name) api->AllocatorFree(alloc, name);
        }
        // Prefer a token-level output; accept either token embeddings or a
        // pre-pooled sentence embedding.
        std::vector<std::string> out_names;
        for (size_t i = 0; i < n_out; ++i) {
            char* name = nullptr;
            if (!check(api->SessionGetOutputName(session, i, alloc, &name), "SessionGetOutputName")) {
                shutdown(); return false;
            }
            out_names.emplace_back(name ? name : "");
            if (name) api->AllocatorFree(alloc, name);
        }
        output_name.clear();
        for (const auto& n : out_names) {
            if (n == "last_hidden_state" || n == "token_embeddings") { output_name = n; break; }
        }
        if (output_name.empty() && !out_names.empty()) output_name = out_names.front();
        if (input_names.empty() || output_name.empty()) {
            init_error = "embedding model has no inputs or outputs";
            shutdown(); return false;
        }
        ready = true;
        return true;
    }

    static bool is_punct(unsigned char c) {
        return std::ispunct(static_cast<int>(c)) != 0 || std::isspace(static_cast<int>(c)) != 0;
    }

    void basic_tokenize(std::string_view text, std::vector<std::string>& out) const {
        std::string cur;
        auto flush = [&]() {
            if (!cur.empty()) { out.push_back(cur); cur.clear(); }
        };
        for (unsigned char c : text) {
            if (c >= 0x80) {
                // Keep UTF-8 bytes in token; unknown pieces map to [UNK].
                cur.push_back(static_cast<char>(c));
                continue;
            }
            if (std::isspace(static_cast<int>(c))) { flush(); continue; }
            if (std::ispunct(static_cast<int>(c))) {
                flush();
                out.emplace_back(1, static_cast<char>(c));
                continue;
            }
            if (std::isupper(static_cast<int>(c))) c = static_cast<unsigned char>(std::tolower(c));
            // Strip simple combining? Not needed for ASCII; non-ASCII stays.
            cur.push_back(static_cast<char>(c));
        }
        flush();
        // Normalize common UTF-8 accented letters to ASCII approximations so
        // WordPiece sees familiar pieces (best-effort, model-specific).
        for (auto& t : out) {
            if (t.size() == 2 && static_cast<unsigned char>(t[0]) == 0xc3) {
                unsigned char c = static_cast<unsigned char>(t[1]);
                if (c >= 0x80 && c <= 0xbf) {
                    static const char* map = "aaaaaaaceeeeiiii" "dnooooo" "ouuuuyty";
                    size_t idx = c - 0x80;
                    char m = idx < std::strlen(map) ? map[idx] : '?';
                    if (m != '?') t.assign(1, m);
                }
            }
        }
    }

    void wordpiece(const std::string& token, std::vector<int64_t>& ids) const {
        if (token.size() > 100) { ids.push_back(token_to_id.count("[UNK]") ? token_to_id.at("[UNK]") : 0); return; }
        size_t start = 0;
        std::vector<int64_t> pieces;
        while (start < token.size()) {
            size_t end = token.size();
            int64_t found = -1;
            while (end > start) {
                std::string sub = token.substr(start, end - start);
                if (start > 0) sub = "##" + sub;
                auto it = token_to_id.find(sub);
                if (it != token_to_id.end()) { found = it->second; break; }
                --end;
            }
            if (found < 0) {
                pieces.clear();
                pieces.push_back(token_to_id.count("[UNK]") ? token_to_id.at("[UNK]") : 0);
                ids.insert(ids.end(), pieces.begin(), pieces.end());
                return;
            }
            pieces.push_back(found);
            start = end;
        }
        ids.insert(ids.end(), pieces.begin(), pieces.end());
    }

    std::vector<int64_t> encode(const std::string& text) const {
        std::vector<std::string> words;
        basic_tokenize(text, words);
        std::vector<int64_t> ids;
        const int64_t cls = token_to_id.count("[CLS]") ? token_to_id.at("[CLS]") : 101;
        const int64_t sep = token_to_id.count("[SEP]") ? token_to_id.at("[SEP]") : 102;
        ids.push_back(cls);
        for (const auto& w : words) {
            if (ids.size() + 1 >= kMaxTokens) break;
            wordpiece(w, ids);
            if (ids.size() + 1 >= kMaxTokens) break;
        }
        ids.resize(std::min(ids.size(), kMaxTokens - 1));
        ids.push_back(sep);
        return ids;
    }

    bool run(const std::string& text, float* out, std::string* error) {
        std::lock_guard<std::mutex> lock(mu);
        if (!init()) {
            if (error) *error = init_error;
            return false;
        }
        auto ids = encode(text);
        const size_t seq = ids.size();
        std::vector<int64_t> mask(seq, 1), types(seq, 0);
        int64_t shape[2] = {1, static_cast<int64_t>(seq)};
        std::vector<OrtValue*> inputs(input_names.size(), nullptr);
        auto make_i64 = [&](std::vector<int64_t>& data, OrtValue*& val) -> bool {
            OrtStatus* st = api->CreateTensorWithDataAsOrtValue(
                mem_info, data.data(), data.size() * sizeof(int64_t), shape, 2,
                ONNX_TENSOR_ELEMENT_DATA_TYPE_INT64, &val);
            return check(st, "CreateTensorWithDataAsOrtValue");
        };
        bool ok = true;
        for (size_t i = 0; i < input_names.size(); ++i) {
            const std::string& n = input_names[i];
            if (n == "input_ids") ok = make_i64(ids, inputs[i]);
            else if (n == "attention_mask") ok = make_i64(mask, inputs[i]);
            else if (n == "token_type_ids") ok = make_i64(types, inputs[i]);
            else ok = make_i64(types, inputs[i]);
            if (!ok) break;
        }
        if (!ok) {
            for (auto* v : inputs) if (v) api->ReleaseValue(v);
            if (error) *error = init_error;
            return false;
        }
        std::vector<const char*> in_names;
        in_names.reserve(input_names.size());
        for (const auto& n : input_names) in_names.push_back(n.c_str());
        std::vector<const OrtValue*> in_vals(inputs.begin(), inputs.end());
        const char* out_names[] = {output_name.c_str()};
        OrtValue* output = nullptr;
        OrtStatus* st = api->Run(session, nullptr, in_names.data(), in_vals.data(), in_names.size(),
                                 out_names, 1, &output);
        for (auto* v : inputs) if (v) api->ReleaseValue(v);
        if (!check(st, "OrtRun")) {
            if (output) api->ReleaseValue(output);
            if (error) *error = init_error;
            return false;
        }
        OrtTensorTypeAndShapeInfo* info = nullptr;
        if (!check(api->GetTensorTypeAndShape(output, &info), "GetTensorTypeAndShape")) {
            api->ReleaseValue(output);
            if (error) *error = init_error;
            return false;
        }
        size_t rank = 0;
        api->GetDimensionsCount(info, &rank);
        int64_t dims[8] = {0};
        if (rank > 8) rank = 8;
        api->GetDimensions(info, dims, rank);
        float* data = nullptr;
        if (!check(api->GetTensorMutableData(output, reinterpret_cast<void**>(&data)),
                   "GetTensorMutableData")) {
            api->ReleaseTensorTypeAndShapeInfo(info);
            api->ReleaseValue(output);
            if (error) *error = init_error;
            return false;
        }
        for (uint32_t i = 0; i < kEmbedDim; ++i) out[i] = 0.0f;
        bool shape_ok = false;
        if (rank >= 3 && static_cast<uint32_t>(dims[rank - 1]) == kEmbedDim) {
            const size_t rows = static_cast<size_t>(std::max<int64_t>(1, dims[rank - 2]));
            const size_t use_rows = std::min(rows, seq);
            double denom = 0.0;
            for (size_t r = 0; r < use_rows; ++r) {
                const float w = r < mask.size() ? static_cast<float>(mask[r]) : 1.0f;
                denom += w;
                for (uint32_t k = 0; k < kEmbedDim; ++k)
                    out[k] += w * data[r * kEmbedDim + k];
            }
            if (denom > 0.0) {
                for (uint32_t k = 0; k < kEmbedDim; ++k) out[k] = static_cast<float>(out[k] / denom);
            }
            shape_ok = true;
        } else if (rank >= 2 && static_cast<uint32_t>(dims[rank - 1]) == kEmbedDim) {
            for (uint32_t k = 0; k < kEmbedDim; ++k) out[k] = data[k];
            shape_ok = true;
        }
        api->ReleaseTensorTypeAndShapeInfo(info);
        api->ReleaseValue(output);
        if (!shape_ok) {
            if (error) *error = "unexpected embedding output shape (expected last dim 384)";
            return false;
        }
        double norm = 0.0;
        for (uint32_t k = 0; k < kEmbedDim; ++k) norm += static_cast<double>(out[k]) * out[k];
        if (norm > 1e-12) {
            const float inv = static_cast<float>(1.0 / std::sqrt(norm));
            for (uint32_t k = 0; k < kEmbedDim; ++k) out[k] *= inv;
        }
        if (error) error->clear();
        return true;
    }
};

Embedder& embedder() {
    static Embedder e;
    return e;
}

}  // namespace

std::string neural_embed_path() {
    return find_embed_model();
}

bool neural_embed_available() {
    auto& e = embedder();
    std::lock_guard<std::mutex> lock(e.mu);
    return e.init();
}

bool neural_embed(std::string_view text, float* out, std::string* error) {
    if (!out) return false;
    return embedder().run(std::string(text), out, error);
}

}  // namespace qwan::detail
