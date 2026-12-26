#include "deflate.hpp"

#include <algorithm>
#include <array>
#include <cstring>
#include <utility>
#include <vector>

namespace qwan::scrape {
namespace {

struct BitReader {
    const uint8_t* data = nullptr;
    std::size_t size = 0;
    std::size_t pos = 0;
    uint32_t bitbuf = 0;
    int bitcnt = 0;

    bool read_bits(int n, uint32_t& value) {
        while (bitcnt < n) {
            if (pos >= size) return false;
            bitbuf |= static_cast<uint32_t>(data[pos++]) << bitcnt;
            bitcnt += 8;
        }
        uint32_t mask = (n == 32) ? 0xffffffffu : ((1u << n) - 1u);
        value = bitbuf & mask;
        bitbuf >>= n;
        bitcnt -= n;
        return true;
    }

    void align_byte() {
        int drop = bitcnt & 7;
        if (drop > 0) {
            bitbuf >>= drop;
            bitcnt -= drop;
        }
    }
};

struct Huffman {
    std::array<int, 16> count{};
    std::vector<int> symbol;
};

bool build_huffman(Huffman& h, const std::vector<int>& lengths) {
    h.count.fill(0);
    for (int len : lengths) {
        if (len < 0 || len > 15) return false;
        if (len > 0) h.count[static_cast<std::size_t>(len)]++;
    }
    // Check for an over-subscribed code set.
    int left = 1;
    for (int len = 1; len <= 15; ++len) {
        left <<= 1;
        left -= h.count[static_cast<std::size_t>(len)];
        if (left < 0) return false;
    }
    std::array<int, 16> offsets{};
    for (int len = 1; len < 15; ++len) {
        offsets[static_cast<std::size_t>(len + 1)] =
            offsets[static_cast<std::size_t>(len)] +
            h.count[static_cast<std::size_t>(len)];
    }
    h.symbol.assign(static_cast<std::size_t>(offsets[15] + h.count[15]), 0);
    for (std::size_t sym = 0; sym < lengths.size(); ++sym) {
        int len = lengths[sym];
        if (len > 0) {
            h.symbol[static_cast<std::size_t>(offsets[static_cast<std::size_t>(len)]++)] =
                static_cast<int>(sym);
        }
    }
    return true;
}

bool decode_symbol(BitReader& br, const Huffman& h, int& sym) {
    int code = 0;
    int first = 0;
    int index = 0;
    for (int len = 1; len <= 15; ++len) {
        uint32_t bit = 0;
        if (!br.read_bits(1, bit)) return false;
        code |= static_cast<int>(bit);
        int count = h.count[static_cast<std::size_t>(len)];
        if (code - first < count) {
            int at = index + (code - first);
            if (at < 0 || static_cast<std::size_t>(at) >= h.symbol.size()) return false;
            sym = h.symbol[static_cast<std::size_t>(at)];
            return true;
        }
        index += count;
        first = (first + count) << 1;
        code <<= 1;
    }
    return false;
}

const int kLengthBase[29] = {
    3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 15, 17, 19, 23, 27, 31,
    35, 43, 51, 59, 67, 83, 99, 115, 131, 163, 195, 227, 258};
const int kLengthExtra[29] = {0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2,
                              2, 3, 3, 3, 3, 4, 4, 4, 4, 5, 5, 5, 5, 0};
const int kDistBase[30] = {
    1, 2, 3, 4, 5, 7, 9, 13, 17, 25, 33, 49, 65, 97, 129, 193,
    257, 385, 513, 769, 1025, 1537, 2049, 3073, 4097, 6145, 8193, 12289,
    16385, 24577};
const int kDistExtra[30] = {0, 0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6,
                            6, 7, 7, 8, 8, 9, 9, 10, 10, 11, 11, 12, 12,
                            13, 13};

struct InflateState {
    BitReader br;
    std::string* out = nullptr;
    std::size_t max_out = 0;
    std::string* error = nullptr;
    bool* truncated = nullptr;

