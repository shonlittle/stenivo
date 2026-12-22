"""Local models (M22): what Ollama on this Mac has, for the Settings pickers."""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from stenivo.api.deps import ServicesDep
from stenivo.llm.base import ProviderError

router = APIRouter(prefix="/api/llm", tags=["llm"])


class LocalModelOut(BaseModel):
    name: str
    size_bytes: int | None
    parameter_size: str | None


class LocalModelsView(BaseModel):
    url: str
    reachable: bool
    models: list[LocalModelOut]
    error: str | None = None


@router.get("/ollama/models")
async def ollama_models(services: ServicesDep) -> LocalModelsView:
    """The models Ollama has pulled, at the saved (loopback-only) address.

    Not reaching Ollama is an answer, not an error: Settings shows it as a status.
    """
    url = (await services.settings.get()).values.ollama_url
    try:
        models = await services.local_llm(url).list_models()
    except ProviderError as exc:
        return LocalModelsView(url=url, reachable=False, models=[], error=str(exc))
    return LocalModelsView(
        url=url,
        reachable=True,
        models=[
            LocalModelOut(name=m.name, size_bytes=m.size_bytes, parameter_size=m.parameter_size)
            for m in models
        ],
    )
