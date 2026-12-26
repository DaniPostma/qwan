#include "qbin_v3_validate.hpp"

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <cstring>
#include <map>
#include <set>
#include <string>
#include <vector>

#include "checksum.hpp"
#include "qbin_v3_types.hpp"

namespace qwan {
namespace compiler {
namespace backend {

namespace {

std::uint16_t r16(const std::uint8_t* p, std::size_t off) {
    return static_cast<std::uint16_t>(p[off] | (p[off + 1] << 8));
}
std::uint32_t r32(const std::uint8_t* p, std::size_t off) {
    return static_cast<std::uint32_t>(p[off]) |
           (static_cast<std::uint32_t>(p[off + 1]) << 8) |
           (static_cast<std::uint32_t>(p[off + 2]) << 16) |
           (static_cast<std::uint32_t>(p[off + 3]) << 24);
}
std::uint64_t r64(const std::uint8_t* p, std::size_t off) {
    std::uint64_t v = 0;
    for (int i = 0; i < 8; ++i)
        v |= static_cast<std::uint64_t>(p[off + i]) << (8 * i);
    return v;
}
bool pow2(std::uint64_t v) { return v != 0 && (v & (v - 1)) == 0; }
bool allZero(const std::uint8_t* p, std::size_t n) {
    for (std::size_t i = 0; i < n; ++i) if (p[i] != 0) return false;
    return true;
}
double f32At(const std::uint8_t* p, std::size_t off) {
    const std::uint32_t b = r32(p, off);
    float f = 0.0f;
    std::memcpy(&f, &b, sizeof(f));
    return static_cast<double>(f);
}
bool finitePositiveF32(const std::uint8_t* p, std::size_t off) {
    const double v = f32At(p, off);
    return std::isfinite(v) && v > 0.0;
}
bool validUtf8(const std::string& s) {
    std::size_t i = 0;
    while (i < s.size()) {
        const unsigned char c = static_cast<unsigned char>(s[i]);
        if (c < 0x80) { ++i; continue; }
        int n = 0;
        if ((c & 0xE0) == 0xC0) n = 1;
        else if ((c & 0xF0) == 0xE0) n = 2;
        else if ((c & 0xF8) == 0xF0) n = 3;
        else return false;
        if (i + static_cast<std::size_t>(n) >= s.size()) return false;
        for (int k = 1; k <= n; ++k) {
            if ((static_cast<unsigned char>(s[i + static_cast<std::size_t>(k)]) &
                 0xC0) != 0x80) return false;
        }
        i += static_cast<std::size_t>(n + 1);
    }
    return true;
}

struct Sec {
    std::uint32_t id = 0;
    std::uint16_t kind = 0;
    std::uint16_t flags = 0;
    std::uint64_t offset = 0;
    std::uint64_t size = 0;
    std::uint64_t count = 0;
    std::uint32_t crc32c = 0;
    std::uint32_t crc32 = 0;
    std::uint32_t alignment = 64;
    std::uint32_t pv = 1;
};

struct Ctx {
    const std::vector<std::uint8_t>& b;
    Diagnostics& d;
    std::vector<Sec> secs;
    std::map<std::uint32_t, std::size_t> by_id;
    std::vector<std::string> strings;
    std::uint32_t tensor_count = 0;
    std::uint32_t graph_nodes = 0;
    std::uint32_t adapter_count = 0;
    std::uint16_t moe_top_k = 0;
    bool has_tokenizer = false;
    bool fail(const std::string& code, const std::string& msg,
              std::uint32_t sid = 0) {
        d.error(code, msg, sid);
        return false;
    }
    const Sec* sec(std::uint32_t id) const {
        auto it = by_id.find(id);
        return it == by_id.end() ? nullptr : &secs[it->second];
    }
    const std::uint8_t* p(const Sec& s) const { return b.data() + s.offset; }
    bool strId(std::uint32_t id, bool allow_empty, std::uint32_t sid) const {
        if (id >= strings.size()) {
            return const_cast<Ctx*>(this)->fail("bad_string_id",
                                                "string ID out of range", sid);
        }
        if (!allow_empty && id == 0)
            return const_cast<Ctx*>(this)->fail("bad_string_id",
                                                "non-empty string ID is 0", sid);
        return true;
    }
};

// Minimal SHA-256 for IntegrityManifest validation.
struct Sha256 {
    std::uint32_t h[8] = {0x6a09e667u, 0xbb67ae85u, 0x3c6ef372u, 0xa54ff53au,
                          0x510e527fu, 0x9b05688cu, 0x1f83d9abu, 0x5be0cd19u};
    std::uint8_t buf[64] = {0};
    std::size_t fill = 0;
    std::uint64_t total = 0;
    static std::uint32_t rotr(std::uint32_t x, int n) {
        return (x >> n) | (x << (32 - n));
    }
    void block(const std::uint8_t* p) {
        static const std::uint32_t K[64] = {
            0x428a2f98u,0x71374491u,0xb5c0fbcfu,0xe9b5dba5u,0x3956c25bu,0x59f111f1u,0x923f82a4u,0xab1c5ed5u,
            0xd807aa98u,0x12835b01u,0x243185beu,0x550c7dc3u,0x72be5d74u,0x80deb1feu,0x9bdc06a7u,0xc19bf174u,
            0xe49b69c1u,0xefbe4786u,0x0fc19dc6u,0x240ca1ccu,0x2de92c6fu,0x4a7484aau,0x5cb0a9dcu,0x76f988dau,
            0x983e5152u,0xa831c66du,0xb00327c8u,0xbf597fc7u,0xc6e00bf3u,0xd5a79147u,0x06ca6351u,0x14292967u,
            0x27b70a85u,0x2e1b2138u,0x4d2c6dfcu,0x53380d13u,0x650a7354u,0x766a0abbu,0x81c2c92eu,0x92722c85u,
            0xa2bfe8a1u,0xa81a664bu,0xc24b8b70u,0xc76c51a3u,0xd192e819u,0xd6990624u,0xf40e3585u,0x106aa070u,
            0x19a4c116u,0x1e376c08u,0x2748774cu,0x34b0bcb5u,0x391c0cb3u,0x4ed8aa4au,0x5b9cca4fu,0x682e6ff3u,
            0x748f82eeu,0x78a5636fu,0x84c87814u,0x8cc70208u,0x90befffau,0xa4506cebu,0xbef9a3f7u,0xc67178f2u};
        std::uint32_t w[64];
        for (int i = 0; i < 16; ++i)
            w[i] = (static_cast<std::uint32_t>(p[i * 4]) << 24) |
                   (static_cast<std::uint32_t>(p[i * 4 + 1]) << 16) |
                   (static_cast<std::uint32_t>(p[i * 4 + 2]) << 8) |
                   p[i * 4 + 3];
        for (int i = 16; i < 64; ++i) {
            const std::uint32_t s0 = rotr(w[i - 15], 7) ^ rotr(w[i - 15], 18) ^ (w[i - 15] >> 3);
            const std::uint32_t s1 = rotr(w[i - 2], 17) ^ rotr(w[i - 2], 19) ^ (w[i - 2] >> 10);
            w[i] = w[i - 16] + s0 + w[i - 7] + s1;
        }
        std::uint32_t a=h[0],b2=h[1],c=h[2],d2=h[3],e=h[4],f=h[5],g=h[6],h2=h[7];
        for (int i = 0; i < 64; ++i) {
            const std::uint32_t S1 = rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25);
            const std::uint32_t ch = (e & f) ^ (~e & g);
            const std::uint32_t t1 = h2 + S1 + ch + K[i] + w[i];
            const std::uint32_t S0 = rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22);
            const std::uint32_t maj = (a & b2) ^ (a & c) ^ (b2 & c);
            const std::uint32_t t2 = S0 + maj;
            h2=g; g=f; f=e; e=d2+t1; d2=c; c=b2; b2=a; a=t1+t2;
        }
        h[0]+=a; h[1]+=b2; h[2]+=c; h[3]+=d2; h[4]+=e; h[5]+=f; h[6]+=g; h[7]+=h2;
    }
    void update(const void* data, std::size_t n) {
        const std::uint8_t* p = static_cast<const std::uint8_t*>(data);
        total += n;
        while (n > 0) {
            const std::size_t take = std::min<std::size_t>(n, 64 - fill);
            std::memcpy(buf + fill, p, take);
            fill += take; p += take; n -= take;
            if (fill == 64) { block(buf); fill = 0; }
        }
    }
    void finish(std::uint8_t out[32]) {
        const std::uint64_t bits = total * 8;
        std::uint8_t pad = 0x80;
        update(&pad, 1);
        std::uint8_t z = 0;
        while (fill != 56) update(&z, 1);
        std::uint8_t len[8];
        for (int i = 0; i < 8; ++i) len[7 - i] = static_cast<std::uint8_t>((bits >> (8 * i)) & 0xFF);
        update(len, 8);
        for (int i = 0; i < 8; ++i) {
            out[i * 4] = static_cast<std::uint8_t>(h[i] >> 24);
            out[i * 4 + 1] = static_cast<std::uint8_t>(h[i] >> 16);
            out[i * 4 + 2] = static_cast<std::uint8_t>(h[i] >> 8);
            out[i * 4 + 3] = static_cast<std::uint8_t>(h[i]);
        }
    }
};

bool checkStrings(Ctx& c) {
    const Sec* s = c.sec(kV3SecStrings);
    if (!s) return c.fail("bad_string_pool", "section 2 Strings missing", 2);
    if (s->size < 40) return c.fail("truncated", "Strings header truncated", 2);
    const std::uint8_t* p = c.p(*s);
    if (std::memcmp(p, "QSTR", 4) != 0 || r16(p, 4) != 1 || r16(p, 6) != 0)
        return c.fail("bad_string_pool", "Strings magic/version/flags invalid", 2);
    const std::uint32_t count = r32(p, 8);
    if (count > kQbinV3MaxStringEntries)
        return c.fail("limit_exceeded", "string pool count exceeds limit", 2);
    if (s->count != count)
        return c.fail("bad_string_pool", "Strings directory count mismatch", 2);
    if (r64(p, 12) != 40)
        return c.fail("bad_string_pool", "Strings offsets region invalid", 2);
    const std::uint64_t data_off = r64(p, 32);
    const std::uint64_t data_size = r64(p, 40);
    const std::uint64_t expect_off = detail::alignUp(40ull + 16ull * count, 8);
    if (data_off != expect_off || expect_off > s->size ||
        data_size != s->size - data_off)
        return c.fail("bad_string_pool", "Strings data region mismatch", 2);
    const std::uint8_t* data = p + data_off;
    std::uint64_t prev_off = 0;
    std::string prev;
    c.strings.clear();
    c.strings.reserve(count);
    for (std::uint32_t i = 0; i < count; ++i) {
        const std::size_t o = 40u + 16u * i;
        const std::uint64_t so = r64(p, o);
        const std::uint32_t sl = r32(p, o + 8);
        const std::uint32_t hash = r32(p, o + 12);
        if (so > data_size || sl > data_size - so)
            return c.fail("bad_string_pool", "string entry out of data bounds", 2);
        if (i == 0 && (so != 0 || sl != 0))
            return c.fail("bad_string_pool", "string ID 0 must be empty", 2);
        if (so < prev_off)
            return c.fail("bad_string_pool", "string offsets not monotonic", 2);
        if (crc32c(data + so, sl) != hash)
            return c.fail("bad_string_pool", "string hash32 mismatch", 2);
        std::string str(reinterpret_cast<const char*>(data + so), sl);
        if (i > 0 && !bytesLess(prev, str))
            return c.fail("bad_string_pool", "string pool not sorted/unique", 2);
        prev_off = so + sl;
        prev = str;
        c.strings.push_back(std::move(str));
    }
    if (prev_off != data_size)
        return c.fail("bad_string_pool", "string data has trailing bytes", 2);
    return true;
}

bool checkModelConfig(Ctx& c) {
    const Sec* s = c.sec(kV3SecModelConfig);
    if (!s) return true;
    if (s->size != 128 || s->count != 1)
        return c.fail("bad_model_config", "ModelConfig size/count invalid", 3);
    const std::uint8_t* p = c.p(*s);
    if (std::memcmp(p, "QMCF", 4) != 0 || r16(p, 4) != 1)
        return c.fail("bad_model_config", "ModelConfig magic/version invalid", 3);
    const std::uint16_t fl = r16(p, 6);
    if ((fl & ~0x001Fu) != 0)
        return c.fail("bad_model_config", "ModelConfig reserved flags set", 3);
    const std::uint32_t tie = r32(p, 80);
    if (tie > 1 || (tie != 0) != ((fl & 2u) != 0))
        return c.fail("bad_model_config", "tie_word_embeddings mismatch", 3);
    if (r32(p, 16) == 0 || r32(p, 20) == 0 ||
        r32(p, 24) < 1 || r32(p, 24) > 4096 ||
        r32(p, 28) == 0 || r32(p, 32) == 0 ||
        r32(p, 32) > r32(p, 28) ||
        (r32(p, 28) % r32(p, 32)) != 0 ||
        r32(p, 36) == 0 || r32(p, 40) == 0)
        return c.fail("bad_model_config", "ModelConfig dimensions invalid", 3);
    const std::uint32_t rd = r32(p, 44);
    if (rd != 0 && ((rd & 1u) != 0 || rd > r32(p, 36)))
        return c.fail("bad_model_config", "ModelConfig rotary_dim invalid", 3);
    if (!finitePositiveF32(p, 48) || !finitePositiveF32(p, 52) ||
        !finitePositiveF32(p, 60))
        return c.fail("bad_model_config", "ModelConfig float parameter invalid", 3);
    const double drop = f32At(p, 56);
    if (!std::isfinite(drop) || drop < 0.0 || drop > 1.0)
        return c.fail("bad_model_config", "attention_dropout invalid", 3);
    if (r32(p, 92) != 0 || r32(p, 120) != 0 || r32(p, 124) != 0)
        return c.fail("bad_model_config", "ModelConfig reserved fields nonzero", 3);
    const Sec* t16 = c.sec(kV3SecTokenizerConfig);
    const std::uint32_t expect_tok = t16
        ? crc32c(c.p(*t16), static_cast<std::size_t>(t16->size)) : 0u;
    if (r32(p, 96) != expect_tok)
        return c.fail("bad_model_config", "tokenizer_config_crc32c mismatch", 3);
    const std::uint32_t stored_fp = r32(p, 100);
    std::vector<std::uint8_t> tmp(p, p + 128);
    tmp[100] = tmp[101] = tmp[102] = tmp[103] = 0;
    if (stored_fp != crc32c(tmp.data(), tmp.size()))
        return c.fail("bad_model_config", "model_fingerprint mismatch", 3);
    if ((fl & 4u) != 0) {
        const Sec* moe = c.sec(kV3SecMoEConfig);
        if (!moe)
            return c.fail("bad_model_config", "ModelConfig moe requires section 40", 3);
        if (moe->size >= 64) {
            const std::uint32_t moe_top = r32(c.p(*moe), 16);
            if (r32(p, 108) != moe_top)
                return c.fail("bad_model_config", "num_experts_per_tok mismatch", 3);
        }
    }
    if (t16) {
        const std::uint32_t vocab = r32(c.p(*t16), 8);
        if (r32(p, 12) != vocab)
            return c.fail("bad_model_config", "ModelConfig vocab_size mismatch", 3);
        if (r32(p, 64) >= vocab || r32(p, 68) >= vocab ||
            r32(p, 72) >= vocab || r32(p, 76) >= vocab)
            return c.fail("bad_model_config", "special token ID out of range", 3);
    }
    return true;
}

bool checkModelSpec(Ctx& c) {
    const Sec* s = c.sec(kV3SecModelSpec);
    if (!s) return true;
    if (s->size < 32 || s->count != 1)
        return c.fail("bad_model_spec", "ModelSpec size/count invalid", 4);
    const std::uint8_t* p = c.p(*s);
    if (std::memcmp(p, "QMSP", 4) != 0 || r16(p, 4) != 1 ||
        (r16(p, 6) & ~1u) != 0 || r32(p, 8) != 1 ||
        r64(p, 16) != 32)
        return c.fail("bad_model_spec", "ModelSpec header invalid", 4);
    const std::uint64_t len = r64(p, 24);
    if (len != s->size - 32)
        return c.fail("bad_model_spec", "ModelSpec content length mismatch", 4);
    const std::uint32_t crc = r32(p, 12);
    if ((len == 0 && crc != 0) ||
        (len != 0 && crc != crc32c(p + 32, static_cast<std::size_t>(len))))
        return c.fail("bad_model_spec", "ModelSpec content CRC mismatch", 4);
    std::string content(reinterpret_cast<const char*>(p + 32),
                        static_cast<std::size_t>(len));
    if (!validUtf8(content))
        return c.fail("bad_model_spec", "ModelSpec content is not valid UTF-8", 4);
    return true;
}

bool checkTokenizerCompat(Ctx& c) {
    const Sec* s = c.sec(kV3SecTokenizerCompat);
    if (!s) return true;
    if (s->size != 64 || s->count != 1)
        return c.fail("bad_tokenizer_compat", "TokenizerCompat size/count invalid", 20);
    const std::uint8_t* p = c.p(*s);
    if (std::memcmp(p, "QTCX", 4) != 0 || r16(p, 4) != 1 ||
        (r16(p, 6) & ~7u) != 0)
        return c.fail("bad_tokenizer_compat", "TokenizerCompat magic/version/flags invalid", 20);
    const Sec* s16 = c.sec(kV3SecTokenizerConfig);
    const Sec* s17 = c.sec(kV3SecTokenizerVocab);
    if (!s16 || !s17)
        return c.fail("bad_tokenizer_compat", "TokenizerCompat requires sections 16/17", 20);
    const std::uint32_t c16 = crc32c(c.p(*s16), static_cast<std::size_t>(s16->size));
    const std::uint32_t c17 = crc32c(c.p(*s17), static_cast<std::size_t>(s17->size));
    if (r32(p, 8) != c16 || r32(p, 12) != c17)
        return c.fail("bad_tokenizer_compat", "TokenizerCompat CRC mismatch", 20);
    if (r32(p, 32) != 12 || r32(p, 40) != 12 || r32(p, 44) != 267 ||
        r64(p, 60) != 0)
        return c.fail("bad_tokenizer_compat", "TokenizerCompat constants invalid", 20);
    std::uint64_t h = 0xcbf29ce484222325ull;
    auto mix = [&](const std::vector<std::uint8_t>& bytes) {
        for (std::uint8_t x : bytes) {
            h ^= x;
            h *= 0x100000001b3ull;
        }
    };
    (void)mix;
    // Tokenizer fingerprint over 16,17,18,19 payloads in order.
    Crc32c unused;
    (void)unused;
    std::uint64_t fp = 1469598103934665603ull;
    for (std::uint32_t id : {16u, 17u, 18u, 19u}) {
        const Sec* ss = c.sec(id);
        if (!ss) continue;
        const std::uint8_t* q = c.p(*ss);
        for (std::uint64_t i = 0; i < ss->size; ++i) {
            fp ^= q[i];
            fp *= 1099511628211ull;
        }
    }
    if (r64(p, 48) != fp)
        return c.fail("bad_tokenizer_compat", "TokenizerCompat fingerprint mismatch", 20);
    return true;
}

bool checkTokenizer(Ctx& c) {
    const Sec* s16 = c.sec(kV3SecTokenizerConfig);
    if (!s16) return true;
    c.has_tokenizer = true;
    if (s16->size != 64 || s16->count != 1)
        return c.fail("bad_tokenizer", "TokenizerConfig size/count invalid", 16);
    const std::uint8_t* p = c.p(*s16);
    if (std::memcmp(p, "QTOK", 4) != 0 || r16(p, 4) != 1)
        return c.fail("bad_tokenizer", "TokenizerConfig magic/version invalid", 16);
    const std::uint16_t fl = r16(p, 6);
    if ((fl & ~0x00FFu) != 0 || (fl & 1u) == 0 || (fl & 0x80u) == 0)
        return c.fail("bad_tokenizer", "TokenizerConfig flags invalid", 16);
    const std::uint32_t vocab = r32(p, 8);
    const std::uint32_t merges = r32(p, 12);
    if (vocab == 0 || vocab > (1u << 20) || r32(p, 16) != vocab ||
        r32(p, 20) != 12 || merges >= (1u << 20) || r32(p, 52) == 0 ||
        r32(p, 52) > 4096 || r32(p, 60) != 0)
        return c.fail("bad_tokenizer", "TokenizerConfig counts invalid", 16);
    const Sec* s17 = c.sec(kV3SecTokenizerVocab);
    if (!s17 || s17->count != vocab || s17->size != 16ull * vocab)
        return c.fail("bad_tokenizer", "TokenizerVocab size/count mismatch", 17);
    if (r32(p, 56) != crc32c(c.p(*s17), static_cast<std::size_t>(s17->size)))
        return c.fail("bad_tokenizer", "Tokenizer vocab_crc32c mismatch", 16);
    if ((fl & 2u) != 0) {
        const Sec* s18 = c.sec(kV3SecTokenizerMerges);
        if (!s18 || s18->count != merges || s18->size != 16ull * merges)
            return c.fail("bad_tokenizer", "TokenizerMerges size/count mismatch", 18);
    }
    if ((fl & 4u) != 0) {
        const Sec* s19 = c.sec(kV3SecTokenizerScores);
        if (!s19 || s19->count != vocab || s19->size != 8ull * vocab)
            return c.fail("bad_tokenizer", "TokenizerScores size/count mismatch", 19);
    }
    return true;
}

bool checkTensors(Ctx& c) {
    const Sec* dir = c.sec(kV3SecTensorDirectory);
    if (!dir) return true;
    if (dir->pv != 1 && dir->pv != 2)
        return c.fail("unsupported_feature", "TensorDirectory payload version unsupported", 32);
    if (dir->pv == 1) {
        // v2 compact layout: 32B header + 128B descriptors.
        if (dir->size < 32 || std::memcmp(c.p(*dir), "QTEN", 4) != 0 ||
            r16(c.p(*dir), 4) != 1)
            return c.fail("bad_tensor", "pv1 TensorDirectory header invalid", 32);
        const std::uint32_t count = r32(c.p(*dir), 8);
        if (count != dir->count || r32(c.p(*dir), 12) != 128 ||
            dir->size < 32ull + 128ull * count)
            return c.fail("bad_tensor", "pv1 TensorDirectory size/count invalid", 32);
        c.tensor_count = count;
        const Sec* data = c.sec(kV3SecTensorData);
        if (data && data->pv != 1)
            return c.fail("bad_tensor", "mixed pv1/pv2 tensor sections", 33);
        return true;
    }
    if (dir->size < 48)
        return c.fail("truncated", "TensorDirHeaderV3 truncated", 32);
    const std::uint8_t* p = c.p(*dir);
    if (std::memcmp(p, "QTEN", 4) != 0 || r16(p, 4) != 2 ||
        (r16(p, 6) & ~1u) != 0 || (r16(p, 6) & 1u) == 0)
        return c.fail("bad_tensor", "TensorDirHeaderV3 magic/version/flags invalid", 32);
    const std::uint32_t count = r32(p, 8);
    if (count != dir->count || count > (1u << 24) || r32(p, 12) != 256)
        return c.fail("bad_tensor", "TensorDirectory count/descriptor_size invalid", 32);
    std::uint64_t table_bytes = 0;
    if (!checkedMul64(count, 256, table_bytes))
        return c.fail("overflow", "tensor descriptor table overflow", 32);
    if (table_bytes > dir->size - 48 ||
        !allZero(p + 48 + table_bytes,
                 static_cast<std::size_t>(dir->size - 48 - table_bytes)))
        return c.fail("bad_tensor", "TensorDirectory padding/size invalid", 32);
    std::vector<std::uint8_t> hdr(p, p + 48);
    hdr[16] = hdr[17] = hdr[18] = hdr[19] = 0;
    if (r32(p, 16) != crc32c(hdr.data(), hdr.size()))
        return c.fail("bad_tensor", "TensorDirHeaderV3 CRC mismatch", 32);
    if (r32(p, 20) != crc32c(p + 48, static_cast<std::size_t>(table_bytes)))
        return c.fail("bad_tensor", "TensorDirectory table CRC mismatch", 32);
    if (r64(p, 24) != 0 || r64(p, 32) != 0 || r64(p, 40) != 0)
        return c.fail("bad_tensor", "TensorDirHeaderV3 reserved fields nonzero", 32);
    const Sec* data = c.sec(kV3SecTensorData);
    if (count > 0 && data && data->pv != 2)
        return c.fail("bad_tensor", "mixed pv1/pv2 tensor sections", 33);
    const Sec* sparse_dir = c.sec(kV3SecSparseDirectory);
    std::string prev_name;
    for (std::uint32_t i = 0; i < count; ++i) {
        const std::uint8_t* q = p + 48 + static_cast<std::size_t>(i) * 256;
        const std::uint32_t name_id = r32(q, 0);
        if (!c.strId(name_id, false, 32))
            return false;
        const std::string& name = c.strings[name_id];
        if (i > 0 && !bytesLess(prev_name, name))
            return c.fail("bad_tensor", "tensor descriptors not sorted by name", 32);
        prev_name = name;
        if (r32(q, 20) != i)
            return c.fail("bad_tensor", "tensor_id != descriptor index", 32);
        const std::uint16_t dtype = r16(q, 4);
        const std::uint16_t layout = r16(q, 6);
        const std::uint8_t rank = q[8];
        const std::uint8_t scheme = q[9];
        const std::uint8_t sflags = q[11];
        if (dtype < 1 || dtype > 19 || layout > 1 || rank < 1 || rank > 8)
            return c.fail("bad_tensor", "tensor dtype/layout/rank invalid", 32);
        std::uint64_t elems = 1;
        for (std::uint8_t k = 0; k < 8; ++k) {
            const std::uint64_t dim = r64(q, 40 + 8 * k);
            if (k < rank) {
                if (dim == 0)
                    return c.fail("bad_tensor", "tensor zero dimension", 32);
                if (elems > kQbinV3MaxTensorElements / dim)
                    return c.fail("overflow", "tensor element count overflow", 32);
                elems *= dim;
            } else if (dim != 0) {
                return c.fail("bad_tensor", "tensor unused dim nonzero", 32);
            }
        }
        if (elems > kQbinV3MaxTensorElements)
            return c.fail("limit_exceeded", "tensor elements exceed limit", 32);
        if (scheme > kV3QuantPerTensorSymmetric)
            return c.fail("bad_quant", "tensor quant_scheme invalid", 32);
        if ((sflags & ~kV3TensorFlagKnownMask) != 0 ||
            (r16(q, 18) & ~kV3CodecFlagKnownMask) != 0)
            return c.fail("bad_codec", "tensor flags/codec reserved bits set", 32);
        const std::uint32_t dsec = r32(q, 24);
        const std::uint32_t ssec = r32(q, 28);
        const std::uint32_t zsec = r32(q, 32);
        const std::uint32_t sp = r32(q, 36);
        const std::uint64_t doff = r64(q, 104), dsize = r64(q, 112);
        const std::uint64_t soff = r64(q, 120), ssize = r64(q, 128);
        const std::uint64_t zoff = r64(q, 136), zsize = r64(q, 144);
        const bool sparse_view = (sflags & kV3TensorFlagSparseView) != 0;
        const bool tied = (sflags & kV3TensorFlagTied) != 0;
        if (sparse_view) {
            if (dsec != 0 || dsize != 0 || soff != 0 || ssize != 0 ||
                zoff != 0 || zsize != 0 || scheme != kV3QuantNone ||
                sp == UINT32_MAX)
                return c.fail("bad_sparse", "sparse_view tensor fields invalid", 32);
            if (sparse_dir && sp >= sparse_dir->count)
                return c.fail("bad_sparse", "sparse_entry out of range", 32);
        } else if (sp != UINT32_MAX) {
            return c.fail("bad_sparse", "sparse_entry set without sparse_view", 32);
        }
        if (tied && (dsec != 0 || dsize != 0 || sp != UINT32_MAX))
            return c.fail("bad_tensor", "tied tensor must not alias bytes", 32);
        auto checkRegion = [&](std::uint32_t sec_id, std::uint64_t off,
                               std::uint64_t sz, std::uint32_t expected_crc,
                               bool& present) -> bool {
            present = sz != 0;
            if (!present) {
                if (off != 0 || expected_crc != 0)
                    return c.fail("bad_tensor", "absent tensor region has offset/CRC", 32);
                return true;
            }
            if ((off % 64) != 0)
                return c.fail("bad_tensor", "tensor region misaligned", 32);
            const Sec* ds = c.sec(sec_id);
            if (!ds)
                return c.fail("bad_tensor", "tensor region section missing", 32);
            if (off > ds->size || sz > ds->size - off)
                return c.fail("bad_tensor", "tensor region out of section bounds", 32);
            if (crc32c(c.p(*ds) + off, static_cast<std::size_t>(sz)) != expected_crc)
                return c.fail("bad_tensor", "tensor region CRC mismatch", 32);
            return true;
        };
        bool pres = false;
        if (!sparse_view) {
            if (dsize == 0 && !tied) {
                if (dsec != 0 || doff != 0)
                    return c.fail("bad_tensor", "zero-size tensor data fields invalid", 32);
                if (r32(q, 184) != 0)
                    return c.fail("bad_tensor", "zero-size tensor data_crc nonzero", 32);
            } else if (dsize != 0) {
                if (dsec == 0)
                    return c.fail("bad_tensor", "tensor data_section missing", 32);
                if (!checkRegion(dsec, doff, dsize, r32(q, 184), pres))
                    return false;
            } else if (dsec != 0) {
                return c.fail("bad_tensor", "tied tensor data_section must be 0", 32);
            }
            if (scheme == kV3QuantNone) {
                if (ssize != 0 || zsize != 0 || q[16] != 0 || q[17] != 0)
                    return c.fail("bad_quant", "unquantized tensor has scale/zero metadata", 32);
            } else if (scheme >= 1) {
                if (ssize == 0)
                    return c.fail("bad_quant", "quantized tensor scales missing", 32);
                if (ssec == 0)
                    return c.fail("bad_quant", "quantized tensor scales_section missing", 32);
                if (!checkRegion(ssec, soff, ssize, r32(q, 188), pres))
                    return false;
                if (scheme <= kV3QuantPerExpertAffine ||
                    scheme == kV3QuantBlockFP) {
                    const bool zexpected = scheme <= kV3QuantPerExpertAffine ||
                        (q[17] != 0);
                    if (zexpected) {
                        if (zsize == 0 || zsec == 0 ||
                            (sflags & kV3TensorFlagHasZeroPoints) == 0)
                            return c.fail("bad_quant", "affine tensor zero points missing", 32);
                        if (!checkRegion(zsec, zoff, zsize, r32(q, 192), pres))
                            return false;
                    } else if (zsize != 0 || zoff != 0) {
                        return c.fail("bad_quant", "unexpected zero points", 32);
                    }
                } else if (zsize != 0 || zoff != 0 ||
                           (sflags & kV3TensorFlagHasZeroPoints) != 0) {
                    return c.fail("bad_quant", "symmetric tensor has zero points", 32);
                }
                const std::uint8_t sf = q[16];
                const std::uint32_t sw = sf == 0 ? 4 : (sf == 1 ? 2 : (sf == 2 ? 1 : 0));
                if (sw == 0 || (sf == 2 && scheme != kV3QuantBlockFP) ||
                    (ssize % sw) != 0)
                    return c.fail("bad_quant", "scale format/size invalid", 32);
                const std::uint32_t scount = static_cast<std::uint32_t>(ssize / sw);
                if (zsize != 0) {
                    const std::uint8_t zf = q[17];
                    const std::uint32_t zw = zf == 1 ? 1 : (zf == 2 ? 2 : (zf == 3 ? 4 : 0));
                    if (zw == 0 || (zsize % zw) != 0 ||
                        zsize / zw != scount)
                        return c.fail("bad_quant", "zero point format/size invalid", 32);
                }
            }
        }
        if (r32(q, 160) > 31)
            return c.fail("bad_tensor", "tensor bandwidth_class out of range", 32);
        if ((r32(q, 168) % 64) != 0 || (r32(q, 172) % 64) != 0)
            return c.fail("bad_tensor", "tensor chunk size not 64-aligned", 32);
        if (r32(q, 168) != 0 && r32(q, 172) != 0 &&
            r32(q, 172) < r32(q, 168))
            return c.fail("bad_tensor", "tensor min/max chunk invalid", 32);
        if (r32(q, 204) != 0 || !allZero(q + 208, 48))
            return c.fail("bad_tensor", "tensor reserved fields nonzero", 32);
    }
    c.tensor_count = count;
    return true;
}

bool checkSparse(Ctx& c) {
    const Sec* dir = c.sec(kV3SecSparseDirectory);
    if (!dir) return true;
    if (dir->size < 32 || std::memcmp(c.p(*dir), "QSPR", 4) != 0 ||
        r16(c.p(*dir), 4) != 1 || (r16(c.p(*dir), 6) & ~0x000Fu) != 0)
        return c.fail("bad_sparse", "SparseDirectory header invalid", 34);
    const std::uint8_t* p = c.p(*dir);
    const std::uint32_t count = r32(p, 8);
    if (count != dir->count || count > (1u << 24) || r32(p, 12) != 32 ||
        dir->size != 32ull + 160ull * count)
        return c.fail("bad_sparse", "SparseDirectory size/count invalid", 34);
    const Sec* idx = c.sec(kV3SecSparseIndexData);
    const Sec* val = c.sec(kV3SecSparseValueData);
    if (count > 0 && (!idx || !val))
        return c.fail("bad_sparse", "SparseDirectory requires sections 35/36", 34);
    if (idx && r64(p, 16) != idx->size)
        return c.fail("bad_sparse", "index_data_size mismatch", 34);
    if (val && r64(p, 24) != val->size)
        return c.fail("bad_sparse", "value_data_size mismatch", 34);
    std::set<std::uint32_t> names;
    for (std::uint32_t i = 0; i < count; ++i) {
        const std::uint8_t* q = p + 32 + static_cast<std::size_t>(i) * 160;
        if (r32(q, 0) != i) return c.fail("bad_sparse", "sparse id != index", 34);
        const std::uint32_t nid = r32(q, 4);
        if (!c.strId(nid, false, 34)) return false;
        if (!names.insert(nid).second)
            return c.fail("bad_sparse", "duplicate sparse name", 34);
        if (q[10] > 3 || q[10] < 1 || r32(q, 128) & ~0x000Fu)
            return c.fail("bad_sparse", "sparse format/flags invalid", 34);
        if (r32(q, 80) != 35 || r32(q, 84) != 36)
            return c.fail("bad_sparse", "sparse index/value section invalid", 34);
        const std::uint64_t io = r64(q, 88), is = r64(q, 96);
        const std::uint64_t vo = r64(q, 104), vs = r64(q, 112);
        if ((io % 64) != 0 || (vo % 64) != 0)
            return c.fail("bad_sparse", "sparse offset misaligned", 34);
        if (idx && (io > idx->size || is > idx->size - io))
            return c.fail("bad_sparse", "sparse index range out of bounds", 34);
        if (val && (vo > val->size || vs > val->size - vo))
            return c.fail("bad_sparse", "sparse value range out of bounds", 34);
        if (idx && crc32c(c.p(*idx) + io, static_cast<std::size_t>(is)) != r32(q, 140))
            return c.fail("bad_sparse", "sparse index CRC mismatch", 34);
        if (val && crc32c(c.p(*val) + vo, static_cast<std::size_t>(vs)) != r32(q, 144))
            return c.fail("bad_sparse", "sparse value CRC mismatch", 34);
        if (r32(q, 148) != 0 || r64(q, 152) != 0)
            return c.fail("bad_sparse", "sparse reserved fields nonzero", 34);
    }
    return true;
}

bool checkMoE(Ctx& c) {
    const Sec* cfg = c.sec(kV3SecMoEConfig);
    if (!cfg) return true;
    if (cfg->size != 64 || cfg->count != 1)
        return c.fail("bad_moe", "MoEConfig size/count invalid", 40);
    const std::uint8_t* p = c.p(*cfg);
    if (std::memcmp(p, "QMOC", 4) != 0 || r16(p, 4) != 1 ||
        (r16(p, 6) & ~0x000Fu) != 0 || (r16(p, 6) & 1u) == 0)
        return c.fail("bad_moe", "MoEConfig magic/version/flags invalid", 40);
    const std::uint32_t layers = r32(p, 8);
    const std::uint32_t experts = r32(p, 12);
    const std::uint32_t topk = r32(p, 16);
    if (layers > 4096 || experts > (1u << 20) || topk < 1 || topk > 64)
        return c.fail("bad_moe", "MoE counts/top_k invalid", 40);
    c.moe_top_k = static_cast<std::uint16_t>(
        std::min<std::uint32_t>(topk, 0xFFFFu));
    if (!std::isfinite(f32At(p, 20)) || f32At(p, 20) <= 0.0 ||
        !std::isfinite(f32At(p, 24)) || f32At(p, 24) < 0.0 ||
        !std::isfinite(f32At(p, 28)) || f32At(p, 28) < 0.0 ||
        r32(p, 40) == 0 || r32(p, 44) == 0)
        return c.fail("bad_moe", "MoEConfig parameters invalid", 40);
    const Sec* lt = c.sec(kV3SecMoELayerTable);
    const Sec* et = c.sec(kV3SecMoEExpertTable);
    const Sec* mt = c.sec(kV3SecMoEExpertTensorMap);
    if ((layers > 0 && !lt) || lt && (lt->count != layers || lt->size != 64ull * layers))
        return c.fail("bad_moe", "MoELayerTable size/count mismatch", 41);
    if ((experts > 0 && !et) || et && (et->count != experts || et->size != 96ull * experts))
        return c.fail("bad_moe", "MoEExpertTable size/count mismatch", 42);
    if (mt && mt->size != 32ull * mt->count)
        return c.fail("bad_moe", "MoEExpertTensorMap size/count mismatch", 43);
    return true;
}

bool checkGraph(Ctx& c) {
    const Sec* meta = c.sec(kV3SecGraphMeta);
    if (!meta) return true;
    if (meta->pv != 1 && meta->pv != 2)
        return c.fail("unsupported_feature", "GraphMeta payload version unsupported", 48);
    if (meta->pv == 1) {
        if (meta->size != 32 || std::memcmp(c.p(*meta), "QGRF", 4) != 0 ||
            r16(c.p(*meta), 4) != 1)
            return c.fail("bad_graph", "pv1 GraphMeta invalid", 48);
        c.graph_nodes = r32(c.p(*meta), 8);
        return true;
    }
    if (meta->size != 64 || meta->count != 1 ||
        std::memcmp(c.p(*meta), "QGRF", 4) != 0 ||
        r16(c.p(*meta), 4) != 2)
        return c.fail("bad_graph", "GraphMetaV3 header invalid", 48);
    const std::uint8_t* p = c.p(*meta);
    const std::uint16_t fl = r16(p, 6);
    if ((fl & ~0x001Fu) != 0 || (fl & 1u) == 0)
        return c.fail("bad_graph", "GraphMetaV3 flags invalid", 48);
    const std::uint32_t nodes = r32(p, 8);
    const std::uint32_t edges = r32(p, 12);
    const std::uint32_t attrs = r32(p, 16);
    const std::uint32_t adata = r32(p, 20);
    if (nodes == 0 || nodes > (1u << 24) || edges > (1u << 26) ||
        r32(p, 40) != 96 || r32(p, 56) != 0 || r64(p, 60) != 0)
        return c.fail("bad_graph", "GraphMetaV3 counts/reserved invalid", 48);
    const Sec* ns = c.sec(kV3SecGraphNodes);
    const Sec* es = c.sec(kV3SecGraphEdges);
    const Sec* as = c.sec(kV3SecGraphAttrs);
    const Sec* ads = c.sec(kV3SecGraphAttrData);
    if (!ns || ns->pv != 2 || ns->size != 96ull * nodes || ns->count != nodes)
        return c.fail("bad_graph", "GraphNodesV3 size/count/pv mismatch", 49);
    if (!es || es->size != 32ull * edges || es->count != edges)
        return c.fail("bad_graph", "GraphEdges size/count mismatch", 50);
    if (!as || as->size != 32ull * attrs || as->count != attrs)
        return c.fail("bad_graph", "GraphAttrs size/count mismatch", 51);
    if (!ads || ads->size != adata)
        return c.fail("bad_graph", "GraphAttrData size mismatch", 52);
    const std::uint8_t* q = c.p(*ns);
    for (std::uint32_t i = 0; i < nodes; ++i) {
        const std::uint8_t* n = q + static_cast<std::size_t>(i) * 96;
        if (!c.strId(r32(n, 0), false, 49)) return false;
        const std::uint32_t op = r32(n, 4);
        if (op < 1 || op > 23)
            return c.fail("bad_graph", "GraphNodeV3 op_id invalid", 49);
        if ((r16(n, 8) & ~0x001Fu) != 0 || r16(n, 10) != 0)
            return c.fail("bad_graph", "GraphNodeV3 flags/reserved invalid", 49);
        const std::uint32_t ino = r32(n, 12), inc = r32(n, 16);
        if (ino > edges || inc > edges - ino)
            return c.fail("bad_graph", "GraphNodeV3 in-edge slice out of range", 49);
        if (r32(n, 64) != 0 || !allZero(n + 72, 24))
            return c.fail("bad_graph", "GraphNodeV3 reserved fields nonzero", 49);
    }
    const std::uint8_t* ep = c.p(*es);
    for (std::uint32_t i = 0; i < edges; ++i) {
        const std::uint8_t* e = ep + static_cast<std::size_t>(i) * 32;
        const std::uint32_t src = r32(e, 0), dst = r32(e, 8);
        if (src >= nodes || dst >= nodes || src >= dst)
            return c.fail("bad_graph", "GraphEdge endpoints/order invalid", 50);
        if (r16(e, 6) != 0 || r16(e, 14) != 0 || r32(e, 16) != 0 ||
            r32(e, 20) != 0 || r64(e, 24) != 0)
            return c.fail("bad_graph", "GraphEdge reserved fields nonzero", 50);
    }
    const std::uint8_t* ap = c.p(*as);
    for (std::uint32_t i = 0; i < attrs; ++i) {
        const std::uint8_t* a = ap + static_cast<std::size_t>(i) * 32;
        if (!c.strId(r32(a, 0), false, 51)) return false;
        if (a[4] > 9 || a[5] != 0 || r16(a, 6) != 0 || r64(a, 24) != 0)
            return c.fail("bad_attr", "GraphAttr record invalid", 51);
    }
    c.graph_nodes = nodes;
    return true;
}

bool checkAdapters(Ctx& c) {
    const Sec* cfg = c.sec(kV3SecAdapterConfig);
    const Sec* dir = c.sec(kV3SecAdapterDirectory);
    const Sec* data = c.sec(kV3SecAdapterData);
    if (!cfg && !dir && !data) return true;
    if (!cfg || !dir || !data)
        return c.fail("bad_adapter", "adapter sections 136/137/138 must coexist", 136);
    if (cfg->size != 64 || cfg->count != 1 ||
        std::memcmp(c.p(*cfg), "QADC", 4) != 0 ||
        r16(c.p(*cfg), 4) != 1 || (r16(c.p(*cfg), 6) & ~0x003Fu) != 0)
        return c.fail("bad_adapter", "AdapterConfig header invalid", 136);
    const std::uint8_t* p = c.p(*cfg);
    const std::uint32_t count = r32(p, 8);
    if (count != dir->count || count > (1u << 16) ||
        dir->size != 128ull * count)
        return c.fail("bad_adapter", "AdapterDirectory size/count mismatch", 137);
    if (r64(p, 32) != data->size)
        return c.fail("bad_adapter", "AdapterConfig data_size mismatch", 136);
    if (r32(p, 40) != crc32c(c.p(*data), static_cast<std::size_t>(data->size)))
        return c.fail("bad_adapter", "AdapterConfig data_crc32c mismatch", 136);
    if (r32(p, 44) != 0 || r64(p, 56) != 0)
        return c.fail("bad_adapter", "AdapterConfig reserved fields nonzero", 136);
    std::uint64_t prev_end = 0;
    const std::uint8_t* q = c.p(*dir);
    for (std::uint32_t i = 0; i < count; ++i) {
        const std::uint8_t* r = q + static_cast<std::size_t>(i) * 128;
        if (r32(r, 0) != i) return c.fail("bad_adapter", "adapter_id != index", 137);
        if (!c.strId(r32(r, 4), false, 137)) return false;
        if (r16(r, 8) > 5 || (r16(r, 10) & ~0x001Fu) != 0 ||
            r16(r, 14) != 0 || r32(r, 36) != 0 || r32(r, 60) != 0 ||
            !allZero(r + 64, 64))
            return c.fail("bad_adapter", "AdapterDesc fields invalid", 137);
        const std::uint64_t off = r64(r, 40), sz = r64(r, 48);
        if ((off % 64) != 0 || off < prev_end || off > data->size ||
            sz > data->size - off || sz == 0)
            return c.fail("bad_adapter", "AdapterDesc region invalid/overlapping", 137);
        if (r32(r, 56) != crc32c(c.p(*data) + off, static_cast<std::size_t>(sz)))
            return c.fail("bad_adapter", "AdapterDesc data_crc32c mismatch", 137);
        prev_end = off + sz;
        c.adapter_count = count;
    }
    return true;
}

bool checkStreaming(Ctx& c) {
    const Sec* s = c.sec(kV3SecStreamingPlan);
    if (s) {
        if (s->size < 48 || std::memcmp(c.p(*s), "QSPL", 4) != 0 ||
            r16(c.p(*s), 4) != 1 || (r16(c.p(*s), 6) & ~0x000Fu) != 0)
            return c.fail("bad_streaming_plan", "StreamingPlan header invalid", 152);
        const std::uint8_t* p = c.p(*s);
        const std::uint32_t n = r32(p, 8);
        if (n != s->count || n > (1u << 24) || r32(p, 36) != 0 ||
            r64(p, 40) != 0 || s->size != 48ull + 96ull * n)
            return c.fail("bad_streaming_plan", "StreamingPlan size/count invalid", 152);
        std::vector<std::uint8_t> tmp(p, p + s->size);
        tmp[32] = tmp[33] = tmp[34] = tmp[35] = 0;
        if (r32(p, 32) != crc32c(tmp.data(), tmp.size()))
            return c.fail("bad_streaming_plan", "StreamingPlan plan_crc32c mismatch", 152);
        const std::uint32_t tt = r32(p, 12);
        if ((n > 0 && tt == 0) || r64(p, 16) == 0 ||
            r32(p, 24) == 0 || r32(p, 28) == 0)
            return c.fail("bad_streaming_plan", "StreamingPlan header values invalid", 152);
        std::set<std::uint64_t> orders;
        for (std::uint32_t i = 0; i < n; ++i) {
            const std::uint8_t* e = p + 48 + static_cast<std::size_t>(i) * 96;
            if (!orders.insert(r64(e, 0)).second)
                return c.fail("bad_streaming_plan", "StreamEntry stream_order duplicate", 152);
            if (r32(e, 8) >= c.tensor_count)
                return c.fail("bad_streaming_plan", "StreamEntry tensor_id out of range", 152);
            if ((r32(e, 32) & ~0x7Fu) != 0 || r32(e, 36) != 0 ||
                r64(e, 80) != 0 || r64(e, 88) != 0 ||
                r32(e, 48) > 31 || r32(e, 52) != 0)
                return c.fail("bad_streaming_plan", "StreamEntry fields invalid", 152);
        }
    }
    const Sec* b = c.sec(kV3SecBandwidthHints);
    if (b) {
        if (b->size < 48 || std::memcmp(c.p(*b), "QBWH", 4) != 0 ||
            r16(c.p(*b), 4) != 1 || (r16(c.p(*b), 6) & ~0x0003u) != 0)
            return c.fail("bad_bandwidth_hints", "BandwidthHeader invalid", 153);
        const std::uint8_t* p = c.p(*b);
        const std::uint32_t n = r32(p, 8);
        if (n != b->count || n > 31 || r32(p, 12) != 0 || r64(p, 40) != 0 ||
            b->size != 48ull + 48ull * n)
            return c.fail("bad_bandwidth_hints", "BandwidthHints size/count invalid", 153);
        std::uint32_t prev = 0;
        for (std::uint32_t i = 0; i < n; ++i) {
            const std::uint8_t* h = p + 48 + static_cast<std::size_t>(i) * 48;
            const std::uint32_t cls = r32(h, 0);
            if (cls < 1 || cls > 31 || cls <= prev)
                return c.fail("bad_bandwidth_hints", "bandwidth class invalid/unsorted", 153);
            if ((r32(h, 4) & ~0x000Fu) != 0 || r64(h, 8) == 0 ||
                r64(h, 40) != 0)
                return c.fail("bad_bandwidth_hints", "BandwidthHint fields invalid", 153);
            const std::uint32_t al = r32(h, 20);
            if (al != 0 && (!pow2(al) || al < 64 || al > (1u << 20)))
                return c.fail("bad_bandwidth_hints", "BandwidthHint alignment invalid", 153);
            prev = cls;
        }
    }
    const Sec* l = c.sec(kV3SecTensorLayout);
    if (l) {
        if (l->size < 32 || std::memcmp(c.p(*l), "QTLH", 4) != 0 ||
            r16(c.p(*l), 4) != 1 || (r16(c.p(*l), 6) & ~0x0007u) != 0)
            return c.fail("bad_layout", "TensorLayout header invalid", 154);
        const std::uint8_t* p = c.p(*l);
        const std::uint32_t n = r32(p, 8);
        if (n != l->count || l->size != 32ull + 64ull * n ||
            r32(p, 20) != 0 || r64(p, 24) != 0)
            return c.fail("bad_layout", "TensorLayout size/count invalid", 154);
        const std::uint32_t storage = r32(p, 16);
        if (!c.sec(storage))
            return c.fail("bad_layout", "TensorLayout storage_section missing", 154);
        for (std::uint32_t i = 0; i < n; ++i) {
            const std::uint8_t* r = p + 32 + static_cast<std::size_t>(i) * 64;
            if (r32(r, 0) >= c.tensor_count || r32(r, 16) != storage ||
                r32(r, 20) != 0 || (r64(r, 24) % 64) != 0 ||
                r64(r, 32) == 0 || (r32(r, 52) & ~1u) != 0 || r64(r, 56) != 0)
                return c.fail("bad_layout", "LayoutChunkRec invalid", 154);
        }
    }
    return true;
}

bool checkExecution(Ctx& c) {
    const Sec* kh = c.sec(kV3SecKernelSelectionHints);
    if (kh) {
        if (kh->size < 48 || std::memcmp(c.p(*kh), "QKSH", 4) != 0 ||
            r16(c.p(*kh), 4) != 1 || (r16(c.p(*kh), 6) & ~0x0007u) != 0)
            return c.fail("bad_kernel_hints", "KernelHintsHeader invalid", 155);
        const std::uint8_t* p = c.p(*kh);
        const std::uint32_t n = r32(p, 8);
        if (n != kh->count || kh->size != 48ull + 64ull * n ||
            r32(p, 24) != 0 || r64(p, 32) != 0 || r64(p, 40) != 0)
            return c.fail("bad_kernel_hints", "KernelSelectionHints size/count invalid", 155);
    }
    const Sec* fk = c.sec(kV3SecFusedKernels);
    if (fk) {
        if (fk->size < 48 || std::memcmp(c.p(*fk), "QFKS", 4) != 0 ||
            r16(c.p(*fk), 4) != 1 || (r16(c.p(*fk), 6) & ~0x000Fu) != 0)
            return c.fail("bad_fused_kernels", "FusedKernelsHeader invalid", 156);
        const std::uint8_t* p = c.p(*fk);
        const std::uint32_t n = r32(p, 8);
        if (n != fk->count || fk->size != 48ull + 128ull * n ||
            r64(p, 24) != 0 || r64(p, 32) != 0 || r64(p, 40) != 0)
            return c.fail("bad_fused_kernels", "FusedKernels size/count invalid", 156);
        if (n > 0 && c.graph_nodes == 0)
            return c.fail("bad_fused_kernels", "FusedKernels requires GraphNodes", 156);
        for (std::uint32_t i = 0; i < n; ++i) {
            const std::uint8_t* k = p + 48 + static_cast<std::size_t>(i) * 128;
            if (r32(k, 0) != i) return c.fail("bad_fused_kernels", "kernel_id != index", 156);
            if (!c.strId(r32(k, 4), false, 156)) return false;
            if (r16(k, 10) & ~0x007Fu)
                return c.fail("bad_fused_kernels", "fused kernel flags reserved", 156);
            const std::uint32_t off = r32(k, 12), cnt = r32(k, 16);
            if (cnt == 0 || off > c.graph_nodes || cnt > c.graph_nodes - off)
                return c.fail("bad_fused_kernels", "fused kernel node slice invalid", 156);
            if (r32(k, 28) == 0 || r32(k, 32) == 0 ||
                (r64(k, 40) % 64) != 0)
                return c.fail("bad_fused_kernels", "fused kernel counts/workspace invalid", 156);
        }
    }
    const Sec* of = c.sec(kV3SecOffloadMap);
    if (of) {
        if (of->size < 48 || std::memcmp(c.p(*of), "QOFL", 4) != 0 ||
            r16(c.p(*of), 4) != 1 || (r16(c.p(*of), 6) & ~0x001Fu) != 0)
            return c.fail("bad_offload", "OffloadHeader invalid", 157);
        const std::uint8_t* p = c.p(*of);
        const std::uint32_t n = r32(p, 8);
        if (n != of->count || of->size != 48ull + 64ull * n ||
            r32(p, 12) > 64 ||
            (r64(p, 32) != 0 && r64(p, 24) > r64(p, 32)))
            return c.fail("bad_offload", "OffloadMap size/count invalid", 157);
        for (std::uint32_t i = 0; i < n; ++i) {
            const std::uint8_t* r = p + 48 + static_cast<std::size_t>(i) * 64;
            if (r32(r, 0) != i) return c.fail("bad_offload", "entry_id != index", 157);
            if (r32(r, 4) >= c.tensor_count || (r32(r, 16) & ~0x003Fu) != 0 ||
                r16(r, 20) > 4)
                return c.fail("bad_offload", "OffloadRec fields invalid", 157);
        }
    }
    return true;
}

bool checkSectionGraph(Ctx& c) {
    const Sec* s = c.sec(kV3SecSectionGraph);
    if (!s) return c.fail("bad_section_graph", "SectionGraph missing", 5);
    if ((s->flags & kV3SectionFlagRequired) == 0)
        return c.fail("bad_section_graph", "SectionGraph missing REQUIRED flag", 5);
    if (s->size < 48 || s->pv != 1)
        return c.fail("bad_section_graph", "SectionGraph header truncated/pv invalid", 5);
    const std::uint8_t* p = c.p(*s);
    if (std::memcmp(p, "QSGR", 4) != 0 || r16(p, 4) != 1 ||
        (r16(p, 6) & ~1u) != 0)
        return c.fail("bad_section_graph", "SectionGraph magic/version/flags invalid", 5);
    const std::uint32_t nn = r32(p, 8);
    const std::uint32_t ne = r32(p, 12);
    const std::uint32_t nr = r32(p, 16);
    if (nn != c.secs.size() || r32(p, 20) != 0 ||
        r64(p, 24) != 48 || s->count != nn)
        return c.fail("bad_section_graph", "SectionGraph node_count/header invalid", 5);
    if (nr != 0) return c.fail("bad_section_ref", "unexpected SectionRef records", 5);
    std::uint64_t eoff = detail::alignUp(48ull + 24ull * nn, 8);
    std::uint64_t roff = 0;
    if (!checkedAdd64(eoff, 16ull * ne, roff) ||
        !alignUpChecked(roff, 8, roff) ||
        r64(p, 32) != eoff || r64(p, 40) != roff || roff != s->size)
        return c.fail("bad_section_graph", "SectionGraph offsets invalid", 5);
    if (!allZero(p + 48 + 24ull * nn,
                 static_cast<std::size_t>(eoff - (48 + 24ull * nn))))
        return c.fail("bad_section_graph", "SectionGraph padding nonzero", 5);
    if (ne > 0 && !allZero(p + eoff + 16ull * ne,
                           static_cast<std::size_t>(roff - (eoff + 16ull * ne))))
        return c.fail("bad_section_graph", "SectionGraph refs padding nonzero", 5);
    struct Edge { std::uint32_t src, dst; std::uint16_t rel; };
    std::vector<Edge> edges;
    std::map<std::uint32_t, std::vector<std::pair<std::uint32_t, std::uint16_t>>> by_src;
    std::uint32_t expect_off = 0;
    std::size_t sec_idx = 0;
    for (std::uint32_t i = 0; i < nn; ++i) {
        const std::uint8_t* n = p + 48 + static_cast<std::size_t>(i) * 24;
        const std::uint32_t id = r32(n, 0);
        if (id <= (i > 0 ? r32(p + 48 + static_cast<std::size_t>(i - 1) * 24, 0) : 0))
            return c.fail("bad_section_graph", "SectionNodeRec not sorted/unique", 5);
        if (r16(n, 4) != sectionKindV3(id) || r64(n, 16) != 0)
            return c.fail("bad_section_graph", "SectionNodeRec kind/reserved invalid", 5);
        const Sec* ds = c.sec(id);
        if (!ds || r16(n, 6) != ds->pv)
            return c.fail("bad_section_graph", "SectionNodeRec does not match directory", 5);
        while (sec_idx < c.secs.size() && c.secs[sec_idx].id < id) ++sec_idx;
        const std::uint32_t dep_off = r32(n, 8), dep_cnt = r32(n, 12);
        if (dep_off != expect_off || dep_cnt > ne - dep_off)
            return c.fail("bad_section_graph", "SectionNodeRec dep slice invalid", 5);
        if (id == 5 && dep_cnt != 0)
            return c.fail("bad_section_graph", "SectionGraph node must have no deps", 5);
        std::uint32_t prev_dst = 0;
        std::uint16_t prev_rel = 0;
        for (std::uint32_t k = 0; k < dep_cnt; ++k) {
            const std::uint8_t* e = p + eoff + static_cast<std::size_t>(dep_off + k) * 16;
            const std::uint32_t src = r32(e, 0), dst = r32(e, 4);
            const std::uint16_t rel = r16(e, 8), fl = r16(e, 10);
            if (src != id || r32(e, 12) != 0 || (fl & ~1u) != 0)
                return c.fail("bad_section_graph", "SectionEdgeRec fields invalid", 5);
            if (rel < 1 || rel > 11 || dst == id)
                return c.fail("bad_section_graph", "SectionEdge relation/self invalid", 5);
            if (k > 0 && (dst < prev_dst ||
                          (dst == prev_dst && rel <= prev_rel)))
                return c.fail("bad_section_graph", "SectionEdge not sorted/unique", 5);
            if (!c.sec(dst) && (fl & 1u) == 0)
                return c.fail("bad_section_graph", "SectionEdge references absent section", 5);
            prev_dst = dst; prev_rel = rel;
            edges.push_back(Edge{src, dst, rel});
            by_src[src].push_back({dst, rel});
        }
        expect_off += dep_cnt;
    }
    if (expect_off != ne)
        return c.fail("bad_section_graph", "SectionGraph edges not fully covered", 5);
    auto requireEdge = [&](std::uint32_t src, std::uint32_t dst, std::uint16_t rel)
        -> bool {
        if (!c.sec(src) || !c.sec(dst)) return true;
        for (const auto& e : by_src[src])
            if (e.first == dst && e.second == rel) return true;
        return c.fail("bad_section_graph",
                      "missing required structural dependency edge", 5);
    };
    for (std::uint32_t src : {32u, 48u, 49u, 50u, 51u, 52u, 53u, 54u})
        if (!requireEdge(src, 2, kV3RelReferences)) return false;
    if (!requireEdge(32, 33, kV3RelContains)) return false;
    // Iterative cycle check over edges.
    std::map<std::uint32_t, std::vector<std::uint32_t>> succ;
    std::map<std::uint32_t, std::uint32_t> indeg;
    for (const Sec& x : c.secs) { indeg[x.id] = 0; }
    for (const Edge& e : edges) {
        succ[e.src].push_back(e.dst);
        indeg[e.dst]++;
    }
    std::vector<std::uint32_t> stack;
    for (const Sec& x : c.secs) if (indeg[x.id] == 0) stack.push_back(x.id);
    std::size_t visited = 0;
    while (!stack.empty()) {
        const std::uint32_t u = stack.back(); stack.pop_back();
        ++visited;
        for (std::uint32_t v : succ[u]) {
            if (--indeg[v] == 0) stack.push_back(v);
        }
    }
    if (visited != c.secs.size())
        return c.fail("bad_section_graph", "SectionGraph contains a cycle", 5);
    return true;
}

bool checkManifest(Ctx& c) {
    const Sec* s = c.sec(kV3SecIntegrityManifest);
    if (!s) return true;
    if (s->size < 48 || s->pv != 1)
        return c.fail("bad_manifest", "IntegrityManifest header truncated", 6);
    const std::uint8_t* p = c.p(*s);
    if (std::memcmp(p, "QIMH", 4) != 0 || r16(p, 4) != 1 ||
        (r16(p, 6) & ~0x000Fu) != 0 || r16(p, 12) != 1 ||
        r16(p, 14) != 0 || r32(p, 20) != 0 || r32(p, 28) != 0 ||
        r64(p, 40) != 0)
        return c.fail("bad_manifest", "IntegrityManifest header invalid", 6);
    const std::uint32_t n = r32(p, 8);
    if (n != s->count || n > (1u << 24) || s->size != 48ull + 96ull * n)
        return c.fail("bad_manifest", "IntegrityManifest size/count invalid", 6);
    if (r32(p, 16) != r32(c.b.data(), 48) || r32(p, 24) != r32(c.b.data() + r32(c.b.data(), 64) + 48 - 64, 0))
        return c.fail("bad_manifest", "IntegrityManifest anchor copies mismatch", 6);
    // Verify file_crc32c copy against footer.
    const std::uint64_t foff = r64(c.b.data(), 64);
    if (foff + 64 > c.b.size() || r32(p, 24) != r32(c.b.data() + foff, 48))
        return c.fail("bad_manifest", "IntegrityManifest file_crc32c mismatch", 6);
    std::uint32_t prev_sid = 0;
    std::uint16_t prev_kind = 0;
    std::uint32_t prev_rec = 0;
    std::uint64_t prev_off = 0;
    for (std::uint32_t i = 0; i < n; ++i) {
        const std::uint8_t* e = p + 48 + static_cast<std::size_t>(i) * 96;
        const std::uint32_t sid = r32(e, 0);
        const std::uint16_t kind = r16(e, 4);
        const std::uint16_t fl = r16(e, 6);
        const std::uint32_t rec = r32(e, 8);
        const std::uint64_t off = r64(e, 16), sz = r64(e, 24);
        if ((fl & ~3u) != 0 || r32(e, 12) != 0 || r32(e, 36) != 0 ||
            !allZero(e + 72, 24) || kind > 6)
            return c.fail("bad_manifest", "ManifestEntry fields invalid", 6);
        if (i > 0 && (sid < prev_sid ||
                      (sid == prev_sid && (kind < prev_kind ||
                       (kind == prev_kind && (rec < prev_rec ||
                        (rec == prev_rec && off < prev_off)))))))
            return c.fail("bad_manifest", "ManifestEntry records not sorted/unique", 6);
        if (off > foff || sz > foff - off)
            return c.fail("bad_manifest", "ManifestEntry range out of bounds", 6);
        if (kind == 0) {
            if (sid == 6 || sid == 7 || rec != 0 || !c.sec(sid))
                return c.fail("bad_manifest", "ManifestEntry section range invalid", 6);
            const Sec* ds = c.sec(sid);
            if (off != ds->offset || sz != ds->size)
                return c.fail("bad_manifest", "ManifestEntry section range mismatch", 6);
        }
        if (crc32c(c.b.data() + off, static_cast<std::size_t>(sz)) != r32(e, 32))
            return c.fail("bad_manifest", "ManifestEntry section_crc32c mismatch", 6);
        Sha256 sha;
        sha.update(c.b.data() + off, static_cast<std::size_t>(sz));
        std::uint8_t dig[32];
        sha.finish(dig);
        if (std::memcmp(dig, e + 40, 32) != 0)
            return c.fail("bad_manifest", "ManifestEntry SHA-256 mismatch", 6);
        prev_sid = sid; prev_kind = kind; prev_rec = rec; prev_off = off;
    }
    return true;
}

bool validateImpl(const std::vector<std::uint8_t>& bytes, Diagnostics& d,
                  V3ValidationSummary& summary) {
    summary = V3ValidationSummary();
    auto fail = [&](const std::string& code, const std::string& msg,
                    std::uint32_t sid = 0) {
        d.error(code, msg, sid);
        if (summary.first_error_code.empty()) {
            summary.first_error_code = code;
            summary.first_error_message = msg;
        }
        return false;
    };
    // 1. Size / mapping.
    if (bytes.size() < kQbinV3HeaderSize + kQbinV3FooterSize)
        return fail("truncated", "file smaller than header+footer");
    const std::uint8_t* bp = bytes.data();
    summary.file_size = bytes.size();

    // 2. Header.
    if (std::memcmp(bp, "QWBIN3\0\0", 8) != 0)
        return fail("bad_magic", "v3 header magic mismatch");
    if (r16(bp, 8) != 3 || r16(bp, 10) != 0)
        return fail("unsupported_version", "unsupported qbin version");
    if (r32(bp, 12) != 128)
        return fail("bad_header_crc", "header_size must be 128");
    const std::uint32_t section_count = r32(bp, 16);
    if (section_count > kQbinV3MaxSectionCount)
        return fail("limit_exceeded", "section_count exceeds 8192");
    const std::uint32_t hflags = r32(bp, 20);
    if ((hflags & ~kV3HeaderKnownMask) != 0)
        return fail("unsupported_feature", "unknown header flag bits set");
    if ((hflags & kV3HeaderRequiredMask) != kV3HeaderRequiredMask)
        return fail("bad_header_crc", "required header flags missing");
    if (r32(bp, 24) != 1)
        return fail("unsupported_feature", "checksum_alg must be 1");
    if (r32(bp, 52) != 0 || r64(bp, 96) != 0 || r64(bp, 104) != 0 ||
        r64(bp, 112) != 0 || r64(bp, 120) != 0)
        return fail("bad_header_crc", "header reserved fields nonzero");
    if (r64(bp, 80) >> 19 != 0)
        return fail("unsupported_feature", "header feature_bits reserved bits set");
    std::vector<std::uint8_t> hdr(bp, bp + 128);
    hdr[28] = hdr[29] = hdr[30] = hdr[31] = 0;
    if (r32(bp, 28) != crc32c(hdr.data(), hdr.size()))
        return fail("bad_header_crc", "header CRC32C mismatch");
    const std::uint64_t dir_off = r64(bp, 32);
    const std::uint64_t dir_size = r64(bp, 40);
    if (dir_off != 128 || dir_size != 64ull * section_count)
        return fail("bad_header_crc", "directory offset/size invalid");
    const std::uint64_t file_size = r64(bp, 56);
    const std::uint64_t footer_off = r64(bp, 64);
    if (file_size != bytes.size() || footer_off + 64 != file_size ||
        file_size > kQbinV3MaxFileSize)
        return fail("bad_footer", "file size/footer offset mismatch");
    if (r64(bp, 88) != align64V3(dir_off + dir_size))
        return fail("bad_header_crc", "first_section_offset invalid");

    // 3. Footer.
    const std::uint8_t* fp = bp + footer_off;
    if (std::memcmp(fp, "QWFTR3\0\0", 8) != 0 ||
        std::memcmp(fp + 56, "QEND3\0\0\0", 8) != 0)
        return fail("bad_footer", "footer magic/end_magic mismatch");
    if (r32(fp, 8) != 64 || r32(fp, 12) != 1 ||
        r64(fp, 16) != dir_off || r64(fp, 24) != dir_size ||
        r32(fp, 32) != r32(bp, 48) || r64(fp, 40) != file_size ||
        r32(fp, 52) != 0)
        return fail("bad_footer", "footer copies/fields invalid");
    std::vector<std::uint8_t> ftr(fp, fp + 64);
    ftr[36] = ftr[37] = ftr[38] = ftr[39] = 0;
    if (r32(fp, 36) != crc32c(ftr.data(), ftr.size()))
        return fail("bad_footer", "footer CRC32C mismatch");
    if (r32(fp, 48) != crc32c(bp, static_cast<std::size_t>(footer_off)))
        return fail("bad_file_crc", "file_crc32c mismatch");

    // 4. Directory.
    const std::uint8_t* dp = bp + dir_off;
    if (r32(bp, 48) != crc32c(dp, static_cast<std::size_t>(dir_size)))
        return fail("bad_directory_crc", "directory CRC32C mismatch");
    Ctx c{bytes, d};
    c.secs.reserve(section_count);
    std::uint64_t prev_end = dir_off + dir_size;
    std::uint64_t expect_first = align64V3(prev_end);
    if (!allZero(bp + prev_end, static_cast<std::size_t>(expect_first - prev_end)))
        return fail("bad_section_bounds", "non-zero gap before first section");
    std::set<std::uint32_t> ids;
    for (std::uint32_t i = 0; i < section_count; ++i) {
        const std::uint8_t* e = dp + static_cast<std::size_t>(i) * 64;
        Sec s;
        s.id = r32(e, 0);
        s.kind = r16(e, 4);
        s.flags = r16(e, 6);
        s.offset = r64(e, 8);
        s.size = r64(e, 16);
        s.count = r64(e, 24);
        s.crc32c = r32(e, 32);
        s.crc32 = r32(e, 36);
        s.alignment = r32(e, 40);
        s.pv = r32(e, 44);
        if (r64(e, 48) != 0 || r64(e, 56) != 0)
            return fail("bad_section_bounds", "directory reserved fields nonzero", s.id);
        if (!ids.insert(s.id).second)
            return fail("duplicate_section", "duplicate section ID " + std::to_string(s.id), s.id);
        const std::uint16_t known_kind = sectionKindV3(s.id);
        if (known_kind == 0) {
            if (s.id < 256)
                return fail("bad_section_id", "reserved section ID used", s.id);
            if (s.flags & kV3SectionFlagRequired)
                return fail("unknown_required_section", "unknown required section ID", s.id);
            continue;
        }
        if (s.kind != known_kind)
            return fail("bad_section_id", "known section kind mismatch", s.id);
        if ((s.flags & ~kV3SectionFlagValidMask) != 0 ||
            (s.flags & kV3SectionFlagCompressed) != 0)
            return fail("unsupported_feature", "section flags invalid/compressed", s.id);
        if (!isSupportedPayloadVersionV3(s.id, s.pv))
            return fail("unsupported_feature", "unsupported payload_version", s.id);
        if (!pow2(s.alignment) || s.alignment < 64 || s.alignment > (1u << 20))
            return fail("misaligned_section", "section alignment invalid", s.id);
        if ((s.offset % std::max<std::uint64_t>(64, s.alignment)) != 0)
            return fail("misaligned_section", "section offset not aligned", s.id);
        if (s.size > kQbinV3MaxSectionSize)
            return fail("limit_exceeded", "section size exceeds 2^46-1", s.id);
        if (s.offset < expect_first || s.offset > footer_off ||
            s.size > footer_off - s.offset)
            return fail("bad_section_bounds", "section payload out of bounds", s.id);
        if (s.offset < prev_end) {
            return fail(s.offset == prev_end && false ? "bad_section_bounds"
                                                      : "section_overlap",
                        "section payload overlaps prior region", s.id);
        }
        if (s.offset > prev_end &&
            !allZero(bp + prev_end,
                     static_cast<std::size_t>(s.offset - prev_end)))
            return fail("bad_section_bounds", "non-zero padding between sections", s.id);
        if (i > 0 && s.offset < c.secs.back().offset)
            return fail("bad_section_order", "directory not sorted by offset", s.id);
        prev_end = s.offset + s.size;
        c.by_id[s.id] = c.secs.size();
        c.secs.push_back(s);
    }
    if (prev_end > footer_off)
        return fail("bad_section_bounds", "section ends beyond footer");
    if (footer_off > prev_end &&
        !allZero(bp + prev_end, static_cast<std::size_t>(footer_off - prev_end)))
        return fail("bad_section_bounds", "non-zero padding before footer");
    if (footer_off != align64V3(prev_end) &&
        footer_off != align64V3(expect_first) )
        return fail("bad_section_bounds", "footer_offset not aligned", 0);
    summary.section_count = static_cast<std::uint32_t>(c.secs.size());

    // 5. Required presence / flags.
    const Sec* sg = c.sec(kV3SecSectionGraph);
    if (!sg)
        return fail("bad_section_graph", "SectionGraph required in v3", 5);
    if ((sg->flags & kV3SectionFlagRequired) == 0)
        return fail("bad_section_graph", "SectionGraph must be REQUIRED", 5);
    const bool has152 = c.sec(kV3SecStreamingPlan) != nullptr;
    const bool has156 = c.sec(kV3SecFusedKernels) != nullptr;
    const bool has7 = c.sec(kV3SecSignatures) != nullptr;
    if ((hflags & kV3HeaderFlagStreamingPlan) != 0 && !has152)
        return fail("bad_header_crc", "STREAMING_PLAN flag without section 152", 0);
    if ((hflags & kV3HeaderFlagStreamingPlan) == 0 && has152)
        return fail("bad_header_crc", "section 152 without STREAMING_PLAN flag", 152);
    if ((hflags & kV3HeaderFlagFusedPlans) != 0 && !has156)
        return fail("bad_header_crc", "FUSED_PLANS flag without section 156", 0);
    if ((hflags & kV3HeaderFlagFusedPlans) == 0 && has156)
        return fail("bad_header_crc", "section 156 without FUSED_PLANS flag", 156);
    if (has7 || (hflags & kV3HeaderFlagSigned) != 0)
        return fail("bad_signature",
                    "signature verification is unavailable; v3 SIGNED files rejected", 7);
    if (c.sec(kV3SecAdapterConfig) || c.sec(kV3SecAdapterDirectory) ||
        c.sec(kV3SecAdapterData)) {
        if (!c.sec(kV3SecAdapterConfig) || !c.sec(kV3SecAdapterDirectory) ||
            !c.sec(kV3SecAdapterData))
            return fail("bad_adapter", "adapter sections must appear together", 136);
    }

    // 6. Section CRCs.
    for (const Sec& s : c.secs) {
        if (s.crc32c != crc32c(bp + s.offset, static_cast<std::size_t>(s.size)))
            return fail("bad_section_crc", "section CRC32C mismatch", s.id);
        if (s.crc32 != crc32(bp + s.offset, static_cast<std::size_t>(s.size)))
            return fail("bad_section_crc", "section CRC32 mismatch", s.id);
    }
    // 7-14. Nested sections in verification order.
    if (!checkStrings(c)) return false;
    if (!checkModelConfig(c)) return false;
    if (!checkModelSpec(c)) return false;
    if (!checkTokenizerCompat(c)) return false;
    if (!checkTokenizer(c)) return false;
    if (!checkTensors(c)) return false;
    if (!checkSparse(c)) return false;
    if (!checkMoE(c)) return false;
    if (!checkGraph(c)) return false;
    if (!checkAdapters(c)) return false;
    if (!checkStreaming(c)) return false;
    if (!checkExecution(c)) return false;
    // 15. SectionGraph.
    if (!checkSectionGraph(c)) return false;
    // 16. Integrity manifest.
    if (!checkManifest(c)) return false;
    // 17. Signatures already rejected above.
    summary.valid = true;
    summary.tensor_count = c.tensor_count;
    summary.graph_node_count = c.graph_nodes;
    summary.adapter_count = c.adapter_count;
    return true;
}

} // namespace

bool validateQbinV3(const std::vector<std::uint8_t>& bytes,
                    Diagnostics& diagnostics) {
    V3ValidationSummary summary;
    return validateImpl(bytes, diagnostics, summary);
}

bool validateQbinV3(const std::vector<std::uint8_t>& bytes,
                    Diagnostics& diagnostics,
                    V3ValidationSummary& summary) {
    return validateImpl(bytes, diagnostics, summary);
}

V3RoundTripReport roundTripCheckV3(const std::vector<std::uint8_t>& bytes) {
    Diagnostics d;
    V3RoundTripReport r = roundTripCheckV3(bytes, d);
    return r;
}

V3RoundTripReport roundTripCheckV3(const std::vector<std::uint8_t>& bytes,
                                   Diagnostics& diagnostics) {
    V3RoundTripReport r;
    if (!validateImpl(bytes, diagnostics, r.summary)) {
        r.ok = false;
        for (const Diagnostic& x : diagnostics.entries()) {
            if (x.severity == Severity::Error) {
                r.error = x.code + ": " + x.message;
                break;
            }
        }
        if (r.error.empty()) r.error = "validation failed";
        return r;
    }
    // Canonical round-trip dimensional/count checks: re-parse header and
    // directory and verify all copied fields and total sizes are stable.
    if (bytes.size() < 192) {
        r.error = "truncated";
        return r;
    }
    const std::uint8_t* p = bytes.data();
    const std::uint32_t n = r32(p, 16);
    if (r64(p, 40) != 64ull * n ||
        r64(p, 56) != bytes.size() ||
        r64(p, 64) + 64 != bytes.size() ||
        r.summary.section_count != n) {
        r.error = "roundtrip_container_mismatch";
        return r;
    }
    r.ok = true;
    return r;
}

} // namespace backend
} // namespace compiler
} // namespace qwan
