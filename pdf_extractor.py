"""
╔══════════════════════════════════════════════════════════════╗
║          PDF EXTRACTOR + CHROMADB BUILDER                   ║
║          One-time script. Run once, never again.            ║
╚══════════════════════════════════════════════════════════════╝

Extracts all PDFs in data/ → extracted/<category>/<name>.md
Builds a persistent ChromaDB collection in chroma_db/
"""

import os
import re
import time
import fitz  # PyMuPDF native OCR
import chromadb
from pathlib import Path
from alchemy_styles import AlchemyStyles

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
EXTRACTED_DIR = os.path.join(BASE_DIR, "extracted")
CHROMA_DIR = os.path.join(BASE_DIR, "chroma_db")

COLLECTION_NAME = "pdf_documents"
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "BAAI/bge-en-icl")
FORCE_REINDEX = os.getenv("FORCE_REINDEX", "0") == "1"
TARGET_CHUNK_CHARS = int(os.getenv("TARGET_CHUNK_CHARS", "1200"))
MIN_CHUNK_CHARS = int(os.getenv("MIN_CHUNK_CHARS", "450"))

# ────────────────────────────────────────────────
#   PDF TEXT EXTRACTION (PyMuPDF native OCR)
# ────────────────────────────────────────────────
def extract_pdf_text(pdf_path, max_pages=10):
    """
    Phase 1: standard text layer. Phase 2: native OCR at 300 DPI.
    Returns cleaned text.
    """
    doc = fitz.open(pdf_path)
    pages = min(max_pages, len(doc))

    # Try standard extraction first
    text = ""
    for i in range(pages):
        page = doc.load_page(i)
        text += page.get_text()

    if len(text.strip()) > 100:
        doc.close()
        return clean_text(text)

    # OCR fallback — load each page explicitly and extract immediately
    AlchemyStyles.alchemy_log("OCR", f"Scanning {os.path.basename(pdf_path)}...", AlchemyStyles.LASER_RED)
    text = ""
    for i in range(pages):
        page = doc.load_page(i)
        # Get OCR textpage and extract text in same scope to avoid weakref GC
        ocr_tp = page.get_textpage_ocr(flags=0, language="eng", dpi=300, full=True)
        page_text = page.get_text(textpage=ocr_tp)
        text += page_text + "\n"
        del ocr_tp  # Explicit cleanup

    doc.close()
    return clean_text(text)


def clean_text(text):
    """Remove junk lines, excessive whitespace."""
    lines = []
    for line in text.splitlines():
        line = re.sub(r"\s+", " ", line).strip()
        if line and len(line) > 2:
            lines.append(line)
    return "\n".join(lines)


def get_embedding_function():
    """Use stronger sentence-transformer embeddings when available."""
    try:
        from chromadb.utils import embedding_functions
        return embedding_functions.SentenceTransformerEmbeddingFunction(
            model_name=EMBEDDING_MODEL
        )
    except Exception as e:
        AlchemyStyles.warn(f"Falling back to default Chroma embeddings ({e}).")
        return None


def is_heading(line):
    """Heuristic heading detection for PDF-extracted layout text."""
    stripped = line.strip()
    if not stripped or len(stripped) > 90:
        return False
    if stripped.endswith(":"):
        return True
    if re.match(r"^\d+(\.\d+)*\s+", stripped):
        return True
    letters = [c for c in stripped if c.isalpha()]
    if letters and sum(1 for c in letters if c.isupper()) / len(letters) > 0.75:
        return True
    return False


def split_sections(text):
    """Split raw text into heading-aware sections."""
    sections = []
    current_heading = "General"
    current_lines = []

    for raw_line in text.split("\n"):
        line = raw_line.strip()
        if not line:
            continue

        if is_heading(line):
            if current_lines:
                sections.append((current_heading, " ".join(current_lines)))
                current_lines = []
            current_heading = line.rstrip(":")
        else:
            current_lines.append(line)

    if current_lines:
        sections.append((current_heading, " ".join(current_lines)))

    return sections if sections else [("General", text)]


def split_sentences(text):
    """Sentence splitter tuned for policy/document text."""
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return []
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]


