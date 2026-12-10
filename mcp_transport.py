"""Shared JSON-RPC transport for local STDIO MCP connectors."""

import json
import sqlite3
import subprocess


LEGACY_PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
MODERN_PROTOCOL = "2026-07-28"
MAX_RPC_BYTES = 256_000


def field(kind, description, **properties):
    return {"type": kind, "description": description, **properties}


def tool(name, description, properties, required=(), readonly=True):
    return {
        "name": name,
        "description": description,
        "inputSchema": {"type": "object", "properties": properties,
                        "required": list(required), "additionalProperties": False},
        "annotations": {"readOnlyHint": readonly, "destructiveHint": not readonly,
                        "openWorldHint": name in {"codex_start", "codex_session_send", "codex_session_compact",
                                                  "send_to_codex"}},
    }


def validate_arguments(schema, arguments):
    if not isinstance(arguments, dict):
        raise ValueError("Tool arguments must be a JSON object")
    fields = schema["properties"]
    if set(arguments).difference(fields) or set(schema["required"]).difference(arguments):
        raise ValueError("Unexpected or missing tool arguments")
    for key, value in arguments.items():
        spec = fields[key]
        expected = {"string": str, "integer": int, "array": list}[spec["type"]]
        if type(value) is not expected or ("enum" in spec and value not in spec["enum"]):
            raise ValueError(f"Invalid value for {key}")
        if expected is list and (len(value) > spec["maxItems"] or any(
                not isinstance(name, str) or not name.strip() or len(name) > 120 or "\0" in name
                for name in value)):
            raise ValueError(f"Invalid value for {key}")


def rpc_error(request_id, code, message):
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def rpc(bridge, request):
    if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
        return rpc_error(None, -32600, "Invalid request")
    if "id" not in request:
        return None
    request_id = request["id"]
    method = request.get("method")
    if not isinstance(method, str):
        return rpc_error(request_id, -32600, "Invalid method")
    params = request.get("params", {})
    if not isinstance(params, dict):
        return rpc_error(request_id, -32602, "Invalid params")
    metadata = params.get("_meta", {})
    if not isinstance(metadata, dict):
        return rpc_error(request_id, -32602, "Invalid metadata")
    requested = metadata.get("io.modelcontextprotocol/protocolVersion")
    if requested is not None and requested != MODERN_PROTOCOL and requested not in LEGACY_PROTOCOLS:
        error = rpc_error(request_id, -32022, "Unsupported protocol version")
        error["error"]["data"] = {"requested": requested, "supported": [MODERN_PROTOCOL, *LEGACY_PROTOCOLS]}
        return error
    instructions = bridge.instructions
    info = bridge.server_info
    if method == "initialize":
        version = params.get("protocolVersion")
        result = {
            "protocolVersion": version if version in LEGACY_PROTOCOLS else LEGACY_PROTOCOLS[0],
            "capabilities": {"tools": {}},
            "serverInfo": info,
            "instructions": instructions,
        }
    elif method == "server/discover":
        result = {"supportedVersions": [MODERN_PROTOCOL, *LEGACY_PROTOCOLS],
                  "capabilities": {"tools": {}}, "instructions": instructions,
                  "_meta": {"io.modelcontextprotocol/serverInfo": info}}
    elif method == "tools/list":
        result = {"tools": bridge.tools}
    elif method == "tools/call":
        try:
            content = bridge.call(params.get("name"), params.get("arguments", {}))
            result = {"content": [{"type": "text", "text": json.dumps(content, ensure_ascii=False)}]}
        except (KeyError, TypeError, ValueError, OSError, sqlite3.Error, subprocess.SubprocessError) as error:
            result = {"isError": True, "content": [{"type": "text", "text": str(error)}]}
    elif method == "ping":
        result = {}
    elif method in {"prompts/list", "resources/list", "resources/templates/list"}:
        result = {{"prompts/list": "prompts", "resources/list": "resources",
                   "resources/templates/list": "resourceTemplates"}[method]: []}
    else:
        return rpc_error(request_id, -32601, "Method not found")
    if method == "server/discover" or requested == MODERN_PROTOCOL:
        result["resultType"] = "complete"
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def serve(bridge, incoming, outgoing):
    while True:
        line = incoming.readline(MAX_RPC_BYTES + 1)
        if not line:
            return
        if len(line) > MAX_RPC_BYTES:
            print(json.dumps(rpc_error(None, -32600, "MCP request exceeds the local size limit")),
                  file=outgoing, flush=True)
            return
        try:
            request = json.loads(line)
        except (ValueError, UnicodeError, RecursionError):
            response = rpc_error(None, -32700, "Invalid JSON")
        else:
            response = rpc(bridge, request)
        if response is not None:
            print(json.dumps(response), file=outgoing, flush=True)