    bool fail(const char* message, bool is_truncated = false) {
        if (error) *error = message;
        if (truncated) *truncated = is_truncated;
        return false;
    }

    bool emit_byte(uint8_t b) {
        if (out->size() >= max_out) {
            return fail("decompressed output exceeds size limit", true);
        }
        out->push_back(static_cast<char>(b));
        return true;
    }

    bool decode_codes(const Huffman& lit, const Huffman& dist) {
        for (;;) {
            int sym = 0;
            if (!decode_symbol(br, lit, sym)) return fail("invalid or truncated deflate symbol");
            if (sym < 256) {
                if (!emit_byte(static_cast<uint8_t>(sym))) return false;
                continue;
            }
            if (sym == 256) return true;
            if (sym < 257 || sym > 285) return fail("invalid deflate length code");
            int len_idx = sym - 257;
            uint32_t extra = 0;
            if (kLengthExtra[len_idx] > 0) {
                if (!br.read_bits(kLengthExtra[len_idx], extra)) {
                    return fail("truncated deflate length");
                }
            }
            std::size_t length =
                static_cast<std::size_t>(kLengthBase[len_idx] + static_cast<int>(extra));

            int dsym = 0;
            if (!decode_symbol(br, dist, dsym)) return fail("invalid or truncated deflate distance");
            if (dsym < 0 || dsym > 29) return fail("invalid deflate distance code");
            uint32_t dextra = 0;
            if (kDistExtra[dsym] > 0) {
                if (!br.read_bits(kDistExtra[dsym], dextra)) {
                    return fail("truncated deflate distance");
                }
            }
            std::size_t distance =
                static_cast<std::size_t>(kDistBase[dsym] + static_cast<int>(dextra));
            if (distance == 0 || distance > out->size()) {
                return fail("deflate distance beyond output");
            }
            // Overlapping copies are defined byte-by-byte.
            for (std::size_t i = 0; i < length; ++i) {
                uint8_t b = static_cast<uint8_t>((*out)[out->size() - distance]);
                if (!emit_byte(b)) return false;
            }
        }
    }

    bool build_fixed(Huffman& lit, Huffman& dist) {
        std::vector<int> lit_len(288, 0);
        for (int i = 0; i <= 143; ++i) lit_len[static_cast<std::size_t>(i)] = 8;
        for (int i = 144; i <= 255; ++i) lit_len[static_cast<std::size_t>(i)] = 9;
        for (int i = 256; i <= 279; ++i) lit_len[static_cast<std::size_t>(i)] = 7;
        for (int i = 280; i <= 287; ++i) lit_len[static_cast<std::size_t>(i)] = 8;
        std::vector<int> dist_len(30, 5);
        return build_huffman(lit, lit_len) && build_huffman(dist, dist_len);
    }

