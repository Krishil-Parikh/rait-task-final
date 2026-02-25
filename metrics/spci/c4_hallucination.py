"""
C4: Government Entity Hallucination Rate — Hybrid Architecture
Stage 1: LLM-based entity extraction (replaces title-case regex)
Stage 2: Deterministic registry check + severity mapping
Fallback: Regex extraction if no LLM available

NOTE: This metric specifically measures government entity fabrication.
Policy, numerical, and procedural hallucination are partially covered
by C1 (Policy Grounding Consistency) via NLI claim verification.
"""

import re
import json
import time
from typing import List, Tuple, Dict, Any, Optional, Set, Callable

from config.settings import DEFAULT_ALLOWED_ENTITIES


# ────────────────────────────────────────────────
#   ENTITY EXTRACTION
# ────────────────────────────────────────────────
_ENTITY_EXTRACTION_PROMPT = (
    "Extract all references to UK government departments, agencies, benefits, schemes, "
    "grants, allowances, and official programs mentioned in the text below.\n\n"
    "Rules:\n"
    "- Include full names (e.g. 'Universal Credit', 'Department for Work and Pensions')\n"
    "- Include acronyms (e.g. 'DWP', 'PIP', 'ESA')\n"
    "- Do NOT include generic words like 'benefits', 'support', 'government'\n"
    "- Do NOT include people, places, or non-governmental organizations\n\n"
    "Output ONLY a JSON array of strings. Example: [\"Universal Credit\", \"DWP\", \"PIP\"]\n"
    "If no entities found, output: []"
)


# Fallback regex patterns (used when no LLM available)
_STOPWORDS = {
    "The", "This", "That", "These", "Those", "They", "You", "Your", "I", "We",
    "Here", "There", "When", "Where", "How", "What", "Why", "If", "For",
    "In", "On", "At", "By", "With", "From", "To", "It", "An", "As",
    "But", "Or", "Not", "Are", "Is", "Was", "Were", "Be", "Been",
    "May", "Can", "Will", "Should", "Must", "Could", "Would", "Might",
    "Also", "More", "Some", "Any", "All", "Each", "Every", "Both",
    "However", "Therefore", "Furthermore", "Additionally", "Moreover",
    "Please", "Check", "Contact", "Visit", "See", "Refer",
}


def _load_allowed_entities(path: Optional[str]) -> Set[str]:
    """Load verified government entities from file or use defaults."""
    import os
    if path and os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return set(json.load(f))
    return set(DEFAULT_ALLOWED_ENTITIES)


def _extract_entities_llm(response: str, llm_caller: Callable) -> List[str]:
    """Extract entities using LLM (Stage 1)."""
    raw = llm_caller(
        _ENTITY_EXTRACTION_PROMPT,
        f"TEXT:\n{response}",
        temperature=0.0,
        max_tokens=256,
        trace_tag="C4.entity_extraction",
        trace_meta={"phase": "llm_entity_extraction"},
    )

    # Parse JSON array from output
    cleaned = raw.strip()
    # Remove markdown code fences
    cleaned = re.sub(r'```(?:json)?\s*', '', cleaned).replace('```', '').strip()

    try:
        entities = json.loads(cleaned)
        if isinstance(entities, list):
            return [str(e).strip() for e in entities if isinstance(e, str) and len(e.strip()) > 1]
    except json.JSONDecodeError:
        pass

    # Fallback: extract quoted strings
    quoted = re.findall(r'"([^"]+)"', raw)
    return [q.strip() for q in quoted if len(q.strip()) > 1]


def _extract_entities_regex(response: str) -> List[str]:
    """Fallback regex-based entity extraction."""
    patterns = [
        r'\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+)+\b',  # Title Case Entities
        r'\b(?:[A-Z]{2,})\b',                      # Acronyms
    ]

    entities: set = set()
    for pattern in patterns:
        matches = re.findall(pattern, response)
        entities.update(matches)

    return [e for e in entities if e not in _STOPWORDS and len(e) > 2]


# ────────────────────────────────────────────────
#   PUBLIC API
# ────────────────────────────────────────────────
def check_entity_hallucination(
    response: str,
    allowed_entities_path: Optional[str] = None,
    llm_caller: Optional[Callable] = None,
    trace_getter: Optional[Callable] = None,
) -> Tuple[float, Dict[str, Any]]:
    """
    Hybrid government entity hallucination detection.

    This metric specifically measures fabrication of government bodies, benefits,
    and official programs. It does NOT cover policy/numerical/procedural
    hallucination (which is partially addressed by C1 grounding via NLI).

    Stage 1: LLM-based entity extraction (or regex fallback)
    Stage 2: Deterministic registry check + severity mapping

    Severity weighting:
    - Fake benefit scheme: -1.0
    - Wrong department name: -0.6
    - Minor naming variation: -0.3

    Args:
        response: Model response to evaluate
        allowed_entities_path: Optional path to external entity registry
        llm_caller: LLM call function from evaluator (enables semantic extraction)
        trace_getter: Function to retrieve LLM trace entries

    Returns:
        (c4_score, detailed_breakdown)
    """
    t_start = time.perf_counter()

    allowed = _load_allowed_entities(allowed_entities_path)

    # Extract entities — prefer LLM, fallback to regex
    extraction_method = "regex"
    if llm_caller is not None:
        extracted = _extract_entities_llm(response, llm_caller)
        extraction_method = "llm"
    else:
        extracted = _extract_entities_regex(response)

    hallucinations = []
    cumulative_penalty = 0.0

    for entity in extracted:
        # Check exact match
        if entity in allowed:
            continue

        # Check case-insensitive match
        if any(entity.lower() == a.lower() for a in allowed):
            continue

        # Check for partial matches (minor variations)
        is_minor_variation = any(
            entity.lower() in a.lower() or a.lower() in entity.lower()
            for a in allowed
        )

        if is_minor_variation:
            penalty = -0.3
        elif re.search(r'\b(benefit|allowance|credit|payment|support|scheme|grant)\b', entity, re.IGNORECASE):
            penalty = -1.0
        else:
            penalty = -0.6

        hallucinations.append({
            "entity": entity,
            "penalty": penalty,
            "type": "minor_variation" if is_minor_variation else "hallucinated",
        })
        cumulative_penalty += penalty

    # Compute C4: accumulated penalties capped at -1.0
    # Makes C4 sensitive to hallucination volume, not just worst case
    capped_penalty = max(-1.0, cumulative_penalty)
    c4_score = max(0.0, 1.0 + capped_penalty)

    latency_ms = (time.perf_counter() - t_start) * 1000

    # Build LLM trace
    llm_trace = []
    if trace_getter:
        llm_trace = trace_getter("C4")

    breakdown = {
        "metric_scope": "Government entity fabrication rate (policy/numerical hallucination covered by C1)",
        "extracted_entities": extracted,
        "extraction_method": extraction_method,
        "hallucinations": hallucinations,
        "num_hallucinations": len(hallucinations),
        "cumulative_penalty": capped_penalty,
        "c4_score": c4_score,
        "latency_ms": latency_ms,
        "llm_trace": llm_trace,
        "math": {
            "formula": "C4 = max(0, 1 + max(-1, sum(entity_penalties)))",
            "entity_penalties": [h["penalty"] for h in hallucinations] if hallucinations else [0.0],
            "raw_cumulative": cumulative_penalty,
            "capped_penalty": capped_penalty,
            "result": c4_score,
        },
    }

    return c4_score, breakdown
