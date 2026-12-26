#include "sequence.hpp"

#include <algorithm>
#include <cmath>

namespace qwan {
namespace runtime {
namespace attention {

PackedSequence pack_sequences(
    const std::vector<std::vector<int32_t>>& sequences,
    bool reset_positions_per_sequence) {
    PackedSequence out;
    const std::size_t n = sequences.size();
    out.cu_seqlens.reserve(n + 1);
    out.lengths.reserve(n);
    out.cu_seqlens.push_back(0);
    std::size_t total = 0;
    for (const auto& seq : sequences) total += seq.size();
    out.tokens.reserve(total);
    out.segment_ids.reserve(total);
    out.positions.reserve(total);

    int32_t running = 0;
    int32_t max_len = 0;
    for (std::size_t s = 0; s < n; ++s) {
        const auto& seq = sequences[s];
        const int32_t len = static_cast<int32_t>(seq.size());
        out.lengths.push_back(len);
        if (len > max_len) max_len = len;
        for (int32_t i = 0; i < len; ++i) {
            out.tokens.push_back(seq[static_cast<std::size_t>(i)]);
            out.segment_ids.push_back(static_cast<int32_t>(s));
            out.positions.push_back(reset_positions_per_sequence
                                        ? i
                                        : running + i);
        }
        running += len;
        out.cu_seqlens.push_back(running);
    }
    out.max_seq_len = max_len;
    return out;
}

PackedSequence pack_token_ids(
    const std::vector<std::vector<int32_t>>& sequences,
    bool reset_positions_per_sequence) {
    return pack_sequences(sequences, reset_positions_per_sequence);
}

std::vector<std::vector<int32_t>> unpack_sequences(
    const PackedSequence& packed) {
    std::vector<int32_t> cu = packed.cu_seqlens;
    if (cu.empty() && !packed.lengths.empty()) {
        cu.reserve(packed.lengths.size() + 1);
        cu.push_back(0);
        int32_t acc = 0;
        for (int32_t len : packed.lengths) {
            acc += std::max<int32_t>(0, len);
            cu.push_back(acc);
        }
    }
    std::vector<std::vector<int32_t>> result;
    if (cu.size() < 2) return result;
    result.reserve(cu.size() - 1);
    const int32_t total = static_cast<int32_t>(packed.tokens.size());
    for (std::size_t s = 0; s + 1 < cu.size(); ++s) {
        const int32_t start =
            std::min<int32_t>(std::max<int32_t>(0, cu[s]), total);
        const int32_t end =
            std::min<int32_t>(std::max<int32_t>(start, cu[s + 1]), total);
        result.emplace_back(packed.tokens.begin() + start,
                            packed.tokens.begin() + end);
    }
    return result;
}

std::vector<int32_t> make_segment_ids(const std::vector<int32_t>& cu_seqlens) {
    if (cu_seqlens.size() < 2) return {};
    const int32_t total = std::max<int32_t>(0, cu_seqlens.back());
    std::vector<int32_t> seg(static_cast<std::size_t>(total), 0);
    for (std::size_t s = 0; s + 1 < cu_seqlens.size(); ++s) {
        const int32_t start =
            std::min<int32_t>(std::max<int32_t>(0, cu_seqlens[s]), total);
        const int32_t end = std::min<int32_t>(
            std::max<int32_t>(start, cu_seqlens[s + 1]), total);
        for (int32_t i = start; i < end; ++i)
            seg[static_cast<std::size_t>(i)] = static_cast<int32_t>(s);
    }
    return seg;
}

PaddedBatch pad_sequences(const std::vector<std::vector<int32_t>>& sequences,
                          int32_t pad_token_id, PaddingSide side) {
    PaddedBatch out;
    out.batch_size = static_cast<int32_t>(sequences.size());
    out.pad_token_id = pad_token_id;
    out.side = side;
    if (sequences.empty()) return out;

    int32_t max_len = 0;
    for (const auto& s : sequences)
        max_len = std::max<int32_t>(max_len, static_cast<int32_t>(s.size()));
    out.max_length = max_len;

    const std::size_t B = sequences.size();
    const std::size_t T = static_cast<std::size_t>(max_len);
    out.tokens.assign(B * T, pad_token_id);
    out.lengths.resize(B);
    out.attention_mask.assign(B * T, 0);
    out.key_padding_mask.assign(B * T, 1);
    out.position_ids.assign(B * T, 0);

    for (std::size_t b = 0; b < B; ++b) {
        const auto& seq = sequences[b];
        const int32_t len = static_cast<int32_t>(seq.size());
        out.lengths[b] = len;
        const std::size_t start =
            side == PaddingSide::Left ? T - static_cast<std::size_t>(len) : 0;
        const std::size_t row = b * T;
        for (int32_t t = 0; t < len; ++t) {
            const std::size_t idx = row + start + static_cast<std::size_t>(t);
            out.tokens[idx] = seq[static_cast<std::size_t>(t)];
            out.attention_mask[idx] = 1;
            out.key_padding_mask[idx] = 0;
            out.position_ids[idx] = t;
        }
    }
    return out;
}

std::vector<std::vector<int32_t>> unpad_sequences(const PaddedBatch& batch) {
    std::vector<std::vector<int32_t>> result;
    if (batch.batch_size <= 0 || batch.max_length <= 0) {
        result.resize(static_cast<std::size_t>(std::max<int32_t>(0, batch.batch_size)));
        return result;
    }
    const std::size_t B = static_cast<std::size_t>(batch.batch_size);
    const std::size_t T = static_cast<std::size_t>(batch.max_length);
    result.resize(B);
    for (std::size_t b = 0; b < B; ++b) {
        const int32_t len =
            b < batch.lengths.size()
                ? std::min<int32_t>(std::max<int32_t>(0, batch.lengths[b]),
                                    batch.max_length)
                : 0;
        const std::size_t start =
            batch.side == PaddingSide::Left
                ? T - static_cast<std::size_t>(len)
                : 0;
        const std::size_t row = b * T;
        if (batch.tokens.size() >= row + T && len > 0) {
            result[b].assign(
                batch.tokens.begin() + static_cast<std::ptrdiff_t>(row + start),
                batch.tokens.begin() +
                    static_cast<std::ptrdiff_t>(row + start + len));
        }
    }
    return result;
}

std::vector<int32_t> pad_or_truncate_tokens(
    const std::vector<int32_t>& tokens, int32_t target_len,
    int32_t pad_token_id, PaddingSide side) {
    if (target_len <= 0) return {};
    const std::size_t target = static_cast<std::size_t>(target_len);
    if (tokens.size() == target) return tokens;
    if (tokens.size() > target) {
        const bool keep_left = side == PaddingSide::Right;
        if (keep_left) {
            return std::vector<int32_t>(tokens.begin(),
                                        tokens.begin() +
                                            static_cast<std::ptrdiff_t>(target));
        }
        return std::vector<int32_t>(
            tokens.end() - static_cast<std::ptrdiff_t>(target), tokens.end());
    }
    std::vector<int32_t> out(target, pad_token_id);
    const std::size_t pad = target - tokens.size();
    const std::size_t offset = side == PaddingSide::Left ? pad : 0;
    std::copy(tokens.begin(), tokens.end(), out.begin() +
                                                static_cast<std::ptrdiff_t>(offset));
    return out;
}

std::vector<int32_t> truncate_tokens(const std::vector<int32_t>& tokens,
                                     int32_t max_len, KeepSide keep) {
    if (max_len <= 0) return {};
    const std::size_t limit = static_cast<std::size_t>(max_len);
    if (tokens.size() <= limit) return tokens;
    if (keep == KeepSide::Left) {
        return std::vector<int32_t>(tokens.begin(),
                                    tokens.begin() +
                                        static_cast<std::ptrdiff_t>(limit));
    }
    return std::vector<int32_t>(
        tokens.end() - static_cast<std::ptrdiff_t>(limit), tokens.end());
}

std::vector<std::vector<int32_t>> chunk_sliding_window(
    const std::vector<int32_t>& tokens, int32_t window_size, int32_t stride,
    bool include_partial_tail) {
    std::vector<std::vector<int32_t>> chunks;
    if (tokens.empty() || window_size <= 0 || stride <= 0) return chunks;
    const std::size_t n = tokens.size();
    const std::size_t w = static_cast<std::size_t>(window_size);
    const std::size_t s = static_cast<std::size_t>(stride);
    for (std::size_t start = 0; start < n; start += s) {
        const std::size_t end = std::min(n, start + w);
        const bool partial = (end - start) < w;
        if (partial && !include_partial_tail) break;
        chunks.emplace_back(tokens.begin() +
                                static_cast<std::ptrdiff_t>(start),
                            tokens.begin() + static_cast<std::ptrdiff_t>(end));
        if (end == n) break;
    }
    return chunks;
}

std::vector<uint8_t> make_key_padding_mask(
    const std::vector<int32_t>& key_lengths, int32_t max_key_len,
    bool left_padding) {
    if (max_key_len <= 0) return {};
    const std::size_t B = key_lengths.size();
    const std::size_t T = static_cast<std::size_t>(max_key_len);
    std::vector<uint8_t> mask(B * T, 0);
    for (std::size_t b = 0; b < B; ++b) {
        const int32_t valid = std::min<int32_t>(
            std::max<int32_t>(0, key_lengths[b]), max_key_len);
        const std::size_t v = static_cast<std::size_t>(valid);
        const std::size_t row = b * T;
        if (left_padding) {
            for (std::size_t j = 0; j < T - v; ++j) mask[row + j] = 1;
        } else {
            for (std::size_t j = v; j < T; ++j) mask[row + j] = 1;
        }
    }
    return mask;
}

std::vector<uint8_t> make_causal_mask(int32_t q_len, int32_t k_len,
                                      int64_t past_len) {
    if (q_len <= 0 || k_len <= 0) return {};
    const std::size_t Q = static_cast<std::size_t>(q_len);
    const std::size_t K = static_cast<std::size_t>(k_len);
    std::vector<uint8_t> mask(Q * K, 0);
    for (int64_t i = 0; i < q_len; ++i) {
        const int64_t qpos = past_len + i;
        for (int64_t j = 0; j < k_len; ++j) {
            if (static_cast<int64_t>(j) > qpos)
                mask[static_cast<std::size_t>(i) * K +
                     static_cast<std::size_t>(j)] = 1;
        }
    }
    return mask;
}

std::vector<uint8_t> make_packed_attention_mask(
    const std::vector<int32_t>& segment_ids, bool causal) {
    const std::size_t N = segment_ids.size();
    std::vector<uint8_t> mask(N * N, 0);
    for (std::size_t i = 0; i < N; ++i) {
        for (std::size_t j = 0; j < N; ++j) {
            const bool blocked = segment_ids[i] != segment_ids[j] ||
                                 (causal && j > i);
            mask[i * N + j] = blocked ? 1 : 0;
        }
    }
    return mask;
}

std::vector<float> mask_to_additive(const std::vector<uint8_t>& blocked_mask,
                                    float block_value) {
    std::vector<float> out(blocked_mask.size(), 0.0f);
    for (std::size_t i = 0; i < blocked_mask.size(); ++i)
        if (blocked_mask[i] != 0) out[i] = block_value;
    return out;
}

SequenceBatchDescriptor make_sequence_batch_descriptor(
    const std::vector<int32_t>& query_lens,
    const std::vector<int32_t>& past_lens, bool causal,
    const std::vector<int32_t>& slot_ids) {
    SequenceBatchDescriptor d;
    const int32_t B = static_cast<int32_t>(query_lens.size());
    d.batch_size = B;
    d.causal = causal;
    d.query_lens.resize(static_cast<std::size_t>(B));
    d.past_lens.resize(static_cast<std::size_t>(B));
    d.slot_ids.resize(static_cast<std::size_t>(B));
    int32_t max_q = 0;
    int32_t max_k = 0;
    for (int32_t b = 0; b < B; ++b) {
        const int32_t q =
            std::max<int32_t>(0, query_lens[static_cast<std::size_t>(b)]);
        const int32_t p =
            static_cast<std::size_t>(b) < past_lens.size()
                ? std::max<int32_t>(
                      0, past_lens[static_cast<std::size_t>(b)])
                : 0;
        d.query_lens[static_cast<std::size_t>(b)] = q;
        d.past_lens[static_cast<std::size_t>(b)] = p;
        max_q = std::max(max_q, q);
        max_k = std::max(max_k, p + q);
        d.slot_ids[static_cast<std::size_t>(b)] =
            static_cast<std::size_t>(b) < slot_ids.size()
                ? slot_ids[static_cast<std::size_t>(b)]
                : b;
    }
    d.max_query_len = max_q;
    d.max_key_len = max_k;
    return d;
}

PackedSequence packed_from_padded(const PaddedBatch& batch,
                                  bool reset_positions_per_sequence) {
    std::vector<std::vector<int32_t>> seqs = unpad_sequences(batch);
    return pack_sequences(seqs, reset_positions_per_sequence);
}

}  // namespace attention
}  // namespace runtime
}  // namespace qwan
