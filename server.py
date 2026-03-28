"""
TON Tolk Compiler MCP Server
Wraps the Tolk compiler (via tolk-js) as MCP tools for AI agents.
Bounty: https://github.com/ton-society/grants-and-bounties/issues/1200
"""

import json
import subprocess
import tempfile
import os
from pathlib import Path

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import Tool, TextContent

TOLK_JS_DIR = Path(__file__).parent
TOLK_CLI = TOLK_JS_DIR / "node_modules" / "@ton" / "tolk-js" / "dist" / "cli.js"
STDLIB_DIR = TOLK_JS_DIR / "node_modules" / "@ton" / "tolk-js" / "dist" / "tolk-stdlib"

server = Server("tolk-compiler")


@server.list_tools()
async def list_tools() -> list[Tool]:
    return [
        Tool(
            name="get_compiler_version",
            description="Get the Tolk compiler version.",
            inputSchema={"type": "object", "properties": {}},
        ),
        Tool(
            name="compile_tolk",
            description="Compile Tolk source code to FIFT assembly and BOC bytecode.",
            inputSchema={
                "type": "object",
                "properties": {
                    "source": {
                        "type": "string",
                        "description": "Tolk source code to compile",
                    },
                    "filename": {
                        "type": "string",
                        "description": "Filename for the entrypoint (default: main.tolk)",
                        "default": "main.tolk",
                    },
                    "optimization_level": {
                        "type": "integer",
                        "description": "Optimization level 0-2 (default: 2)",
                        "default": 2,
                    },
                    "with_stack_comments": {
                        "type": "boolean",
                        "description": "Include stack comments in FIFT output",
                        "default": False,
                    },
                    "with_src_line_comments": {
                        "type": "boolean",
                        "description": "Include source line comments in FIFT output",
                        "default": False,
                    },
                },
                "required": ["source"],
            },
        ),
        Tool(
            name="get_stdlib_modules",
            description="List available Tolk standard library modules.",
            inputSchema={"type": "object", "properties": {}},
        ),
    ]


@server.call_tool()
async def call_tool(name: str, arguments: dict) -> list[TextContent]:

    if name == "get_compiler_version":
        try:
            result = subprocess.run(
                ["node", str(TOLK_CLI), "--version"],
                capture_output=True, text=True, timeout=10,
                cwd=str(TOLK_JS_DIR),
            )
            version = result.stdout.strip() or result.stderr.strip()
            return [TextContent(type="text", text=json.dumps({"version": version}))]
        except Exception as e:
            return [TextContent(type="text", text=json.dumps({"error": str(e)}))]

    elif name == "compile_tolk":
        source = arguments["source"]
        filename = arguments.get("filename", "main.tolk")
        opt_level = arguments.get("optimization_level", 2)
        stack_comments = arguments.get("with_stack_comments", False)
        src_comments = arguments.get("with_src_line_comments", False)

        # Use workspace temp dir so subprocess can access it
        import uuid
        tmpdir = os.path.join(str(TOLK_JS_DIR), "_tmp", uuid.uuid4().hex[:8])
        os.makedirs(tmpdir, exist_ok=True)

        try:
            # Write source file
            source_path = os.path.join(tmpdir, filename)
            with open(source_path, "w") as f:
                f.write(source)

            # Build command
            out_path = os.path.join(tmpdir, "out.json")
            cmd = [
                "node", str(TOLK_CLI),
                "--output-json", out_path,
                filename,
            ]
            if stack_comments:
                cmd.append("--with-stack-comments")
            if src_comments:
                cmd.append("--with-src-line-comments")

            result = subprocess.run(
                cmd,
                capture_output=True, text=True, timeout=30,
                cwd=tmpdir,
            )

            # Check if output JSON exists
            if os.path.exists(out_path):
                with open(out_path) as f:
                    output = json.load(f)

                response = {
                    "status": "success" if output.get("fiftCode") else "error",
                }

                if output.get("fiftCode"):
                    response["fift_code"] = output.get("fiftCode", "")
                    response["code_boc_base64"] = output.get("codeBoc64", "")
                    response["code_hash_hex"] = output.get("codeHashHex", "")
                    response["tolk_version"] = output.get("tolkVersion", "")
                    if result.stderr.strip():
                        response["warnings"] = result.stderr.strip()
                else:
                    response["error"] = output.get("message", result.stderr.strip() or "Unknown error")

                return [TextContent(type="text", text=json.dumps(response, indent=2))]

            else:
                # No output file — compilation failed, parse error from stderr
                error_msg = result.stderr.strip() or result.stdout.strip() or "Compilation failed"
                return [TextContent(
                    type="text",
                    text=json.dumps({"status": "error", "error": error_msg})
                )]

        except subprocess.TimeoutExpired:
            return [TextContent(
                type="text",
                text=json.dumps({"status": "error", "error": "Compilation timed out (30s limit)"})
            )]
        except Exception as e:
            return [TextContent(
                type="text",
                text=json.dumps({"status": "error", "error": str(e)})
            )]
        finally:
            # Cleanup temp dir
            import shutil
            if os.path.exists(tmpdir):
                shutil.rmtree(tmpdir, ignore_errors=True)

    elif name == "get_stdlib_modules":
        try:
            modules = []
            if STDLIB_DIR.exists():
                for f in sorted(STDLIB_DIR.glob("*.tolk")):
                    modules.append({
                        "name": f.stem,
                        "file": f.name,
                        "description": f.read_text().split("\n")[0][:100] if f.stat().st_size > 0 else "",
                    })

            return [TextContent(type="text", text=json.dumps({
                "modules": modules,
                "count": len(modules),
                "note": "Standard library modules are automatically available during compilation. You do NOT need to include them in your source — just import them.",
            }, indent=2))]
        except Exception as e:
            return [TextContent(type="text", text=json.dumps({"error": str(e)}))]

    else:
        return [TextContent(type="text", text=f"Unknown tool: {name}")]


async def main():
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