    bool build_dynamic(Huffman& lit, Huffman& dist) {
        uint32_t v = 0;
        if (!br.read_bits(5, v)) return fail("truncated dynamic block header");
        int hlit = static_cast<int>(v) + 257;
        if (!br.read_bits(5, v)) return fail("truncated dynamic block header");
        int hdist = static_cast<int>(v) + 1;
        if (!br.read_bits(4, v)) return fail("truncated dynamic block header");
        int hclen = static_cast<int>(v) + 4;
        if (hlit > 286 || hdist > 32) return fail("invalid dynamic Huffman counts");
        static const int kOrder[19] = {16, 17, 18, 0, 8, 7, 9, 6, 10, 5,
                                       11, 4, 12, 3, 13, 2, 14, 1, 15};
        std::vector<int> clen(19, 0);
        for (int i = 0; i < hclen; ++i) {
            uint32_t len = 0;
            if (!br.read_bits(3, len)) return fail("truncated code-length table");
            clen[static_cast<std::size_t>(kOrder[i])] = static_cast<int>(len);
        }
        Huffman clh;
        if (!build_huffman(clh, clen)) return fail("invalid code-length Huffman table");
        std::vector<int> lengths;
        lengths.reserve(static_cast<std::size_t>(hlit + hdist));
        while (static_cast<int>(lengths.size()) < hlit + hdist) {
            int sym = 0;
            if (!decode_symbol(br, clh, sym)) return fail("invalid code-length symbol");
            if (sym <= 15) {
                lengths.push_back(sym);
            } else if (sym == 16) {
                if (lengths.empty()) return fail("repeat code with no previous length");
                uint32_t extra = 0;
                if (!br.read_bits(2, extra)) return fail("truncated repeat length");
                int repeat = static_cast<int>(extra) + 3;
                int prev = lengths.back();
                if (static_cast<int>(lengths.size()) + repeat > hlit + hdist) {
                    return fail("repeat exceeds code-length table");
                }
                lengths.insert(lengths.end(), static_cast<std::size_t>(repeat), prev);
            } else if (sym == 17) {
                uint32_t extra = 0;
                if (!br.read_bits(3, extra)) return fail("truncated zero repeat");
                int repeat = static_cast<int>(extra) + 3;
                if (static_cast<int>(lengths.size()) + repeat > hlit + hdist) {
                    return fail("zero repeat exceeds code-length table");
                }
                lengths.insert(lengths.end(), static_cast<std::size_t>(repeat), 0);
            } else if (sym == 18) {
                uint32_t extra = 0;
                if (!br.read_bits(7, extra)) return fail("truncated zero repeat");
                int repeat = static_cast<int>(extra) + 11;
                if (static_cast<int>(lengths.size()) + repeat > hlit + hdist) {
                    return fail("zero repeat exceeds code-length table");
                }
                lengths.insert(lengths.end(), static_cast<std::size_t>(repeat), 0);
            } else {
                return fail("invalid code-length symbol");
            }
        }
        std::vector<int> lit_len(lengths.begin(), lengths.begin() + hlit);
        std::vector<int> dist_len(lengths.begin() + hlit, lengths.end());
        if (lit_len.size() <= 256 || lit_len[256] == 0) {
            return fail("dynamic block missing end-of-block code");
        }
        if (!build_huffman(lit, lit_len)) return fail("invalid literal/length Huffman table");
        if (!build_huffman(dist, dist_len)) return fail("invalid distance Huffman table");
        return true;
    }

