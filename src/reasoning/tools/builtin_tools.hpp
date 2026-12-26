#pragma once

// Built-in QWAN reasoning tools: file read/write/list, constrained shell,
// optional pluggable HTTP fetch transport, and local corpus search.

#include "json.hpp"
#include "registry.hpp"

#include <atomic>
#include <cstddef>
#include <cstdint>
#include <memory>
#include <string>
#include <utility>
#include <vector>

namespace qwan {
namespace reasoning {
namespace tools {

struct FileReadConfig {
    std::uint64_t default_max_bytes = 64ull * 1024ull;
    std::uint64_t hard_max_bytes = 16ull * 1024ull * 1024ull;
};

class FileReadTool final : public Tool {
 public:
    explicit FileReadTool(FileReadConfig config = {});
    ToolSpec spec() const override;
    ToolResult invoke(const Json& arguments, ToolContext& context) override;
    void describe_sandbox_request(const Json& arguments,
                                  SandboxRequest& request) const override;

 private:
    FileReadConfig config_;
};

struct FileWriteConfig {
    std::uint64_t max_bytes = 16ull * 1024ull * 1024ull;
    bool allow_create_dirs = true;
    bool atomic_write = true;
};

class FileWriteTool final : public Tool {
 public:
    explicit FileWriteTool(FileWriteConfig config = {});
    ToolSpec spec() const override;
    ToolResult invoke(const Json& arguments, ToolContext& context) override;
    void describe_sandbox_request(const Json& arguments,
                                  SandboxRequest& request) const override;

 private:
    FileWriteConfig config_;
};

struct FileListConfig {
    std::size_t default_max_entries = 1000;
    std::size_t hard_max_entries = 10000;
};

class FileListTool final : public Tool {
 public:
    explicit FileListTool(FileListConfig config = {});
    ToolSpec spec() const override;
    ToolResult invoke(const Json& arguments, ToolContext& context) override;
    void describe_sandbox_request(const Json& arguments,
                                  SandboxRequest& request) const override;

 private:
    FileListConfig config_;
};

struct ShellToolConfig {
    std::vector<std::string> allowed_commands = {
        "echo", "printf", "pwd", "ls", "cat", "head", "tail", "wc",
        "grep", "find", "sort", "uniq", "cut", "tr", "date", "env",
    };
    std::vector<std::string> denied_commands = {
        "rm", "rmdir", "mv", "cp", "chmod", "chown", "dd", "mkfs",
        "mount", "umount", "sudo", "su", "sh", "bash", "zsh", "dash",
        "python", "python3", "perl", "ruby", "node", "curl", "wget",
        "nc", "ncat", "ssh", "scp", "kill", "pkill", "reboot",
    };
    std::vector<std::string> denied_substrings;
    bool allow_metacharacters = false;
    std::uint64_t max_output_bytes = 256ull * 1024ull;
    std::uint64_t max_stdin_bytes = 1024ull * 1024ull;
    std::uint32_t default_timeout_ms = 5000;
    std::uint32_t max_timeout_ms = 30000;
    bool restrict_cwd_to_workspace = true;
};

class ShellTool final : public Tool {
 public:
    explicit ShellTool(ShellToolConfig config = {});
    ToolSpec spec() const override;
    ToolResult invoke(const Json& arguments, ToolContext& context) override;
    void describe_sandbox_request(const Json& arguments,
                                  SandboxRequest& request) const override;