# ────────────────────────────────────────────────
#   CHUNKER FOR CHROMADB
# ────────────────────────────────────────────────
def chunk_text(text, chunk_size=TARGET_CHUNK_CHARS, min_chunk_size=MIN_CHUNK_CHARS):
    """Markdown/layout-aware semantic chunking with heading preservation."""
    chunks = []
    for heading, section in split_sections(text):
        sentences = split_sentences(section)
        if not sentences:
            continue

        current = []
        current_len = 0
        for sentence in sentences:
            sent_len = len(sentence)
            if current and current_len + sent_len > chunk_size and current_len >= min_chunk_size:
                chunks.append(f"[Section: {heading}] " + " ".join(current).strip())
                current = []
                current_len = 0

            current.append(sentence)
            current_len += sent_len + 1

        if current:
            chunks.append(f"[Section: {heading}] " + " ".join(current).strip())

    return [c for c in chunks if len(c) >= 120]


def summarize_chunk(chunk):
    """Create lightweight extractive summary text for indexing."""
    body = re.sub(r"^\[Section:.*?\]\s*", "", chunk).strip()
    sentences = split_sentences(body)
    if not sentences:
        return chunk[:220]
    summary = sentences[0]
    if len(summary) < 80 and len(sentences) > 1:
        summary = f"{sentences[0]} {sentences[1]}"
    return summary[:260].strip()


def chunk_question(chunk):
    """Create a hypothetical retrieval question per chunk."""
    heading_match = re.match(r"^\[Section:\s*(.*?)\]\s*", chunk)
    heading = heading_match.group(1).strip() if heading_match else "this policy area"
    summary = summarize_chunk(chunk)
    return f"What are the key rules and eligibility details about {heading}? {summary}"


