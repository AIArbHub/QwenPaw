# -*- coding: utf-8 -*-
"""Regression tests for MCP OAuth metadata discovery helpers.

The helpers live with the optional MCP protocol plugin; import them through
the repository ``plugins`` package after ``aiarb`` installs the legacy
``qwenpaw`` alias used by plugin modules.
"""

from __future__ import annotations

import logging

import httpx
import pytest

import aiarb  # noqa: F401  (installs the qwenpaw compatibility alias)
from plugins.protocol.mcp.oauth_helpers import (
    _fetch_as_metadata,
    _resolve_auth_server_url,
)

logger = logging.getLogger(__name__)


@pytest.mark.asyncio
async def test_path_aware_protected_resource_metadata_discovery() -> None:
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        if request.url.path == (
            "/.well-known/oauth-protected-resource/coop/mcp"
        ):
            return httpx.Response(
                200,
                json={
                    "resource": "https://mcp.example.com/coop/mcp",
                    "authorization_servers": ["https://mcp.example.com"],
                },
            )
        return httpx.Response(405)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
    ) as client:
        result = await _resolve_auth_server_url(
            client,
            "https://mcp.example.com/coop/mcp",
            logger,
        )

    assert result == "https://mcp.example.com"
    assert (
        "https://mcp.example.com/.well-known/"
        "oauth-protected-resource/coop/mcp"
    ) in requested


@pytest.mark.asyncio
async def test_authorization_server_metadata_discovery() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/.well-known/oauth-authorization-server":
            return httpx.Response(
                200,
                json={
                    "authorization_endpoint": (
                        "https://mcp.example.com/oauth/authorize"
                    ),
                    "token_endpoint": "https://mcp.example.com/oauth/token",
                },
            )
        return httpx.Response(404)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
    ) as client:
        result = await _fetch_as_metadata(
            client,
            "https://mcp.example.com",
            logger,
        )

    assert result is not None
    assert result["token_endpoint"] == "https://mcp.example.com/oauth/token"
