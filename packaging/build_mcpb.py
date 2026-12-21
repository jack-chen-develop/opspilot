"""Build a deterministic, allowlisted UV bundle and matching registry metadata."""
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "packaging" / "mcpb"
MODULES = "__init__ approval audit command_guard config credentials hardware hardware_probe mcp_server memory redactor ssh_pool storage".split()


def build():
    manifest = json.loads((SOURCE / "manifest.json").read_text(encoding="utf8"))
    version = manifest["version"]
    repo = manifest["repository"]["url"]
    deps = (ROOT / "requirements-mcp.txt").read_text().splitlines()
    project = (
        '[project]\nname = "opspilot-mcp"\n'
        f'version = "{version}"\nrequires-python = ">=3.10"\n'
        f'dependencies = {json.dumps(deps)}\n'
    )
    files = {"pyproject.toml": project}
    for path in [SOURCE / "manifest.json", SOURCE / "server.py", ROOT / "LICENSE"]:
        files[path.name] = path.read_text(encoding="utf8")
    for module in MODULES:
        path = f"ops_agent/{module}.py"
        files[path] = (ROOT / path).read_text(encoding="utf8")
    output = ROOT / "dist" / "opspilot.mcpb"
    output.parent.mkdir(exist_ok=True)
    with ZipFile(output, "w") as bundle:
        for name, content in sorted(files.items()):
            info = ZipInfo(name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            bundle.writestr(info, content.encode())
    registry = {
        "$schema": "https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json",
        "name": "io.github.jack-chen-develop/opspilot",
        "title": "OpsPilot",
        "description": manifest["description"],
        "repository": {"url": repo, "source": "github"},
        "version": version,
        "packages": [{
            "registryType": "mcpb",
            "identifier": f"{repo}/releases/download/v{version}/{output.name}",
            "fileSha256": hashlib.sha256(output.read_bytes()).hexdigest(),
            "transport": {"type": "stdio"},
        }],
    }
    (ROOT / "server.json").write_text(json.dumps(registry, indent=2) + "\n", encoding="utf8")


if __name__ == "__main__":
    build()
