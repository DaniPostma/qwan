#include "hash.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>

#include "common.hpp"

namespace qwan {
namespace reasoning {
namespace cache {

namespace {

inline std::uint32_t rotr(std::uint32_t x, std::uint32_t n) noexcept {
    return (x >> n) | (x << (32U - n));
}

const std::uint32_t kSha256K[64] = {
    0x428a2f98U, 0x71374491U, 0xb5c0fbcfU, 0xe9b5dba5U, 0x3956c25bU, 0x59f111f1U,
    0x923f82a4U, 0xab1c5ed5U, 0xd807aa98U, 0x12835b01U, 0x243185beU, 0x550c7dc3U,
    0x72be5d74U, 0x80deb1feU, 0x9bdc06a7U, 0xc19bf174U, 0xe49b69c1U, 0xefbe4786U,
    0x0fc19dc6U, 0x240ca1ccU, 0x2de92c6fU, 0x4a7484aaU, 0x5cb0a9dcU, 0x76f988daU,
    0x983e5152U, 0xa831c66dU, 0xb00327c8U, 0xbf597fc7U, 0xc6e00bf3U, 0xd5a79147U,
    0x06ca6351U, 0x14292967U, 0x27b70a85U, 0x2e1b2138U, 0x4d2c6dfcU, 0x53380d13U,
    0x650a7354U, 0x766a0abbU, 0x81c2c92eU, 0x92722c85U, 0xa2bfe8a1U, 0xa81a664bU,
    0xc24b8b70U, 0xc76c51a3U, 0xd192e819U, 0xd6990624U, 0xf40e3585U, 0x106aa070U,
    0x19a4c116U, 0x1e376c08U, 0x2748774cU, 0x34b0bcb5U, 0x391c0cb3U, 0x4ed8aa4aU,
    0x5b9cca4fU, 0x682e6ff3U, 0x748f82eeU, 0x78a5636fU, 0x84c87814U, 0x8cc70208U,
    0x90befffaU, 0xa4506cebU, 0xbef9a3f7U, 0xc67178f2U
};

void sha256_transform(std::uint32_t state[8], const std::uint8_t block[64]) noexcept {
    std::uint32_t w[64];
    for (int i = 0; i < 16; ++i) {
        w[i] = (static_cast<std::uint32_t>(block[i * 4]) << 24) |
               (static_cast<std::uint32_t>(block[i * 4 + 1]) << 16) |
               (static_cast<std::uint32_t>(block[i * 4 + 2]) << 8) |
               static_cast<std::uint32_t>(block[i * 4 + 3]);
    }
    for (int i = 16; i < 64; ++i) {
        const std::uint32_t s0 = rotr(w[i - 15], 7) ^ rotr(w[i - 15], 18) ^ (w[i - 15] >> 3);
        const std::uint32_t s1 = rotr(w[i - 2], 17) ^ rotr(w[i - 2], 19) ^ (w[i - 2] >> 10);
        w[i] = w[i - 16] + s0 + w[i - 7] + s1;
    }
    std::uint32_t a = state[0];
    std::uint32_t b = state[1];
    std::uint32_t c = state[2];
    std::uint32_t d = state[3];
    std::uint32_t e = state[4];
    std::uint32_t f = state[5];
    std::uint32_t g = state[6];
    std::uint32_t h = state[7];
    for (int i = 0; i < 64; ++i) {
        const std::uint32_t s1 = rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25);
        const std::uint32_t ch = (e & f) ^ ((~e) & g);
        const std::uint32_t temp1 = h + s1 + ch + kSha256K[i] + w[i];
        const std::uint32_t s0 = rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22);
        const std::uint32_t maj = (a & b) ^ (a & c) ^ (b & c);
        const std::uint32_t temp2 = s0 + maj;
        h = g;
        g = f;
        f = e;
        e = d + temp1;
        d = c;
        c = b;
        b = a;
        a = temp1 + temp2;
    }
    state[0] += a;
    state[1] += b;
    state[2] += c;
    state[3] += d;
    state[4] += e;
    state[5] += f;
    state[6] += g;
    state[7] += h;
}

const std::uint32_t* crc32c_table() {
    static std::uint32_t table[256];
    static bool initialized = false;
    if (!initialized) {
        for (std::uint32_t i = 0; i < 256; ++i) {
            std::uint32_t c = i;
            for (int k = 0; k < 8; ++k) {
                c = (c & 1U) ? (0x82F63B78U ^ (c >> 1)) : (c >> 1);
            }
            table[i] = c;
        }
        initialized = true;
    }
    return table;
}

const std::uint32_t* crc32_table() {
    static std::uint32_t table[256];
    static bool initialized = false;
    if (!initialized) {
        for (std::uint32_t i = 0; i < 256; ++i) {
            std::uint32_t c = i;
            for (int k = 0; k < 8; ++k) {
                c = (c & 1U) ? (0xEDB88320U ^ (c >> 1)) : (c >> 1);
            }
            table[i] = c;
        }
        initialized = true;
    }
    return table;
}

}  // namespace

Sha256Digest sha256_raw(std::string_view data) {
    std::uint32_t state[8] = {
        0x6a09e667U, 0xbb67ae85U, 0x3c6ef372U, 0xa54ff53aU,
        0x510e527fU, 0x9b05688cU, 0x1f83d9abU, 0x5be0cd19U
    };
    std::size_t offset = 0;
    while (data.size() - offset >= 64) {
        const std::uint8_t* block =
            reinterpret_cast<const std::uint8_t*>(data.data() + offset);
        sha256_transform(state, block);
        offset += 64;
    }
    std::uint8_t tail[128];
    std::memset(tail, 0, sizeof(tail));
    const std::size_t remaining = data.size() - offset;
    if (remaining > 0) {
        std::memcpy(tail, data.data() + offset, remaining);
    }
    tail[remaining] = 0x80;
    std::size_t padded_len = (remaining < 56) ? 64 : 128;
    const std::uint64_t bit_len = static_cast<std::uint64_t>(data.size()) * 8ULL;
    for (int i = 0; i < 8; ++i) {
        tail[padded_len - 1 - static_cast<std::size_t>(i)] =
            static_cast<std::uint8_t>((bit_len >> (8 * i)) & 0xFFU);
    }
    sha256_transform(state, tail);
    if (padded_len == 128) sha256_transform(state, tail + 64);
    Sha256Digest digest;
    for (int i = 0; i < 8; ++i) {
        digest[static_cast<std::size_t>(i) * 4] =
            static_cast<std::uint8_t>((state[i] >> 24) & 0xFFU);
        digest[static_cast<std::size_t>(i) * 4 + 1] =
            static_cast<std::uint8_t>((state[i] >> 16) & 0xFFU);
        digest[static_cast<std::size_t>(i) * 4 + 2] =
            static_cast<std::uint8_t>((state[i] >> 8) & 0xFFU);
        digest[static_cast<std::size_t>(i) * 4 + 3] =
            static_cast<std::uint8_t>(state[i] & 0xFFU);
    }
    return digest;
}

std::string sha256_hex_bytes(const std::string& raw_bytes) {
    const Sha256Digest digest = sha256_raw(raw_bytes);
    return hex_encode(std::string_view(reinterpret_cast<const char*>(digest.data()),
                                       digest.size()));
}

std::string sha256_hex(std::string_view data) {
    const Sha256Digest digest = sha256_raw(data);
    return hex_encode(std::string_view(reinterpret_cast<const char*>(digest.data()),
                                       digest.size()));
}

std::uint32_t crc32c_update(std::uint32_t crc, std::string_view data) noexcept {
    const std::uint32_t* table = crc32c_table();
    for (unsigned char c : data) {
        crc = table[(crc ^ c) & 0xFFU] ^ (crc >> 8);
    }
    return crc;
}

std::uint32_t crc32c(std::string_view data) noexcept {
    return crc32c_update(0xFFFFFFFFU, data) ^ 0xFFFFFFFFU;
}

std::uint32_t crc32_update(std::uint32_t crc, std::string_view data) noexcept {
    const std::uint32_t* table = crc32_table();
    for (unsigned char c : data) {
        crc = table[(crc ^ c) & 0xFFU] ^ (crc >> 8);
    }
    return crc;
}

std::uint32_t crc32(std::string_view data) noexcept {
    return crc32_update(0xFFFFFFFFU, data) ^ 0xFFFFFFFFU;
}

std::uint64_t fnv1a64(std::string_view data) noexcept {
    std::uint64_t hash = 14695981039346656037ULL;
    for (unsigned char c : data) {
        hash ^= static_cast<std::uint64_t>(c);
        hash *= 1099511628211ULL;
    }
    return hash;
}

std::uint64_t splitmix64(std::uint64_t value) noexcept {
    value += 0x9E3779B97F4A7C15ULL;
    value = (value ^ (value >> 30)) * 0xBF58476D1CE4E5B9ULL;
    value = (value ^ (value >> 27)) * 0x94D049BB133111EBULL;
    return value ^ (value >> 31);
}

std::vector<std::string> tokenize(std::string_view text) {
    std::vector<std::string> tokens;
    std::string current;
    current.reserve(32);
    auto flush = [&]() {
        if (!current.empty()) {
            if (current.size() > 64) current.resize(64);
            tokens.push_back(current);
            current.clear();
        }
    };
    for (std::size_t i = 0; i < text.size(); ++i) {
        const unsigned char c = static_cast<unsigned char>(text[i]);
        if ((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
            (c >= '0' && c <= '9') || c >= 0x80) {
            if (c >= 'A' && c <= 'Z') {
                current.push_back(static_cast<char>(c - 'A' + 'a'));
            } else {
                current.push_back(static_cast<char>(c));
            }
        } else {
            flush();
        }
    }
    flush();
    return tokens;
}

std::vector<std::uint64_t> shingle_hashes(std::string_view text,
                                          std::size_t shingle_size) {
    const std::vector<std::string> tokens = tokenize(text);
    std::vector<std::uint64_t> hashes;
    if (tokens.empty()) {
        // Character 5-gram fallback so arbitrary binary-ish payloads still get
        // a stable signature.
        if (text.empty()) {
            hashes.push_back(fnv1a64(""));
            return hashes;
        }
        const std::size_t w = 5;
        if (text.size() < w) {
            hashes.push_back(fnv1a64(text));
            return hashes;
        }
        for (std::size_t i = 0; i + w <= text.size(); ++i) {
            hashes.push_back(fnv1a64(text.substr(i, w)));
        }
        return hashes;
    }
    if (shingle_size <= 1 || tokens.size() < shingle_size) {
        for (const auto& token : tokens) hashes.push_back(fnv1a64(token));
        return hashes;
    }
    std::string joined;
    for (std::size_t i = 0; i + shingle_size <= tokens.size(); ++i) {
        joined.clear();
        for (std::size_t j = 0; j < shingle_size; ++j) {
            if (j != 0) joined.push_back(' ');
            joined.append(tokens[i + j]);
        }
        hashes.push_back(fnv1a64(joined));
    }
    return hashes;
}

std::vector<std::uint64_t> minhash_signature(std::string_view text,
                                             std::size_t k,
                                             std::size_t shingle_size) {
    if (k == 0) k = 1;
    if (k > 512) k = 512;
    std::vector<std::uint64_t> signature(k, std::numeric_limits<std::uint64_t>::max());
    const std::vector<std::uint64_t> shingles = shingle_hashes(text, shingle_size);
    for (std::uint64_t h : shingles) {
        const std::uint64_t basis = splitmix64(h);
        for (std::size_t i = 0; i < k; ++i) {
            const std::uint64_t v =
                splitmix64(basis + 0x9E3779B97F4A7C15ULL * static_cast<std::uint64_t>(i + 1));
            if (v < signature[i]) signature[i] = v;
        }
    }
    return signature;
}

double minhash_jaccard(const std::vector<std::uint64_t>& a,
                       const std::vector<std::uint64_t>& b) noexcept {
    if (a.empty() || b.empty() || a.size() != b.size()) return 0.0;
    std::size_t equal = 0;
    for (std::size_t i = 0; i < a.size(); ++i) {
        if (a[i] == b[i]) ++equal;
    }
    return static_cast<double>(equal) / static_cast<double>(a.size());
}

std::uint64_t simhash64(std::string_view text) {
    const std::vector<std::string> tokens = tokenize(text);
    if (tokens.empty()) return 0;
    std::map<std::string, int> frequencies;
    for (const auto& token : tokens) ++frequencies[token];
    double vector[64] = {0.0};
    for (const auto& entry : frequencies) {
        const std::uint64_t h = fnv1a64(entry.first);
        const double weight = static_cast<double>(entry.second);
        for (int bit = 0; bit < 64; ++bit) {
            if ((h >> static_cast<unsigned>(bit)) & 1ULL) vector[bit] += weight;
            else vector[bit] -= weight;
        }
    }
    std::uint64_t result = 0;
    for (int bit = 0; bit < 64; ++bit) {
        if (vector[bit] > 0.0) result |= (1ULL << static_cast<unsigned>(bit));
    }
    return result;
}

double simhash_similarity(std::uint64_t a, std::uint64_t b) noexcept {
    std::uint64_t x = a ^ b;
    unsigned count = 0;
    while (x != 0) {
        x &= (x - 1);
        ++count;
    }
    return 1.0 - static_cast<double>(count) / 64.0;
}

TermVector term_vector(std::string_view text) {
    TermVector vector;
    const std::vector<std::string> tokens = tokenize(text);
    if (tokens.empty()) return vector;
    for (const auto& token : tokens) ++vector[token];
    double norm = 0.0;
    for (const auto& entry : vector) norm += entry.second * entry.second;
    norm = std::sqrt(norm);
    if (norm <= 0.0) return TermVector();
    for (auto& entry : vector) entry.second /= norm;
    return vector;
}

double cosine_similarity(const TermVector& a, const TermVector& b) noexcept {
    if (a.empty() || b.empty()) return 0.0;
    const TermVector* small = &a;
    const TermVector* large = &b;
    if (small->size() > large->size()) std::swap(small, large);
    double dot = 0.0;
    for (const auto& entry : *small) {
        auto it = large->find(entry.first);
        if (it != large->end()) dot += entry.second * it->second;
    }
    if (dot < 0.0) dot = 0.0;
    if (dot > 1.0) dot = 1.0;
    return dot;
}

}  // namespace cache
}  // namespace reasoning
}  // namespace qwan
