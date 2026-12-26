"""Retrieval network help topics: stations, concepts, and local-first truth.

Every topic is offline, plain language first, and links only to real local
docs paths.  Domain terms required on first use by §11.9 (qbin, corpus, chunk,
embedding, hybrid retrieval, RAG, trace) are all defined here.
"""

from __future__ import annotations

from dataclasses import dataclass

from .models import DocsLink, HelpTopic, TopicSection

# Display order of the retrieval spine stations (§5.2 RetrievalSpine).
RETRIEVAL_STATIONS: tuple[tuple[str, str, str], ...] = (
    ("source", "Source", "Raw documents, files, or records selected for local ingestion."),
    ("ingest", "Ingest", "Read sources locally, normalise text, and record provenance."),
    ("chunk", "Chunk", "Split normalised text into bounded, overlapping passages."),
    ("index", "Index", "Store chunks and embeddings in a local retrieval index."),
    ("query", "Query", "Turn a question into a local embedding and search request."),
    ("candidates", "Candidates", "Candidate chunks retrieved before reranking or fusion."),
    ("score", "Score", "Deterministic score breakdown for each candidate."),
    ("rag", "RAG", "Ground a grounded answer in retrieved passages with citations."),
    ("explain", "Explain", "Show candidates, scores, grounding, citations, and trace."),
)

STATION_TOPIC_IDS: dict[str, str] = {
    "source": "station_source",
    "ingest": "station_ingest",
    "chunk": "station_chunk",
    "index": "station_index",
    "query": "station_query",
    "candidates": "station_candidates",
    "score": "station_score",
    "rag": "station_rag",
    "explain": "station_explain",
}


@dataclass(frozen=True)
class StationHelp:
    station_id: str
    label: str
    summary: str
    topic_id: str


def station_help() -> tuple[StationHelp, ...]:
    return tuple(
        StationHelp(station_id=sid, label=label, summary=summary, topic_id=STATION_TOPIC_IDS[sid])
        for sid, label, summary in RETRIEVAL_STATIONS
    )


def station_for(identifier: str) -> StationHelp | None:
    key = str(identifier or "").strip().lower()
    for item in station_help():
        if item.station_id == key or item.topic_id == key or item.label.lower() == key:
            return item
    return None


