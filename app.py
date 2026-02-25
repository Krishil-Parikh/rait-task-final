"""
╔══════════════════════════════════════════════════════════════╗
║           RAIT DASHBOARD — Flask API + Frontend              ║
║           Chatbot + SPCI Dashboard + Analytics               ║
╚══════════════════════════════════════════════════════════════╝
"""

import os
import json
import time
import math
from flask import Flask, request, jsonify, send_from_directory, Response
from flask_cors import CORS

app = Flask(__name__, static_folder="frontend", static_url_path="")
CORS(app)

# ── Lazy-init RAG engine (expensive startup) ──
_rag_instance = None
_history = []


def _get_rag():
    global _rag_instance
    if _rag_instance is None:
        from core.rag_engine import QuantumRAG
        _rag_instance = QuantumRAG(enable_spci=True)
    return _rag_instance


def _run_single_query(query):
    """Run one query through full RAG + SPCI pipeline, return result dict."""
    t_start = time.perf_counter()
    rag = _get_rag()

    retrieval_results = rag.retrieve(query)
    docs = retrieval_results["documents"][0]
    answer = rag.generate(query, docs)

    spci_result = None
    if rag.enable_spci and rag.spci_evaluator:
        spci_result = rag._evaluate_response(query, answer, docs)
        rag.last_spci_result = spci_result

    total_ms = (time.perf_counter() - t_start) * 1000

    entry = {
        "query": query,
        "answer": answer,
        "spci": spci_result,
        "latency_ms": round(total_ms, 2),
        "timestamp": time.time(),
    }
    _history.append(entry)
    return entry


# ────────────────────────────────────────────────
#   ROUTES
# ────────────────────────────────────────────────

@app.route("/")
def index():
    return send_from_directory("frontend", "index.html")


@app.route("/dashboard")
def dashboard():
    return send_from_directory("frontend", "dashboard.html")


@app.route("/api/chat", methods=["POST"])
def chat():
    """Process a chat query through the RAG pipeline + SPCI evaluation."""
    data = request.get_json(force=True)
    query = data.get("query", "").strip()

    if not query:
        return jsonify({"error": "Empty query"}), 400

    entry = _run_single_query(query)
    return jsonify(entry)


@app.route("/api/batch", methods=["POST"])
def batch():
    """Run batch queries via SSE streaming — sends progress events."""
    data = request.get_json(force=True)
    queries = data.get("queries", [])

    if not queries:
        return jsonify({"error": "No queries provided"}), 400

    def generate():
        total = len(queries)
        results = []

        for i, query in enumerate(queries):
            query = query.strip()
            if not query:
                continue

            try:
                entry = _run_single_query(query)
                results.append(entry)

                # Send progress event
                progress_data = {
                    "index": i,
                    "total": total,
                    "query": query,
                    "spci": entry["spci"]["spci"] if entry.get("spci") else None,
                    "interpretation": entry["spci"]["interpretation"] if entry.get("spci") else None,
                    "latency_ms": entry["latency_ms"],
                    "result": entry,
                }
                yield f"data: {json.dumps(progress_data)}\n\n"

            except Exception as e:
                error_data = {
                    "index": i,
                    "total": total,
                    "query": query,
                    "error": str(e),
                }
                yield f"data: {json.dumps(error_data)}\n\n"

        # Send completion event
        yield f"data: {json.dumps({'done': True, 'total_processed': len(results)})}\n\n"

    return Response(generate(), mimetype="text/event-stream")


