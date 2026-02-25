"""
╔══════════════════════════════════════════════════════════════╗
║               Q U A N T U M   R A G   E N G I N E           ║
║        Advanced Retrieval Augmented Generation System        ║
║        Metric: Cosine Similarity | Latency: Real-time        ║
╚══════════════════════════════════════════════════════════════╝
"""

import os
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, as_completed
from difflib import SequenceMatcher
import requests
import chromadb
from alchemy_styles import AlchemyStyles

# ────────────────────────────────────────────────
#   CONFIGURATION
# ────────────────────────────────────────────────
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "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")
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_MODEL = os.getenv("GEN_MODEL", "qwen/qwen2.5-7b-instruct")

INITIAL_CANDIDATES = int(os.getenv("RAG_INITIAL_CANDIDATES", "24"))
FINAL_TOP_K = int(os.getenv("RAG_TOP_K", "5"))
PER_VARIANT_MIN = int(os.getenv("RAG_PER_VARIANT_MIN", "6"))

RERANK_MODEL = os.getenv("RERANK_MODEL", "mixedbread-ai/mxbai-rerank-large-v1")
RERANK_BATCH_SIZE = int(os.getenv("RERANK_BATCH_SIZE", "32"))
ENABLE_RERANK = os.getenv("ENABLE_RERANK", "1") == "1"

QUERY_CACHE_SIZE = int(os.getenv("QUERY_CACHE_SIZE", "256"))
QUERY_SIMILARITY_THRESHOLD = float(os.getenv("QUERY_CACHE_SIM", "0.92"))

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CHROMA_DIR = os.path.join(BASE_DIR, "chroma_db")

class QuantumRAG:
    def __init__(self):
        self.client = chromadb.PersistentClient(path=CHROMA_DIR)
        self.collection = self.client.get_collection(name="pdf_documents")
        self.query_expansion_cache = OrderedDict()
        self.reranker = self._init_reranker() if ENABLE_RERANK else None
        self.warmup()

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
        
    def warmup(self):
        """Display collection health and stats."""
        count = self.collection.count()
        results = self.collection.get(include=["metadatas"])
        docs = len(set(m["source_file"] for m in results["metadatas"])) if results["metadatas"] else 0
        metadata = self.collection.metadata or {}
        embedding_model = metadata.get("embedding_model", "unknown")
        AlchemyStyles.info(f"Quantum Vault Synced: {docs} Documents | {count} Neural Chunks | Embeddings: {embedding_model}")

    def log_latency(self, label, duration_ms):
        """Standardized latency logging with high-fidelity visuals."""
        color = AlchemyStyles.MATRIX_GREEN if duration_ms < 500 else AlchemyStyles.GOLDEN_CODE
        if duration_ms > 2000: color = AlchemyStyles.LASER_RED
        
        AlchemyStyles.alchemy_log("TIMER", f"{label.ljust(15)} :: {duration_ms:>7.2f} ms", color)

    def _normalized(self, text):
        return " ".join(text.lower().split())

    def _cache_get(self, query):
        normalized = self._normalized(query)
        if normalized in self.query_expansion_cache:
            self.query_expansion_cache.move_to_end(normalized)
            return self.query_expansion_cache[normalized]

        # Similar-question cache hit (fuzzy)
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
            "X-Title": "Quantum RAG"
        }
        payload = {
            "model": DEFAULT_MODEL,
            # Force small tokens for expansion/reasoning if needed
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt}
            ],
            "temperature": temperature
        }
        resp = requests.post(OPENROUTER_URL, headers=headers, json=payload, timeout=60)
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"].strip()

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
            show_progress_bar=False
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

        # Deduplicate by ID (which isn't returned in query by default, use chunk content + source_file as proxy)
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
            "distances": [[h[2] for h in sorted_hits]]
        }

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
            # Note: Chroma cosine distances are usually 1 - similarity
            similarity = 1.0 - dist
            rerank_score = meta.get("rerank_score")
            suffix = f" | rerank={rerank_score:>6.3f}" if isinstance(rerank_score, (int, float)) else ""
            AlchemyStyles.alchemy_log(
                f"HIT_{i+1}", 
                f"[{similarity:>5.2f}] {meta['source_file']} (chunk {meta['chunk_index']}){suffix}", 
                AlchemyStyles.PURPLE_HAZE
            )

        # 2. Generation
        AlchemyStyles.header("SYNTHESIZING RESPONSE")
        answer = self.generate(user_input, docs)
        
        t_total_end = time.perf_counter()
        total_latency = (t_total_end - t_total_start) * 1000
        
        # 3. Display Result
        print(f"\n{AlchemyStyles.BOLD}{AlchemyStyles.MATRIX_GREEN}RESULT: {AlchemyStyles.RESET}")
        print(f"{answer}\n")
        
        self.log_latency("TOTAL_E2E", total_latency)
        
        return answer

def main():
    AlchemyStyles.start_animation()
    rag = QuantumRAG()
    
    while True:
        try:
            print(f"{AlchemyStyles.NEON_CYAN}┌───[ QUANTUM INPUT ]{AlchemyStyles.RESET}")
            query_text = input(f"{AlchemyStyles.NEON_CYAN}└──> {AlchemyStyles.RESET}").strip()
            
            if query_text.lower() in ["exit", "quit", "bye"]:
                AlchemyStyles.alchemy_log("EXIT", "Shutting down neural link...", AlchemyStyles.LASER_RED)
                break
            
            if not query_text: continue
            
            rag.query(query_text)
            print("─" * 60 + "\n")
            
        except KeyboardInterrupt:
            break
        except Exception as e:
            AlchemyStyles.error(f"Quantum error: {e}")

if __name__ == "__main__":
    main()
