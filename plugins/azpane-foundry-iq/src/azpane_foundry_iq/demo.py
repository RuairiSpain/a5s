"""Made-up responses for --demo and tests."""

from __future__ import annotations

from typing import Any

_BASES = [
    {
        "name": "support-kb",
        "description": "Customer support answers",
        "knowledgeSources": [{"name": "articles-ks"}, {"name": "policies-files"}],
        "models": [{"kind": "azureOpenAI"}],
        "retrievalReasoningEffort": {"kind": "low"},
        "outputMode": "answerSynthesis",
    },
    {
        "name": "catalogue-kb",
        "knowledgeSources": [{"name": "products-ks"}],
        "retrievalReasoningEffort": {"kind": "minimal"},
        "outputMode": "extractiveData",
    },
]
_SOURCES = [
    {"name": "articles-ks", "kind": "searchIndex"},
    {"name": "policies-files", "kind": "file"},
    {"name": "products-ks", "kind": "azureBlob"},
]


def respond(method: str, url: str, params: dict, body: Any) -> dict | None:
    if ".search.windows.net/knowledge" not in url:
        return None
    path = url.split(".search.windows.net/", 1)[1]
    if path == "knowledgebases":
        return {"value": _BASES}
    if path == "knowledgesources":
        return {"value": _SOURCES}
    if path.startswith("knowledgebases(") and path.endswith("/retrieve"):
        question = (
            body["intents"][0]["search"]
            if "intents" in body
            else body["messages"][0]["content"][0]["text"]
        )
        return {
            "response": [
                {"content": [{"type": "text", "text": f"Demo answer to: {question} [ref_id:0]"}]}
            ],
            "references": [
                {
                    "id": "0",
                    "type": "searchIndex",
                    "rerankerScore": 2.81,
                    "sourceData": {"title": "Returns policy"},
                }
            ],
            "activity": [
                {
                    "type": "modelQueryPlanning",
                    "elapsedMs": 410,
                    "inputTokens": 820,
                    "outputTokens": 64,
                },
                {"type": "searchIndex", "elapsedMs": 120},
            ],
        }
    if path.endswith("/status"):
        return {"synchronizationStatus": "active", "statistics": {"totalSynchronization": 14}}
    if path.endswith("/files"):
        return {"value": [{"fileName": "returns.pdf", "sizeInBytes": 182_000, "status": "ready"}]}
    return None