def _station_topic(station_id: str) -> HelpTopic:
    for sid, label, summary in RETRIEVAL_STATIONS:
        if sid != station_id:
            continue
        details = {
            "source": (
                "What goes in",
                (
                    "A source is a file, folder, or record the user explicitly points Studio at. "
                    "Sources stay local; nothing is uploaded and no hosted model is called.",
                ),
                (
                    "Use 'qwan studio' Ingest or the palette 'Retrieval: Add source'.",
                    "Sources may be markdown, text, source code, or supported records.",
                    "Removing a source removes its chunks on the next index rebuild.",
                ),
            ),
            "ingest": (
                "Local ingestion",
                (
                    "Ingest reads sources, extracts text, and records path provenance. "
                    "It reports counts and failures per file without discarding good files.",
                ),
                (
                    "Ingest is idempotent per source fingerprint.",
                    "Permission errors name the path and never partially write the index.",
                    "Run 'qwan doctor' to verify read permissions before a large ingest.",
                ),
            ),
            "chunk": (
                "Chunking",
                (
                    "A chunk is a bounded passage of text with a stable id, source path, "
                    "and character offsets. Chunking keeps answers auditable back to the source.",
                ),
                (
                    "Chunks are small enough to fit the local embedding model.",
                    "Overlap preserves sentences that cross a boundary.",
                    "Re-chunking marks existing index data stale until rebuild.",
                ),
            ),
            "index": (
                "Local index",
                (
                    "The index maps chunk ids to vectors and metadata in local storage. "
                    "It is a directory on disk, not a hosted service.",
                ),
                (
                    "Index writes are atomic; interrupted builds keep the previous index.",
                    "A locked index shows the lock owner and safe retry route.",
                    "Stale indexes display age and a rebuild action.",
                ),
            ),
            "query": (
                "Query",
                (
                    "A query embeds your question with the same local model used for chunks, "
                    "then searches the index for nearest passages.",
                ),
                (
                    "Query never leaves the machine.",
                    "Empty queries are rejected locally with inline guidance.",
                    "Long queries are truncated deterministically and say so.",
                ),
            ),
            "candidates": (
                "Candidates",
                (
                    "Candidates are the chunks retrieved before final scoring. "
                    "The candidates table shows source, offsets, and preview text.",
                ),
                (
                    "Opening a candidate shows its full chunk and provenance.",
                    "Candidates are ranked deterministically for a fixed index and query.",
                    "No candidates usually means an empty or stale index.",
                ),
            ),
            "score": (
                "Score breakdown",
                (
                    "Scores combine keyword and embedding similarity in hybrid retrieval. "
                    "Every candidate shows the numeric vector, lexical, and fused values.",
                ),
                (
                    "Bars are paired with numbers and text, never colour alone.",
                    "Weights come from local retrieval settings and are shown in Explain.",
                    "Ties break by chunk id so ordering is reproducible.",
                ),
            ),
            "rag": (
                "RAG and grounding",
                (
                    "RAG means retrieval-augmented generation: retrieved passages are placed "
                    "in the model prompt so answers cite local evidence.",
                ),
                (
                    "If no passage clears the grounding threshold, the answer says so.",
                    "Citations list source path and offsets for each claim.",
                    "Disabling RAG runs the model without retrieval and labels the answer ungrounded.",
                ),
            ),
            "explain": (
                "Explain and trace",
                (
                    "Explain shows the query, candidates, score decomposition, grounding "
                    "decisions, and a stage-by-stage trace with durations.",
                ),
                (
                    "Trace stages use text labels and durations, not colour alone.",
                    "Copy trace copies a redacted local summary.",
                    "A trace is local metadata; it is not telemetry.",
                ),
            ),
        }[sid]
        heading, paragraphs, bullets = details
        return HelpTopic(
            id=STATION_TOPIC_IDS[sid],
            title=f"Retrieval station: {label}",
            summary=summary,
            sections=(
                TopicSection(heading=heading, paragraphs=paragraphs, bullets=bullets),
                TopicSection(
                    heading="Where to find it",
                    paragraphs=(
                        "The RetrievalSpine shows all nine stations in order. Focus the spine "
                        "with F6 or open it from the palette, then press Enter on a station.",
                    ),
                    bullets=(
                        "Palette: 'Retrieval: Go to station'",
                        "CLI: 'qwan doctor' checks local retrieval dependencies",
                        "Docs: docs/guides/chat.md covers grounded chat",
                    ),
                ),
            ),
            tags=("retrieval", "station", sid, "local"),
            related=("retrieval_network", "hybrid_retrieval", "explainability"),
            docs=(
                DocsLink(
                    "Retrieval guide",
                    "docs/guides/chat.md",
                    commands=("qwan chat", "qwan studio"),
                ),
                DocsLink(
                    "Troubleshooting",
                    "docs/guides/troubleshooting.md",
                    commands=("qwan doctor",),
                ),
            ),
            category="station",
        )
    raise KeyError(station_id)


def _topic(
    topic_id: str,
    title: str,
    summary: str,
    sections: tuple[TopicSection, ...],
    *,
    tags: tuple[str, ...],
    related: tuple[str, ...] = (),
    docs: tuple[DocsLink, ...] = (),
    category: str = "concept",
) -> HelpTopic:
    return HelpTopic(
        id=topic_id,
        title=title,
        summary=summary,
        sections=sections,
        tags=tags,
        related=related,
        docs=docs,
        category=category,
    )


DOC_INDEX = DocsLink("Documentation index", "docs/index.md")
DOC_GETTING_STARTED = DocsLink("Getting started", "docs/getting-started.md", commands=("qwan init", "qwan compile"))
DOC_CLI = DocsLink("CLI reference", "docs/cli-reference.md", commands=("qwan help",))
DOC_CONFIG = DocsLink("Configuration", "docs/guides/config.md", commands=("qwan config",))
DOC_CHAT = DocsLink("Grounded chat guide", "docs/guides/chat.md", commands=("qwan chat", "qwan studio"))
DOC_PROJECTS = DocsLink("Projects guide", "docs/guides/projects.md", commands=("qwan init",))
DOC_TROUBLE = DocsLink("Troubleshooting", "docs/guides/troubleshooting.md", commands=("qwan doctor",))


