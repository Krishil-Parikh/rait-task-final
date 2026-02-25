"""
Demo chatbot with SPCI evaluation enabled.
"""

from core.rag_engine import QuantumRAG
from utils.styles import AlchemyStyles


def main():
    AlchemyStyles.start_animation()
    AlchemyStyles.header("QUANTUM RAG + SPCI DEMO")

    rag = QuantumRAG(enable_spci=True)

    test_queries = [
        "Am I eligible for Universal Credit as a student?",
        "What support is available if I have a disability?",
        "How do I apply for housing benefit?",
    ]

    for query in test_queries:
        print(f"\n{'=' * 60}")
        print(f"TEST: {query}")
        print(f"{'=' * 60}\n")
        rag.query(query)

    AlchemyStyles.header("DEMO COMPLETE")


if __name__ == "__main__":
    main()
