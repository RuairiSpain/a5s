"""Made-up responses for --demo and tests."""

from __future__ import annotations

from typing import Any

_FIELDS = [
    {"name": "id", "type": "Edm.String", "key": True, "retrievable": True, "filterable": True},
    {"name": "title", "type": "Edm.String", "searchable": True, "retrievable": True},
    {"name": "content", "type": "Edm.String", "searchable": True, "retrievable": True},
    {"name": "vector", "type": "Collection(Edm.Single)", "searchable": True, "dimensions": 3072},
]

_LISTS: dict[str, list] = {
    "indexes": [{"name": n, "fields": _FIELDS} for n in ("products", "support-articles")],
    "indexstats": [
        {
            "name": "products",
            "documentCount": 1840,
            "storageSize": 52_428_800,
            "vectorIndexSize": 22_020_096,
        },
        {
            "name": "support-articles",
            "documentCount": 312,
            "storageSize": 8_388_608,
            "vectorIndexSize": 3_932_160,
        },
    ],
    "indexers": [
        {
            "name": "articles-indexer",
            "dataSourceName": "articles-blob",
            "targetIndexName": "support-articles",
            "schedule": {"interval": "PT2H"},
            "disabled": False,
        }
    ],
    "datasources": [
        {
            "name": "articles-blob",
            "type": "azureblob",
            "credentials": {"connectionString": "demo-secret"},
        }
    ],
    "skillsets": [{"name": "chunk-and-embed", "description": "Split and vectorise"}],
    "synonymmaps": [],
    "aliases": [{"name": "catalogue", "indexes": ["products"]}],
}


def respond(method: str, url: str, params: dict, body: Any) -> dict | None:
    if ".search.windows.net/" not in url:
        return None
    path = url.split(".search.windows.net/", 1)[1]
    if path.endswith("/docs/search.post.search"):
        return {
            "@odata.count": 2,
            "value": [
                {
                    "@search.score": 3.2 - i,
                    "id": str(i),
                    "title": f"Result {i} for {body['search']}",
                    "content": "Returns are accepted within 30 days.",
                    "vector": [0.1] * 12,
                }
                for i in (1, 2)
            ],
        }
    if path == "servicestats":
        return {
            "counters": {
                "indexesCount": {"usage": 2, "quota": 50},
                "documentCount": {"usage": 2152, "quota": None},
                "storageSize": {"usage": 60_817_408, "quota": 171_798_691_840},
            }
        }
    if path.startswith("indexers(") and path.endswith("/search.status"):
        return {
            "status": "running",
            "executionHistory": [
                {
                    "status": "success",
                    "startTime": "2026-11-30T18:00:00Z",
                    "itemsProcessed": 312,
                    "itemsFailed": 0,
                },
                {
                    "status": "transientFailure",
                    "startTime": "2026-11-30T16:00:00Z",
                    "itemsProcessed": 40,
                    "itemsFailed": 3,
                    "errorMessage": "Throttled",
                },
            ],
        }
    if path in _LISTS:
        return {"value": _LISTS[path]}
    return None
