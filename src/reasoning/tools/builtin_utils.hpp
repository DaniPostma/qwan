#pragma once

// Internal helpers shared by built-in tool implementations.

#include "registry.hpp"
#include "schema.hpp"

#include <algorithm>
#include <cstdint>
#include <filesystem>
#include <string>
#include <system_error>
#include <utility>
#include <vector>

namespace qwan {
namespace reasoning {
namespace tools {
namespace detail {

inline Schema make_string(const std::string& description,
                          std::size_t min_length = 0,
                          std::size_t max_length = 0) {
    Schema s;
    s.type = SchemaType::String;
    s.description = description;
    if (min_length > 0) {
        s.has_min_length = true;
        s.min_length = min_length;
    }
    if (max_length > 0) {
        s.has_max_length = true;
        s.max_length = max_length;
    }
    return s;
}

inline Schema make_integer(const std::string& description,
                           bool has_min = false, double minimum = 0.0,
                           bool has_max = false, double maximum = 0.0) {
    Schema s;
    s.type = SchemaType::Integer;
    s.description = description;
    if (has_min) {
        s.has_minimum = true;
        s.minimum = minimum;
    }
    if (has_max) {
        s.has_maximum = true;
        s.maximum = maximum;
    }
    return s;
}

inline Schema make_boolean(const std::string& description,
                           bool has_default = false, bool default_value = false) {
    Schema s;
    s.type = SchemaType::Boolean;
    s.description = description;
    if (has_default) {
        s.has_default = true;
        s.default_value = Json::boolean(default_value);
    }
    return s;
}

inline Schema make_enum(const std::string& description,
                        const std::vector<std::string>& values,
                        bool has_default = false,
                        const std::string& default_value = "") {
    Schema s;
    s.type = SchemaType::String;
    s.description = description;
    for (const auto& value : values) s.enum_values.push_back(Json::string(value));
    if (has_default && !default_value.empty()) {
        s.has_default = true;
        s.default_value = Json::string(default_value);
    }
    return s;
}

inline Schema make_object(const std::string& description = "") {
    Schema s;
    s.type = SchemaType::Object;
    s.description = description;
    s.additional_properties = false;
    return s;
}

inline void add_property(Schema& parent, const std::string& name,
                         Schema property, bool required = false) {
    parent.add_property(name, std::move(property));
    if (required) parent.required.push_back(name);
}

inline Schema make_array(Schema items, const std::string& description = "",
                         std::size_t min_items = 0,
                         std::size_t max_items = 0) {
    Schema s;
    s.type = SchemaType::Array;
    s.description = description;
    s.has_items = true;
    s.items = std::move(items);
    if (min_items > 0) {
        s.has_min_items = true;
        s.min_items = min_items;
    }
    if (max_items > 0) {
        s.has_max_items = true;
        s.max_items = max_items;
    }
    return s;
}

std::string trim_string(const std::string& value);
bool parse_nonnegative_int(const Json& value, std::uint64_t& out);
bool parse_bool_argument(const Json& args, const std::string& key,
                         bool fallback);

// Resolve symlinks for existing paths and for the deepest existing ancestor
// of a not-yet-existing target so policy roots cannot be escaped via links.
bool canonicalize_path(const std::string& raw, std::filesystem::path& out,
                       std::string& error);

bool path_is_within(const std::filesystem::path& child,
                    const std::filesystem::path& root);

bool check_path_policy(const ToolContext& context,
                       const std::string& tool_name, const std::string& raw,
                       const std::filesystem::path& canonical, bool write,
                       ToolResult& failure);

std::uint64_t effective_read_limit(const ToolContext& context,
                                   std::uint64_t configured_hard);
std::uint64_t effective_write_limit(const ToolContext& context,
                                    std::uint64_t configured_hard);

ToolResult denied_result(const PolicyDecision& decision);

}  // namespace detail
}  // namespace tools
}  // namespace reasoning
}  // namespace qwan
