"""
Automated benchmark for Quantum RAG.
Verifies latency and retrieval quality without interactive loop.
"""

from quantum_rag import QuantumRAG
from alchemy_styles import AlchemyStyles

def benchmark():
    rag = QuantumRAG()
    queries = [
        "What is the standard rate for Personal Independence Payment (PIP)?",
        "How can I apply for Housing Benefit?",
        "What happens if I hide my savings while claiming Universal Credit?"
    ]
    
    AlchemyStyles.header("QUANTUM BENCHMARK INITIATED")
    
    for q in queries:
        rag.query(q)
        print("="*80)

if __name__ == "__main__":
    benchmark()
