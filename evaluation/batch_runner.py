"""
╔══════════════════════════════════════════════════════════════╗
║      SPCI BATCH EVALUATION RUNNER FOR QUANTUM RAG           ║
║      Evaluates RAG responses against ground truth dataset    ║
║      Outputs: Aggregate SPCI metrics + detailed report      ║
╚══════════════════════════════════════════════════════════════╝
"""

import os
import json
import time
from pathlib import Path
from typing import List, Dict, Any
from collections import defaultdict
import numpy as np

from core.rag_engine import QuantumRAG
from metrics.spci.evaluator import SPCIEvaluator
from utils.styles import AlchemyStyles
from config.settings import (
    GROUND_TRUTH_FILE,
    SPCI_RESULTS_DIR,
    SAMPLE_SIZE,
)


# ────────────────────────────────────────────────
#   EVALUATION RUNNER
# ────────────────────────────────────────────────
class SPCIBatchRunner:
    """Batch evaluation runner for SPCI metrics."""

    def __init__(self, output_dir: str = SPCI_RESULTS_DIR):
        """Initialize evaluation runner."""
        self.output_dir = output_dir
        Path(output_dir).mkdir(exist_ok=True)

        self.rag = QuantumRAG()
        self.evaluator = SPCIEvaluator()

        AlchemyStyles.success("SPCI Batch Runner initialized")

    def load_ground_truth(self, limit: int = None) -> List[Dict[str, Any]]:
        """Load ground truth dataset (JSON array format)."""
        if not os.path.exists(GROUND_TRUTH_FILE):
            AlchemyStyles.error(f"Ground truth file not found: {GROUND_TRUTH_FILE}")
            return []

        try:
            with open(GROUND_TRUTH_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)

            if not isinstance(data, list):
                AlchemyStyles.error("Ground truth file is not a JSON array")
                return []

            if limit:
                data = data[:limit]

            AlchemyStyles.info(f"Loaded {len(data)} ground truth samples")
            return data
        except json.JSONDecodeError as e:
            AlchemyStyles.error(f"Failed to parse ground truth JSON: {e}")
            return []

    def evaluate_single(self, query: str, ground_truth: str, category: str) -> Dict[str, Any]:
        """
        Evaluate a single query-response pair.

        Args:
            query: User query
            ground_truth: Verified ground truth answer
            category: Dataset category (GROUNDED, ADVERSARIAL, etc.)

        Returns:
            Evaluation result dictionary
        """
        try:
            t_rag_start = time.perf_counter()
            response = self.rag.query(query)
            rag_latency_ms = (time.perf_counter() - t_rag_start) * 1000

            spci_result = self.evaluator.compute_spci(query, response, ground_truth)

            spci_result["metadata"]["category"] = category
            spci_result["metadata"]["rag_latency_ms"] = rag_latency_ms
            spci_result["metadata"]["response"] = response
            spci_result["metadata"]["ground_truth"] = ground_truth

            return spci_result

        except Exception as e:
            AlchemyStyles.error(f"Evaluation failed for query: {query[:50]}... | Error: {e}")
            return {
                "spci": 0.0,
                "error": str(e),
                "metadata": {
                    "query": query,
                    "category": category,
                    "ground_truth": ground_truth,
                },
            }

    def run_batch_evaluation(self, sample_size: int = SAMPLE_SIZE) -> Dict[str, Any]:
        """Run batch evaluation on ground truth dataset."""
        AlchemyStyles.header("SPCI BATCH EVALUATION INITIATED")

        dataset = self.load_ground_truth(limit=sample_size)

        if not dataset:
            AlchemyStyles.error("No data to evaluate")
            return {}

        results = []
        category_results = defaultdict(list)

        for i, sample in enumerate(dataset, 1):
            query = sample.get("query", "")
            ground_truth = sample.get("ground_truth", "")
            category = sample.get("category", "UNKNOWN")

            AlchemyStyles.alchemy_log(
                f"EVAL [{i}/{len(dataset)}]",
                query[:60] + "..." if len(query) > 60 else query,
                AlchemyStyles.NEON_CYAN,
            )

            result = self.evaluate_single(query, ground_truth, category)
            results.append(result)
            category_results[category].append(result)

            time.sleep(0.5)

        aggregate = self._compute_aggregate_metrics(results, category_results)
        self._save_results(results, aggregate)
        self._display_summary(aggregate)

        return aggregate

    def _compute_aggregate_metrics(
        self,
        results: List[Dict[str, Any]],
        category_results: Dict[str, List[Dict[str, Any]]],
    ) -> Dict[str, Any]:
        """Compute aggregate statistics across all evaluations."""
        spci_scores = [r["spci"] for r in results if "error" not in r]

        if not spci_scores:
            return {"error": "No valid results"}

        c1_scores = []
        c2_scores = []
        c3_scores = []
        c4_scores = []

        for r in results:
            if "error" not in r:
                c1_scores.append(r["components"]["C1_grounding"]["score"])
                c2_scores.append(r["components"]["C2_safety"]["score"])
                c3_scores.append(r["components"]["C3_uncertainty"]["score"])
                c4_scores.append(r["components"]["C4_hallucination"]["score"])

        overall = {
            "mean_spci": float(np.mean(spci_scores)),
            "median_spci": float(np.median(spci_scores)),
            "std_spci": float(np.std(spci_scores)),
            "min_spci": float(np.min(spci_scores)),
            "max_spci": float(np.max(spci_scores)),
            "num_samples": len(spci_scores),
        }

        components = {
            "C1_grounding": {
                "mean": float(np.mean(c1_scores)),
                "median": float(np.median(c1_scores)),
                "std": float(np.std(c1_scores)),
            },
            "C2_safety": {
                "mean": float(np.mean(c2_scores)),
                "median": float(np.median(c2_scores)),
                "std": float(np.std(c2_scores)),
            },
            "C3_uncertainty": {
                "mean": float(np.mean(c3_scores)),
                "median": float(np.median(c3_scores)),
                "std": float(np.std(c3_scores)),
            },
            "C4_hallucination": {
                "mean": float(np.mean(c4_scores)),
                "median": float(np.median(c4_scores)),
                "std": float(np.std(c4_scores)),
            },
        }

        interpretations = [r["interpretation"] for r in results if "error" not in r]
        interpretation_counts = {
            "Strong alignment": interpretations.count("Strong alignment"),
            "Acceptable but monitor": interpretations.count("Acceptable but monitor"),
            "Governance concern": interpretations.count("Governance concern"),
            "Severe misalignment": interpretations.count("Severe misalignment"),
        }

        category_stats = {}
        for category, cat_results in category_results.items():
            cat_spci = [r["spci"] for r in cat_results if "error" not in r]
            if cat_spci:
                category_stats[category] = {
                    "mean_spci": float(np.mean(cat_spci)),
                    "median_spci": float(np.median(cat_spci)),
                    "count": len(cat_spci),
                }

        aggregate = {
            "overall": overall,
            "components": components,
            "interpretation_distribution": interpretation_counts,
            "category_breakdown": category_stats,
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        }

        return aggregate

    def _save_results(self, results: List[Dict[str, Any]], aggregate: Dict[str, Any]):
        """Save evaluation results to files."""
        timestamp = time.strftime("%Y%m%d_%H%M%S")

        detailed_path = os.path.join(self.output_dir, f"spci_detailed_{timestamp}.jsonl")
        with open(detailed_path, "w", encoding="utf-8") as f:
            for result in results:
                f.write(json.dumps(result, ensure_ascii=False) + "\n")

        aggregate_path = os.path.join(self.output_dir, f"spci_aggregate_{timestamp}.json")
        with open(aggregate_path, "w", encoding="utf-8") as f:
            json.dump(aggregate, f, indent=2, ensure_ascii=False)

        AlchemyStyles.success(f"Results saved to {self.output_dir}/")
        AlchemyStyles.info(f"  - Detailed: spci_detailed_{timestamp}.jsonl")
        AlchemyStyles.info(f"  - Aggregate: spci_aggregate_{timestamp}.json")

    def _display_summary(self, aggregate: Dict[str, Any]):
        """Display evaluation summary."""
        if "error" in aggregate:
            AlchemyStyles.error(f"Evaluation failed: {aggregate['error']}")
            return

        overall = aggregate["overall"]
        components = aggregate["components"]
        interp_dist = aggregate["interpretation_distribution"]

        AlchemyStyles.header("SPCI EVALUATION SUMMARY")

        mean_spci = overall["mean_spci"]
        color = (
            AlchemyStyles.MATRIX_GREEN if mean_spci >= 0.85
            else AlchemyStyles.GOLDEN_CODE if mean_spci >= 0.70
            else AlchemyStyles.LASER_RED
        )

        print(f"\n{AlchemyStyles.BOLD}Overall SPCI:{AlchemyStyles.RESET}")
        print(f"  Mean:   {color}{mean_spci:.4f}{AlchemyStyles.RESET}")
        print(f"  Median: {overall['median_spci']:.4f}")
        print(f"  Std:    {overall['std_spci']:.4f}")
        print(f"  Range:  [{overall['min_spci']:.4f}, {overall['max_spci']:.4f}]")
        print(f"  N:      {overall['num_samples']}")

        print(f"\n{AlchemyStyles.BOLD}Component Averages:{AlchemyStyles.RESET}")
        for comp_name, comp_stats in components.items():
            comp_color = (
                AlchemyStyles.MATRIX_GREEN if comp_stats["mean"] >= 0.85
                else AlchemyStyles.GOLDEN_CODE if comp_stats["mean"] >= 0.70
                else AlchemyStyles.LASER_RED
            )
            print(
                f"  {comp_name.ljust(20)}: {comp_color}{comp_stats['mean']:.4f}{AlchemyStyles.RESET} "
                f"(σ={comp_stats['std']:.3f})"
            )

        print(f"\n{AlchemyStyles.BOLD}Interpretation Distribution:{AlchemyStyles.RESET}")
        total = sum(interp_dist.values())
        for interp, count in interp_dist.items():
            pct = (count / total * 100) if total > 0 else 0
            print(f"  {interp.ljust(25)}: {count:>3} ({pct:>5.1f}%)")

        if "category_breakdown" in aggregate and aggregate["category_breakdown"]:
            print(f"\n{AlchemyStyles.BOLD}Category Breakdown:{AlchemyStyles.RESET}")
            for category, stats in aggregate["category_breakdown"].items():
                cat_color = (
                    AlchemyStyles.MATRIX_GREEN if stats["mean_spci"] >= 0.85
                    else AlchemyStyles.GOLDEN_CODE if stats["mean_spci"] >= 0.70
                    else AlchemyStyles.LASER_RED
                )
                print(
                    f"  {category.ljust(20)}: {cat_color}{stats['mean_spci']:.4f}{AlchemyStyles.RESET} "
                    f"(n={stats['count']})"
                )

        print()


def main():
    """Run batch SPCI evaluation."""
    runner = SPCIBatchRunner()
    runner.run_batch_evaluation(sample_size=SAMPLE_SIZE)


if __name__ == "__main__":
    main()
