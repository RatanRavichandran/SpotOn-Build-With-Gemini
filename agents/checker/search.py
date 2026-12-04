"""Vertex AI Search wrapper for the checker's doc lookup."""
from __future__ import annotations

from config.settings import settings


def vais_search(query: str) -> list[dict]:
    """Search the Vertex AI Search datastore; return up to 3 hits as {id, snippet}."""
    from google.cloud import discoveryengine_v1 as discoveryengine

    client = discoveryengine.SearchServiceClient()
    serving_config = client.serving_config_path(
        project=settings.project,
        location="global",
        data_store=settings.vais_datastore_id,
        serving_config="default_config",
    )
    request = discoveryengine.SearchRequest(
        serving_config=serving_config,
        query=query,
        page_size=3,
        content_search_spec=discoveryengine.SearchRequest.ContentSearchSpec(
            snippet_spec=discoveryengine.SearchRequest.ContentSearchSpec.SnippetSpec(
                return_snippet=True
            )
        ),
    )
    hits = []
    for result in client.search(request).results:
        data = dict(result.document.derived_struct_data or {})
        snippets = [s.get("snippet", "") for s in data.get("snippets", [])]
        hits.append({"id": result.document.id, "snippet": " ".join(snippets).strip()})
        if len(hits) == 3:
            break
    return hits