 private:
    ShellToolConfig config_;
};

// ---------------------------------------------------------------------------
// Optional HTTP fetch transport interface.
// ---------------------------------------------------------------------------

struct HttpRequest {
    std::string url;
    std::string method = "GET";
    std::vector<std::pair<std::string, std::string>> headers;
    std::string body;
    std::uint32_t timeout_ms = 10000;
    std::uint64_t max_response_bytes = 1024ull * 1024ull;
};

struct HttpResponse {
    bool ok = false;          // transport completed (any HTTP status)
    long status_code = 0;
    std::string body;
    std::vector<std::pair<std::string, std::string>> headers;
    std::string error;        // transport-level error when ok=false
    bool retryable = false;
};

// Hosts provide a concrete transport (for example an OS-sandboxed helper
// process). The library deliberately ships no network client.
class HttpTransport {
 public:
    virtual ~HttpTransport() = default;
    virtual HttpResponse fetch(const HttpRequest& request,
                               const std::atomic<bool>* cancelled) = 0;
};

struct HttpFetchConfig {
    std::uint64_t default_max_bytes = 1024ull * 1024ull;
    std::uint64_t hard_max_bytes = 16ull * 1024ull * 1024ull;
    std::uint32_t default_timeout_ms = 10000;
    std::uint32_t max_timeout_ms = 60000;
    std::vector<std::string> allowed_methods = {"GET", "POST", "HEAD"};
    // When a policy is present, policy.check_network is authoritative. When
    // absent, network access remains denied unless this explicit bypass is
    // set by the embedding host.
    bool allow_without_policy = false;
};

class HttpFetchTool final : public Tool {
 public:
    HttpFetchTool(HttpTransport* transport, HttpFetchConfig config = {});
    ToolSpec spec() const override;
    ToolResult invoke(const Json& arguments, ToolContext& context) override;
    void describe_sandbox_request(const Json& arguments,
                                  SandboxRequest& request) const override;

 private:
    HttpTransport* transport_ = nullptr;
    HttpFetchConfig config_;
};

// ---------------------------------------------------------------------------
// Local corpus search (lexical / BM25).
// ---------------------------------------------------------------------------

struct CorpusDocument {
    std::string id;
    std::string title;
    std::string path;
    std::string text;
};

struct CorpusLoadConfig {
    std::uint64_t max_file_bytes = 1024ull * 1024ull;
    bool recursive = true;
    std::vector<std::string> extensions;  // empty = all text-looking files
};

class LocalCorpus {
 public:
    void add_document(std::string id, std::string title, std::string text,
                      std::string path = "");
    bool add_file(const std::string& path, std::string* error = nullptr,
                  const CorpusLoadConfig& config = {});
    bool add_directory(const std::string& path, std::string* error = nullptr,
                       const CorpusLoadConfig& config = {});
    void clear();
    std::size_t size() const { return documents_.size(); }
    const std::vector<CorpusDocument>& documents() const {
        return documents_;
    }

    struct SearchOptions {
        std::size_t top_k = 5;
        std::string mode = "bm25";  // "bm25" or "lexical"
        bool case_sensitive = false;
        std::size_t max_snippet_bytes = 240;
    };

    struct SearchHit {
        std::string id;
        std::string title;
        std::string path;
        double score = 0.0;
        std::string snippet;
        std::vector<std::string> matched_terms;
    };

    struct SearchResponse {
        std::string query;
        std::string mode;
        std::size_t total_matches = 0;
        std::vector<SearchHit> hits;
    };

    SearchResponse search(const std::string& query,
                          const SearchOptions& options = {}) const;

 private:
    std::vector<CorpusDocument> documents_;
};

struct CorpusSearchConfig {
    std::size_t default_top_k = 5;
    std::size_t max_top_k = 50;
    std::size_t max_query_length = 1024;
    std::size_t max_snippet_bytes = 240;
};

class CorpusSearchTool final : public Tool {
 public:
    CorpusSearchTool(std::shared_ptr<LocalCorpus> corpus,
                     CorpusSearchConfig config = {});
    ToolSpec spec() const override;
    ToolResult invoke(const Json& arguments, ToolContext& context) override;
    const std::shared_ptr<LocalCorpus>& corpus() const { return corpus_; }

 private:
    std::shared_ptr<LocalCorpus> corpus_;
    CorpusSearchConfig config_;
};

// Register built-in tools into a registry. Returns false with an error when
// registration fails (for example duplicate names); tools registered before
// the failure remain registered.
struct BuiltinToolsOptions {
    FileReadConfig file_read;
    FileWriteConfig file_write;
    FileListConfig file_list;
    ShellToolConfig shell;
    HttpFetchConfig http_fetch;
    CorpusSearchConfig corpus_search;
    std::shared_ptr<LocalCorpus> corpus;
    HttpTransport* http_transport = nullptr;
    bool register_file_read = true;
    bool register_file_write = true;
    bool register_file_list = true;
    bool register_shell = true;
    bool register_http_fetch = true;
    bool register_corpus_search = true;
};

bool register_builtin_tools(ToolRegistry& registry,
                            const BuiltinToolsOptions& options = {},
                            std::string* error = nullptr);

}  // namespace tools
}  // namespace reasoning
}  // namespace qwan
