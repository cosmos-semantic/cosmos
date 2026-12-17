#!/usr/bin/env python3
"""A minimal MCP client for the zero-step demo (scripts/demo/m5z_autodetect.ps1).

It starts the Cosmos MCP server the way an AI tool does: the server's working directory is the folder, the
client optionally advertises workspace roots and answers ``roots/list`` with that folder, and the server
runs with the given python (a fresh venv). Each invocation is a new server process, like a new session.

  python m5z_client.py --python <venv python> --folder <dir> [--roots] [--home <dir>]
      [--call <tool> --args <json>]... [--wait-task <task>]

Prints one JSON object: the answers to each call (payload parsed, seconds taken), and for --wait-task the
seconds until the server stopped saying "attaching" for that task.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import tomllib
from pathlib import Path


class Client:
    def __init__(self, argv: list[str], folder: Path, roots: bool, home: str | None,
                 extra_env: dict[str, str] | None = None) -> None:
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PWD=str(folder))  # tools that read PWD see the folder
        if extra_env:
            env.update({str(k): str(v) for k, v in extra_env.items()})
        if home:
            # The server's notion of the home folder (refusals). On Windows expanduser reads USERPROFILE first.
            env["HOME"] = home
            env["USERPROFILE"] = home
        self.folder = folder
        self.roots = roots
        self.proc = subprocess.Popen(argv, cwd=str(folder), env=env,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     text=True, encoding="utf-8", bufsize=1)
        self.next_id = 1

    def send(self, message: dict) -> None:
        self.proc.stdin.write(json.dumps(message) + "\n")
        self.proc.stdin.flush()

    def read(self) -> dict:
        line = self.proc.stdout.readline()
        if not line:
            raise SystemExit("server closed: " + (self.proc.stderr.read() or "")[-800:])
        return json.loads(line)

    def request(self, method: str, params: dict | None = None) -> dict:
        request_id = self.next_id
        self.next_id += 1
        self.send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params or {}})
        while True:
            message = self.read()
            if message.get("method") == "roots/list":
                if self.roots:
                    uri = self.folder.resolve().as_uri()
                    self.send({"jsonrpc": "2.0", "id": message["id"], "result": {"roots": [{"uri": uri}]}})
                else:
                    self.send({"jsonrpc": "2.0", "id": message["id"],
                               "error": {"code": -32601, "message": "roots not supported"}})
                continue
            if message.get("id") == request_id:
                return message

    def initialize(self) -> dict:
        capabilities = {"roots": {"listChanged": True}} if self.roots else {}
        reply = self.request("initialize", {"protocolVersion": "2024-11-05", "capabilities": capabilities,
                                            "clientInfo": {"name": "m5z-demo", "version": "1"}})
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return reply

    def call(self, tool: str, arguments: dict) -> dict:
        started = time.perf_counter()
        reply = self.request("tools/call", {"name": tool, "arguments": arguments})
        seconds = round(time.perf_counter() - started, 3)
        text = reply["result"]["content"][0]["text"] if "result" in reply else json.dumps(reply.get("error"))
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            payload = {"raw": text}
        return {"tool": tool, "arguments": arguments, "seconds": seconds, "payload": payload,
                "is_error": bool(reply.get("result", {}).get("isError"))}

    def close(self) -> None:
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        self.proc.wait(timeout=60)


def load_vscode_server_config(config_path: Path | str) -> tuple[list[str], dict[str, str] | None]:
    """Parse ``servers.cosmos`` from a VS Code ``mcp.json`` file into ``(argv, env)``."""
    data = json.loads(Path(config_path).read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError(f"{config_path}: expected JSON object")
    servers = data.get("servers")
    if not isinstance(servers, dict) or not isinstance(servers.get("cosmos"), dict):
        raise ValueError(f"{config_path}: missing servers.cosmos object")
    server = servers["cosmos"]
    if server.get("type") != "stdio":
        raise ValueError(f"{config_path}: servers.cosmos must have type='stdio'")
    command = server.get("command")
    args = server.get("args", [])
    if not isinstance(command, str) or not command:
        raise ValueError(f"{config_path}: servers.cosmos.command must be a non-empty string")
    if not isinstance(args, list) or not all(isinstance(item, str) for item in args):
        raise ValueError(f"{config_path}: servers.cosmos.args must be a list of strings")
    raw_env = server.get("env")
    extra_env: dict[str, str] | None = None
    if raw_env is not None:
        if not isinstance(raw_env, dict):
            raise ValueError(f"{config_path}: servers.cosmos.env must be a JSON object")
        extra_env = {str(k): str(v) for k, v in raw_env.items()}
    return [command, *args], extra_env


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--python", required=True)
    parser.add_argument("--codex-config", default=None,
                        help="start the server exactly as this Codex config.toml registers it (mcp_servers.cosmos)")
    parser.add_argument("--vscode-config", default=None,
                        help="start the server exactly as this VS Code mcp.json registers it (servers.cosmos)")
    parser.add_argument("--folder", required=True)
    parser.add_argument("--roots", action="store_true")
    parser.add_argument("--home", default=None)
    parser.add_argument("--call", action="append", default=[])
    parser.add_argument("--args", action="append", default=[])
    parser.add_argument("--wait-task", default=None)
    parser.add_argument("--wait-seconds", type=int, default=600)
    parser.add_argument("--out", default=None, help="write the JSON here instead of stdout")
    options = parser.parse_args()

    if options.codex_config and options.vscode_config:
        parser.error("--codex-config and --vscode-config are mutually exclusive")
    extra_env: dict[str, str] | None = None
    if options.codex_config:
        server = tomllib.loads(Path(options.codex_config).read_text(encoding="utf-8"))["mcp_servers"]["cosmos"]
        argv = [server["command"], *server["args"]]
    elif options.vscode_config:
        argv, extra_env = load_vscode_server_config(options.vscode_config)
    else:
        argv = [options.python, "-m", "tools.cosmos_mcp_server"]
    client = Client(argv, Path(options.folder), options.roots, options.home, extra_env=extra_env)
    result: dict = {"initialize_instructions_start": ""}
    try:
        init = client.initialize()
        result["initialize_instructions_start"] = (init.get("result", {}).get("instructions") or "")[:80]
        result["calls"] = []
        for index, tool in enumerate(options.call):
            value = options.args[index] if index < len(options.args) else "{}"
            # --args is a JSON file (a path), or inline JSON; a file avoids shell quoting of the JSON.
            arguments = json.loads(Path(value).read_text(encoding="utf-8-sig")) if Path(value).is_file() else json.loads(value)
            result["calls"].append(client.call(tool, arguments))
        if options.wait_task:
            started = time.perf_counter()
            attempts = []
            while True:
                answer = client.call("cosmos_bind", {"task": options.wait_task})
                attempts.append({"status": answer["payload"].get("status"), "seconds": answer["seconds"]})
                if answer["payload"].get("status") not in ("attaching", "absent"):
                    break
                if time.perf_counter() - started > options.wait_seconds:
                    break
                time.sleep(2)
            result["wait"] = {"seconds_until_ready": round(time.perf_counter() - started, 3),
                              "attempts": len(attempts), "first": attempts[0] if attempts else None,
                              "last": attempts[-1] if attempts else None,
                              "answer": answer["payload"] if attempts else None}
    finally:
        client.close()
    text = json.dumps(result, indent=2)
    if options.out:
        Path(options.out).write_text(text, encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
