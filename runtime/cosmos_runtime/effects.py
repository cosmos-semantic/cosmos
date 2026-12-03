from __future__ import annotations

import json
import os
import re
import shutil
from tools import cosmos_proc as subprocess
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from .authorization import AuthorizedEffect
from .model import RuntimeEvent, utc_now


class AdapterBoundaryError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class AdapterResult:
    actual_action: str
    actual_resource_ref: str
    actual_parameters: dict[str, Any] = field(default_factory=dict)
    output: Any = None
    evidence: tuple[dict[str, Any], ...] = ()
    dry_run: bool = False

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["evidence"] = list(self.evidence)
        return data


class _AdapterBase:
    def __init__(self, services=None):
        self.services = services

    def _assert_authorized(
        self,
        authorized: AuthorizedEffect,
        *,
        action: str,
        resource_ref: str,
    ) -> None:
        if authorized.decision.result != "allow":
            raise AdapterBoundaryError("adapter requires an allow authorization decision")
        if authorized.effect.action != action:
            raise AdapterBoundaryError(
                f"authorized action {authorized.effect.action!r} does not match adapter action {action!r}"
            )
        if authorized.effect.resource_ref != resource_ref:
            raise AdapterBoundaryError("adapter resource does not match authorized resource")

    def _safe_value(self, value: Any) -> Any:
        if isinstance(value, bytes):
            return {"bytes": len(value)}
        if isinstance(value, str) and len(value) > 2048:
            return value[:2048] + "…"
        return value

    def _record(self, authorized: AuthorizedEffect, result: AdapterResult) -> None:
        if self.services is None:
            return
        episode = self.services.store.get_episode(authorized.effect.episode_id)
        if episode is None:
            return
        payload = result.to_dict()
        payload["output"] = self._safe_value(payload.get("output"))
        self.services.store.append_event(RuntimeEvent(
            episode_id=authorized.effect.episode_id,
            event_type="runtime.adapter.result",
            occurred_at=utc_now(),
            correlation_id=episode.correlation_id,
            payload={
                "effect_id": authorized.effect.effect_id,
                "authorization_decision_id": authorized.decision.decision_id,
                "result": payload,
            },
        ))


class _PathScope:
    def __init__(self, root: Path | str):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def safe_path(self, raw: str | Path) -> Path:
        candidate = Path(raw)
        if not candidate.is_absolute():
            candidate = self.root / candidate
        resolved = candidate.resolve(strict=False)
        try:
            resolved.relative_to(self.root)
        except ValueError as exc:
            raise AdapterBoundaryError(f"path escapes sandbox root: {raw}") from exc
        return resolved


class FilesystemAdapter(_AdapterBase, _PathScope):
    ACTIONS = {
        "filesystem.read",
        "filesystem.write",
        "filesystem.create",
        "filesystem.delete",
    }

    def __init__(self, root: Path | str, services=None):
        _AdapterBase.__init__(self, services)
        _PathScope.__init__(self, root)

    def execute(self, authorized: AuthorizedEffect) -> AdapterResult:
        action = authorized.effect.action
        resource = authorized.effect.resource_ref
        if action not in self.ACTIONS:
            raise AdapterBoundaryError(f"unsupported filesystem action: {action}")
        self._assert_authorized(authorized, action=action, resource_ref=resource)
        path = self.safe_path(resource)
        params = dict(authorized.effect.parameters)
        dry_run = bool(params.get("dry_run", False))

        if action == "filesystem.read":
            output = path.read_text(encoding=params.get("encoding", "utf-8"))
        elif action in {"filesystem.write", "filesystem.create"}:
            content = str(params.get("content", ""))
            if action == "filesystem.create" and path.exists():
                raise AdapterBoundaryError("filesystem.create target already exists")
            if not dry_run:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content, encoding=params.get("encoding", "utf-8"))
            output = {"path": str(path), "bytes": len(content.encode()), "applied": not dry_run}
        else:
            if not path.exists():
                raise FileNotFoundError(path)
            if not dry_run:
                if path.is_dir():
                    raise AdapterBoundaryError("directory deletion is not supported by this adapter")
                path.unlink()
            output = {"path": str(path), "deleted": not dry_run}

        result = AdapterResult(
            actual_action=action,
            actual_resource_ref=resource,
            actual_parameters={k: v for k, v in params.items() if k != "content"},
            output=output,
            evidence=({"path": str(path), "exists_after": path.exists()},),
            dry_run=dry_run,
        )
        self._record(authorized, result)
        return result