RETRIEVAL_NETWORK_TOPICS: tuple[HelpTopic, ...] = (
    _topic(
        "retrieval_network",
        "Retrieval network overview",
        "The local retrieval pipeline as nine stations from source to explain, all running on this machine.",
        (
            TopicSection(
                heading="The story in one pass",
                paragraphs=(
                    "A source is ingested, split into chunks, embedded, and stored in a local index. "
                    "A query embeds your question, retrieves candidate chunks, scores them with hybrid "
                    "retrieval, and RAG grounds an answer with citations. Explain shows the trace.",
                ),
                bullets=(
                    "source -> ingest -> chunk -> index -> query -> candidates -> score -> rag -> explain",
                    "Every station works offline; no hosted AI, telemetry, or network fallback is used.",
                    "The RetrievalSpine shows current station, loading, error, empty, and stale states.",
                ),
            ),
            TopicSection(
                heading="Try it",
                paragraphs=("Open Home for network truth, then ingest a small folder and ask a question in Query.",),
                code=(
                    "qwan init demo",
                    "qwan studio demo",
                    "qwan studio",
                ),
            ),
        ),
        tags=("retrieval", "network", "pipeline", "overview"),
        related=("hybrid_retrieval", "rag", "trace", "qbin"),
        docs=(DOC_GETTING_STARTED, DOC_CHAT),
    ),
    _topic(
        "qbin",
        "qbin",
        "qbin is QWAN's local binary container format for compiled models, tensors, and metadata.",
        (
            TopicSection(
                heading="Plain language",
                paragraphs=(
                    "A qbin file is a self-describing local model artifact. It packages compiled "
                    "weights, graph metadata, and a manifest verified by a checksum.",
                ),
                bullets=(
                    "Produced by 'qwan compile' and inspected by 'qwan inspect'.",
                    "Integrity errors name the artifact and never silently continue.",
                    "Everything runs locally; no model is downloaded from a hosted service.",
                ),
            ),
            TopicSection(
                heading="Commands",
                paragraphs=("Use the CLI or Studio Inspect for the same artifact metadata.",),
                code=("qwan compile model.qwan -o out/model.qbin", "qwan inspect out/model.qbin"),
            ),
        ),
        tags=("format", "artifact", "model", "qbin"),
        related=("corpus", "adapter", "retrieval_network"),
        docs=(DocsLink("Qbin v2 overview", "docs/qbin-v2-overview.md"), DOC_GETTING_STARTED),
    ),
    _topic(
        "corpus",
        "Corpus",
        "A corpus is the collection of local sources and chunks that retrieval searches over.",
        (
            TopicSection(
                heading="What it contains",
                paragraphs=(
                    "The corpus is the named set of sources you ingest for one project or profile. "
                    "It holds provenance, chunks, and their embeddings in a local index.",
                ),
                bullets=(
                    "Adding or removing sources changes the corpus on the next ingest/rebuild.",
                    "Empty corpus states point to Ingest or docs/guides/projects.md.",
                    "Corpora are project-local and never uploaded.",
                ),
            ),
        ),
        tags=("corpus", "sources", "project", "retrieval"),
        related=("retrieval_network", "chunk", "embedding", "station_ingest"),
        docs=(DOC_PROJECTS,),
    ),
    _topic(
        "chunk",
        "Chunk",
        "A chunk is a bounded passage of text with stable provenance used as the retrieval unit.",
        (
            TopicSection(
                heading="Why chunks",
                paragraphs=(
                    "Models have finite context, so ingestion splits sources into chunks. "
                    "Each chunk records its source path and character offsets so answers cite evidence.",
                ),
                bullets=(
                    "Chunk size and overlap are local retrieval settings.",
                    "Re-chunking marks an index stale until rebuilt.",
                    "Inspect a chunk from the Candidates table or Explain trace.",
                ),
            ),
        ),
        tags=("chunk", "retrieval", "provenance"),
        related=("corpus", "embedding", "station_chunk"),
        docs=(DOC_CHAT,),
    ),
    _topic(
        "embedding",
        "Embedding",
        "An embedding is a numeric vector representing text meaning, computed by a local model.",
        (
            TopicSection(
                heading="Where it is used",
                paragraphs=(
                    "Embeddings let retrieval find passages with similar meaning even when words differ. "
                    "The same local embedding model encodes chunks at index time and queries at search time.",
                ),
                bullets=(
                    "An embedding mismatch between index and query model shows a rebuild prompt.",
                    "Vectors stay in the local index; nothing is sent to a hosted endpoint.",
                    "Scores display numeric values alongside bars.",
                ),
            ),
        ),
        tags=("embedding", "vector", "semantic", "local"),
        related=("hybrid_retrieval", "station_index", "station_query"),
        docs=(DOC_CHAT, DOC_CONFIG),
    ),
    _topic(
        "hybrid_retrieval",
        "Hybrid retrieval",
        "Hybrid retrieval fuses keyword (lexical) and embedding (vector) search into one ranked list.",
        (
            TopicSection(
                heading="Why hybrid",
                paragraphs=(
                    "Keyword search is precise for names and codes; embedding search handles paraphrase. "
                    "Hybrid retrieval combines both scores deterministically and shows each component.",
                ),
                bullets=(
                    "Score breakdowns show lexical, vector, and fused numeric values.",
                    "Weights come from local retrieval settings.",
                    "Fusion breaks ties by chunk id for reproducibility.",
                ),
            ),
        ),
        tags=("hybrid", "retrieval", "fusion", "search", "score"),
        related=("embedding", "station_score", "explainability", "retrieval_network"),
        docs=(DOC_CHAT, DOC_CONFIG),
    ),
    _topic(
        "rag",
        "RAG (retrieval-augmented generation)",
        "RAG grounds a model answer in retrieved local passages and cites them.",
        (
            TopicSection(
                heading="Plain language",
                paragraphs=(
                    "RAG means retrieval-augmented generation: before answering, Studio retrieves "
                    "relevant chunks and includes them in the prompt. The answer cites those chunks. "
                    "If evidence is too weak, the grounded answer says so instead of guessing.",
                ),
                bullets=(
                    "RAG is optional; disabling it labels answers ungrounded.",
                    "Citations show local source paths and offsets.",
                    "No retrieved passage clears the grounding threshold -> explicit refusal.",
                ),
            ),
        ),
        tags=("rag", "grounding", "citations", "retrieval"),
        related=("grounding", "citations", "station_rag", "trace"),
        docs=(DOC_CHAT,),
    ),
    _topic(
        "adapter",
        "Adapter",
        "An adapter connects a local model or retrieval backend to Studio's common interface.",
        (
            TopicSection(
                heading="Adapters are local",
                paragraphs=(
                    "Adapters describe how a project talks to a model format, embedding backend, or "
                    "retrieval store. They are configuration, not remote services, and removing one "
                    "is a destructive action that requires confirmation.",
                ),
                bullets=(
                    "Delete confirmations state object, count, consequence, and reversibility.",
                    "Adapter selection affects compile, embed, and generate steps.",
                    "CLI: 'qwan config get adapters' shows configured local adapters.",
                ),
            ),
        ),
        tags=("adapter", "backend", "config", "local"),
        related=("qbin", "embedding", "local_privacy"),
        docs=(DOC_CONFIG, DocsLink("Plugins guide", "docs/guides/plugins.md")),
    ),
    _topic(
        "trace",
        "Trace",
        "A trace is the ordered local record of retrieval stages and durations for one query.",
        (
            TopicSection(
                heading="What a trace shows",
                paragraphs=(
                    "The trace lists each stage (embed query, search, fuse scores, ground answer) "
                    "with duration, counts, and status. It is local metadata used for Explain "
                    "and diagnostics, never telemetry.",
                ),
                bullets=(
                    "Stages show text labels and durations, not colour alone.",
                    "A failed stage shows the error code and safe retry for that stage.",
                    "Copy trace produces a redacted local summary.",
                ),
            ),
        ),
        tags=("trace", "explain", "diagnostics", "local"),
        related=("explainability", "station_explain", "rag"),
        docs=(DOC_CHAT, DOC_TROUBLE),
    ),
    _topic(
        "grounding",
        "Grounding",
        "Grounding means the answer's claims are supported by retrieved local passages.",
        (
            TopicSection(
                heading="How Studio reports it",
                paragraphs=(
                    "Each claim carries a textual badge such as 'grounded', 'partial', or "
                    "'not grounded', with the supporting chunk ids. Weak evidence never becomes a "
                    "confident answer.",
                ),
                bullets=(
                    "Grounding status is a word plus glyph, never colour alone.",
                    "Citations are always available from Explain or the context panel.",
                    "Ungrounded answers are labelled when RAG is disabled or no passage qualifies.",
                ),
            ),
        ),
        tags=("grounding", "rag", "claims", "evidence"),
        related=("rag", "citations", "station_rag"),
        docs=(DOC_CHAT,),
    ),
    _topic(
        "citations",
        "Citations",
        "Citations link answer claims back to local source paths, offsets, and chunk ids.",
        (
            TopicSection(
                heading="Reading a citation",
                paragraphs=(
                    "A citation names the source file, character range, and chunk id. Opening it "
                    "shows the quoted passage and its score breakdown.",
                ),
                bullets=(
                    "Paths are shown relative to the project root where possible.",
                    "Long paths truncate in the middle; detail and copy show the full path.",
                    "Missing sources are marked stale, not silently hidden.",
                ),
            ),
        ),
        tags=("citations", "sources", "provenance", "grounding"),
        related=("grounding", "rag", "chunk"),
        docs=(DOC_CHAT,),
    ),
    _topic(
        "explainability",
        "Explainability",
        "Explain shows why a result appeared: candidates, score breakdown, grounding, and trace.",
        (
            TopicSection(
                heading="What you can inspect",
                paragraphs=(
                    "Explainability is a first-class screen, not a debug log. For each answer you can "
                    "see which chunks were candidates, how each component scored, which claims were "
                    "grounded, and how long each stage took.",
                ),
                bullets=(
                    "Numeric score components accompany every bar.",
                    "Grounding badges use text and glyphs.",
                    "Trace stages show durations in text.",
                ),
            ),
        ),
        tags=("explain", "explainability", "scores", "trace"),
        related=("trace", "station_score", "station_explain", "hybrid_retrieval"),
        docs=(DOC_CHAT,),
    ),
    _topic(
        "stale_index",
        "Stale index",
        "An index is stale when sources, chunking, or embedding model changed after the last build.",
        (
            TopicSection(
                heading="Recognising stale data",
                paragraphs=(
                    "Studio marks stale indexes and chunks with a 'stale' badge and age, instead of "
                    "silently returning outdated results. The retrieval spine shows stale state.",
                ),
                bullets=(
                    "Change a source or retrieval setting -> index becomes stale.",
                    "Queries still run but label results as stale until rebuilt.",
                    "Rebuild with the palette 'Retrieval: Rebuild index' or 'qwan doctor'.",
                ),
            ),
        ),
        tags=("stale", "index", "age", "rebuild"),
        related=("rebuild", "station_index", "local_privacy"),
        docs=(DOC_TROUBLE, DOC_CHAT),
    ),
    _topic(
        "rebuild",
        "Rebuild index",
        "Rebuilding recomputes chunks and embeddings and atomically replaces the local index.",
        (
            TopicSection(
                heading="Safe rebuilds",
                paragraphs=(
                    "A rebuild writes to a temporary directory and swaps atomically. If it fails or "
                    "is cancelled, the previous index remains usable and the failure is contained.",
                ),
                bullets=(
                    "A locked index names the owner and refuses destructive overlap.",
                    "Rebuild shows progress counts and supports graceful cancel.",
                    "No partial index is presented as complete.",
                ),
            ),
        ),
        tags=("rebuild", "index", "atomic", "cancel"),
        related=("stale_index", "station_index", "local_privacy"),
        docs=(DOC_TROUBLE, DOC_CONFIG),
    ),
    _topic(
        "feedback",
        "Local feedback",
        "Feedback preferences tune local ranking heuristics without sending data anywhere.",
        (
            TopicSection(
                heading="What feedback does",
                paragraphs=(
                    "You can mark a candidate helpful or unhelpful. Studio stores the choice in local "
                    "project state and applies deterministic, inspectable adjustments. No feedback "
                    "is uploaded and no hosted model is trained.",
                ),
                bullets=(
                    "Feedback is reversible from Settings or the palette.",
                    "Explain shows when a local feedback adjustment affected a score.",
                    "Reset feedback is available with confirmation.",
                ),
            ),
        ),
        tags=("feedback", "ranking", "local", "privacy"),
        related=("hybrid_retrieval", "local_privacy", "explainability"),
        docs=(DOC_CONFIG,),
    ),
    _topic(
        "local_privacy",
        "Local privacy",
        "Studio and retrieval run locally: no hosted AI, no telemetry, and no automatic network fallback.",
        (
            TopicSection(
                heading="What leaves the machine",
                paragraphs=(
                    "Nothing does. Ingestion, embeddings, generation, scores, and traces all stay on "
                    "this machine. Help and docs are local files. There is no hosted AI help and no "
                    "dead external URL.",
                ),
                bullets=(
                    "Error details redact secrets; copy details uses the same redaction.",
                    "State paths and config paths are shown in Help About and Doctor.",
                    "Offline services show 'not running' with a local Start/retry action.",
                ),
            ),
        ),
        tags=("privacy", "local", "offline", "security"),
        related=("retrieval_network", "feedback", "rebuild"),
        docs=(DocsLink("Dependency policy", "docs/DEPENDENCY.md"), DOC_TROUBLE),
    ),
    *tuple(_station_topic(sid) for sid, _, _ in RETRIEVAL_STATIONS),
)

NETWORK_TOPIC_IDS = tuple(topic.id for topic in RETRIEVAL_NETWORK_TOPICS)

__all__ = [
    "NETWORK_TOPIC_IDS",
    "RETRIEVAL_NETWORK_TOPICS",
    "RETRIEVAL_STATIONS",
    "STATION_TOPIC_IDS",
    "StationHelp",
    "station_for",
    "station_help",
]
