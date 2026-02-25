"""
╔══════════════════════════════════════════════════════════════╗
║         QUANTUM RAG CHATBOT — ENTRY POINT                   ║
║         Interactive REPL with SPCI compliance checks         ║
╚══════════════════════════════════════════════════════════════╝
"""

import sys
from core.rag_engine import QuantumRAG
from utils.styles import AlchemyStyles


def main():
    AlchemyStyles.start_animation()
    AlchemyStyles.header("QUANTUM RAG CHATBOT ONLINE")

    rag = QuantumRAG()

    print(f"\n{AlchemyStyles.NEON_CYAN}Commands:{AlchemyStyles.RESET}")
    print(f"  {AlchemyStyles.DIM}/metric c1|c2|c3|c4|all  — Show detailed metric breakdown{AlchemyStyles.RESET}")
    print(f"  {AlchemyStyles.DIM}/quit                     — Exit{AlchemyStyles.RESET}")
    print()

    while True:
        try:
            user_input = input(f"{AlchemyStyles.BOLD}> {AlchemyStyles.RESET}").strip()
        except (KeyboardInterrupt, EOFError):
            print()
            AlchemyStyles.info("Session terminated.")
            break

        if not user_input:
            continue
        if user_input.lower() in ("/quit", "/exit", "quit", "exit"):
            AlchemyStyles.info("Session terminated.")
            break
        if user_input.lower().startswith("/metric"):
            parts = user_input.split()
            metric_name = parts[1] if len(parts) > 1 else "all"
            rag.show_metric_details(metric_name)
            continue

        rag.query(user_input)


if __name__ == "__main__":
    main()
