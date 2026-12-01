from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlsplit

from fastapi import Request


@dataclass(frozen=True, slots=True)
class WebOrigin:
    scheme: str
    host: str
    port: int

    @classmethod
    def parse(cls, value: str, *, referrer: bool = False) -> WebOrigin:
        if not value or any(character.isspace() or ord(character) < 32 for character in value):
            raise ValueError("Invalid Web origin")
        url = urlsplit(value)
        if url.scheme not in {"http", "https"} or not url.hostname or url.username is not None:
            raise ValueError("Invalid Web origin")
        if not referrer and (url.path or "?" in value or "#" in value):
            raise ValueError("Web origin must contain only scheme, host and port")
        port = url.port
        if port == 0 or url.netloc.endswith(":"):
            raise ValueError("Invalid Web port")
        return cls(url.scheme, url.hostname, port or (443 if url.scheme == "https" else 80))

    @property
    def loopback(self) -> bool:
        return self.host in {"127.0.0.1", "localhost", "::1"}

    @property
    def secure(self) -> bool:
        return self.scheme == "https"


class WebRequestTrust:
    def __init__(self, origins: tuple[str, ...], development_origin: str | None) -> None:
        self.origins = frozenset(map(WebOrigin.parse, origins))
        if not self.origins:
            raise ValueError("PERSONAL_AGENT_WEB_ORIGINS must contain at least one origin")
        if any(not origin.secure and not origin.loopback for origin in self.origins):
            raise ValueError("External Web origins must use HTTPS")
        if len({(origin.host, origin.port) for origin in self.origins}) != len(self.origins):
            raise ValueError("Each Web host and port must have a single scheme")
        self.development_origin = WebOrigin.parse(development_origin) if development_origin else None
        if self.development_origin and (not self.development_origin.loopback or self.development_origin.secure):
            raise ValueError("PERSONAL_AGENT_WEB_DEV_ORIGIN must be a loopback HTTP origin")

    def target(self, request: Request) -> WebOrigin | None:
        authorities = request.headers.getlist("host")
        if len(authorities) != 1:
            return None
        authority = authorities[0]
        for origin in self.origins:
            try:
                if WebOrigin.parse(f"{origin.scheme}://{authority}") == origin:
                    return origin
            except ValueError:
                continue
        return None

    def source(self, request: Request, target: WebOrigin, *, required: bool) -> WebOrigin | None:
        sites = request.headers.getlist("sec-fetch-site")
        if sites and (len(sites) != 1 or sites[0] == "cross-site"):
            return None
        origins = request.headers.getlist("origin")
        referrer = not origins
        if referrer:
            origins = request.headers.getlist("referer")
        if not origins:
            return None if required else target
        if len(origins) != 1:
            return None
        try:
            source = WebOrigin.parse(origins[0], referrer=referrer)
        except ValueError:
            return None
        if source == target:
            return source
        if target.loopback and not target.secure and source == self.development_origin:
            return source
        return None
