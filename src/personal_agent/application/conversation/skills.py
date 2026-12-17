"""Skill visibility and name resolution for an authenticated Conversation."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from personal_agent.application.bash_execution.models import BashWorkspaceFile
from personal_agent.application.bash_execution.ports import BashArtifactPort
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, ExecutionScope, SessionId


SkillName = Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=64)]
SkillSource = Literal["project", "user", "bundled"]
LOAD_SKILL_CAPABILITY = "load_skill"


class LoadedSkillIdentity(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    name: SkillName
    source: SkillSource


class LoadedSkill(LoadedSkillIdentity):
    instructions: str = Field(min_length=1)


class InstalledSkill(LoadedSkill):
    description: str = Field(min_length=1, max_length=1024)
    model_invocable: bool = True
    directory: Path = Field(exclude=True)

    def loaded(self) -> LoadedSkill:
        return LoadedSkill(name=self.name, source=self.source, instructions=self.instructions)


@dataclass(frozen=True)
class SkillScript:
    relative_path: str
    content: bytes


class PublishedSkillScripts(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    resource_base: str = Field(min_length=1)
    files: tuple[BashWorkspaceFile, ...] = Field(min_length=1)


def publish_skill_scripts(
    skill: InstalledSkill, scope: ExecutionScope, loaded_files: tuple[BashWorkspaceFile, ...], *, input_root: str,
    read_scripts: Callable[[Path], tuple[SkillScript, ...]], artifacts: BashArtifactPort,
) -> PublishedSkillScripts | None:
    scripts = read_scripts(skill.directory)
    if not scripts:
        return None
    script_digests = tuple((item, sha256(item.content).hexdigest()) for item in scripts)
    revision = canonical_digest([(item.relative_path, digest) for item, digest in script_digests])
    directory = f"skills/{skill.name}/{revision}"
    loaded = {file.name: file for file in loaded_files}
    producer_scope = scope.model_copy(update={"task_id": None})
    files = []
    for item, digest in script_digests:
        path = f"{directory}/{item.relative_path}"
        existing = loaded.get(path)
        if existing is not None:
            metadata = artifacts.describe_upload(existing.resource_ref, principal=scope.principal, owner=scope.principal)
            if (metadata.resource_ref != existing.resource_ref or metadata.content_digest != digest
                    or metadata.size_bytes != len(item.content)):
                raise ValueError("Skill script Artifact differs from the installed version")
            files.append(existing)
            continue
        ref = artifacts.publish_machine(
            execution_scope=producer_scope, producer_key=f"skill-script:{scope.turn_id}:{path}", producer_ref=path,
            filename=Path(item.relative_path).name, content_type="application/octet-stream",
            file_bytes=item.content, kind="skill_script",
        )
        files.append(BashWorkspaceFile(name=path, resource_ref=ref))
    return PublishedSkillScripts(resource_base=f"{input_root}/{directory}", files=tuple(files))


def render_skill_summaries(skills: Mapping[str, InstalledSkill]) -> str:
    return "\n".join(
        "- " + json.dumps({"name": skill.name, "description": skill.description}, ensure_ascii=False)
        for skill in skills.values()
    )


@dataclass(frozen=True, slots=True)
class WebAccount:
    owner: AuthenticatedPrincipal
    home: Path


class SkillLibrary(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    source: SkillSource
    root_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    skills: tuple[InstalledSkill, ...]
    owner: AuthenticatedPrincipal | None = None
    session_id: SessionId | None = None

    @model_validator(mode="after")
    def validate_scope(self) -> "SkillLibrary":
        if (self.source == "bundled") != (self.owner is None):
            raise ValueError("Only bundled skills are shared across principals")
        if (self.source == "project") != (self.session_id is not None):
            raise ValueError("Only project skills require a session")
        if any(skill.source != self.source for skill in self.skills):
            raise ValueError("Skill source does not match library scope")
        if len({skill.name for skill in self.skills}) != len(self.skills):
            raise ValueError("Duplicate skill name in library")
        return self


@dataclass(frozen=True, slots=True)
class SkillProvider:
    libraries: tuple[SkillLibrary, ...]


class SkillCatalog:
    """Immutable startup snapshot. Preserve provider order within each visibility tier."""

    def __init__(self, providers: list[SkillProvider]) -> None:
        self._libraries = tuple(
            library
            for source in ("project", "user", "bundled")
            for provider in providers
            for library in provider.libraries
            if library.source == source
        )

    @property
    def available(self) -> bool:
        return any(skill.model_invocable for library in self._libraries for skill in library.skills)

    def scope_digest(self, principal: AuthenticatedPrincipal, session_id: str, *, source_platform: str) -> str | None:
        libraries = self._visible_libraries(principal, session_id, source_platform=source_platform)
        if all(library.source == "bundled" for library in libraries):
            return None
        return canonical_digest([(library.source, library.root_digest) for library in libraries])

    def visible(
        self, principal: AuthenticatedPrincipal, session_id: str | None, *, source_platform: str | None,
    ) -> dict[str, InstalledSkill]:
        visible = {}
        for library in self._visible_libraries(principal, session_id, source_platform=source_platform):
            for skill in library.skills:
                visible.setdefault(skill.name, skill)
        return {name: skill for name, skill in visible.items() if skill.model_invocable}

    def load(
        self, name: str, scope: ExecutionScope, *, source_platform: str | None,
    ) -> LoadedSkill | None:
        skill = self.visible(scope.principal, scope.session_id, source_platform=source_platform).get(name)
        return skill.loaded() if skill else None

    def resolve_loaded(
        self, loaded: LoadedSkill, scope: ExecutionScope, *, source_platform: str | None,
    ) -> InstalledSkill:
        skill = self.visible(scope.principal, scope.session_id, source_platform=source_platform).get(loaded.name)
        if skill is None or skill.loaded() != loaded:
            raise ValueError("The loaded skill definition cannot be resolved in its authorised source")
        return skill

    def _visible_libraries(
        self, principal: AuthenticatedPrincipal, session_id: str | None, *, source_platform: str | None,
    ) -> tuple[SkillLibrary, ...]:
        return tuple(
            library for library in self._libraries
            if library.source == "bundled" or (
                source_platform == "web" and library.owner == principal
                and (library.session_id is None or library.session_id == session_id)
            )
        )
