#include "layout.hpp"

#include <algorithm>
#include <limits>
#include <map>
#include <set>
#include <sstream>
#include <vector>

namespace qwan {
namespace ir {

namespace {

uint32_t normalize_alignment(uint32_t a) {
  if (a == 0) return 64;
  // Round up to a power of two >= 1, capped to avoid overflow.
  uint32_t p = 1;
  while (p < a && p < (1u << 30)) p <<= 1;
  return p;
}

uint64_t align_up(uint64_t v, uint32_t a) {
  if (a <= 1) return v;
  uint64_t m = static_cast<uint64_t>(a) - 1;
  if (v > std::numeric_limits<uint64_t>::max() - m) return v;
  return (v + m) & ~m;
}

uint64_t value_size(const IRValue& v, bool& dynamic) {
  dynamic = v.type.has_dynamic_dim() || v.type.dtype == DType::UNKNOWN;
  if (dynamic) return 0;
  int64_t n = v.type.numel();
  if (n < 0) {
    dynamic = true;
    return 0;
  }
  uint64_t es = dtype_size(v.type.dtype);
  if (static_cast<uint64_t>(n) >
      std::numeric_limits<uint64_t>::max() / (es ? es : 1))
    return 0;
  return static_cast<uint64_t>(n) * es;
}

struct Slot {
  int index = -1;
  uint64_t size = 0;
  uint32_t alignment = 64;
  int64_t last_end = -1;
};

bool contains_id(const std::vector<ValueId>& ids, ValueId v) {
  return std::find(ids.begin(), ids.end(), v) != ids.end();
}

}  // namespace

LayoutResult assign_layout(IRGraph& g, const LayoutOptions& options) {
  LayoutResult res;
  const uint32_t base_align = normalize_alignment(options.alignment);
  const uint32_t weight_align = normalize_alignment(options.weight_alignment);

  // 1. Identify weight/parameter values.
  const size_t nvals = g.values.size();
  std::vector<uint8_t> is_weight(nvals, 0);
  for (const auto& v : g.values) {
    if (v.is_constant) is_weight[v.id] = 1;
    auto it = v.attrs.find("parameter");
    if (it != v.attrs.end()) {
      if (auto p = std::get_if<bool>(&it->second)) {
        if (*p) is_weight[v.id] = 1;
      }
    }
  }
  for (const auto& n : g.nodes) {
    bool weight_op = n.op == "linear" || n.op == "fused_linear_activation" ||
                     n.op == "matmul" || n.op == "embedding" ||
                     n.op == "layernorm" || n.op == "rmsnorm";
    if (!weight_op) continue;
    size_t start_slot = 0;
    if (n.op == "embedding") start_slot = 1;
    else if (n.op == "layernorm" || n.op == "rmsnorm") start_slot = 1;
    for (size_t i = start_slot; i < n.inputs.size(); ++i) {
      // Norm bias (slot 2) is also a weight; linear third input is bias.
      ValueId id = n.inputs[i];
      if (id >= nvals) continue;
      const IRValue& v = g.values[id];
      if (v.is_constant || v.producer == kInvalidNode) is_weight[id] = 1;
    }
  }

  const std::string device =
      options.device.empty() ? std::string("cpu") : options.device;
  res.values.resize(nvals);
  for (size_t i = 0; i < nvals; ++i) {
    ValueLayout vl;
    vl.value = static_cast<ValueId>(i);
    vl.name = g.values[i].name;
    vl.device = device;
    vl.constant = g.values[i].is_constant;
    vl.layout = "row_major";
    res.values[i] = vl;
  }

  // 2. Place weight region.
  std::vector<ValueId> weight_ids;
  std::vector<ValueId> other_ids;
  for (const auto& v : g.values) {
    if (is_weight[v.id])
      weight_ids.push_back(v.id);
    else
      other_ids.push_back(v.id);
  }
  std::sort(weight_ids.begin(), weight_ids.end());
  std::sort(other_ids.begin(), other_ids.end());

  uint64_t woff = 0;
  for (ValueId id : weight_ids) {
    ValueLayout& vl = res.values[id];
    const IRValue& v = g.values[id];
    bool dyn = false;
    uint64_t size = value_size(v, dyn);
    vl.dynamic_size = dyn;
    vl.size_bytes = size;
    vl.region = "weights";
    vl.alignment = weight_align;
    uint32_t this_align = weight_align;
    std::string layout = "row_major";
    if (options.pack_weights && v.type.shape.size() >= 2 && !dyn &&
        static_cast<uint64_t>(v.type.numel()) >= options.pack_min_elements) {
      layout = "packed_row_major";
    }
    auto lit = v.attrs.find("layout");
    if (lit != v.attrs.end()) {
      if (auto p = std::get_if<std::string>(&lit->second)) {
        if (!p->empty()) layout = *p;
      }
    }
    vl.layout = layout;
    vl.packed = layout != "row_major";
    vl.offset = align_up(woff, this_align);
    woff = vl.offset + size;
  }
  res.weights_bytes = woff;

  // 3. Liveness for activation values.
  std::vector<NodeId> order;
  std::string err;
  if (!g.toposort(order, &err)) {
    order.clear();
    for (size_t i = 0; i < g.nodes.size(); ++i)
      order.push_back(static_cast<NodeId>(i));
  }
  const int64_t N = static_cast<int64_t>(g.nodes.size());
  std::map<NodeId, int64_t> pos;
  for (size_t i = 0; i < order.size(); ++i) pos[order[i]] = static_cast<int64_t>(i);

  struct Life {
    ValueId id;
    int64_t start;
    int64_t end;
    bool live;
  };
  std::vector<Life> lives;

  for (ValueId id : other_ids) {
    const IRValue& v = g.values[id];
    bool is_in = contains_id(g.inputs, id);
    bool is_out = contains_id(g.outputs, id);
    bool has_prod = v.producer != kInvalidNode && pos.count(v.producer) != 0;
    int64_t start = has_prod ? pos[v.producer] : 0;
    int64_t end = start;
    bool any_use = false;
    for (const auto& n : g.nodes) {
      bool uses = false;
      for (ValueId in : n.inputs) {
        if (in == id) {
          uses = true;
          break;
        }
      }
      if (!uses) continue;
      any_use = true;
      auto it = pos.find(n.id);
      if (it != pos.end() && it->second > end) end = it->second;
    }
    if (is_out) end = std::max(end, N);
    bool live = is_in || is_out || has_prod || any_use;
    if (live && end < start) end = start;
    lives.push_back(Life{id, start, end, live});
  }

  // 4. Greedy deterministic slot reuse (sort by start, end, id).
  std::vector<Life> sorted;
  for (const auto& l : lives) {
    if (l.live) sorted.push_back(l);
  }
  std::sort(sorted.begin(), sorted.end(), [](const Life& a, const Life& b) {
    if (a.start != b.start) return a.start < b.start;
    if (a.end != b.end) return a.end < b.end;
    return a.id < b.id;
  });

  std::vector<Slot> slots;
  std::vector<int> value_slot(nvals, -1);
  for (const auto& l : sorted) {
    const IRValue& v = g.values[l.id];
    bool dyn = false;
    uint64_t size = value_size(v, dyn);
    uint32_t align = base_align;
    int chosen = -1;
    for (size_t s = 0; s < slots.size(); ++s) {
      if (slots[s].last_end < l.start) {
        chosen = static_cast<int>(s);
        break;
      }
    }
    if (chosen < 0) {
      Slot s;
      s.index = static_cast<int>(slots.size());
      s.size = size;
      s.alignment = align;
      s.last_end = l.end;
      slots.push_back(s);
      chosen = s.index;
    } else {
      Slot& s = slots[static_cast<size_t>(chosen)];
      if (size > s.size) s.size = size;
      if (align > s.alignment) s.alignment = align;
      s.last_end = std::max(s.last_end, l.end);
    }
    value_slot[l.id] = chosen;
  }

  // 5. Deterministic offset layout: larger slots first, tie by slot id.
  std::vector<size_t> slot_order;
  for (size_t i = 0; i < slots.size(); ++i) slot_order.push_back(i);
  std::sort(slot_order.begin(), slot_order.end(), [&](size_t a, size_t b) {
    if (slots[a].size != slots[b].size) return slots[a].size > slots[b].size;
    return a < b;
  });
  uint64_t base = align_up(res.weights_bytes, base_align);
  res.activation_base = base;
  std::vector<uint64_t> slot_offsets(slots.size(), 0);
  uint64_t cur = base;
  for (size_t si : slot_order) {
    uint64_t off = align_up(cur, std::max(slots[si].alignment, base_align));
    slot_offsets[si] = off;
    cur = off + slots[si].size;
  }
  res.activation_bytes = cur >= base ? cur - base : 0;
  res.peak_bytes = cur;
  res.slot_count = slots.size();

  // 6. Annotate all values.
  for (ValueId id : other_ids) {
    ValueLayout& vl = res.values[id];
    const IRValue& v = g.values[id];
    bool dyn = false;
    uint64_t size = value_size(v, dyn);
    vl.dynamic_size = dyn;
    vl.size_bytes = size;
    vl.layout = "row_major";
    vl.alignment = base_align;
    vl.region = "activation";
    int slot = value_slot[id];
    vl.slot = slot;
    if (slot >= 0) {
      vl.offset = slot_offsets[static_cast<size_t>(slot)];
    } else {
      vl.offset = 0;
      vl.region = "none";
    }
    auto lit = v.attrs.find("layout");
    if (lit != v.attrs.end()) {
      if (auto p = std::get_if<std::string>(&lit->second)) {
        if (!p->empty()) vl.layout = *p;
      }
    }
  }

  for (const auto& vl : res.values) {
    IRValue& v = g.values[vl.value];
    v.type.device = vl.device;
    v.attrs["layout"] = attr_string(vl.layout);
    v.attrs["device"] = attr_string(vl.device);
    v.attrs["region"] = attr_string(vl.region);
    v.attrs["alignment"] = attr_int(static_cast<int64_t>(vl.alignment));
    v.attrs["offset"] = attr_int(static_cast<int64_t>(vl.offset));
    v.attrs["size_bytes"] = attr_int(static_cast<int64_t>(vl.size_bytes));
    v.attrs["slot"] = attr_int(vl.slot);
    v.attrs["packed"] = attr_bool(vl.packed);
  }

  g.metadata["layout.plan.weights_bytes"] =
      std::to_string(res.weights_bytes);
  g.metadata["layout.plan.activation_base"] =
      std::to_string(res.activation_base);
  g.metadata["layout.plan.activation_bytes"] =
      std::to_string(res.activation_bytes);
  g.metadata["layout.plan.peak_bytes"] = std::to_string(res.peak_bytes);
  g.metadata["layout.plan.slots"] = std::to_string(res.slot_count);
  g.metadata["layout.plan.alignment"] = std::to_string(base_align);
  g.metadata["layout.device"] = device;
  return res;
}

}  // namespace ir
}  // namespace qwan