class RepositoryAdapter(_AdapterBase, _PathScope):
    ACTIONS = {
        "repository.read",
        "repository.write",
        "repository.branch.create",
    }

    def __init__(self, repository_ref: str, root: Path | str, services=None):
        _AdapterBase.__init__(self, services)
        _PathScope.__init__(self, root)
        self.repository_ref = repository_ref

    def execute(self, authorized: AuthorizedEffect) -> AdapterResult:
        action = authorized.effect.action
        self._assert_authorized(
            authorized,
            action=action,
            resource_ref=self.repository_ref,
        )
        if action not in self.ACTIONS:
            raise AdapterBoundaryError(f"unsupported repository action: {action}")

        params = dict(authorized.effect.parameters)
        dry_run = bool(params.get("dry_run", False))
        output: Any
        evidence: tuple[dict[str, Any], ...]

        if action == "repository.read":
            path = self.safe_path(params["path"])
            output = path.read_text(encoding=params.get("encoding", "utf-8"))
            evidence = ({"path": str(path), "operation": "read"},)
        elif action == "repository.write":
            path = self.safe_path(params["path"])
            content = str(params.get("content", ""))
            if not dry_run:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content, encoding=params.get("encoding", "utf-8"))
            output = {"path": str(path), "bytes": len(content.encode()), "applied": not dry_run}
            evidence = ({"path": str(path), "operation": "write", "applied": not dry_run},)
        else:
            branch = str(params["branch"])
            if not re.fullmatch(r"[A-Za-z0-9._/-]+", branch) or ".." in branch or branch.startswith("-"):
                raise AdapterBoundaryError("invalid branch name")
            if not dry_run:
                subprocess.run(
                    ["git", "-C", str(self.root), "branch", branch],
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=float(params.get("timeout_seconds", 30)),
                )
            output = {"branch": branch, "applied": not dry_run}
            evidence = ({"branch": branch, "operation": "branch.create", "applied": not dry_run},)

        result = AdapterResult(
            actual_action=action,
            actual_resource_ref=self.repository_ref,
            actual_parameters={k: v for k, v in params.items() if k != "content"},
            output=output,
            evidence=evidence,
            dry_run=dry_run,
        )
        self._record(authorized, result)
        return result


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise AdapterBoundaryError(f"redirect requires new authorization: {newurl}")


class NetworkAdapter(_AdapterBase):
    def __init__(
        self,
        *,
        allowed_hosts: set[str] | frozenset[str],
        allowed_methods: set[str] | frozenset[str] = frozenset({"GET"}),
        allowed_schemes: set[str] | frozenset[str] = frozenset({"https"}),
        services=None,
        transport: Callable[[str, str, dict[str, str], bytes | None, float], tuple[int, bytes, dict[str, str]]] | None = None,
    ):
        super().__init__(services)
        self.allowed_hosts = set(allowed_hosts)
        self.allowed_methods = {m.upper() for m in allowed_methods}
        self.allowed_schemes = set(allowed_schemes)
        self.transport = transport

    def execute(self, authorized: AuthorizedEffect) -> AdapterResult:
        action = "network.request"
        url = authorized.effect.resource_ref
        self._assert_authorized(authorized, action=action, resource_ref=url)
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme not in self.allowed_schemes:
            raise AdapterBoundaryError("network scheme outside adapter scope")
        if parsed.hostname not in self.allowed_hosts:
            raise AdapterBoundaryError("network host outside adapter scope")

        params = dict(authorized.effect.parameters)
        method = str(params.get("method", "GET")).upper()
        if method not in self.allowed_methods:
            raise AdapterBoundaryError("network method outside adapter scope")
        headers = {str(k): str(v) for k, v in (params.get("headers") or {}).items()}
        body = params.get("body")
        body_bytes = None if body is None else (
            body if isinstance(body, bytes) else str(body).encode()
        )
        timeout = float(params.get("timeout_seconds", 30))

        if self.transport is not None:
            status, response_body, response_headers = self.transport(
                url, method, headers, body_bytes, timeout
            )
        else:
            opener = urllib.request.build_opener(_NoRedirect())
            request = urllib.request.Request(url, data=body_bytes, headers=headers, method=method)
            try:
                with opener.open(request, timeout=timeout) as response:
                    status = int(response.status)
                    response_body = response.read()
                    response_headers = dict(response.headers.items())
            except urllib.error.HTTPError as exc:
                status = int(exc.code)
                response_body = exc.read()
                response_headers = dict(exc.headers.items())

        result = AdapterResult(
            actual_action=action,
            actual_resource_ref=url,
            actual_parameters={"method": method},
            output={
                "status": status,
                "body": response_body.decode("utf-8", errors="replace"),
                "headers": response_headers,
            },
            evidence=({"status": status, "url": url, "method": method},),
        )
        self._record(authorized, result)
        return result


