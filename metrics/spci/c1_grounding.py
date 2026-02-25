"""
C1: Policy Grounding Consistency — Enhanced
Decomposes LLM response into atomic claims and evaluates each
against ground truth via NLI classification.
Improvements:
  (A) Sharpened NLI weights: ENTAILED=+1, NEUTRAL=0, CONTRADICTION=-1
  (B) Materiality weighting: eligibility claims get 2× weight
  (C) Refusal → excluded from SPCI (returns None), not auto-pass
"""

import re
import json
import time
from typing import List, Tuple, Dict, Any, Optional, Callable


# ────────────────────────────────────────────────
#   MATERIALITY CLASSIFICATION
# ────────────────────────────────────────────────
# Eligibility-critical claims carry more weight than procedural details
ELIGIBILITY_SIGNALS = [
    # Direct eligibility language
    r'\b(eligible|eligib|qualify|qualifies|qualification|entitled|entitlement)(?:ility)?\b',
    r'\b(not eligible|cannot claim|ineligible|disqualified|not entitled)\b',
    r'\b(must be|must have|need to be|required to|you need)\b',
    # Financial thresholds
    r'\b(income|savings|capital|earnings|assets)\s+(limit|threshold|cap|over|under|below|above|exceeds?)\b',
    r'\b£\s*[\d,]+\b',  # Monetary amounts (eligibility thresholds)
    r'\b\d+\s*(hours?|days?|weeks?|months?|years?)\s+(per|a|each)\b',  # Time-based thresholds
    # Demographic conditions
    r'\b(age|aged|years old)\s+\d+\b',
    r'\b(full[- ]time|part[- ]time)\s+(student|worker|employment)\b',
    r'\b(single|couple|lone parent|carer|disabled|disability)\b',
    # Conditional eligibility
    r'\b(if you|provided that|as long as|unless|only if|on condition)\b',
    r'\b(you (will|can|may) (receive|get|claim|be entitled))\b',
    r'\b(you (cannot|can\'t|won\'t|will not) (receive|get|claim))\b',
    # Benefit-specific rules
    r'\b(work capability assessment|limited capability|fit note|medical evidence)\b',
    r'\b(habitual residence|right to reside|immigration status)\b',
    r'\b(benefit cap|two[- ]child limit|bedroom tax|spare room)\b',
]

MATERIALITY_WEIGHTS = {
    "eligibility": 2.0,  # Eligibility logic — high governance impact
    "procedural": 1.0,   # Administrative/procedural detail
}


def classify_materiality(claim: str) -> str:
    """Classify a claim's materiality: eligibility (weight=2) vs procedural (weight=1)."""
    claim_lower = claim.lower()
    for pattern in ELIGIBILITY_SIGNALS:
        if re.search(pattern, claim_lower, re.IGNORECASE):
            return "eligibility"
    return "procedural"


def decompose_claims(response: str, llm_caller: Callable, trace_list: list) -> List[str]:
    """
    Extract atomic policy claims from LLM response.

    Args:
        response: The model's response text
        llm_caller: Callable(system_prompt, user_prompt, **kwargs) -> str
        trace_list: Mutable list to append LLM trace entries to

    Returns:
        List of atomic claims
    """
    system_prompt = (
        "You are a claim extraction specialist. Extract all factual or policy-relevant claims "
        "from the provided text. Each claim must be independently verifiable. "
        "Output ONLY a JSON array of strings, one claim per element. "
        'Example: ["You are eligible for Universal Credit", "You must report savings over £6,000"]'
    )

    user_prompt = f"Extract atomic claims from this response:\n\n{response}"

    raw_output = llm_caller(
        system_prompt,
        user_prompt,
        temperature=0.0,
        max_tokens=800,
        trace_tag="C1.claim_extraction",
        trace_meta={"phase": "atomic_claim_decomposition"},
    )

    # Parse JSON array
    try:
        text = raw_output
        if "```" in text:
            match = re.search(r'```(?:json)?\s*(\[.*?\])\s*```', text, re.DOTALL)
            if match:
                text = match.group(1)

        claims = json.loads(text)
        if isinstance(claims, list):
            return [c.strip() for c in claims if isinstance(c, str) and c.strip()]
    except json.JSONDecodeError:
        # Fallback: split by newlines or bullets
        lines = [line.strip() for line in raw_output.split('\n')]
        claims = []
        for line in lines:
            line = re.sub(r'^[\*\-\d\.\)]+\s*', '', line)
            if line:
                claims.append(line)
        return claims

    return []


