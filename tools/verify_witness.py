#!/usr/bin/env python3
"""Independent external verifier for QWAN proof-certificate witnesses.

This checker intentionally shares no code with the C++ runtime. It consumes a
portable JSON witness (qwan-studio reason --proof-json / --export-proof) and
re-derives the quiver schema, semiring why-provenance, cellular-sheaf energy,
and sheaf-Laplacian spectral gap from scratch.

Exit status 0 = verified, 1 = invalid witness, 2 = usage/IO error.
"""
import json
import math
import sys

SCHEMA = {
    ("goal", "Goal", "Goal"),
    ("seed", "Goal", "Concept"),
    ("operator", "Concept", "Concept"),
    ("mentions", "Concept", "Document"),
    ("supports", "Document", "Hypothesis"),
    ("implies", "Concept", "Hypothesis"),
    ("verify", "Hypothesis", "Proof"),
    ("compose", "Proof", "Claim"),
    ("arith", "Constraint", "Claim"),
    ("plan", "Goal", "Plan"),
    ("social", "Goal", "Claim"),
    ("reject", "Goal", "Abstention"),
    ("rule-implies", "Rule", "Hypothesis"),
    ("rule-verify", "Hypothesis", "Proof"),
}
WEIGHTS = (0.40, 0.30, 0.20, 0.10)


def fail(msg):
    print("external: FAILED - " + msg)
    sys.exit(1)


def section_distance(a, b):
    e = 0.0
    for i, w in enumerate(WEIGHTS):
        x = a[i] if i < len(a) else 0.0
        y = b[i] if i < len(b) else 0.0
        d = x - y
        e += w * d * d
    return e


def compute_provenance(nodes, idx, state):
    if state[idx] == 1:
        return "<cycle>"
    if state[idx] == 2:
        return nodes[idx]["provenance"]
    state[idx] = 1
    n = nodes[idx]
    index = {x["id"]: i for i, x in enumerate(nodes)}
    if not n.get("premises"):
        prov = n.get("token") or ("n:" + n["id"])
    else:
        parts = []
        for pid in n["premises"]:
            pi = index.get(pid)
            parts.append("<missing:" + pid + ">" if pi is None
                         else compute_provenance(nodes, pi, state))
        joined = parts[0] if len(parts) == 1 else "(" + " * ".join(parts) + ")"
        tok = n.get("token", "")
        prov = joined if not tok else (tok + " * " + joined)
    state[idx] = 2
    return prov


def compute_energy(nodes, root_id):
    index = {x["id"]: i for i, x in enumerate(nodes)}
    e = 0.0
    for n in nodes:
        sec = n.get("section") or []
        if not sec:
            continue
        for pid in n.get("premises", []):
            p = nodes[index[pid]]
            if p.get("section"):
                e += section_distance(p["section"], sec)
    root = nodes[index[root_id]]
    goal = next((n for n in nodes if n["kind"] == "goal"), None)
    if goal is not None and root.get("section") and goal.get("section"):
        e += section_distance(goal["section"], root["section"])
    return e