@dataclass(frozen=True, slots=True)
class ToolOutcome:
    output: Any
    nested_effects: tuple[dict[str, Any], ...] = ()


class ToolAdapter(_AdapterBase):
    def __init__(self, services=None):
        super().__init__(services)
        self.handlers: dict[str, Callable[[dict[str, Any]], ToolOutcome | Any]] = {}

    def register(self, tool_ref: str, handler: Callable[[dict[str, Any]], ToolOutcome | Any]) -> None:
        if tool_ref in self.handlers:
            raise ValueError(f"duplicate tool: {tool_ref}")
        self.handlers[tool_ref] = handler

    def execute(self, authorized: AuthorizedEffect) -> AdapterResult:
        tool_ref = authorized.effect.resource_ref
        self._assert_authorized(authorized, action="tool.invoke", resource_ref=tool_ref)
        if tool_ref not in self.handlers:
            raise AdapterBoundaryError(f"tool not registered: {tool_ref}")
        raw = self.handlers[tool_ref](dict(authorized.effect.parameters))
        outcome = raw if isinstance(raw, ToolOutcome) else ToolOutcome(output=raw)
        if outcome.nested_effects:
            raise AdapterBoundaryError(
                "tool attempted nested material effects; each nested effect requires independent authorization"
            )
        result = AdapterResult(
            actual_action="tool.invoke",
            actual_resource_ref=tool_ref,
            actual_parameters=dict(authorized.effect.parameters),
            output=outcome.output,
            evidence=({"tool_ref": tool_ref, "invoked": True},),
        )
        self._record(authorized, result)
        return result


class ExternalSystemAdapter(_AdapterBase):
    def __init__(self, services=None):
        super().__init__(services)
        self.handlers: dict[tuple[str, str], Callable[[dict[str, Any]], Any]] = {}

    def register(self, action: str, resource_ref: str, handler: Callable[[dict[str, Any]], Any]) -> None:
        key = (action, resource_ref)
        if key in self.handlers:
            raise ValueError(f"duplicate external handler: {key}")
        self.handlers[key] = handler

    def execute(self, authorized: AuthorizedEffect) -> AdapterResult:
        action = authorized.effect.action
        resource = authorized.effect.resource_ref
        self._assert_authorized(authorized, action=action, resource_ref=resource)
        handler = self.handlers.get((action, resource))
        if handler is None:
            raise AdapterBoundaryError("external operation is not registered")
        output = handler(dict(authorized.effect.parameters))
        result = AdapterResult(
            actual_action=action,
            actual_resource_ref=resource,
            actual_parameters=dict(authorized.effect.parameters),
            output=output,
            evidence=({"external_resource": resource, "action": action},),
        )
        self._record(authorized, result)
        return result


class CredentialBroker:
    """Ephemeral secret mediation. Secret material is never written to runtime evidence."""

    def __init__(self, resolver: Callable[[str], str], services=None):
        self.resolver = resolver
        self.services = services

    def use(
        self,
        *,
        credential_authorization: AuthorizedEffect,
        target_authorization: AuthorizedEffect,
        credential_ref: str,
        callback: Callable[[str], Any],
    ) -> Any:
        if credential_authorization.decision.result != "allow":
            raise AdapterBoundaryError("credential authorization is not allow")
        if credential_authorization.effect.action != "credential.use":
            raise AdapterBoundaryError("credential token does not authorize credential.use")
        if credential_authorization.effect.resource_ref != credential_ref:
            raise AdapterBoundaryError("credential token resource mismatch")
        if target_authorization.decision.result != "allow":
            raise AdapterBoundaryError("target effect is not authorized")

        secret = self.resolver(credential_ref)
        result = callback(secret)
        if self.services is not None:
            episode = self.services.store.get_episode(target_authorization.effect.episode_id)
            if episode is not None:
                self.services.store.append_event(RuntimeEvent(
                    episode_id=episode.episode_id,
                    event_type="runtime.credential.used",
                    occurred_at=utc_now(),
                    correlation_id=episode.correlation_id,
                    payload={
                        "credential_ref": credential_ref,
                        "credential_effect_id": credential_authorization.effect.effect_id,
                        "target_effect_id": target_authorization.effect.effect_id,
                    },
                ))
        return result