    bool run() {
        bool final_block = false;
        while (!final_block) {
            uint32_t bfinal = 0;
            uint32_t btype = 0;
            if (!br.read_bits(1, bfinal) || !br.read_bits(2, btype)) {
                return fail("truncated deflate block header");
            }
            final_block = (bfinal != 0);
            if (btype == 0) {
                br.align_byte();
                uint32_t len = 0;
                uint32_t nlen = 0;
                if (!br.read_bits(16, len) || !br.read_bits(16, nlen)) {
                    return fail("truncated stored block header");
                }
                if ((len ^ 0xffffu) != nlen) return fail("stored block length mismatch");
                for (uint32_t i = 0; i < len; ++i) {
                    uint32_t b = 0;
                    if (!br.read_bits(8, b)) return fail("truncated stored block data");
                    if (!emit_byte(static_cast<uint8_t>(b))) return false;
                }
            } else if (btype == 1) {
                Huffman lit;
                Huffman dist;
                if (!build_fixed(lit, dist)) return fail("failed to build fixed Huffman tables");
                if (!decode_codes(lit, dist)) return false;
            } else if (btype == 2) {
                Huffman lit;
                Huffman dist;
                if (!build_dynamic(lit, dist)) return false;
                if (!decode_codes(lit, dist)) return false;
            } else {
                return fail("invalid deflate block type");
            }
        }
        return true;
    }
};

}  // namespace

bool raw_inflate(const uint8_t* data, std::size_t size, std::string& out,
                 std::size_t max_out, std::string* error, bool* truncated) {
    out.clear();
    if (error) error->clear();
    if (truncated) *truncated = false;
    if (data == nullptr && size > 0) {
        if (error) *error = "null input buffer";
        return false;
    }
    InflateState st;
    st.br.data = data;
    st.br.size = size;
    st.br.pos = 0;
    st.br.bitbuf = 0;
    st.br.bitcnt = 0;
    st.out = &out;
    st.max_out = max_out;
    st.error = error;
    st.truncated = truncated;
    return st.run();
}

bool zlib_inflate(const uint8_t* data, std::size_t size, std::string& out,
                  std::size_t max_out, std::string* error, bool* truncated) {
    out.clear();
    if (error) error->clear();
    if (truncated) *truncated = false;
    if (data == nullptr || size < 2) {
        if (error) *error = "truncated zlib header";
        return false;
    }
    uint8_t cmf = data[0];
    uint8_t flg = data[1];
    if ((cmf & 0x0f) != 8) {
        if (error) *error = "unsupported zlib compression method";
        return false;
    }
    if ((cmf >> 4) > 7) {
        if (error) *error = "invalid zlib window size";
        return false;
    }
    if (((static_cast<unsigned>(cmf) << 8) | flg) % 31 != 0) {
        if (error) *error = "invalid zlib header check";
        return false;
    }
    if (flg & 0x20) {
        if (error) *error = "zlib preset dictionary is not supported";
        return false;
    }
    return raw_inflate(data + 2, size - 2, out, max_out, error, truncated);
}

bool gzip_inflate(const uint8_t* data, std::size_t size, std::string& out,
                  std::size_t max_out, std::string* error, bool* truncated) {
    out.clear();
    if (error) error->clear();
    if (truncated) *truncated = false;
    if (data == nullptr || size < 10) {
        if (error) *error = "truncated gzip header";
        return false;
    }
    if (data[0] != 0x1f || data[1] != 0x8b) {
        if (error) *error = "invalid gzip magic";
        return false;
    }
    if (data[2] != 8) {
        if (error) *error = "unsupported gzip compression method";
        return false;
    }
    uint8_t flg = data[3];
    if (flg & 0xe0) {
        if (error) *error = "reserved gzip flags set";
        return false;
    }
    std::size_t pos = 10;
    if (flg & 0x04) {  // FEXTRA
        if (pos + 2 > size) {
            if (error) *error = "truncated gzip extra field";
            return false;
        }
        std::size_t xlen = static_cast<std::size_t>(data[pos]) |
                           (static_cast<std::size_t>(data[pos + 1]) << 8);
        pos += 2;
        if (pos + xlen > size) {
            if (error) *error = "truncated gzip extra field";
            return false;
        }
        pos += xlen;
    }
    if (flg & 0x08) {  // FNAME
        while (pos < size && data[pos] != 0) ++pos;
        if (pos >= size) {
            if (error) *error = "unterminated gzip file name";
            return false;
        }
        ++pos;
    }
    if (flg & 0x10) {  // FCOMMENT
        while (pos < size && data[pos] != 0) ++pos;
        if (pos >= size) {
            if (error) *error = "unterminated gzip comment";
            return false;
        }
        ++pos;
    }
    if (flg & 0x02) {  // FHCRC
        if (pos + 2 > size) {
            if (error) *error = "truncated gzip header CRC";
            return false;
        }
        pos += 2;
    }
    if (pos >= size) {
        if (error) *error = "missing gzip deflate body";
        return false;
    }
    return raw_inflate(data + pos, size - pos, out, max_out, error, truncated);
}

bool raw_inflate(const std::string& in, std::string& out, std::size_t max_out,
                 std::string* error, bool* truncated) {
    return raw_inflate(reinterpret_cast<const uint8_t*>(in.data()), in.size(), out,
                       max_out, error, truncated);
}
bool zlib_inflate(const std::string& in, std::string& out, std::size_t max_out,
                  std::string* error, bool* truncated) {
    return zlib_inflate(reinterpret_cast<const uint8_t*>(in.data()), in.size(), out,
                        max_out, error, truncated);
}
bool gzip_inflate(const std::string& in, std::string& out, std::size_t max_out,
                  std::string* error, bool* truncated) {
    return gzip_inflate(reinterpret_cast<const uint8_t*>(in.data()), in.size(), out,
                        max_out, error, truncated);
}

}  // namespace qwan::scrape