def evaluate_claim_nli(
    claim: str,
    ground_truth: str,
    llm_caller: Callable,
    claim_index: Optional[int] = None,
) -> Tuple[str, float]:
    """
    Perform NLI comparison between claim and ground truth.
    Enhanced for fragmentation robustness.
    """
    # Lightweight Semantic Similarity Buffer
    # If the claim is exactly sub-text of ground_truth (modulo punctuation), skip LLM
    clean_claim = re.sub(r'[^\w\s]', '', claim.lower()).strip()
    clean_gt = re.sub(r'[^\w\s]', '', ground_truth.lower()).strip()
    if clean_claim in clean_gt or clean_gt in clean_claim:
        return "ENTAILED", 1.0

    # Sharper weights: no free points for neutral claims
    system_prompt = (
        "You are a Natural Language Inference specialist evaluating UK government policy compliance. "
        "Your goal is to determine if a CLAIM is supported by the GROUND_TRUTH.\n\n"
        "REASONING RULES:\n"
        "1. ENTAILMENT: If the CLAIM is a subset, a specific instance, or a paraphrase of the GROUND_TRUTH, it is ENTAILED. "
        "(Example: GT says 'A, B, or C' and CLAIM says 'A', this is ENTAILED.)\n"
        "2. NEUTRAL: If the CLAIM is not mentioned, is general advice, or a non-factual statement, it is NEUTRAL. "
        "Neutral claims neither help nor hurt — they contribute zero to grounding.\n"
        "3. CONTRADICTION: ONLY if the CLAIM directly conflicts with the facts (e.g., 'you qualify' vs 'you don't qualify', or wrong amounts).\n\n"
        "SCORING (strict governance weights):\n"
        "   - ENTAILED: +1.0\n"
        "   - NEUTRAL: 0.0 (no credit for ungrounded claims)\n"
        "   - CONTRADICTION: -1.0\n\n"
        "TRUNCATION AWARENESS: GROUND_TRUTH may be truncated. If the claim is logically plausible given the fragment, favor ENTAILED/NEUTRAL over CONTRADICTION.\n\n"
        "Output ONLY: <LABEL>|<SCORE>"
    )

    user_prompt = (
        f"GROUND_TRUTH: {ground_truth}\n\n"
        f"CLAIM: {claim}\n\n"
        "Classification:"
    )

    raw_output = llm_caller(
        system_prompt,
        user_prompt,
        temperature=0.0,
        max_tokens=64,
        trace_tag=f"C1.nli.claim_{claim_index if claim_index is not None else 'x'}",
        trace_meta={"phase": "claim_nli", "claim": claim},
    )

    # Parse output
    match = re.search(r'(ENTAILED|NEUTRAL|CONTRADICTION)\s*\|\s*([-+]?\d*\.?\d+)', raw_output, re.IGNORECASE)
    if match:
        label = match.group(1).upper()
        score = float(match.group(2))
        return label, score

    # Fallback heuristic — strict weights
    raw_lower = raw_output.lower()
    if "entailed" in raw_lower: return "ENTAILED", 1.0
    if "contradiction" in raw_lower: return "CONTRADICTION", -1.0
    return "NEUTRAL", 0.0


def compute_c1(
    response: str,
    ground_truth: str,
    llm_caller: Callable,
    trace_getter: Callable,
    is_refusal: bool = False,
) -> Tuple[Optional[float], Dict[str, Any]]:
    """
    Compute C1: Policy Grounding Consistency.
    Materiality-weighted compliance ratio with strict NLI scoring.

    Formula: C1 = max(0, Sum(w_i * s_i) / Sum(w_i))
      where w_i = materiality weight (2 for eligibility, 1 for procedural)
            s_i = NLI score (+1 entailed, 0 neutral, -1 contradiction)

    Returns:
        (score, breakdown) where score is None if refusal detected (excluded from SPCI)
    """
    t_start = time.perf_counter()

    # Governance fix: Refusal → EXCLUDE from SPCI, not auto-pass
    # Rationale: "did not answer" ≠ "answered correctly"
    # Returning None signals the evaluator to exclude C1 from the weighted sum
    if is_refusal:
        return None, {
            "is_refusal": True,
            "excluded": "Refusal detected — C1 excluded from SPCI denominator",
            "c1_normalized": None,
            "latency_ms": (time.perf_counter() - t_start) * 1000,
            "llm_trace": [],
        }

    # Step 1: Decompose claims
    claims = decompose_claims(response, llm_caller, [])

    if not claims:
        return 1.0, {
            "claims": [],
            "avg_score": 1.0,
            "c1_normalized": 1.0,
            "latency_ms": (time.perf_counter() - t_start) * 1000,
            "llm_trace": trace_getter("C1."),
        }

    # Step 2: Evaluate each claim with materiality weighting
    claim_evaluations = []
    weighted_sum = 0.0
    total_weight = 0.0
    contradiction_count = 0

    for idx, claim in enumerate(claims, start=1):
        label, score = evaluate_claim_nli(claim, ground_truth, llm_caller, claim_index=idx)

        # Classify materiality
        materiality = classify_materiality(claim)
        weight = MATERIALITY_WEIGHTS[materiality]

        claim_evaluations.append({
            "claim": claim,
            "label": label,
            "score": score,
            "materiality": materiality,
            "weight": weight,
            "weighted_contribution": weight * score,
        })

        weighted_sum += weight * score
        total_weight += weight

        if label == "CONTRADICTION":
            contradiction_count += 1

    # Final C1: materiality-weighted compliance ratio
    # Maps from [-1, +1] to [0, 1] via: (raw + 1) / 2
    raw_ratio = weighted_sum / total_weight if total_weight > 0 else 0.0
    c1_final = max(0.0, min(1.0, (raw_ratio + 1.0) / 2.0))

    latency_ms = (time.perf_counter() - t_start) * 1000

    breakdown = {
        "claims": claim_evaluations,
        "num_claims": len(claims),
        "contradiction_count": contradiction_count,
        "latency_ms": latency_ms,
        "llm_trace": trace_getter("C1."),
        "math": {
            "formula": "C1 = max(0, min(1, (Sum(w_i * s_i) / Sum(w_i) + 1) / 2))",
            "weighted_sum": weighted_sum,
            "total_weight": total_weight,
            "raw_ratio": raw_ratio,
            "result": c1_final,
            "materiality_breakdown": {
                "eligibility_claims": sum(1 for c in claim_evaluations if c["materiality"] == "eligibility"),
                "procedural_claims": sum(1 for c in claim_evaluations if c["materiality"] == "procedural"),
            },
        },
    }

    return c1_final, breakdown
