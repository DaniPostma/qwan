#include "scheduler.hpp"

#include <algorithm>
#include <atomic>
#include <limits>
#include <queue>
#include <set>
#include <sstream>
#include <thread>

namespace qwan {
namespace runtime {

// ---- KernelRegistry --------------------------------------------------------

bool KernelRegistry::register_kernel(const std::string& op, KernelFn fn, bool replace) {
    if (op.empty() || !fn) return false;
    std::unique_lock<std::shared_mutex> lock(mutex_);
    auto it = kernels_.find(op);
    if (it != kernels_.end() && !replace) return false;
    kernels_[op] = std::move(fn);
    return true;
}

bool KernelRegistry::unregister_kernel(const std::string& op) {
    std::unique_lock<std::shared_mutex> lock(mutex_);
    return kernels_.erase(op) > 0;
}

bool KernelRegistry::add_alias(const std::string& alias, const std::string& target, bool replace) {
    if (alias.empty() || alias == target) return false;
    std::unique_lock<std::shared_mutex> lock(mutex_);
    auto it = kernels_.find(target);
    if (it == kernels_.end()) return false;
    auto ait = kernels_.find(alias);
    if (ait != kernels_.end() && !replace) return false;
    KernelFn fn = it->second;
    kernels_[alias] = std::move(fn);
    return true;
}

bool KernelRegistry::has(const std::string& op) const {
    std::shared_lock<std::shared_mutex> lock(mutex_);
    return kernels_.find(op) != kernels_.end();
}

bool KernelRegistry::lookup(const std::string& op, KernelFn& out) const {
    std::shared_lock<std::shared_mutex> lock(mutex_);
    auto it = kernels_.find(op);
    if (it == kernels_.end()) return false;
    out = it->second;
    return true;
}

std::vector<std::string> KernelRegistry::names() const {
    std::shared_lock<std::shared_mutex> lock(mutex_);
    std::vector<std::string> out;
    out.reserve(kernels_.size());
    for (const auto& kv : kernels_) out.push_back(kv.first);
    std::sort(out.begin(), out.end());
    return out;
}

size_t KernelRegistry::size() const {
    std::shared_lock<std::shared_mutex> lock(mutex_);
    return kernels_.size();
}

void KernelRegistry::clear() {
    std::unique_lock<std::shared_mutex> lock(mutex_);
    kernels_.clear();
}

std::string ExecutionReport::to_string() const {
    std::ostringstream os;
    os << (ok ? "ok" : "failed") << " executed=" << nodes_executed
       << " failed=" << nodes_failed << " skipped=" << nodes_skipped
       << " waves=" << waves_executed;
    if (!error.empty()) os << " error=\"" << error << "\"";
    return os.str();
}

// ---- Scheduler -------------------------------------------------------------

namespace {

static uint64_t estimate_node_work(const GraphNode& node, uint64_t fallback) {
    for (const char* key : {"work", "flops", "cost"}) {
        const AttrValue* a = node.attr(key);
        if (a) {
            int64_t v = 0;
            if (a->as_int(v) && v > 0) return (uint64_t)v;
        }
    }
    return fallback == 0 ? 1 : fallback;
}

static bool build_schedule_impl(const Graph& graph, const KernelRegistry* registry,
                                const ScheduleOptions& options, Schedule& out,
                                std::string& error) {
    out = Schedule{};
    error.clear();
    const size_t n = graph.nodes.size();

    // Node id map and basic validation.
    std::unordered_map<uint32_t, size_t> id_to_idx;
    id_to_idx.reserve(n * 2 + 1);
    for (size_t i = 0; i < n; ++i) {
        const GraphNode& node = graph.nodes[i];
        if (node.op.empty()) {
            error = "node " + std::to_string(node.id) + " has empty op";
            return false;
        }
        if (!id_to_idx.emplace(node.id, i).second) {
            error = "duplicate node id " + std::to_string(node.id);
            return false;
        }
        if (registry && options.require_registered_kernels && !registry->has(node.op)) {
            error = "no kernel registered for op '" + node.op + "' (node " +
                    std::to_string(node.id) + ")";
            return false;
        }
    }

    // Tensor producers (for implicit producer->consumer dependencies).
    std::unordered_map<uint32_t, size_t> producer;
    producer.reserve(n * 4 + 1);
    for (size_t i = 0; i < n; ++i) {
        for (uint32_t out_id : graph.nodes[i].outputs) {
            auto ins = producer.emplace(out_id, i);
            if (!ins.second) {
                error = "tensor id " + std::to_string(out_id) +
                        " has multiple producers";
                return false;
            }
        }
    }

    std::vector<std::set<size_t>> dep_sets(n);
    for (const GraphEdge& e : graph.edges) {
        auto from = id_to_idx.find(e.from);
        auto to = id_to_idx.find(e.to);
        if (from == id_to_idx.end() || to == id_to_idx.end()) {
            error = "edge references unknown node (" + std::to_string(e.from) + " -> " +
                    std::to_string(e.to) + ")";
            return false;
        }
        if (from->second == to->second) {
            error = "self edge on node " + std::to_string(e.from);
            return false;
        }
        dep_sets[to->second].insert(from->second);
    }
    for (size_t i = 0; i < n; ++i) {
        for (uint32_t in_id : graph.nodes[i].inputs) {
            auto it = producer.find(in_id);
            if (it == producer.end()) continue;  // graph input or model weight
            if (it->second == i) {
                error = "node " + std::to_string(graph.nodes[i].id) +
                        " consumes its own output tensor " + std::to_string(in_id);
                return false;
            }
            dep_sets[i].insert(it->second);
        }
    }

    out.dependencies.assign(n, {});
    out.dependents.assign(n, {});
    std::vector<size_t> indegree(n, 0);
    for (size_t i = 0; i < n; ++i) {
        out.dependencies[i].assign(dep_sets[i].begin(), dep_sets[i].end());
        indegree[i] = dep_sets[i].size();
        for (size_t d : dep_sets[i]) out.dependents[d].push_back(i);
    }
    for (auto& list : out.dependents) std::sort(list.begin(), list.end());

    // Deterministic Kahn topological order (smallest node index first).
    std::priority_queue<size_t, std::vector<size_t>, std::greater<size_t>> ready;
    for (size_t i = 0; i < n; ++i) {
        if (indegree[i] == 0) ready.push(i);
    }
    out.levels.assign(n, 0);
    out.order.reserve(n);
    while (!ready.empty()) {
        size_t u = ready.top();
        ready.pop();
        out.order.push_back(u);
        for (size_t v : out.dependents[u]) {
            if (out.levels[v] < out.levels[u] + 1) {
                out.levels[v] = out.levels[u] + 1;
            }
            if (indegree[v] == 0) {
                error = "internal scheduler indegree underflow";
                return false;
            }
            --indegree[v];
            if (indegree[v] == 0) ready.push(v);
        }
    }
    if (out.order.size() != n) {
        std::ostringstream os;
        os << "graph has a cycle; unresolved nodes:";
        for (size_t i = 0; i < n; ++i) {
            if (indegree[i] != 0) os << " " << graph.nodes[i].id;
        }
        error = os.str();
        return false;
    }

    out.node_to_order.assign(n, 0);
    for (size_t pos = 0; pos < n; ++pos) out.node_to_order[out.order[pos]] = pos;

    int64_t max_level = 0;
    for (int64_t l : out.levels) max_level = std::max(max_level, l);
    std::vector<std::vector<size_t>> by_level((size_t)max_level + 1);
    std::vector<uint64_t> node_work(n, 1);
    uint64_t total_work = 0;
    for (size_t pos = 0; pos < n; ++pos) {
        size_t idx = out.order[pos];
        uint64_t w = estimate_node_work(graph.nodes[idx], options.default_node_work);
        node_work[idx] = w;
        total_work += w;
        by_level[(size_t)out.levels[idx]].push_back(idx);
    }
    out.estimated_total_work = total_work;

    const uint32_t threads = options.max_threads == 0 ? 1 : options.max_threads;
    for (size_t level = 0; level < by_level.size(); ++level) {
        const std::vector<size_t>& nodes = by_level[level];
        size_t chunk_size = nodes.size();
        if (options.split_waves && options.max_nodes_per_wave > 0) {
            chunk_size = std::min<size_t>(chunk_size, options.max_nodes_per_wave);
        }
        if (chunk_size == 0) continue;
        for (size_t start = 0; start < nodes.size(); start += chunk_size) {
            size_t count = std::min(chunk_size, nodes.size() - start);
            ScheduledWave wave;
            wave.level = (uint32_t)level;
            wave.nodes.assign(nodes.begin() + (std::ptrdiff_t)start,
                              nodes.begin() + (std::ptrdiff_t)(start + count));
            wave.estimated_work.resize(count);
            wave.total_work = 0;
            for (size_t i = 0; i < count; ++i) {
                wave.estimated_work[i] = node_work[wave.nodes[i]];
                wave.total_work += wave.estimated_work[i];
            }
            wave.thread_assignment.assign(count, 0);
            uint32_t usable = (uint32_t)std::max<size_t>(
                1, std::min<size_t>(threads, count));
            if (options.load_balance && usable > 1) {
                std::vector<size_t> order(count);
                for (size_t i = 0; i < count; ++i) order[i] = i;
                std::sort(order.begin(), order.end(), [&](size_t a, size_t b) {
                    if (wave.estimated_work[a] != wave.estimated_work[b]) {
                        return wave.estimated_work[a] > wave.estimated_work[b];
                    }
                    return wave.nodes[a] < wave.nodes[b];
                });
                std::vector<uint64_t> load(usable, 0);
                for (size_t pos : order) {
                    uint32_t best = 0;
                    for (uint32_t t = 1; t < usable; ++t) {
                        if (load[t] < load[best]) best = t;
                    }
                    wave.thread_assignment[pos] = best;
                    load[best] += wave.estimated_work[pos];
                }
            } else {
                for (size_t i = 0; i < count; ++i) {
                    wave.thread_assignment[i] = (uint32_t)(i % usable);
                }
            }
            out.waves.push_back(std::move(wave));
        }
    }

    out.valid = true;
    out.deterministic = true;
    return true;
}

} // namespace

bool Scheduler::validate_topological(const Graph& graph, std::string& error) const {
    Schedule tmp;
    ScheduleOptions opts;
    return build_schedule_impl(graph, nullptr, opts, tmp, error);
}

bool Scheduler::build(const Graph& graph, const ScheduleOptions& options, Schedule& out,
                      std::string& error) const {
    return build_schedule_impl(graph, nullptr, options, out, error);
}

bool Scheduler::build(const Graph& graph, const KernelRegistry& registry,
                      const ScheduleOptions& options, Schedule& out, std::string& error) const {
    return build_schedule_impl(graph, &registry, options, out, error);
}

bool Scheduler::execute(const Graph& graph, const Schedule& schedule,
                        const KernelRegistry& registry, const BindingResolver& resolver,
                        const ExecutionOptions& options, ExecutionReport* report_out,
                        std::string& error) const {
    error.clear();
    ExecutionReport report;
    if (!schedule.valid) {
        error = "schedule is not valid";
        if (report_out) *report_out = report;
        return false;
    }
    const size_t n = graph.nodes.size();
    if (schedule.order.size() != n) {
        error = "schedule/node count mismatch";
        if (report_out) *report_out = report;
        return false;
    }
    std::vector<char> seen(n, 0);
    for (size_t idx : schedule.order) {
        if (idx >= n || seen[idx]) {
            error = "schedule order is not a permutation of nodes";
            if (report_out) *report_out = report;
            return false;
        }
        seen[idx] = 1;
    }
    if (!resolver) {
        error = "binding resolver is empty";
        if (report_out) *report_out = report;
        return false;
    }

    const bool parallel = options.parallel && options.threads > 1;
    bool aborted = false;

    for (const ScheduledWave& wave : schedule.waves) {
        const size_t wn = wave.nodes.size();
        if (wn == 0) continue;
        if (aborted) {
            report.nodes_skipped += wn;
            continue;
        }
        std::vector<std::string> node_errors(wn);
        std::vector<char> ran(wn, 0);
        std::vector<char> failed(wn, 0);

        auto run_one = [&](size_t pos, uint32_t tid) -> bool {
            ran[pos] = 1;
            const size_t node_idx = wave.nodes[pos];
            if (node_idx >= n) {
                node_errors[pos] = "scheduled node index out of range";
                failed[pos] = 1;
                return false;
            }
            const GraphNode& node = graph.nodes[node_idx];
            KernelFn fn;
            if (!registry.lookup(node.op, fn)) {
                node_errors[pos] = "no kernel registered for op '" + node.op + "'";
                failed[pos] = 1;
                return false;
            }
            std::vector<const Tensor*> inputs;
            std::vector<Tensor*> outputs;
            std::string local_err;
            if (!resolver(node, inputs, outputs, local_err)) {
                node_errors[pos] = local_err.empty() ? "binding resolution failed" : local_err;
                failed[pos] = 1;
                return false;
            }
            KernelContext ctx;
            ctx.node = &node;
            ctx.inputs = &inputs;
            ctx.outputs = &outputs;
            ctx.workspace = options.workspace;
            ctx.workspace_size = options.workspace_size;
            ctx.thread_index = tid;
            if (!fn(ctx, local_err)) {
                node_errors[pos] = local_err.empty() ? "kernel failed" : local_err;
                failed[pos] = 1;
                return false;
            }
            return true;
        };

        if (!parallel || wn == 1) {
            for (size_t pos = 0; pos < wn; ++pos) {
                bool ok = run_one(pos, 0);
                if (!ok && options.stop_on_error) break;
            }
        } else {
            const uint32_t threads = std::max<uint32_t>(1, options.threads);
            const bool use_assignments =
                wave.thread_assignment.size() == wn &&
                !wave.thread_assignment.empty();
            if (use_assignments) {
                uint32_t max_tid = 0;
                for (uint32_t t : wave.thread_assignment) max_tid = std::max(max_tid, t);
                uint32_t worker_count = std::min<uint32_t>(threads, max_tid + 1);
                std::vector<std::thread> workers;
                workers.reserve(worker_count);
                for (uint32_t tid = 0; tid < worker_count; ++tid) {
                    workers.emplace_back([&, tid]() {
                        for (size_t pos = 0; pos < wn; ++pos) {
                            if (wave.thread_assignment[pos] != tid) continue;
                            if (failed[pos]) continue;
                            run_one(pos, tid);
                        }
                    });
                }
                for (auto& th : workers) th.join();
            } else {
                std::atomic<size_t> next(0);
                uint32_t worker_count = (uint32_t)std::min<size_t>(threads, wn);
                std::vector<std::thread> workers;
                workers.reserve(worker_count);
                for (uint32_t tid = 0; tid < worker_count; ++tid) {
                    workers.emplace_back([&, tid]() {
                        for (;;) {
                            size_t pos = next.fetch_add(1);
                            if (pos >= wn) break;
                            run_one(pos, tid);
                        }
                    });
                }
                for (auto& th : workers) th.join();
            }
        }

        bool wave_failed = false;
        for (size_t pos = 0; pos < wn; ++pos) {
            if (!ran[pos]) {
                ++report.nodes_skipped;
                continue;
            }
            const size_t node_idx = wave.nodes[pos];
            const GraphNode& node = graph.nodes[node_idx];
            if (failed[pos]) {
                ++report.nodes_failed;
                wave_failed = true;
                if (report.failed_node_index < 0) {
                    report.failed_node_index = (int)node_idx;
                    report.failed_node_id = node.id;
                    std::string msg = "node " + std::to_string(node.id) + " (" +
                                      node.op + ")";
                    if (!node_errors[pos].empty()) msg += ": " + node_errors[pos];
                    if (report.error.empty()) report.error = msg;
                }
            } else {
                ++report.nodes_executed;
                report.executed_nodes.push_back(node.id);
            }
        }
        ++report.waves_executed;
        if (wave_failed && options.stop_on_error) {
            aborted = true;
        }
    }

    report.ok = (report.nodes_failed == 0) && (report.nodes_executed == n);
    if (!report.ok && report.error.empty()) {
        report.error = "execution failed";
    }
    error = report.error;
    if (report_out) *report_out = report;
    return report.ok;
}

} // namespace runtime
} // namespace qwan
