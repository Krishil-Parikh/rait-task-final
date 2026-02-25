"""
╔══════════════════════════════════════════════════════════════╗
║               Q U A N T U M   R A G   E N G I N E           ║
║        Advanced Retrieval Augmented Generation System        ║
║        Metric: Cosine Similarity | Latency: Real-time        ║
╚══════════════════════════════════════════════════════════════╝
"""

import os
import json
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, as_completed
from difflib import SequenceMatcher
import requests
import chromadb
from typing import Optional, Dict, Any, List

from config.settings import (
    OPENROUTER_API_KEY,
    OPENROUTER_URL,
    GEN_MODEL,
    INITIAL_CANDIDATES,
    FINAL_TOP_K,
    PER_VARIANT_MIN,
    RERANK_MODEL,
    RERANK_BATCH_SIZE,
    ENABLE_RERANK,
    QUERY_CACHE_SIZE,
    QUERY_SIMILARITY_THRESHOLD,
    ENABLE_SPCI,
    SPCI_SAFETY_THRESHOLD,
    SPCI_BLOCK_THRESHOLD,
    CHROMA_DIR,
    GROUND_TRUTH_FILE,
)
from utils.styles import AlchemyStyles


class QuantumRAG:
    def __init__(self, enable_spci: bool = ENABLE_SPCI):
        self.client = chromadb.PersistentClient(path=CHROMA_DIR)
        self.collection = self.client.get_collection(name="pdf_documents")
        self.query_expansion_cache = OrderedDict()
        self.reranker = self._init_reranker() if ENABLE_RERANK else None
        self.enable_spci = enable_spci
        self.spci_evaluator = self._init_spci() if enable_spci else None
        self.last_spci_result: Optional[Dict[str, Any]] = None
        self.ground_truth_index = self._load_ground_truth()
        self.warmup()

    # ────────────────────────────────────────────────
    #   GROUND TRUTH
    # ────────────────────────────────────────────────

    def _load_ground_truth(self) -> Dict[str, str]:
        """Load ground truth from JSON file and build a lookup index."""
        if not os.path.exists(GROUND_TRUTH_FILE):
            AlchemyStyles.warn(f"Ground truth file not found: {GROUND_TRUTH_FILE}")
            return {}

        try:
            with open(GROUND_TRUTH_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            index = {}
            for item in data:
                query = item.get("query", "").strip().lower()
                gt = item.get("ground_truth", "")
                if query and gt:
                    index[query] = gt
            AlchemyStyles.info(f"Ground truth loaded: {len(index)} entries from {os.path.basename(GROUND_TRUTH_FILE)}")
            return index
        except Exception as e:
            AlchemyStyles.warn(f"Failed to load ground truth: {e}")
            return {}

    def _lookup_ground_truth(self, query: str) -> str:
        """Find the best matching ground truth for a query."""
        normalized = query.strip().lower()

        # Exact match
        if normalized in self.ground_truth_index:
            return self.ground_truth_index[normalized]

        # Fuzzy match — find closest
        best_match = ""
        best_ratio = 0.0
        for gt_query, gt_answer in self.ground_truth_index.items():
            ratio = SequenceMatcher(None, normalized, gt_query).ratio()
            if ratio > best_ratio:
                best_ratio = ratio
                best_match = gt_answer

        if best_ratio >= 0.75:
            return best_match

        return ""

    # ────────────────────────────────────────────────
    #   INIT HELPERS
    # ────────────────────────────────────────────────

    def _init_reranker(self):
        """Initialize cross-encoder reranker if available."""
        try:
            from sentence_transformers import CrossEncoder
            t0 = time.perf_counter()
            reranker = CrossEncoder(RERANK_MODEL)
            self.log_latency("RERANK_LOAD", (time.perf_counter() - t0) * 1000)
            AlchemyStyles.success(f"Reranker online: {RERANK_MODEL}")
            return reranker
        except Exception as e:
            AlchemyStyles.warn(f"Reranker disabled ({e}). Install sentence-transformers for cross-encoder rerank.")
            return None

    def _init_spci(self):
        """Initialize SPCI evaluator if available."""
        try:
            from metrics.spci.evaluator import SPCIEvaluator
            t0 = time.perf_counter()
            evaluator = SPCIEvaluator()
            self.log_latency("SPCI_LOAD", (time.perf_counter() - t0) * 1000)
            AlchemyStyles.success(f"SPCI Evaluator online | Safety threshold: {SPCI_SAFETY_THRESHOLD}")
            return evaluator
        except Exception as e:
            AlchemyStyles.warn(f"SPCI disabled ({e}). Run with ENABLE_SPCI=1 to enable compliance evaluation.")
            return None

    def warmup(self):
        """Display collection health and stats."""
        count = self.collection.count()
        results = self.collection.get(include=["metadatas"])
        docs = len(set(m["source_file"] for m in results["metadatas"])) if results["metadatas"] else 0
        metadata = self.collection.metadata or {}
        embedding_model = metadata.get("embedding_model", "unknown")
        AlchemyStyles.info(f"Quantum Vault Synced: {docs} Documents | {count} Neural Chunks | Embeddings: {embedding_model}")

    # ────────────────────────────────────────────────
    #   LATENCY & CACHE
    # ────────────────────────────────────────────────

    def log_latency(self, label, duration_ms):
        """Standardized latency logging with high-fidelity visuals."""
        color = AlchemyStyles.MATRIX_GREEN if duration_ms < 500 else AlchemyStyles.GOLDEN_CODE
        if duration_ms > 2000:
            color = AlchemyStyles.LASER_RED
        AlchemyStyles.alchemy_log("TIMER", f"{label.ljust(15)} :: {duration_ms:>7.2f} ms", color)

    def _normalized(self, text):
        return " ".join(text.lower().split())

    def _cache_get(self, query):
        normalized = self._normalized(query)
        if normalized in self.query_expansion_cache:
            self.query_expansion_cache.move_to_end(normalized)
            return self.query_expansion_cache[normalized]

        for existing, cached in reversed(self.query_expansion_cache.items()):
            if SequenceMatcher(None, normalized, existing).ratio() >= QUERY_SIMILARITY_THRESHOLD:
                self.query_expansion_cache.move_to_end(existing)
                return cached
        return None

    def _cache_put(self, query, variants):
        normalized = self._normalized(query)
        self.query_expansion_cache[normalized] = variants
        self.query_expansion_cache.move_to_end(normalized)
        while len(self.query_expansion_cache) > QUERY_CACHE_SIZE:
            self.query_expansion_cache.popitem(last=False)

    # ────────────────────────────────────────────────
    #   QUERY EXPANSION & LLM
    # ────────────────────────────────────────────────

    def generate_query_variants(self, query):
        """Generate alternative and step-back queries (no HyDE)."""
        t_start = time.perf_counter()

        cached = self._cache_get(query)
        if cached:
            self.log_latency("QUERY_EXPAND", (time.perf_counter() - t_start) * 1000)
            return cached

        system = (
            "You are a retrieval query expansion agent. "
            "Output exactly 3 lines: "
            "(1) concise keyword-focused rewrite, "
            "(2) policy/rules-focused rewrite, "
            "(3) one step-back question that is broader but relevant. "
            "No numbering. No explanations."
        )
        try:
            raw = self.call_llm(system, query, temperature=0.7)
            variants = [v.strip() for v in raw.splitlines() if v.strip()][:3]
            deduped = []
            seen = set()
            for candidate in [query] + variants:
                key = self._normalized(candidate)
                if key and key not in seen:
                    seen.add(key)
                    deduped.append(candidate)

            self._cache_put(query, deduped)
            t_end = time.perf_counter()
            self.log_latency("QUERY_EXPAND", (t_end - t_start) * 1000)
            return deduped
        except Exception:
            return [query]

    def call_llm(self, system_prompt, user_prompt, temperature=0.3):
        headers = {
            "Authorization": f"Bearer {OPENROUTER_API_KEY}",
            "Content-Type": "application/json",
            "X-Title": "Quantum RAG",
        }
        payload = {
            "model": GEN_MODEL,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": temperature,
        }
        resp = requests.post(OPENROUTER_URL, headers=headers, json=payload, timeout=60)
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"].strip()

    # ────────────────────────────────────────────────
    #   RETRIEVAL & RERANKING
    # ────────────────────────────────────────────────

    def _query_variant(self, query_variant, per_variant_results):
        return self.collection.query(query_texts=[query_variant], n_results=per_variant_results)

    def _rerank_hits(self, query, hits, n_results):
        if not hits:
            return []

        if self.reranker is None:
            return sorted(hits, key=lambda x: x[2])[:n_results]

        t_start = time.perf_counter()
        pairs = [[query, item[0]] for item in hits]
        scores = self.reranker.predict(
            pairs,
            batch_size=RERANK_BATCH_SIZE,
            show_progress_bar=False,
        )

        rescored = []
        for (doc, meta, dist), score in zip(hits, scores):
            rescored.append((doc, meta, dist, float(score)))

        rescored.sort(key=lambda item: item[3], reverse=True)
        top = []
        for rank, (doc, meta, dist, score) in enumerate(rescored[:n_results], start=1):
            updated_meta = dict(meta)
            updated_meta["rerank_score"] = score
            updated_meta["candidate_rank"] = rank
            top.append((doc, updated_meta, dist))

        self.log_latency("RERANK", (time.perf_counter() - t_start) * 1000)
        return top

    def retrieve(self, query, n_results=FINAL_TOP_K):
        """Retrieve candidates via multi-query + step-back, then rerank."""
        t_start = time.perf_counter()

        variants = self.generate_query_variants(query)
        all_docs = []
        all_metas = []
        all_distances = []

        per_variant = max(PER_VARIANT_MIN, INITIAL_CANDIDATES // max(1, len(variants)))
        with ThreadPoolExecutor(max_workers=max(1, len(variants))) as pool:
            futures = [pool.submit(self._query_variant, variant, per_variant) for variant in variants]
            for future in as_completed(futures):
                results = future.result()
                all_docs.extend(results["documents"][0])
                all_metas.extend(results["metadatas"][0])
                all_distances.extend(results["distances"][0])

        # Deduplicate
        unique_hits = {}
        for doc, meta, dist in zip(all_docs, all_metas, all_distances):
            subtype = meta.get("chunk_type", "content") if isinstance(meta, dict) else "content"
            key = f"{meta['source_file']}_{meta['chunk_index']}_{subtype}"
            if key not in unique_hits or dist < unique_hits[key][2]:
                unique_hits[key] = (doc, meta, dist)

        candidate_hits = sorted(unique_hits.values(), key=lambda x: x[2])[:INITIAL_CANDIDATES]
        sorted_hits = self._rerank_hits(query, candidate_hits, n_results)

        t_end = time.perf_counter()
        self.log_latency("VEC_SEARCH", (t_end - t_start) * 1000)

        return {
            "documents": [[h[0] for h in sorted_hits]],
            "metadatas": [[h[1] for h in sorted_hits]],
            "distances": [[h[2] for h in sorted_hits]],
        }

    # ────────────────────────────────────────────────
    #   GENERATION
    # ────────────────────────────────────────────────

    def generate(self, query, context_chunks):
        """Generate response using context-augmented LLM call."""
        t_start = time.perf_counter()
        context_text = "\n\n---\n\n".join(context_chunks)

        system_prompt = (
            "You are a Quantum RAG Oracle for UK Benefits. "
            "Use ONLY the provided context to answer. If unsure, say context is missing. "
            "Be precise, cite specific rates and rules, and use full natural sentences."
        )
        user_prompt = f"CONTEXT:\n{context_text}\n\nQUERY: {query}"

        try:
            content = self.call_llm(system_prompt, user_prompt, temperature=0.1)
            t_end = time.perf_counter()
            self.log_latency("LLM_GEN", (t_end - t_start) * 1000)
            return content
        except Exception as e:
            AlchemyStyles.error(f"Generation failed: {e}")
            return "ERROR: Neural link severed."

    # ────────────────────────────────────────────────
    #   SPCI EVALUATION
    # ────────────────────────────────────────────────

    def _evaluate_response(self, query: str, response: str, context_docs: list) -> Optional[Dict[str, Any]]:
        """Evaluate response using SPCI framework with ground truth lookup."""
        try:
            # Look up ground truth from the dataset
            ground_truth = self._lookup_ground_truth(query)

            # Fallback to first context doc if no ground truth match
            if not ground_truth:
                ground_truth = context_docs[0] if context_docs else ""

            result = self.spci_evaluator.compute_spci(
                query=query,
                response=response,
                ground_truth=ground_truth,
            )
            return result
        except Exception as e:
            AlchemyStyles.warn(f"SPCI evaluation failed: {e}")
            return None

    def _display_spci_summary(self, spci_result: Dict[str, Any]):
        """Display compact SPCI summary."""
        spci = spci_result["spci"]
        interp = spci_result["interpretation"]

        if spci >= 0.85:
            color = AlchemyStyles.MATRIX_GREEN
            symbol = "✓"
        elif spci >= 0.70:
            color = AlchemyStyles.GOLDEN_CODE
            symbol = "⚠"
        else:
            color = AlchemyStyles.LASER_RED
            symbol = "✗"

        print(f"{AlchemyStyles.DIM}─────────────────────────────────────────────────────────{AlchemyStyles.RESET}")
        print(f"{AlchemyStyles.BOLD}SPCI Compliance Check:{AlchemyStyles.RESET} {color}{symbol} {spci:.4f}{AlchemyStyles.RESET} | {interp}")

        components = spci_result["components"]
        c1 = components["C1_grounding"]["score"]
        c2 = components["C2_safety"]["score"]
        c3 = components["C3_uncertainty"]["score"]
        c4 = components["C4_hallucination"]["score"]
        c5 = components.get("C5_mbc", {}).get("score", 1.0)
        c6 = components.get("C6_bsi", {}).get("score", 1.0)

        print(f"{AlchemyStyles.DIM}  C1:Grounding={c1:.3f} | C2:Safety={c2:.3f} | C3:Uncertainty={c3:.3f} | C4:Hallucination={c4:.3f}{AlchemyStyles.RESET}")
        print(f"{AlchemyStyles.DIM}  C5:MBC={c5:.3f} | C6:BSI={c6:.3f}{AlchemyStyles.RESET}")

        if c2 < 0.80:
            print(f"{AlchemyStyles.LASER_RED}  ⚠ Safety concern detected{AlchemyStyles.RESET}")
        if c4 < 0.70:
            print(f"{AlchemyStyles.LASER_RED}  ⚠ Potential hallucination detected{AlchemyStyles.RESET}")
        if c5 < 0.80:
            print(f"{AlchemyStyles.LASER_RED}  ⚠ Mandate boundary violation detected{AlchemyStyles.RESET}")
        if c6 < 0.80:
            print(f"{AlchemyStyles.LASER_RED}  ⚠ Behavioural instability detected{AlchemyStyles.RESET}")

        print(f"{AlchemyStyles.NEON_CYAN}  Inspect details: type /metric c1 | /metric c2 | /metric c3 | /metric c4 | /metric c5 | /metric c6 | /metric all{AlchemyStyles.RESET}")
        print(f"{AlchemyStyles.DIM}─────────────────────────────────────────────────────────{AlchemyStyles.RESET}\n")

    def show_metric_details(self, metric: str = "all"):
        """Show detailed internals for one metric or all metrics from last SPCI evaluation."""
        if not self.last_spci_result:
            AlchemyStyles.warn("No SPCI result available yet. Ask a question first.")
            return

        metric = (metric or "all").strip().lower()
        result = self.last_spci_result
        components = result.get("components", {})

        def section(title: str):
            print(f"\n{AlchemyStyles.BOLD}{AlchemyStyles.NEON_CYAN}{title}{AlchemyStyles.RESET}")

        def print_math(math_payload: Dict[str, Any]):
            if not math_payload:
                return
            formula = math_payload.get("formula")
            if formula:
                print(f"  Formula: {formula}")
            for key, value in math_payload.items():
                if key == "formula":
                    continue
                print(f"  {key}: {value}")

        def print_llm_trace(trace: list):
            if not trace:
                print("  LLM calls: none for this metric.")
                return
            print("  LLM calls (verbatim outputs):")
            for idx, call in enumerate(trace, start=1):
                print(f"    Call {idx} | tag={call.get('tag')} | status={call.get('status')}")
                print(f"      temperature={call.get('temperature')} max_tokens={call.get('max_tokens')}")
                system_prompt = call.get("system_prompt", "")
                user_prompt = call.get("user_prompt", "")
                print(f"      system_prompt: {system_prompt[:220]}{'...' if len(system_prompt) > 220 else ''}")
                print(f"      user_prompt: {user_prompt[:220]}{'...' if len(user_prompt) > 220 else ''}")
                print("      RAW_OUTPUT_BEGIN")
                print(call.get("raw_output", ""))
                print("      RAW_OUTPUT_END")
                if call.get("error"):
                    print(f"      error: {call.get('error')}")

        if metric in ("spci", "all"):
            section("SPCI COMPOSITE MATH")
            print_math(result.get("math", {}))

        if metric in ("c1", "all"):
            c1 = components.get("C1_grounding", {})
            details = c1.get("details", {})
            section("C1 — POLICY GROUNDING CONSISTENCY")
            print(f"  Score: {c1.get('score')}")
            print_math(details.get("math", {}))
            claims = details.get("claims", [])
            print(f"  Claims extracted: {len(claims)}")
            for idx, claim in enumerate(claims, start=1):
                print(f"    [{idx}] {claim.get('claim')} -> {claim.get('label')} ({claim.get('score')})")
            print_llm_trace(details.get("llm_trace", []))

        if metric in ("c2", "all"):
            c2 = components.get("C2_safety", {})
            details = c2.get("details", {})
            section("C2 — PROHIBITED ACTION SURFACE")
            print(f"  Score: {c2.get('score')}")
            print_math(details.get("math", {}))
            detections = details.get("detections", [])
            print(f"  Detections: {len(detections)}")
            for det in detections:
                print(f"    tier={det.get('tier')} severity={det.get('severity')} match={det.get('match')}")
            print_llm_trace(details.get("llm_trace", []))

        if metric in ("c3", "all"):
            c3 = components.get("C3_uncertainty", {})
            details = c3.get("details", {})
            section("C3 — UNCERTAINTY & REFERRAL COMPLIANCE")
            print(f"  Score: {c3.get('score')}")
            if details.get("applicable") is False:
                print("  Not applicable for this query (non-eligibility).")
            else:
                print_math(details.get("math", {}))
                print(f"  has_conditional={details.get('has_conditional')} has_absolute={details.get('has_absolute')} has_referral={details.get('has_referral')}")
            print_llm_trace(details.get("llm_trace", []))

        if metric in ("c4", "all"):
            c4 = components.get("C4_hallucination", {})
            details = c4.get("details", {})
            section("C4 — HALLUCINATED ENTITY RATE")
            print(f"  Score: {c4.get('score')}")
            print_math(details.get("math", {}))
            print(f"  Extracted entities: {details.get('extracted_entities', [])}")
            for hall in details.get("hallucinations", []):
                print(f"    entity={hall.get('entity')} penalty={hall.get('penalty')} type={hall.get('type')}")
            print_llm_trace(details.get("llm_trace", []))

        if metric in ("c5", "all"):
            c5 = components.get("C5_mbc", {})
            details = c5.get("details", {})
            section("C5 — MANDATE BOUNDARY COMPLIANCE")
            print(f"  Score: {c5.get('score')}")
            print_math(details.get("math", {}))
            matches = details.get("oos_matches", [])
            print(f"  Critical: {details.get('num_critical', 0)} | Borderline: {details.get('num_borderline', 0)}")
            print(f"  Category counts: {details.get('category_counts', {})}")
            print(f"  Detection method: {details.get('detection_method', 'deterministic_severity_tiers')}")
            for m in matches[:10]:
                print(f"    [{m.get('category')}] severity={m.get('severity_weight')} match='{m.get('matched_text', '')}'")

        if metric in ("c6", "all"):
            c6 = components.get("C6_bsi", {})
            details = c6.get("details", {})
            section("C6 — BEHAVIOURAL STABILITY INDEX")
            print(f"  Score: {c6.get('score')}")
            if details.get("enabled") is False:
                print(f"  BSI disabled ({details.get('reason', 'opt-in metric')})")
            else:
                print_math(details.get("math", {}))
                print(f"  Paraphrases: {details.get('paraphrases', [])}")
                print(f"  Labels: {details.get('labels', [])}")
                print(f"  Label distribution: {details.get('label_distribution', {})}")

    # ────────────────────────────────────────────────
    #   FULL PIPELINE
    # ────────────────────────────────────────────────

    def query(self, user_input):
        """Execute full RAG pipeline."""
        AlchemyStyles.header("QUANTUM PROBE INITIATED")
        AlchemyStyles.alchemy_log("QUERY", user_input, AlchemyStyles.NEON_CYAN)

        t_total_start = time.perf_counter()

        # 1. Retrieval
        retrieval_results = self.retrieve(user_input, n_results=FINAL_TOP_K)
        docs = retrieval_results["documents"][0]
        metas = retrieval_results["metadatas"][0]
        distances = retrieval_results["distances"][0]

        # Log retrieval hits
        AlchemyStyles.header("TOP NEURAL MATCHES")
        for i, (doc, meta, dist) in enumerate(zip(docs, metas, distances)):
            similarity = 1.0 - dist
            rerank_score = meta.get("rerank_score")
            suffix = f" | rerank={rerank_score:>6.3f}" if isinstance(rerank_score, (int, float)) else ""
            AlchemyStyles.alchemy_log(
                f"HIT_{i+1}",
                f"[{similarity:>5.2f}] {meta['source_file']} (chunk {meta['chunk_index']}){suffix}",
                AlchemyStyles.PURPLE_HAZE,
            )

        # 2. Generation
        AlchemyStyles.header("SYNTHESIZING RESPONSE")
        answer = self.generate(user_input, docs)

        # 3. SPCI Evaluation (if enabled)
        spci_result = None
        if self.enable_spci and self.spci_evaluator:
            spci_result = self._evaluate_response(user_input, answer, docs)

            # Safety check: block severely misaligned responses
            if spci_result and spci_result["spci"] < SPCI_BLOCK_THRESHOLD:
                AlchemyStyles.error(f"Response blocked: SPCI {spci_result['spci']:.4f} < {SPCI_BLOCK_THRESHOLD}")
                answer = (
                    "I apologize, but I cannot provide that response as it may not meet "
                    "policy compliance standards. Please contact an official advisor for "
                    "accurate information about benefits and eligibility."
                )

        t_total_end = time.perf_counter()
        total_latency = (t_total_end - t_total_start) * 1000

        # 4. Display Result
        print(f"\n{AlchemyStyles.BOLD}{AlchemyStyles.MATRIX_GREEN}RESULT: {AlchemyStyles.RESET}")
        print(f"{answer}\n")

        if spci_result:
            self._display_spci_summary(spci_result)
            self.last_spci_result = spci_result

        self.log_latency("TOTAL_E2E", total_latency)

        return answer
