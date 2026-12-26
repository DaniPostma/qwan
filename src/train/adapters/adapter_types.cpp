#include "adapter_types.hpp"

#include <limits>

namespace qwan {
namespace train {
namespace adapters {

namespace {
bool set_err(std::string* error, const char* msg) {
    if (error) *error = msg;
    return false;
}
}  // namespace

std::string join_tags(const std::vector<std::string>& tags) {
    std::string out;
    for (std::size_t i = 0; i < tags.size(); ++i) {
        if (i != 0) out.push_back('\n');
        out += tags[i];
    }
    return out;
}

bool split_tags(const std::string& joined, std::vector<std::string>& out,
                std::string* error) {
    out.clear();
    if (joined.empty()) return true;
    std::size_t start = 0;
    for (;;) {
        std::size_t pos = joined.find('\n', start);
        std::string tag = (pos == std::string::npos)
                              ? joined.substr(start)
                              : joined.substr(start, pos - start);
        if (tag.empty()) {
            return set_err(error, "adapter: empty tag in tag list");
        }
        out.push_back(std::move(tag));
        if (pos == std::string::npos) break;
        start = pos + 1;
    }
    return true;
}

bool validate_metadata(const AdapterMetadata& meta, std::string* error) {
    if (meta.name.empty()) {
        return set_err(error, "adapter: metadata name must be non-empty");
    }
    if (meta.name.size() > std::numeric_limits<uint32_t>::max() ||
        meta.description.size() > std::numeric_limits<uint32_t>::max() ||
        meta.base_model.size() > std::numeric_limits<uint32_t>::max() ||
        meta.dataset.size() > std::numeric_limits<uint32_t>::max()) {
        return set_err(error, "adapter: metadata string exceeds u32 length");
    }
    for (const std::string& t : meta.tags) {
        if (t.empty()) {
            return set_err(error, "adapter: metadata tag must be non-empty");
        }
        if (t.find('\n') != std::string::npos) {
            return set_err(error, "adapter: metadata tag must not contain newline");
        }
    }
    if (error) error->clear();
    return true;
}

}  // namespace adapters
}  // namespace train
}  // namespace qwan
