"""Serializable metadata and errors for local OpenAPI imports."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue


class _Metadata(BaseModel):
    model_config = ConfigDict(extra="forbid")


class OpenApiSource(_Metadata):
    """Source file and versions declared by the document."""

    path: str
    openapi_version: str
    info_version: str


class OpenApiParameter(_Metadata):
    """A named operation parameter with a compact schema summary."""

    name: str
    location: Literal["path", "query", "header", "cookie"]
    required: bool
    schema_summary: dict[str, JsonValue] | None = None


class OpenApiRequestBody(_Metadata):
    """Request body requirement and media-type schema summaries."""

    required: bool
    content: dict[str, dict[str, JsonValue] | None]


class OpenApiOperation(_Metadata):
    """OpenAPI details attached to an existing endpoint contract."""

    operation_id: str | None = None
    tags: list[str] = Field(default_factory=list)
    parameters: list[OpenApiParameter] = Field(default_factory=list)
    request_body: OpenApiRequestBody | None = None
    responses: dict[str, dict[str, dict[str, JsonValue] | None]] = Field(
        default_factory=dict
    )
    security: list[dict[str, list[str]]] = Field(default_factory=list)


class OpenApiImportError(ValueError):
    """Report an import failure with a source, location, and safe reason."""

    def __init__(self, source: str, location: str, reason: str):
        self.source = source
        self.location = location
        self.reason = reason
        super().__init__(f"{source} [{location}]: {reason}")