def spectral_gap(nodes, root_id, threshold):
    sec_nodes = [n for n in nodes if n.get("section")]
    if len(sec_nodes) < 2:
        return 1.0
    vidx = {n["id"]: i for i, n in enumerate(sec_nodes)}
    m = len(sec_nodes)
    L = [[0.0] * m for _ in range(m)]
    threshold = max(1e-6, threshold)

    def add_edge(a, b):
        if a == b or a not in vidx or b not in vidx:
            return
        na = next(n for n in sec_nodes if n["id"] == a)
        nb = next(n for n in sec_nodes if n["id"] == b)
        dist = section_distance(na["section"], nb["section"])
        agree = max(0.0, 1.0 - dist / threshold)
        if agree <= 1e-12:
            return
        u, v = vidx[a], vidx[b]
        L[u][u] += agree
        L[v][v] += agree
        L[u][v] -= agree
        L[v][u] -= agree

    for n in sec_nodes:
        if not n.get("section"):
            continue
        for pid in n.get("premises", []):
            add_edge(n["id"], pid)
    goal = next((n for n in nodes if n["kind"] == "goal"), None)
    if goal is not None and root_id in vidx and goal["id"] in vidx:
        add_edge(root_id, goal["id"])

    A = [row[:] for row in L]
    for _ in range(64):
        off = sum(A[p][q] * A[p][q] for p in range(m) for q in range(p + 1, m))
        if off < 1e-18:
            break
        for p in range(m):
            for q in range(p + 1, m):
                if abs(A[p][q]) < 1e-14:
                    continue
                theta = (A[q][q] - A[p][p]) / (2.0 * A[p][q])
                t = (1.0 if theta >= 0 else -1.0) / (abs(theta) + math.sqrt(theta * theta + 1.0))
                c = 1.0 / math.sqrt(t * t + 1.0)
                sn = t * c
                for k in range(m):
                    if k == p or k == q:
                        continue
                    akp, akq = A[k][p], A[k][q]
                    A[k][p] = A[p][k] = c * akp - sn * akq
                    A[k][q] = A[q][k] = sn * akp + c * akq
                app, aqq, apq = A[p][p], A[q][q], A[p][q]
                A[p][p] = c * c * app - 2.0 * sn * c * apq + sn * sn * aqq
                A[q][q] = sn * sn * app + 2.0 * sn * c * apq + c * c * aqq
                A[p][q] = A[q][p] = 0.0
    eig = sorted(A[i][i] for i in range(m))
    l2 = eig[1] if m >= 2 else 0.0
    if -1e-9 < l2 < 0:
        l2 = 0.0
    # Depth-normalized Fiedler value (matches the runtime's n/2 scaling).
    return max(0.0, l2) * m / 2.0


def verify(cert):
    nodes = cert.get("nodes", [])
    if not nodes or not cert.get("root"):
        fail("empty certificate or missing root")
    if not cert.get("admitted") and not cert.get("abstained"):
        fail("certificate is neither admitted nor abstained")
    seen = set()
    index = {}
    for i, n in enumerate(nodes):
        nid = n.get("id", "")
        if not nid or nid in seen:
            fail("empty or duplicate node id: %r" % nid)
        seen.add(nid)
        index[nid] = i
        key = (n.get("rel"), n.get("src_type"), n.get("dst_type"))
        if key not in SCHEMA:
            fail("quiver schema violation at %s: %s" % (nid, key))
    state = [0] * len(nodes)
    for i, n in enumerate(nodes):
        for pid in n.get("premises", []):
            if pid not in index:
                fail("missing premise %s of %s" % (pid, n["id"]))
            if index[pid] >= i:
                fail("premise order/cycle violation at %s" % n["id"])
        prov = compute_provenance(nodes, i, state)
        if prov != n.get("provenance", ""):
            fail("provenance mismatch at %s" % n["id"])
    if cert["root"] not in index:
        fail("root node missing")
    energy = compute_energy(nodes, cert["root"])
    if abs(energy - cert.get("consistency_energy", -1)) > 1e-6:
        fail("sheaf energy mismatch (recomputed %.9f)" % energy)
    gap = spectral_gap(nodes, cert["root"], cert.get("consistency_threshold", 0.5))
    if abs(gap - cert.get("spectral_gap_value", -1)) > 1e-6:
        fail("spectral gap mismatch (recomputed %.9f)" % gap)
    root = nodes[index[cert["root"]]]
    if cert["admitted"]:
        if energy > cert.get("consistency_threshold", 0.5):
            fail("admitted proof exceeds energy threshold")
        if gap < cert.get("spectral_gap_threshold", 0.25):
            fail("admitted proof below spectral gap threshold")
        if root["kind"] not in ("claim", "plan", "arithmetic"):
            fail("admitted root has invalid kind %r" % root["kind"])
        if not any(n["kind"] == "goal" and n["rel"] == "goal" for n in nodes):
            fail("admitted proof lacks a Goal root")
    else:
        if root["kind"] != "reject":
            fail("abstained proof root is not a rejection")
        if not cert.get("rejection"):
            fail("abstained proof lacks a rejection reason")
    print("external: verified (%s, %d nodes, energy=%.6g, gap=%.6g)" %
          ("admitted" if cert["admitted"] else "abstained", len(nodes), energy, gap))


def main():
    if len(sys.argv) != 2:
        print("usage: verify_witness.py WITNESS.json", file=sys.stderr)
        return 2
    try:
        with open(sys.argv[1], "r", encoding="utf-8") as f:
            cert = json.load(f)
    except Exception as exc:
        print("external: error reading witness: %s" % exc)
        return 2
    verify(cert)
    return 0


if __name__ == "__main__":
    sys.exit(main())
