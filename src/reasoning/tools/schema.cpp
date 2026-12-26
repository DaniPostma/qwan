#include "schema.hpp"

#include <cmath>
#include <cstdlib>
#include <limits>
#include <regex>
#include <sstream>

namespace qwan {
namespace reasoning {
namespace tools {

namespace {

bool read_nonnegative_size(const Json& v, std::size_t& out) {
    if (!v.is_number()) return false;
    const double n = v.as_number();
    if (!std::isfinite(n) || n < 0.0 || std::floor(n) != n) return false;
    if (n >= std::ldexp(1.0, std::numeric_limits<std::size_t>::digits)) {
        return false;
    }
    out = static_cast<std::size_t>(n);
    return true;
}

std::size_t utf8_length(const std::string& s) {
    std::size_t count = 0;
    for (unsigned char c : s) {
        if ((c & 0xC0u) != 0x80u) ++count;
    }
    return count;
}

std::string join_path(const std::string& path, const std::string& key) {
    if (!key.empty()) {
        bool simple = !(key[0] >= '0' && key[0] <= '9');
        for (char c : key) {
            if (!((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
                  (c >= '0' && c <= '9') || c == '_' || c == '-')) {
                simple = false;
                break;
            }
        }
        if (simple) return path + "." + key;
    }
    std::string escaped;
    for (char c : key) {
        if (c == '"' || c == '\\') escaped.push_back('\\');
        escaped.push_back(c);
    }
    return path + "[\"" + escaped + "\"]";
}

std::string join_index(const std::string& path, std::size_t index) {
    return path + "[" + std::to_string(index) + "]";
}

void add_issue(ValidationResult& result, const std::string& path,
               const std::string& message, const ValidationOptions& options) {
    if (options.fail_fast) {
        if (result.issues.empty()) result.issues.push_back({path, message});
        return;
    }
    if (options.max_issues == 0 ||
        result.issues.size() < options.max_issues) {
        result.issues.push_back({path, message});
    }
}

bool should_stop(const ValidationResult& result,
                 const ValidationOptions& options) {
    if (options.fail_fast && !result.issues.empty()) return true;
    return options.max_issues > 0 &&
           result.issues.size() >= options.max_issues;
}

bool coerce_to_number(const Json& value, double& out) {
    if (value.is_number()) {
        out = value.as_number();
        return std::isfinite(out);
    }
    if (value.is_string()) {
        const std::string& text = value.as_string();
        if (text.empty()) return false;
        char* end = nullptr;
        const double parsed = std::strtod(text.c_str(), &end);
        if (end == text.c_str() || end == nullptr || *end != '\0') return false;
        if (!std::isfinite(parsed)) return false;
        out = parsed;
        return true;
    }
    if (value.is_bool()) {
        out = value.as_bool() ? 1.0 : 0.0;
        return true;
    }
    return false;
}

bool coerce_to_bool(const Json& value, bool& out) {
    if (value.is_bool()) {
        out = value.as_bool();
        return true;
    }
    if (value.is_number()) {
        const double n = value.as_number();
        if (n == 0.0) {
            out = false;
            return true;
        }
        if (n == 1.0) {
            out = true;
            return true;
        }
        return false;
    }
    if (value.is_string()) {
        const std::string& s = value.as_string();
        if (s == "true" || s == "True" || s == "TRUE" || s == "1") {
            out = true;
            return true;
        }
        if (s == "false" || s == "False" || s == "FALSE" || s == "0") {
            out = false;
            return true;
        }
    }
    return false;
}

bool enum_contains(const std::vector<Json>& values, const Json& value) {
    for (const auto& candidate : values) {
        if (candidate == value) return true;
    }
    return false;
}

void validate_impl(Json& value, const Schema& schema, const std::string& path,
                   const ValidationOptions& options, ValidationResult& result) {
    if (should_stop(result, options)) return;

    // Null handling first so "nullable" is independent of the base type.
    if (value.is_null()) {
        if (schema.type == SchemaType::Any || schema.type == SchemaType::Null ||
            schema.nullable) {
            if (schema.has_const && !(schema.const_value == value)) {
                add_issue(result, path, "value does not equal required const",
                          options);
            }
            if (!schema.enum_values.empty() &&
                !enum_contains(schema.enum_values, value)) {
                add_issue(result, path, "value is not in the allowed enum",
                          options);
            }
            return;
        }
        if (options.coerce && schema.has_default) {
            value = schema.default_value;
        } else if (options.coerce && !schema.has_default) {
            // Null for a non-nullable primitive cannot be repaired.
        }
        if (value.is_null()) {
            add_issue(result, path,
                      std::string("expected ") + schema_type_name(schema.type) +
                          ", got null",
                      options);
            return;
        }
    }

    switch (schema.type) {
        case SchemaType::Any:
            break;
        case SchemaType::Null:
            if (!value.is_null()) {
                add_issue(result, path, "expected null", options);
                return;
            }
            break;
        case SchemaType::Boolean: {
            if (!value.is_bool()) {
                bool converted = false;
                if (options.coerce && coerce_to_bool(value, converted)) {
                    value = Json::boolean(converted);
                } else {
                    add_issue(result, path, "expected boolean", options);
                    return;
                }
            }
            break;
        }
        case SchemaType::Number: {
            if (!value.is_number()) {
                double converted = 0.0;
                if (options.coerce && coerce_to_number(value, converted)) {
                    value = Json::number(converted);
                } else {
                    add_issue(result, path, "expected number", options);
                    return;
                }
            }
            break;
        }
        case SchemaType::Integer: {
            if (!value.is_number()) {
                double converted = 0.0;
                if (options.coerce && coerce_to_number(value, converted)) {
                    value = Json::number(converted);
                } else {
                    add_issue(result, path, "expected integer", options);
                    return;
                }
            }
            const double n = value.as_number();
            if (!std::isfinite(n) || std::floor(n) != n) {
                if (options.coerce && std::isfinite(n)) {
                    value = Json::number(std::round(n));
                } else {
                    add_issue(result, path, "expected integer", options);
                    return;
                }
            }
            break;
        }
        case SchemaType::String: {
            if (!value.is_string()) {
                if (options.coerce &&
                    (value.is_number() || value.is_bool())) {
                    value = Json::string(value.dump());
                } else {
                    add_issue(result, path, "expected string", options);
                    return;
                }
            }
            break;
        }
        case SchemaType::Array: {
            if (!value.is_array() && options.coerce && value.is_string()) {
                Json parsed;
                if (parse_json(value.as_string(), parsed, nullptr,
                               lenient_json_options()) &&
                    parsed.is_array()) {
                    value = std::move(parsed);
                }
            }
            if (!value.is_array()) {
                add_issue(result, path, "expected array", options);
                return;
            }
            break;
        }
        case SchemaType::Object: {
            if (!value.is_object() && options.coerce && value.is_string()) {
                Json parsed;
                if (parse_json(value.as_string(), parsed, nullptr,
                               lenient_json_options()) &&
                    parsed.is_object()) {
                    value = std::move(parsed);
                }
            }
            if (!value.is_object()) {
                add_issue(result, path, "expected object", options);
                return;
            }
            break;
        }
    }

    // enum / const apply to all values.
    if (schema.has_const && !(schema.const_value == value)) {
        add_issue(result, path, "value does not equal required const", options);
        return;
    }
    if (!schema.enum_values.empty() &&
        !enum_contains(schema.enum_values, value)) {
        add_issue(result, path, "value is not in the allowed enum", options);
        return;
    }

    if (value.is_number()) {
        const double n = value.as_number();
        if (schema.has_minimum) {
            const bool bad = schema.exclusive_minimum ? !(n > schema.minimum)
                                                       : !(n >= schema.minimum);
            if (bad) {
                add_issue(result, path,
                          std::string(schema.exclusive_minimum
                                          ? "value must be > "
                                          : "value must be >= ") +
                              Json::number(schema.minimum).dump(),
                          options);
            }
        }
        if (schema.has_maximum) {
            const bool bad = schema.exclusive_maximum ? !(n < schema.maximum)
                                                       : !(n <= schema.maximum);
            if (bad) {
                add_issue(result, path,
                          std::string(schema.exclusive_maximum
                                          ? "value must be < "
                                          : "value must be <= ") +
                              Json::number(schema.maximum).dump(),
                          options);
            }
        }
        if (schema.has_multiple_of && schema.multiple_of > 0.0) {
            const double q = n / schema.multiple_of;
            if (!std::isfinite(q) || std::fabs(q - std::round(q)) > 1e-9) {
                add_issue(result, path,
                          "value must be a multiple of " +
                              Json::number(schema.multiple_of).dump(),
                          options);
            }
        }
    }

    if (value.is_string()) {
        const std::string& s = value.as_string();
        const std::size_t length = utf8_length(s);
        if (schema.has_min_length && length < schema.min_length) {
            add_issue(result, path,
                      "string shorter than minLength " +
                          std::to_string(schema.min_length),
                      options);
        }
        if (schema.has_max_length && length > schema.max_length) {
            add_issue(result, path,
                      "string longer than maxLength " +
                          std::to_string(schema.max_length),
                      options);
        }
        if (schema.has_pattern) {
            try {
                const std::regex re(schema.pattern,
                                    std::regex::ECMAScript);
                if (!std::regex_search(s, re)) {
                    add_issue(result, path,
                              "string does not match pattern " +
                                  schema.pattern,
                              options);
                }
            } catch (const std::regex_error&) {
                // Invalid patterns are rejected at schema parse time; if one
                // slips through treat it as a schema configuration error.
                add_issue(result, path, "invalid schema pattern", options);
            }
        }
    }

    if (value.is_array()) {
        auto& arr = value.as_array();
        if (schema.has_min_items && arr.size() < schema.min_items) {
            add_issue(result, path,
                      "array has fewer than minItems " +
                          std::to_string(schema.min_items),
                      options);
        }
        if (schema.has_max_items && arr.size() > schema.max_items) {
            add_issue(result, path,
                      "array has more than maxItems " +
                          std::to_string(schema.max_items),
                      options);
        }
        if (schema.unique_items) {
            bool duplicate = false;
            for (std::size_t i = 0; i < arr.size() && !duplicate; ++i) {
                for (std::size_t j = i + 1; j < arr.size(); ++j) {
                    if (arr[i] == arr[j]) {
                        duplicate = true;
                        break;
                    }
                }
            }
            if (duplicate) {
                add_issue(result, path, "array items must be unique", options);
            }
        }
        if (schema.has_items) {
            for (std::size_t i = 0; i < arr.size(); ++i) {
                if (should_stop(result, options)) break;
                validate_impl(arr[i], schema.items, join_index(path, i),
                              options, result);
            }
        }
    }

    if (value.is_object()) {
        auto& obj = value.as_object();
        // Apply defaults before required/property checks.
        if (options.apply_defaults) {
            for (const auto& prop : schema.properties) {
                if (prop.second.has_default &&
                    value.find(prop.first) == nullptr) {
                    value.set(prop.first, prop.second.default_value);
                }
            }
        }
        for (const auto& req : schema.required) {
            if (value.find(req) == nullptr) {
                add_issue(result, join_path(path, req),
                          "missing required property", options);
                if (should_stop(result, options)) return;
            }
        }
        if (schema.has_min_properties &&
            obj.size() < schema.min_properties) {
            add_issue(result, path,
                      "object has fewer than minProperties " +
                          std::to_string(schema.min_properties),
                      options);
        }
        if (schema.has_max_properties &&
            obj.size() > schema.max_properties) {
            add_issue(result, path,
                      "object has more than maxProperties " +
                          std::to_string(schema.max_properties),
                      options);
        }
        // Unknown properties.
        if (!schema.additional_properties) {
            for (std::size_t i = 0; i < obj.size();) {
                if (should_stop(result, options)) return;
                const std::string key = obj[i].first;
                if (schema.find_property(key) == nullptr) {
                    if (options.drop_unknown_properties) {
                        obj.erase(obj.begin() +
                                  static_cast<std::ptrdiff_t>(i));
                        continue;
                    }
                    add_issue(result, join_path(path, key),
                              "unknown property not allowed", options);
                }
                ++i;
            }
        }
        // Validate declared properties present in the object.
        for (const auto& prop : schema.properties) {
            if (should_stop(result, options)) return;
            Json* member = value.find(prop.first);
            if (member == nullptr) continue;
            validate_impl(*member, prop.second, join_path(path, prop.first),
                          options, result);
        }
    }
}

Json skeleton_for(const Schema& schema) {
    if (schema.has_default) return schema.default_value;
    if (schema.has_const) return schema.const_value;
    if (!schema.enum_values.empty()) return schema.enum_values.front();
    switch (schema.type) {
        case SchemaType::Any:
        case SchemaType::Null:
            return Json::null();
        case SchemaType::Boolean:
            return Json::boolean(false);
        case SchemaType::Number:
            return Json::number(0.0);
        case SchemaType::Integer:
            return Json::number(0.0);
        case SchemaType::String:
            if (schema.has_min_length && schema.min_length > 0) {
                const std::size_t length =
                    schema.min_length > 1024 ? 1024 : schema.min_length;
                return Json::string(std::string(length, 'x'));
            }
            return Json::string("");
        case SchemaType::Array: {
            Json arr = Json::array();
            if (schema.has_items && schema.has_min_items &&
                schema.min_items > 0) {
                const std::size_t count =
                    schema.min_items > 64 ? 64 : schema.min_items;
                for (std::size_t i = 0; i < count; ++i) {
                    arr.push_back(skeleton_for(schema.items));
                }
            }
            return arr;
        }
        case SchemaType::Object: {
            Json obj = Json::object();
            for (const auto& prop : schema.properties) {
                if (prop.second.has_default ||
                    schema.is_required(prop.first)) {
                    obj.set(prop.first, skeleton_for(prop.second));
                }
            }
            return obj;
        }
    }
    return Json::null();
}

Json merge_json(const Json& base, const Json& overlay) {
    if (!base.is_object() || !overlay.is_object()) return overlay;
    Json out = base;
    for (const auto& member : overlay.as_object()) {
        const Json* existing = out.find(member.first);
        if (existing != nullptr && existing->is_object() &&
            member.second.is_object()) {
            out.set(member.first, merge_json(*existing, member.second));
        } else {
            out.set(member.first, member.second);
        }
    }
    return out;
}

void describe_schema_impl(const Schema& schema, const std::string& path,
                          int depth, std::ostringstream& out) {
    out << std::string(static_cast<std::size_t>(depth * 2), ' ');
    if (path.empty()) {
        out << "(root)";
    } else {
        out << path;
    }
    out << ": " << schema_type_name(schema.type);
    if (schema.nullable) out << "|null";
    if (schema.has_const) out << " const=" << schema.const_value.dump();
    if (!schema.enum_values.empty()) {
        out << " enum=[";
        for (std::size_t i = 0; i < schema.enum_values.size(); ++i) {
            if (i != 0) out << ", ";
            out << schema.enum_values[i].dump();
        }
        out << "]";
    }
    if (schema.has_minimum) {
        out << (schema.exclusive_minimum ? " >" : " >=") << schema.minimum;
    }
    if (schema.has_maximum) {
        out << (schema.exclusive_maximum ? " <" : " <=") << schema.maximum;
    }
    if (schema.has_multiple_of) out << " multipleOf=" << schema.multiple_of;
    if (schema.has_min_length) out << " minLength=" << schema.min_length;
    if (schema.has_max_length) out << " maxLength=" << schema.max_length;
    if (schema.has_pattern) out << " pattern=" << schema.pattern;
    if (schema.has_min_items) out << " minItems=" << schema.min_items;
    if (schema.has_max_items) out << " maxItems=" << schema.max_items;
    if (schema.unique_items) out << " uniqueItems";
    if (schema.has_default) out << " default=" << schema.default_value.dump();
    if (!schema.description.empty()) out << " — " << schema.description;
    out << "\n";
    if (schema.has_items) {
        describe_schema_impl(schema.items, path.empty() ? "[]" : path + "[]",
                             depth + 1, out);
    }
    for (const auto& prop : schema.properties) {
        std::string child = path.empty() ? prop.first : path + "." + prop.first;
        if (schema.is_required(prop.first)) child += " (required)";
        describe_schema_impl(prop.second, child, depth + 1, out);
    }
}

}  // namespace

const char* schema_type_name(SchemaType type) {
    switch (type) {
        case SchemaType::Any: return "any";
        case SchemaType::Null: return "null";
        case SchemaType::Boolean: return "boolean";
        case SchemaType::Number: return "number";
        case SchemaType::Integer: return "integer";
        case SchemaType::String: return "string";
        case SchemaType::Array: return "array";
        case SchemaType::Object: return "object";
    }
    return "any";
}

bool parse_schema_type(const std::string& name, SchemaType& out) {
    if (name == "any") out = SchemaType::Any;
    else if (name == "null") out = SchemaType::Null;
    else if (name == "boolean" || name == "bool") out = SchemaType::Boolean;
    else if (name == "number") out = SchemaType::Number;
    else if (name == "integer" || name == "int") out = SchemaType::Integer;
    else if (name == "string") out = SchemaType::String;
    else if (name == "array") out = SchemaType::Array;
    else if (name == "object") out = SchemaType::Object;
    else return false;
    return true;
}

const Schema* Schema::find_property(const std::string& name) const noexcept {
    for (const auto& prop : properties) {
        if (prop.first == name) return &prop.second;
    }
    return nullptr;
}

Schema* Schema::find_property(const std::string& name) noexcept {
    for (auto& prop : properties) {
        if (prop.first == name) return &prop.second;
    }
    return nullptr;
}

bool Schema::is_required(const std::string& name) const noexcept {
    for (const auto& req : required) {
        if (req == name) return true;
    }
    return false;
}

void Schema::add_property(const std::string& name, Schema schema) {
    for (auto& prop : properties) {
        if (prop.first == name) {
            prop.second = std::move(schema);
            return;
        }
    }
    properties.emplace_back(name, std::move(schema));
}

bool schema_from_json(const Json& document, Schema& out, std::string* error) {
    out = Schema();
    auto fail = [&](const std::string& message) {
        if (error != nullptr) *error = message;
        return false;
    };
    if (!document.is_object()) return fail("schema must be a JSON object");

    const Json* type = document.find("type");
    if (type != nullptr) {
        if (type->is_string()) {
            if (!parse_schema_type(type->as_string(), out.type)) {
                return fail("unsupported schema type '" + type->as_string() +
                            "'");
            }
        } else if (type->is_array()) {
            bool saw_non_null = false;
            for (const auto& item : type->as_array()) {
                if (!item.is_string()) {
                    return fail("schema type array must contain strings");
                }
                if (item.as_string() == "null") {
                    out.nullable = true;
                    continue;
                }
                SchemaType parsed = SchemaType::Any;
                if (!parse_schema_type(item.as_string(), parsed)) {
                    return fail("unsupported schema type '" + item.as_string() +
                                "'");
                }
                if (saw_non_null) {
                    return fail("schema type array supports only one non-null type");
                }
                out.type = parsed;
                saw_non_null = true;
            }
            if (!saw_non_null) out.type = SchemaType::Null;
        } else {
            return fail("schema type must be a string or array");
        }
    }

    if (const Json* v = document.find("title")) {
        if (v->is_string()) out.title = v->as_string();
    }
    if (const Json* v = document.find("description")) {
        if (v->is_string()) out.description = v->as_string();
    }
    if (const Json* v = document.find("nullable")) {
        if (v->is_bool()) out.nullable = v->as_bool();
    }
    if (const Json* v = document.find("properties")) {
        if (!v->is_object()) return fail("properties must be an object");
        for (const auto& member : v->as_object()) {
            Schema child;
            std::string child_error;
            if (!schema_from_json(member.second, child, &child_error)) {
                return fail("properties." + member.first + ": " + child_error);
            }
            out.add_property(member.first, std::move(child));
        }
    }
    if (const Json* v = document.find("required")) {
        if (!v->is_array()) return fail("required must be an array");
        for (const auto& item : v->as_array()) {
            if (!item.is_string()) {
                return fail("required entries must be strings");
            }
            out.required.push_back(item.as_string());
        }
    }
    if (const Json* v = document.find("additionalProperties")) {
        if (!v->is_bool()) {
            return fail("additionalProperties must be boolean");
        }
        out.additional_properties = v->as_bool();
    }
    if (const Json* v = document.find("minProperties")) {
        if (!read_nonnegative_size(*v, out.min_properties)) {
            return fail("minProperties must be a non-negative integer");
        }
        out.has_min_properties = true;
    }
    if (const Json* v = document.find("maxProperties")) {
        if (!read_nonnegative_size(*v, out.max_properties)) {
            return fail("maxProperties must be a non-negative integer");
        }
        out.has_max_properties = true;
    }
    if (const Json* v = document.find("items")) {
        if (!v->is_object()) {
            return fail("items must be a schema object");
        }
        if (!schema_from_json(*v, out.items, error)) return false;
        out.has_items = true;
    }
    if (const Json* v = document.find("minItems")) {
        if (!read_nonnegative_size(*v, out.min_items)) {
            return fail("minItems must be a non-negative integer");
        }
        out.has_min_items = true;
    }
    if (const Json* v = document.find("maxItems")) {
        if (!read_nonnegative_size(*v, out.max_items)) {
            return fail("maxItems must be a non-negative integer");
        }
        out.has_max_items = true;
    }
    if (const Json* v = document.find("uniqueItems")) {
        if (!v->is_bool()) return fail("uniqueItems must be boolean");
        out.unique_items = v->as_bool();
    }
    if (const Json* v = document.find("enum")) {
        if (!v->is_array()) return fail("enum must be an array");
        if (v->as_array().empty()) return fail("enum must not be empty");
        out.enum_values = v->as_array();
    }
    if (const Json* v = document.find("const")) {
        out.has_const = true;
        out.const_value = *v;
    }
    if (const Json* v = document.find("default")) {
        out.has_default = true;
        out.default_value = *v;
    }
    if (const Json* v = document.find("minimum")) {
        if (!v->is_number()) return fail("minimum must be a number");
        out.minimum = v->as_number();
        out.has_minimum = true;
    }
    if (const Json* v = document.find("maximum")) {
        if (!v->is_number()) return fail("maximum must be a number");
        out.maximum = v->as_number();
        out.has_maximum = true;
    }
    if (const Json* v = document.find("exclusiveMinimum")) {
        if (v->is_bool()) {
            out.exclusive_minimum = v->as_bool();
        } else if (v->is_number()) {
            out.minimum = v->as_number();
            out.has_minimum = true;
            out.exclusive_minimum = true;
        } else {
            return fail("exclusiveMinimum must be boolean or number");
        }
    }
    if (const Json* v = document.find("exclusiveMaximum")) {
        if (v->is_bool()) {
            out.exclusive_maximum = v->as_bool();
        } else if (v->is_number()) {
            out.maximum = v->as_number();
            out.has_maximum = true;
            out.exclusive_maximum = true;
        } else {
            return fail("exclusiveMaximum must be boolean or number");
        }
    }
    if (const Json* v = document.find("multipleOf")) {
        if (!v->is_number() || !(v->as_number() > 0.0)) {
            return fail("multipleOf must be a positive number");
        }
        out.multiple_of = v->as_number();
        out.has_multiple_of = true;
    }
    if (const Json* v = document.find("minLength")) {
        if (!read_nonnegative_size(*v, out.min_length)) {
            return fail("minLength must be a non-negative integer");
        }
        out.has_min_length = true;
    }
    if (const Json* v = document.find("maxLength")) {
        if (!read_nonnegative_size(*v, out.max_length)) {
            return fail("maxLength must be a non-negative integer");
        }
        out.has_max_length = true;
    }
    if (const Json* v = document.find("pattern")) {
        if (!v->is_string()) return fail("pattern must be a string");
        try {
            std::regex re(v->as_string(), std::regex::ECMAScript);
            (void)re;
        } catch (const std::regex_error&) {
            return fail("pattern is not a valid ECMAScript regular expression");
        }
        out.pattern = v->as_string();
        out.has_pattern = true;
    }
    if (out.has_minimum && out.has_maximum &&
        out.minimum > out.maximum) {
        return fail("minimum is greater than maximum");
    }
    if (out.has_min_length && out.has_max_length &&
        out.min_length > out.max_length) {
        return fail("minLength is greater than maxLength");
    }
    if (out.has_min_items && out.has_max_items &&
        out.min_items > out.max_items) {
        return fail("minItems is greater than maxItems");
    }
    return true;
}

Json schema_to_json(const Schema& schema) {
    Json obj = Json::object();
    if (schema.type != SchemaType::Any || schema.nullable) {
        if (schema.nullable && schema.type != SchemaType::Null) {
            Json types = Json::array();
            types.push_back(Json::string(schema_type_name(schema.type)));
            types.push_back(Json::string("null"));
            obj.set("type", std::move(types));
        } else {
            obj.set("type",
                    Json::string(schema_type_name(schema.type)));
        }
    }
    if (!schema.title.empty()) obj.set("title", Json::string(schema.title));
    if (!schema.description.empty()) {
        obj.set("description", Json::string(schema.description));
    }
    if (!schema.properties.empty()) {
        Json props = Json::object();
        for (const auto& prop : schema.properties) {
            props.set(prop.first, schema_to_json(prop.second));
        }
        obj.set("properties", std::move(props));
    }
    if (!schema.required.empty()) {
        Json req = Json::array();
        for (const auto& name : schema.required) {
            req.push_back(Json::string(name));
        }
        obj.set("required", std::move(req));
    }
    if (!schema.additional_properties) {
        obj.set("additionalProperties", Json::boolean(false));
    }
    if (schema.has_min_properties) {
        obj.set("minProperties",
                Json::number(static_cast<double>(schema.min_properties)));
    }
    if (schema.has_max_properties) {
        obj.set("maxProperties",
                Json::number(static_cast<double>(schema.max_properties)));
    }
    if (schema.has_items) {
        obj.set("items", schema_to_json(schema.items));
    }
    if (schema.has_min_items) {
        obj.set("minItems",
                Json::number(static_cast<double>(schema.min_items)));
    }
    if (schema.has_max_items) {
        obj.set("maxItems",
                Json::number(static_cast<double>(schema.max_items)));
    }
    if (schema.unique_items) obj.set("uniqueItems", Json::boolean(true));
    if (!schema.enum_values.empty()) {
        Json values = Json::array();
        for (const auto& value : schema.enum_values) values.push_back(value);
        obj.set("enum", std::move(values));
    }
    if (schema.has_const) obj.set("const", schema.const_value);
    if (schema.has_default) obj.set("default", schema.default_value);
    if (schema.has_minimum) obj.set("minimum", Json::number(schema.minimum));
    if (schema.has_maximum) obj.set("maximum", Json::number(schema.maximum));
    if (schema.exclusive_minimum) {
        obj.set("exclusiveMinimum", Json::boolean(true));
    }
    if (schema.exclusive_maximum) {
        obj.set("exclusiveMaximum", Json::boolean(true));
    }
    if (schema.has_multiple_of) {
        obj.set("multipleOf", Json::number(schema.multiple_of));
    }
    if (schema.has_min_length) {
        obj.set("minLength",
                Json::number(static_cast<double>(schema.min_length)));
    }
    if (schema.has_max_length) {
        obj.set("maxLength",
                Json::number(static_cast<double>(schema.max_length)));
    }
    if (schema.has_pattern) obj.set("pattern", Json::string(schema.pattern));
    return obj;
}

std::string ValidationResult::summary() const {
    if (issues.empty()) return "ok";
    std::ostringstream out;
    for (std::size_t i = 0; i < issues.size(); ++i) {
        if (i != 0) out << "; ";
        out << issues[i].path << ": " << issues[i].message;
    }
    if (issues.size() > 8) out << " ...";
    return out.str();
}

ValidationResult validate_json(const Json& value, const Schema& schema,
                               const std::string& path,
                               const ValidationOptions& options) {
    Json copy = value;
    ValidationOptions local = options;
    // validate_json must not apply transformations externally; it still
    // evaluates apply_defaults/coerce on the local copy so the result matches
    // what validate_and_coerce would report.
    ValidationResult result;
    validate_impl(copy, schema, path, local, result);
    return result;
}

ValidationResult validate_and_coerce(Json& value, const Schema& schema,
                                     const ValidationOptions& options) {
    ValidationResult result;
    validate_impl(value, schema, "$", options, result);
    return result;
}

Json schema_skeleton(const Schema& schema) { return skeleton_for(schema); }

ValidationResult repair_arguments(const Schema& schema, const Json& partial,
                                  Json& out) {
    Json parsed = partial;
    if (partial.is_string()) {
        Json candidate;
        if (parse_json(partial.as_string(), candidate, nullptr,
                       lenient_json_options())) {
            parsed = candidate;
        } else {
            out = parsed;
            return validate_and_coerce(out, schema,
                                       ValidationOptions());
        }
    }
    const Json base = schema_skeleton(schema);
    if (parsed.is_null()) {
        out = base;
    } else {
        out = merge_json(base, parsed);
    }
    ValidationOptions options;
    options.coerce = true;
    options.apply_defaults = true;
    options.drop_unknown_properties = true;
    return validate_and_coerce(out, schema, options);
}

std::string describe_schema(const Schema& schema) {
    std::ostringstream out;
    describe_schema_impl(schema, "", 0, out);
    return out.str();
}

}  // namespace tools
}  // namespace reasoning
}  // namespace qwan
