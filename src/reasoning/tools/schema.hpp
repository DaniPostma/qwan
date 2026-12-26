#pragma once

// JSON-schema-like parameter descriptions, validation, coercion, defaults,
// and deterministic schema generation for QWAN tool calls.

#include "json.hpp"

#include <cstddef>
#include <string>
#include <utility>
#include <vector>

namespace qwan {
namespace reasoning {
namespace tools {

enum class SchemaType {
    Any = 0,
    Null,
    Boolean,
    Number,
    Integer,
    String,
    Array,
    Object,
};

const char* schema_type_name(SchemaType type);
bool parse_schema_type(const std::string& name, SchemaType& out);

struct Schema {
    SchemaType type = SchemaType::Any;
    std::string title;
    std::string description;
    bool nullable = false;

    std::vector<std::pair<std::string, Schema>> properties;
    std::vector<std::string> required;
    bool additional_properties = true;
    bool has_min_properties = false;
    std::size_t min_properties = 0;
    bool has_max_properties = false;
    std::size_t max_properties = 0;

    bool has_items = false;
    Schema items;
    bool has_min_items = false;
    std::size_t min_items = 0;
    bool has_max_items = false;
    std::size_t max_items = 0;
    bool unique_items = false;

    std::vector<Json> enum_values;
    bool has_const = false;
    Json const_value;
    bool has_default = false;
    Json default_value;

    bool has_minimum = false;
    double minimum = 0.0;
    bool exclusive_minimum = false;
    bool has_maximum = false;
    double maximum = 0.0;
    bool exclusive_maximum = false;
    bool has_multiple_of = false;
    double multiple_of = 0.0;

    bool has_min_length = false;
    std::size_t min_length = 0;
    bool has_max_length = false;
    std::size_t max_length = 0;
    bool has_pattern = false;
    std::string pattern;

    const Schema* find_property(const std::string& name) const noexcept;
    Schema* find_property(const std::string& name) noexcept;
    bool is_required(const std::string& name) const noexcept;
    void add_property(const std::string& name, Schema schema);
};

// Conversion between JSON schema documents and Schema objects. Supported
// keywords: type (string or array with "null"), title, description, properties,
// required, additionalProperties (bool), items, min/maxItems, uniqueItems,
// enum, const, default, min/maxProperties, minimum/maximum/exclusiveMinimum/
// exclusiveMaximum, multipleOf, minLength/maxLength/pattern. Unsupported
// keywords are ignored during parsing so forward-compatible drafts load.
bool schema_from_json(const Json& document, Schema& out,
                      std::string* error = nullptr);
Json schema_to_json(const Schema& schema);

struct ValidationIssue {
    std::string path;
    std::string message;
};

struct ValidationResult {
    std::vector<ValidationIssue> issues;

    bool ok() const noexcept { return issues.empty(); }
    explicit operator bool() const noexcept { return ok(); }
    std::string summary() const;
};

struct ValidationOptions {
    // Convert compatible scalar types (e.g. "42" -> 42, "true" -> true).
    bool coerce = false;
    // Insert schema defaults for missing object members.
    bool apply_defaults = false;
    // Remove object members not declared in properties when the schema sets
    // additionalProperties=false. Without this, unknown members are reported.
    bool drop_unknown_properties = false;
    // Stop after the first issue.
    bool fail_fast = false;
    // Maximum number of issues recorded when fail_fast is false.
    std::size_t max_issues = 64;
};

ValidationResult validate_json(const Json& value, const Schema& schema,
                               const std::string& path = "$",
                               const ValidationOptions& options = {});
// Validates and, when enabled in options, mutates `value` in place with
// coercions, defaults, and dropped unknown properties.
ValidationResult validate_and_coerce(Json& value, const Schema& schema,
                                     const ValidationOptions& options = {});

// Build a deterministic skeleton value containing defaults and type
// placeholders for required properties (used by argument generation when a
// caller asks for a valid starter object).
Json schema_skeleton(const Schema& schema);
// Deterministically merge `partial` over a schema skeleton and coerce/repair
// it against the schema. Returns validation issues after the attempt.
ValidationResult repair_arguments(const Schema& schema, const Json& partial,
                                  Json& out);

// Human-readable schema guide suitable for prompt injection.
std::string describe_schema(const Schema& schema);

}  // namespace tools
}  // namespace reasoning
}  // namespace qwan