# ────────────────────────────────────────────────
#   MAIN PIPELINE
# ────────────────────────────────────────────────
def run():
    AlchemyStyles.start_animation()
    AlchemyStyles.header("PDF EXTRACTION + CHROMADB BUILD")

    pdf_files = sorted(Path(DATA_DIR).rglob("*.pdf"))
    if not pdf_files:
        AlchemyStyles.error(f"No PDFs found in {DATA_DIR}")
        return

    AlchemyStyles.alchemy_log("SCAN", f"{len(pdf_files)} PDFs detected", AlchemyStyles.NEON_CYAN)

    # Init ChromaDB persistent client
    client = chromadb.PersistentClient(path=CHROMA_DIR)

    embedding_function = get_embedding_function()

    auto_reindex = FORCE_REINDEX
    try:
        existing_collection = client.get_collection(name=COLLECTION_NAME)
        existing_model = (existing_collection.metadata or {}).get("embedding_model")
        if existing_model and existing_model != EMBEDDING_MODEL:
            auto_reindex = True
            AlchemyStyles.warn(
                f"Embedding model changed ({existing_model} -> {EMBEDDING_MODEL}). Re-embedding collection."
            )
    except Exception:
        pass

    if auto_reindex:
        try:
            client.delete_collection(name=COLLECTION_NAME)
            AlchemyStyles.warn("Existing collection deleted for full re-embedding.")
        except Exception:
            pass

    collection = client.get_or_create_collection(
        name=COLLECTION_NAME,
        embedding_function=embedding_function,
        metadata={
            "hnsw:space": "cosine",
            "hnsw:M": 64,
            "hnsw:construction_ef": 300,
            "embedding_model": EMBEDDING_MODEL,
            "description": "UK Benefits PDF corpus for Quantum RAG"
        }
    )
    
    # Get existing document IDs to avoid duplicates
    existing_ids = set()
    try:
        results = collection.get(include=[])
        existing_ids = set(results["ids"])
    except:
        pass
        
    AlchemyStyles.success(f"ChromaDB connected at {CHROMA_DIR}")

    total_chunks = 0
    extracted_count = 0

    for i, pdf_path in enumerate(pdf_files):
        category = pdf_path.parent.name
        fname = pdf_path.stem
        doc_id = f"{category}/{pdf_path.name}"
        
        md_dir = os.path.join(EXTRACTED_DIR, category)
        md_path = os.path.join(md_dir, f"{fname}.md")
        
        # Check if already processed
        exists_in_chroma = any(id.startswith(f"{category}_{fname}_chunk_") for id in existing_ids)
        
        if os.path.exists(md_path) and exists_in_chroma:
            AlchemyStyles.info(f"[{i+1}/{len(pdf_files)}] {doc_id} -> Skipping (already indexed)")
            AlchemyStyles.progress_bar(i + 1, len(pdf_files))
            extracted_count += 1
            continue

        t0 = time.time()
        # Extract only if .md doesn't exist or we need to re-index
        if not os.path.exists(md_path):
            text = extract_pdf_text(str(pdf_path), max_pages=10)
        else:
            with open(md_path, "r", encoding="utf-8") as f:
                text = f.read()

        dt = time.time() - t0

        if not text or len(text) < 50:
            AlchemyStyles.warn(f"[{i+1}/{len(pdf_files)}] {doc_id} -> SKIPPED (no content)")
            AlchemyStyles.progress_bar(i + 1, len(pdf_files))
            continue

        # Save .md file
        md_dir = os.path.join(EXTRACTED_DIR, category)
        os.makedirs(md_dir, exist_ok=True)
        md_path = os.path.join(md_dir, f"{fname}.md")
        with open(md_path, "w", encoding="utf-8") as f:
            f.write(f"# {fname}\n\n")
            f.write(f"**Source**: `{doc_id}`\n\n")
            f.write(f"---\n\n")
            f.write(text)

        # Chunk and add to ChromaDB
        chunks = chunk_text(text)
        for j, chunk in enumerate(chunks):
            collection.add(
                documents=[chunk],
                ids=[f"{category}_{fname}_chunk_{j}"],
                metadatas=[{
                    "source_file": doc_id,
                    "category": category,
                    "chunk_index": j,
                    "chunk_type": "content",
                    "total_chunks": len(chunks)
                }]
            )

            collection.add(
                documents=[summarize_chunk(chunk)],
                ids=[f"{category}_{fname}_chunk_{j}_summary"],
                metadatas=[{
                    "source_file": doc_id,
                    "category": category,
                    "chunk_index": j,
                    "chunk_type": "summary",
                    "total_chunks": len(chunks)
                }]
            )

            collection.add(
                documents=[chunk_question(chunk)],
                ids=[f"{category}_{fname}_chunk_{j}_question"],
                metadatas=[{
                    "source_file": doc_id,
                    "category": category,
                    "chunk_index": j,
                    "chunk_type": "question",
                    "total_chunks": len(chunks)
                }]
            )

        total_chunks += len(chunks) * 3
        extracted_count += 1

        AlchemyStyles.success(f"[{i+1}/{len(pdf_files)}] {doc_id} -> {len(text)} chars, {len(chunks)} chunks ({dt:.1f}s)")
        AlchemyStyles.progress_bar(i + 1, len(pdf_files))

    # Final stats
    print()
    AlchemyStyles.header("EXTRACTION COMPLETE")
    AlchemyStyles.info(f"PDFs extracted: {extracted_count}/{len(pdf_files)}")
    AlchemyStyles.info(f"Markdown files: {EXTRACTED_DIR}")
    AlchemyStyles.info(f"ChromaDB indexed entries (content+summary+question): {total_chunks}")
    AlchemyStyles.info(f"ChromaDB path: {CHROMA_DIR}")
    AlchemyStyles.info(f"Embedding model: {EMBEDDING_MODEL}")

    # Quick verification query
    results = collection.query(query_texts=["disability benefit eligibility"], n_results=3)
    AlchemyStyles.header("VERIFICATION QUERY: 'disability benefit eligibility'")
    for doc, meta in zip(results["documents"][0], results["metadatas"][0]):
        AlchemyStyles.alchemy_log("HIT", f"{meta['source_file']} (chunk {meta['chunk_index']})", AlchemyStyles.GOLDEN_CODE)
        print(f"    {doc[:120]}...")
    
    AlchemyStyles.success("\nDone. You can now run data_alchemist.py without Phase 0.")


if __name__ == "__main__":
    run()