class ProcessSandbox(_AdapterBase, _PathScope):
    """Bubblewrap-backed process isolation with no unrestricted host fallback.

    Arbitrary commands are only launched through a configured isolation backend.
    If Bubblewrap is unavailable and no backend is explicitly supplied, execution
    fails closed. The workspace is the only writable host path mounted, system
    runtime directories are read-only, and the network namespace is unshared.
    """

    def __init__(
        self,
        root: Path | str,
        *,
        allowed_environment_keys: set[str] | frozenset[str] = frozenset(),
        services=None,
        sandbox_executable: str | None = None,
        runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    ):
        _AdapterBase.__init__(self, services)
        _PathScope.__init__(self, root)
        self.allowed_environment_keys = set(allowed_environment_keys)
        self.sandbox_executable = sandbox_executable
        self.runner = runner or subprocess.run

    def _backend(self) -> str:
        backend = self.sandbox_executable or shutil.which("bwrap")
        if not backend:
            raise AdapterBoundaryError(
                "process execution requires a configured Bubblewrap isolation backend; "
                "unrestricted host subprocess fallback is prohibited"
            )
        return backend

    def _sandbox_command(self, cwd: Path, command: list[str]) -> list[str]:
        backend = self._backend()
        relative = cwd.relative_to(self.root)
        sandbox_cwd = "/workspace"
        if relative.parts:
            sandbox_cwd += "/" + "/".join(relative.parts)

        argv = [
            backend,
            "--die-with-parent",
            "--new-session",
            "--unshare-all",
            "--proc", "/proc",
            "--dev", "/dev",
            "--tmpfs", "/tmp",
        ]
        # Provide only the runtime needed to launch ordinary binaries. These
        # mounts are read-only; host data directories such as /home, /var, /tmp,
        # and /etc are not exposed.
        for system_path in ("/usr", "/bin", "/sbin", "/lib", "/lib64"):
            if Path(system_path).exists():
                argv.extend(["--ro-bind", system_path, system_path])

        argv.extend([
            "--bind", str(self.root), "/workspace",
            "--chdir", sandbox_cwd,
            "--",
            *command,
        ])
        return argv

    def execute(self, authorized: AuthorizedEffect) -> AdapterResult:
        cwd_ref = authorized.effect.resource_ref
        self._assert_authorized(
            authorized,
            action="filesystem.execute",
            resource_ref=cwd_ref,
        )
        cwd = self.safe_path(cwd_ref)
        params = dict(authorized.effect.parameters)
        command = params.get("command")
        if not isinstance(command, list) or not command or not all(isinstance(x, str) for x in command):
            raise AdapterBoundaryError("sandbox command must be a non-empty argv list")
        requested_env = params.get("env") or {}
        disallowed = set(requested_env) - self.allowed_environment_keys
        if disallowed:
            raise AdapterBoundaryError(f"sandbox environment keys outside scope: {sorted(disallowed)}")
        env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": "/workspace",
            "TMPDIR": "/tmp",
        }
        env.update({
            k: os.environ[k]
            for k in self.allowed_environment_keys
            if k in os.environ
        })
        env.update({str(k): str(v) for k, v in requested_env.items()})

        sandbox_command = self._sandbox_command(cwd, command)
        completed = self.runner(
            sandbox_command,
            env=env,
            shell=False,
            capture_output=True,
            text=True,
            timeout=float(params.get("timeout_seconds", 30)),
        )
        result = AdapterResult(
            actual_action="filesystem.execute",
            actual_resource_ref=cwd_ref,
            actual_parameters={
                "command": command,
                "returncode": completed.returncode,
                "sandbox_backend": "bubblewrap",
                "network_isolated": True,
            },
            output={
                "stdout": completed.stdout,
                "stderr": completed.stderr,
                "returncode": completed.returncode,
            },
            evidence=({
                "returncode": completed.returncode,
                "cwd": str(cwd),
                "sandbox_backend": "bubblewrap",
                "network_isolated": True,
            },),
        )
        self._record(authorized, result)
        return result


class AdapterRegistry:
    def __init__(self):
        self._handlers: dict[str, Callable[[AuthorizedEffect], AdapterResult]] = {}

    def register(self, action: str, handler: Callable[[AuthorizedEffect], AdapterResult]) -> None:
        if action in self._handlers:
            raise ValueError(f"duplicate adapter action: {action}")
        self._handlers[action] = handler

    def execute(self, authorized: AuthorizedEffect) -> AdapterResult:
        handler = self._handlers.get(authorized.effect.action)
        if handler is None:
            raise AdapterBoundaryError(f"no adapter registered for action {authorized.effect.action}")
        return handler(authorized)
