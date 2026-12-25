"""Adapt local OpenAPI import to the workflow's project analysis port."""

from dataclasses import dataclass

from testforge.domain.models import ApiEndpoint, ApiTestTask, ProjectProfile
from testforge.domain.openapi import OpenApiImportError
from testforge.repository.openapi import read_openapi_document
from testforge.service.openapi_import import parse_openapi
from testforge.service.openapi_scope import select_openapi_endpoints


@dataclass(frozen=True)
class OpenApiProjectAnalyzer:  # pylint: disable=too-few-public-methods
    """Analyze only the explicitly supplied document, without a fallback."""

    source: str

    def analyze(
        self, task: ApiTestTask
    ) -> tuple[ProjectProfile, list[ApiEndpoint]]:
        """Read one local file and select operations for the task scope."""
        if not self.source.strip():
            raise OpenApiImportError("--openapi", "#", "Expected a file path")
        document = read_openapi_document(self.source)
        profile, endpoints = parse_openapi(document)
        return profile, select_openapi_endpoints(
            endpoints, task.scope, document.source
        )
