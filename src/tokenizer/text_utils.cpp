#include "text_utils.hpp"
#include "unicode.hpp"

#include <utility>

namespace qwan::tokenizer::text {

namespace {

int classify_rune(const unicode::Rune& r) {
    if (!r.valid) return 2;
    if (unicode::is_whitespace(r.cp)) return 0;
    if (unicode::is_punctuation(r.cp)) return 1;
    return 2;
}

}  // namespace

std::vector<Chunk> pretokenize(const std::string& segment, bool lowercase) {
    std::vector<Chunk> chunks;
    const uint8_t* data = reinterpret_cast<const uint8_t*>(segment.data());
    size_t i = 0;
    while (i < segment.size()) {
        unicode::Rune first = unicode::decode_rune(data + i, segment.size() - i);
        int cls = classify_rune(first);
        size_t start = i;
        std::string txt;
        while (i < segment.size()) {
            unicode::Rune r = unicode::decode_rune(data + i, segment.size() - i);
            if (classify_rune(r) != cls) break;
            size_t step = r.bytes == 0 ? 1 : static_cast<size_t>(r.bytes);
            if (i + step > segment.size()) step = segment.size() - i;
            if (lowercase) {
                for (size_t k = 0; k < step; ++k) {
                    unsigned char ch = static_cast<unsigned char>(segment[i + k]);
                    if (ch >= 'A' && ch <= 'Z') ch = static_cast<unsigned char>(ch - 'A' + 'a');
                    txt.push_back(static_cast<char>(ch));
                }
            } else {
                txt.append(segment.data() + i, step);
            }
            i += step;
        }
        Chunk c;
        c.text = std::move(txt);
        c.offset = start;
        chunks.push_back(std::move(c));
    }
    return chunks;
}

bool match_special_at(const std::string& text,
                      size_t pos,
                      const SpecialTokens& special,
                      const VocabTable& vocab,
                      int32_t& id,
                      size_t& len) {
    if (pos > text.size()) return false;
    const std::string* names[5] = {
        &special.unk, &special.bos, &special.eos, &special.pad, &special.mask};
    const int32_t ids[5] = {
        special.unk_id, special.bos_id, special.eos_id, special.pad_id, special.mask_id};
    bool found = false;
    size_t remaining = text.size() - pos;
    size_t best_len = 0;
    int32_t best_id = -1;
    for (size_t i = 0; i < 5; ++i) {
        const std::string& name = *names[i];
        int32_t sid = ids[i];
        if (sid < 0 || name.empty()) continue;
        if (name.size() > remaining) continue;
        if (vocab.entry(sid) == nullptr) continue;
        if (text.compare(pos, name.size(), name) != 0) continue;
        if (!found || name.size() > best_len ||
            (name.size() == best_len && sid < best_id)) {
            found = true;
            best_len = name.size();
            best_id = sid;
        }
    }
    if (!found) return false;
    id = best_id;
    len = best_len;
    return true;
}

std::vector<SpecialMatch> scan_specials(const std::string& text,
                                        const SpecialTokens& special,
                                        const VocabTable& vocab,
                                        bool enabled) {
    std::vector<SpecialMatch> out;
    if (!enabled) return out;
    size_t pos = 0;
    while (pos < text.size()) {
        int32_t id = -1;
        size_t len = 0;
        if (match_special_at(text, pos, special, vocab, id, len) && len > 0) {
            SpecialMatch m;
            m.pos = pos;
            m.len = len;
            m.id = id;
            out.push_back(m);
            pos += len;
        } else {
            ++pos;
        }
    }
    return out;
}

std::vector<std::string> split_non_special(const std::string& text,
                                           const SpecialTokens& special,
                                           const VocabTable& vocab,
                                           bool enabled) {
    std::vector<std::string> out;
    std::vector<SpecialMatch> matches = scan_specials(text, special, vocab, enabled);
    size_t cursor = 0;
    for (const SpecialMatch& m : matches) {
        if (m.pos > cursor) {
            out.push_back(text.substr(cursor, m.pos - cursor));
        }
        cursor = m.pos + m.len;
    }
    if (cursor < text.size()) {
        out.push_back(text.substr(cursor));
    }
    return out;
}

}  // namespace qwan::tokenizer::text