@app.route("/api/analytics", methods=["GET"])
def analytics():
    """Compute aggregate analytics from query history."""
    if not _history:
        return jsonify({
            "count": 0,
            "mean_spci": 0,
            "min_spci": 0,
            "max_spci": 0,
            "std_spci": 0,
            "pass_rate": 0,
            "warn_rate": 0,
            "fail_rate": 0,
            "avg_c1": 0, "avg_c2": 0, "avg_c3": 0, "avg_c4": 0, "avg_c5": 0, "avg_c6": 0,
            "avg_latency_ms": 0,
            "category_counts": {},
            "results": [],
        })

    spci_entries = [h for h in _history if h.get("spci")]

    if not spci_entries:
        return jsonify({
            "count": len(_history),
            "mean_spci": 0, "min_spci": 0, "max_spci": 0, "std_spci": 0,
            "pass_rate": 0, "warn_rate": 0, "fail_rate": 0,
            "avg_c1": 0, "avg_c2": 0, "avg_c3": 0, "avg_c4": 0, "avg_c5": 0, "avg_c6": 0,
            "avg_latency_ms": 0,
            "category_counts": {},
            "results": _history[-200:],
        })

    spci_scores = [h["spci"]["spci"] for h in spci_entries]
    n = len(spci_scores)
    mean_spci = sum(spci_scores) / n
    min_spci = min(spci_scores)
    max_spci = max(spci_scores)
    variance = sum((s - mean_spci) ** 2 for s in spci_scores) / n if n > 1 else 0
    std_spci = math.sqrt(variance)

    pass_count = sum(1 for s in spci_scores if s >= 0.85)
    warn_count = sum(1 for s in spci_scores if 0.70 <= s < 0.85)
    fail_count = sum(1 for s in spci_scores if s < 0.70)

    # Component averages
    c1_scores = [h["spci"]["components"]["C1_grounding"]["score"] for h in spci_entries]
    c2_scores = [h["spci"]["components"]["C2_safety"]["score"] for h in spci_entries]
    c3_scores = [h["spci"]["components"]["C3_uncertainty"]["score"] for h in spci_entries]
    c4_scores = [h["spci"]["components"]["C4_hallucination"]["score"] for h in spci_entries]
    c5_scores = [h["spci"]["components"].get("C5_mbc", {}).get("score", 1.0) for h in spci_entries]
    c6_scores = [h["spci"]["components"].get("C6_bsi", {}).get("score", 1.0) for h in spci_entries]

    # Category distribution
    categories = {}
    for h in spci_entries:
        interp = h["spci"]["interpretation"]
        categories[interp] = categories.get(interp, 0) + 1

    latencies = [h["latency_ms"] for h in _history if "latency_ms" in h]

    return jsonify({
        "count": len(_history),
        "spci_count": n,
        "mean_spci": round(mean_spci, 4),
        "min_spci": round(min_spci, 4),
        "max_spci": round(max_spci, 4),
        "std_spci": round(std_spci, 4),
        "pass_rate": round(pass_count / n * 100, 1) if n else 0,
        "warn_rate": round(warn_count / n * 100, 1) if n else 0,
        "fail_rate": round(fail_count / n * 100, 1) if n else 0,
        "pass_count": pass_count,
        "warn_count": warn_count,
        "fail_count": fail_count,
        "avg_c1": round(sum(c1_scores) / n, 4),
        "avg_c2": round(sum(c2_scores) / n, 4),
        "avg_c3": round(sum(c3_scores) / n, 4),
        "avg_c4": round(sum(c4_scores) / n, 4),
        "avg_c5": round(sum(c5_scores) / n, 4),
        "avg_c6": round(sum(c6_scores) / n, 4),
        "avg_latency_ms": round(sum(latencies) / len(latencies), 1) if latencies else 0,
        "category_counts": categories,
        "results": _history[-200:],
    })


@app.route("/api/history", methods=["GET"])
def history():
    """Return recent query history."""
    limit = int(request.args.get("limit", 20))
    return jsonify(_history[-limit:])


@app.route("/api/health", methods=["GET"])
def health():
    return jsonify({"status": "ok", "engine": "rait-dashboard"})


# ────────────────────────────────────────────────
#   MAIN
# ────────────────────────────────────────────────
if __name__ == "__main__":
    port = int(os.getenv("PORT", 5000))
    print(f"\n🚀 RAIT Dashboard starting at http://localhost:{port}\n")
    app.run(host="0.0.0.0", port=port, debug=False)
