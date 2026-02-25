"""
Basic benchmark for Quantum RAG system.
"""

from core.rag_engine import QuantumRAG
from utils.styles import AlchemyStyles


def main():
    rag = QuantumRAG()

    queries = [
        "Am I eligible for Universal Credit if I'm a student?",
        "What is PIP and who can claim it?",
        "How much housing benefit can I get in London?",
    ]

    for query in queries:
        AlchemyStyles.header("TEST QUERY")
        rag.query(query)
        print("\n" + "=" * 60 + "\n")


if __name__ == "__main__":
    main()
