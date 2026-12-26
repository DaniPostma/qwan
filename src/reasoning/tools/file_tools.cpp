#include "builtin_tools.hpp"

#include "builtin_utils.hpp"

#include <algorithm>
#include <chrono>
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <system_error>

namespace qwan {
namespace reasoning {
namespace tools {

namespace {

namespace fs = std::filesystem;

std::string ascii_lower(std::string s) {
    for (char& c : s) {
        if (c >= 'A' && c <= 'Z') c = static_cast<char>(c - 'A' + 'a');
    }
    return s;
}

std::uint64_t clamp_default(std::uint64_t value, std::uint64_t hard) {
    if (hard == 0) return 0;
    return value > hard ? hard : value;
}

}  // namespace

// ---------------------------------------------------------------------------
// FileReadTool
// ---------------------------------------------------------------------------

FileReadTool::FileReadTool(FileReadConfig config) : config_(config) {
    if (config_.hard_max_bytes == 0) config_.hard_max_bytes = 1;
    if (config_.default_max_bytes == 0) config_.default_max_bytes = 1;
}

ToolSpec FileReadTool::spec() const {
    ToolSpec spec;
    spec.name = "file_read";
    spec.description =
        "Read bytes from a local file with bounded offset/length. Returns "
        "UTF-8/text content; binary data may contain replacement-unfriendly "
        "bytes.";
    spec.category = "filesystem";
    spec.read_only = true;
    spec.mutating = false;
    spec.idempotent = true;
    Schema params = detail::make_object("file_read arguments");
    detail::add_property(params, "path",
                         detail::make_string("File path to read", 1, 4096),
                         true);
    detail::add_property(
        params, "offset",
        detail::make_integer("Byte offset to start reading at", true, 0.0),
        false);
    Schema max_bytes = detail::make_integer(
        "Maximum bytes to read", true, 1.0, true,
        static_cast<double>(config_.hard_max_bytes));
    max_bytes.has_default = true;
    max_bytes.default_value = Json::number(static_cast<double>(
        clamp_default(config_.default_max_bytes, config_.hard_max_bytes)));
    detail::add_property(params, "max_bytes", std::move(max_bytes), false);
    spec.parameters = std::move(params);
    return spec;
}

ToolResult FileReadTool::invoke(const Json& arguments, ToolContext& context) {
    const Json* path_value = arguments.find("path");
    if (path_value == nullptr || !path_value->is_string()) {
        return ToolResult::failure("invalid_arguments",
                                   "path must be a string", false);
    }
    const std::string raw_path = path_value->as_string();
    fs::path canonical;
    std::string path_error;
    if (!detail::canonicalize_path(raw_path, canonical, path_error)) {
        return ToolResult::failure("invalid_path", path_error, false);
    }
    ToolResult denied;
    if (!detail::check_path_policy(context, "file_read", raw_path, canonical,
                                   false, denied)) {
        return denied;
    }
    const std::uint64_t hard_limit =
        detail::effective_read_limit(context, config_.hard_max_bytes);
    if (hard_limit == 0) {
        return ToolResult::failure("limit_exceeded",
                                   "file reading limit is zero", false);
    }
    std::uint64_t offset = 0;
    if (const Json* off = arguments.find("offset")) {
        if (!detail::parse_nonnegative_int(*off, offset)) {
            return ToolResult::failure("invalid_arguments",
                                       "offset must be a non-negative integer",
                                       false);
        }
    }
    std::uint64_t max_bytes = clamp_default(config_.default_max_bytes,
                                            config_.hard_max_bytes);
    if (const Json* mb = arguments.find("max_bytes")) {
        if (!detail::parse_nonnegative_int(*mb, max_bytes) ||
            max_bytes == 0) {
            return ToolResult::failure(
                "invalid_arguments",
                "max_bytes must be a positive integer", false);
        }
    }
    if (max_bytes > hard_limit) {
        return ToolResult::failure(
            "limit_exceeded",
            "max_bytes " + std::to_string(max_bytes) +
                " exceeds read limit " + std::to_string(hard_limit),
            false);
    }

    std::error_code ec;
    const fs::file_status status = fs::status(canonical, ec);
    if (ec || !fs::exists(status)) {
        return ToolResult::failure(
            "not_found", "file not found: " + canonical.generic_string(),
            false);
    }
    if (fs::is_directory(status)) {
        return ToolResult::failure(
            "is_directory",
            "path is a directory (use file_list): " +
                canonical.generic_string(),
            false);
    }
    if (!fs::is_regular_file(status)) {
        return ToolResult::failure(
            "unsupported", "path is not a regular file", false);
    }
    const std::uintmax_t file_size = fs::file_size(canonical, ec);
    if (ec) {
        return ToolResult::failure("io_error",
                                   "failed to stat file: " + ec.message(),
                                   true);
    }
    std::string content;
    bool truncated = false;
    std::uint64_t bytes_read = 0;
    if (offset >= static_cast<std::uint64_t>(file_size)) {
        truncated = false;
    } else {
        const std::uint64_t available =
            static_cast<std::uint64_t>(file_size) - offset;
        const std::uint64_t to_read =
            std::min(available, max_bytes);
        truncated = offset + to_read < static_cast<std::uint64_t>(file_size);
        std::ifstream input(canonical, std::ios::binary);
        if (!input.is_open()) {
            return ToolResult::failure("io_error",
                                       "failed to open file for reading",
                                       true);
        }
        input.seekg(static_cast<std::streamoff>(offset), std::ios::beg);
        if (!input.good()) {
            return ToolResult::failure("io_error",
                                       "failed to seek file", true);
        }
        if (to_read > 0) {
            content.resize(static_cast<std::size_t>(to_read));
            input.read(&content[0], static_cast<std::streamsize>(to_read));
            const std::streamsize got = input.gcount();
            if (got < 0) {
                return ToolResult::failure("io_error",
                                           "failed to read file", true);
            }
            content.resize(static_cast<std::size_t>(got));
            bytes_read = static_cast<std::uint64_t>(got);
        }
    }
    Json result = Json::object();
    result.set("path", Json::string(canonical.generic_string()));
    result.set("content", Json::string(std::move(content)));
    result.set("bytes_read", Json::number(static_cast<double>(bytes_read)));
    result.set("offset", Json::number(static_cast<double>(offset)));
    result.set("file_size",
               Json::number(static_cast<double>(file_size)));
    result.set("truncated", Json::boolean(truncated));
    return ToolResult::success(std::move(result));
}

void FileReadTool::describe_sandbox_request(const Json& arguments,
                                            SandboxRequest& request) const {
    const Json* path = arguments.find("path");
    if (path != nullptr && path->is_string()) {
        request.path = path->as_string();
    }
    request.path_write = false;
}

// ---------------------------------------------------------------------------
// FileWriteTool
// ---------------------------------------------------------------------------

FileWriteTool::FileWriteTool(FileWriteConfig config) : config_(config) {
    if (config_.max_bytes == 0) config_.max_bytes = 1;
}

ToolSpec FileWriteTool::spec() const {
    ToolSpec spec;
    spec.name = "file_write";
    spec.description =
        "Write or append text content to a local file. Oversized writes and "
        "paths outside policy roots are rejected. Writes are atomic by "
        "default.";
    spec.category = "filesystem";
    spec.read_only = false;
    spec.mutating = true;
    spec.idempotent = false;
    Schema params = detail::make_object("file_write arguments");
    detail::add_property(params, "path",
                         detail::make_string("Destination file path", 1, 4096),
                         true);
    detail::add_property(params, "content",
                         detail::make_string("Content to write", 0, 0), true);
    detail::add_property(
        params, "append",
        detail::make_boolean("Append instead of replacing the file", true,
                             false),
        false);
    detail::add_property(
        params, "create_dirs",
        detail::make_boolean("Create missing parent directories", true,
                             false),
        false);
    spec.parameters = std::move(params);
    return spec;
}

ToolResult FileWriteTool::invoke(const Json& arguments, ToolContext& context) {
    const Json* path_value = arguments.find("path");
    const Json* content_value = arguments.find("content");
    if (path_value == nullptr || !path_value->is_string() ||
        content_value == nullptr || !content_value->is_string()) {
        return ToolResult::failure(
            "invalid_arguments", "path and content must be strings", false);
    }
    const std::string raw_path = path_value->as_string();
    const std::string& content = content_value->as_string();
    const bool append =
        detail::parse_bool_argument(arguments, "append", false);
    const bool create_dirs =
        detail::parse_bool_argument(arguments, "create_dirs", false);
    fs::path canonical;
    std::string path_error;
    if (!detail::canonicalize_path(raw_path, canonical, path_error)) {
        return ToolResult::failure("invalid_path", path_error, false);
    }
    ToolResult denied;
    if (!detail::check_path_policy(context, "file_write", raw_path, canonical,
                                   true, denied)) {
        return denied;
    }
    const std::uint64_t limit =
        detail::effective_write_limit(context, config_.max_bytes);
    if (static_cast<std::uint64_t>(content.size()) > limit) {
        return ToolResult::failure(
            "limit_exceeded",
            "content size " + std::to_string(content.size()) +
                " exceeds write limit " + std::to_string(limit),
            false);
    }
    std::error_code ec;
    const fs::file_status status = fs::status(canonical, ec);
    if (ec) ec.clear();
    if (fs::exists(status) && fs::is_directory(status)) {
        return ToolResult::failure(
            "is_directory",
            "destination is a directory: " + canonical.generic_string(),
            false);
    }
    const bool existed = fs::exists(status);
    const fs::path parent = canonical.parent_path();
    bool created_dirs = false;
    if (!parent.empty() && !fs::exists(parent, ec)) {
        if (!create_dirs || !config_.allow_create_dirs) {
            return ToolResult::failure(
                "not_found",
                "parent directory does not exist: " + parent.generic_string(),
                false);
        }
        // Re-check the deepest existing ancestor before creating anything.
        fs::path ancestor = parent;
        while (!ancestor.empty() && ancestor != ancestor.root_path() &&
               !fs::exists(ancestor, ec)) {
            ancestor = ancestor.parent_path();
        }
        if (context.policy != nullptr) {
            const PolicyDecision decision =
                context.policy->check_path(ancestor.generic_string(), true);
            if (!decision.allowed()) {
                return detail::denied_result(decision);
            }
        }
        ec.clear();
        fs::create_directories(parent, ec);
        if (ec) {
            return ToolResult::failure(
                "io_error",
                "failed to create parent directories: " + ec.message(), true);
        }
        created_dirs = true;
    }
    if (append && existed) {
        const std::uintmax_t existing_size = fs::file_size(canonical, ec);
        if (ec) {
            return ToolResult::failure("io_error",
                                       "failed to stat existing file: " +
                                           ec.message(),
                                       true);
        }
        if (static_cast<std::uint64_t>(existing_size) +
                static_cast<std::uint64_t>(content.size()) >
            limit) {
            return ToolResult::failure(
                "limit_exceeded",
                "appended file would exceed write limit " +
                    std::to_string(limit),
                false);
        }
    }

    bool atomic_used = false;
    if (!append && config_.atomic_write) {
        const auto ticks = std::chrono::steady_clock::now()
                               .time_since_epoch()
                               .count();
        fs::path temp = canonical;
        temp += ".qwan_tmp_" + std::to_string(ticks);
        {
            std::ofstream output(temp, std::ios::binary | std::ios::trunc);
            if (!output.is_open()) {
                return ToolResult::failure(
                    "io_error", "failed to open temporary file for writing",
                    true);
            }
            output.write(content.data(),
                         static_cast<std::streamsize>(content.size()));
            output.flush();
            if (!output.good()) {
                output.close();
                fs::remove(temp, ec);
                return ToolResult::failure(
                    "io_error", "failed while writing temporary file", true);
            }
            output.close();
        }
        ec.clear();
        fs::rename(temp, canonical, ec);
        if (ec) {
            std::error_code cleanup_ec;
            fs::remove(temp, cleanup_ec);
            return ToolResult::failure(
                "io_error", "failed to atomically replace file: " +
                                ec.message(),
                true);
        }
        atomic_used = true;
    } else {
        const std::ios::openmode mode =
            std::ios::binary |
            (append ? std::ios::app : std::ios::trunc);
        std::ofstream output(canonical, mode);
        if (!output.is_open()) {
            return ToolResult::failure("io_error",
                                       "failed to open file for writing",
                                       true);
        }
        output.write(content.data(),
                     static_cast<std::streamsize>(content.size()));
        output.flush();
        if (!output.good()) {
            return ToolResult::failure(
                "io_error", "failed while writing file", true);
        }
        output.close();
    }
    Json result = Json::object();
    result.set("path", Json::string(canonical.generic_string()));
    result.set("bytes_written",
               Json::number(static_cast<double>(content.size())));
    result.set("appended", Json::boolean(append));
    result.set("created", Json::boolean(!existed));
    result.set("created_dirs", Json::boolean(created_dirs));
    result.set("atomic", Json::boolean(atomic_used));
    return ToolResult::success(std::move(result));
}

void FileWriteTool::describe_sandbox_request(const Json& arguments,
                                             SandboxRequest& request) const {
    const Json* path = arguments.find("path");
    if (path != nullptr && path->is_string()) {
        request.path = path->as_string();
    }
    request.path_write = true;
}

// ---------------------------------------------------------------------------
// FileListTool
// ---------------------------------------------------------------------------

FileListTool::FileListTool(FileListConfig config) : config_(config) {
    if (config_.hard_max_entries == 0) config_.hard_max_entries = 1;
    if (config_.default_max_entries == 0) config_.default_max_entries = 1;
}

ToolSpec FileListTool::spec() const {
    ToolSpec spec;
    spec.name = "file_list";
    spec.description =
        "List directory entries with deterministic path sorting, optional "
        "recursion, hidden-file filtering, and result limits.";
    spec.category = "filesystem";
    spec.read_only = true;
    spec.mutating = false;
    spec.idempotent = true;
    Schema params = detail::make_object("file_list arguments");
    Schema path_schema =
        detail::make_string("Directory path to list", 1, 4096);
    path_schema.has_default = true;
    path_schema.default_value = Json::string(".");
    detail::add_property(params, "path", std::move(path_schema), false);
    detail::add_property(
        params, "recursive",
        detail::make_boolean("Recurse into subdirectories", true, false),
        false);
    detail::add_property(
        params, "include_hidden",
        detail::make_boolean("Include dot-prefixed entries", true, false),
        false);
    detail::add_property(
        params, "kind",
        detail::make_enum("Entry kind filter", {"all", "file", "dir"}, true,
                          "all"),
        false);
    detail::add_property(
        params, "name_contains",
        detail::make_string("Case-insensitive filename substring filter", 0,
                            256),
        false);
    Schema max_entries = detail::make_integer(
        "Maximum entries to return", true, 1.0, true,
        static_cast<double>(config_.hard_max_entries));
    max_entries.has_default = true;
    max_entries.default_value = Json::number(static_cast<double>(
        clamp_default(config_.default_max_entries, config_.hard_max_entries)));
    detail::add_property(params, "max_entries", std::move(max_entries),
                         false);
    spec.parameters = std::move(params);
    return spec;
}

ToolResult FileListTool::invoke(const Json& arguments, ToolContext& context) {
    std::string raw_path = ".";
    if (const Json* path_value = arguments.find("path")) {
        if (path_value->is_string()) raw_path = path_value->as_string();
    }
    const bool recursive =
        detail::parse_bool_argument(arguments, "recursive", false);
    const bool include_hidden =
        detail::parse_bool_argument(arguments, "include_hidden", false);
    std::string kind = "all";
    if (const Json* kind_value = arguments.find("kind")) {
        if (kind_value->is_string()) kind = kind_value->as_string();
    }
    if (kind != "all" && kind != "file" && kind != "dir") {
        return ToolResult::failure(
            "invalid_arguments", "kind must be one of all, file, dir", false);
    }
    std::string name_filter;
    if (const Json* filter_value = arguments.find("name_contains")) {
        if (filter_value->is_string()) {
            name_filter = ascii_lower(filter_value->as_string());
        }
    }
    std::uint64_t max_entries =
        clamp_default(config_.default_max_entries, config_.hard_max_entries);
    if (const Json* max_value = arguments.find("max_entries")) {
        if (!detail::parse_nonnegative_int(*max_value, max_entries) ||
            max_entries == 0) {
            return ToolResult::failure(
                "invalid_arguments",
                "max_entries must be a positive integer", false);
        }
    }
    std::uint64_t hard_entries = config_.hard_max_entries;
    if (context.policy != nullptr &&
        context.policy->max_directory_entries > 0) {
        hard_entries =
            std::min<std::uint64_t>(hard_entries,
                                    context.policy->max_directory_entries);
    }
    if (max_entries > hard_entries) {
        return ToolResult::failure(
            "limit_exceeded",
            "max_entries " + std::to_string(max_entries) +
                " exceeds directory limit " + std::to_string(hard_entries),
            false);
    }
    fs::path base;
    std::string path_error;
    if (!detail::canonicalize_path(raw_path, base, path_error)) {
        return ToolResult::failure("invalid_path", path_error, false);
    }
    ToolResult denied;
    if (!detail::check_path_policy(context, "file_list", raw_path, base, false,
                                   denied)) {
        return denied;
    }
    std::error_code ec;
    const fs::file_status status = fs::status(base, ec);
    if (ec || !fs::exists(status)) {
        return ToolResult::failure(
            "not_found", "directory not found: " + base.generic_string(),
            false);
    }
    if (!fs::is_directory(status)) {
        return ToolResult::failure(
            "not_directory",
            "path is not a directory: " + base.generic_string(), false);
    }

    struct EntryInfo {
        std::string relative;
        std::string name;
        std::string kind;
        bool hidden = false;
    };
    std::vector<EntryInfo> entries;
    const fs::directory_options options =
        fs::directory_options::skip_permission_denied;
    bool traversal_error = false;
    std::string traversal_message;
    auto process_entry = [&](const fs::directory_entry& entry) {
        const fs::path relative_path =
            entry.path().lexically_relative(base);
        const std::string relative =
            relative_path.empty() ? entry.path().filename().generic_string()
                                  : relative_path.generic_string();
        if (relative.empty() || relative == ".") return;
        bool hidden = false;
        for (const auto& component : relative_path) {
            const std::string part = component.generic_string();
            if (!part.empty() && part[0] == '.') {
                hidden = true;
                break;
            }
        }
        if (hidden && !include_hidden) return;
        const std::string filename =
            entry.path().filename().generic_string();
        if (!name_filter.empty() &&
            ascii_lower(filename).find(name_filter) == std::string::npos) {
            return;
        }
        std::error_code entry_ec;
        const fs::file_status link_status =
            entry.symlink_status(entry_ec);
        if (entry_ec) return;
        std::string entry_kind = "other";
        if (fs::is_symlink(link_status)) {
            entry_kind = "symlink";
        } else if (fs::is_directory(link_status)) {
            entry_kind = "dir";
        } else if (fs::is_regular_file(link_status)) {
            entry_kind = "file";
        }
        if (kind == "file" && entry_kind != "file") return;
        if (kind == "dir" && entry_kind != "dir") return;
        EntryInfo info;
        info.relative = relative;
        info.name = filename;
        info.kind = entry_kind;
        info.hidden = hidden;
        entries.push_back(std::move(info));
    };

    if (recursive) {
        fs::recursive_directory_iterator it(base, options, ec);
        if (ec) {
            return ToolResult::failure(
                "io_error", "failed to open directory: " + ec.message(), true);
        }
        const fs::recursive_directory_iterator end;
        while (it != end) {
            process_entry(*it);
            if (!include_hidden) {
                std::error_code hidden_ec;
                const fs::file_status st =
                    it->symlink_status(hidden_ec);
                if (!hidden_ec && fs::is_directory(st) &&
                    !it->path().filename().generic_string().empty() &&
                    it->path().filename().generic_string()[0] == '.') {
                    it.disable_recursion_pending();
                }
            }
            ec.clear();
            it.increment(ec);
            if (ec) {
                traversal_error = true;
                traversal_message = ec.message();
                break;
            }
        }
    } else {
        fs::directory_iterator it(base, options, ec);
        if (ec) {
            return ToolResult::failure(
                "io_error", "failed to open directory: " + ec.message(), true);
        }
        const fs::directory_iterator end;
        while (it != end) {
            process_entry(*it);
            ec.clear();
            it.increment(ec);
            if (ec) {
                traversal_error = true;
                traversal_message = ec.message();
                break;
            }
        }
    }

    std::sort(entries.begin(), entries.end(),
              [](const EntryInfo& a, const EntryInfo& b) {
                  if (a.relative != b.relative) return a.relative < b.relative;
                  return a.kind < b.kind;
              });
    const bool truncated =
        entries.size() > static_cast<std::size_t>(max_entries);
    if (truncated) entries.resize(static_cast<std::size_t>(max_entries));

    Json list = Json::array();
    for (const auto& info : entries) {
        Json item = Json::object();
        item.set("path", Json::string(info.relative));
        item.set("name", Json::string(info.name));
        item.set("kind", Json::string(info.kind));
        if (info.hidden) item.set("hidden", Json::boolean(true));
        list.push_back(std::move(item));
    }
    Json result = Json::object();
    result.set("path", Json::string(base.generic_string()));
    result.set("entries", std::move(list));
    result.set("count", Json::number(static_cast<double>(entries.size())));
    result.set("truncated", Json::boolean(truncated));
    result.set("recursive", Json::boolean(recursive));
    if (traversal_error) {
        result.set("traversal_partial", Json::boolean(true));
        result.set("traversal_error", Json::string(traversal_message));
    }
    return ToolResult::success(std::move(result));
}

void FileListTool::describe_sandbox_request(const Json& arguments,
                                            SandboxRequest& request) const {
    std::string path = ".";
    if (const Json* value = arguments.find("path")) {
        if (value->is_string()) path = value->as_string();
    }
    request.path = path;
    request.path_write = false;
}

}  // namespace tools
}  // namespace reasoning
}  // namespace qwan
