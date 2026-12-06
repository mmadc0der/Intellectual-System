"""Run repo-local DeepSeek Harness Web with the native Ontologies plugin."""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
from importlib.resources import files
from pathlib import Path
from urllib import error, request

from .harness import _configuration, _plugin

LOOPBACK = "127.0.0.1"
ROOT_PRESET = "isys-ontology-root"
CHILD_PRESET = "isys-ontology-child"


def _preset(id_: str, label: str, description: str, order: int, plugins: list[dict]) -> dict:
    row = _plugin(f"preset-{id_}", "agent-preset", id=id_, description=description,
                  order=order, plugins=plugins)
    row["config"]["name"] = label
    return row


def _web_patch(workspace: Path, ttl_path: Path | None) -> list[dict]:
    built = {row["id"]: row for row in _configuration(workspace)[-1]["insert"]}
    child_plugins = built["ontology-preset"]["config"]["plugins"]
    # MCP scrubs most ambient variables; explicitly pass only the trusted launch option.
    child_plugins[-1]["config"]["env"] = {
        "ISYS_ONTOLOGY_TTL": str(ttl_path) if ttl_path is not None else "",
    }
    delegate = built["delegate-ontology"]
    delegate["config"]["agentPreset"] = CHILD_PRESET
    patches = [
        {"id": id_, "disabled": True}
        for id_ in (
            "preset-standard", "preset-minimal", "preset-ptc", "preset-cordis",
            "session-log-deepseek", "plugin-package-inventory-deepseek",
            "session-title-llm", "tool-agent-team",
        )
    ]
    patches += [
        {"id": "agent-preset-registry", "config": {"default": ROOT_PRESET, "selectedDefault": ROOT_PRESET}},
        {"id": "subagent", "config": {"maxDepth": 1, "maxActiveSubagents": 1}},
        {"insert": [
            _preset(ROOT_PRESET, "Ontology Research", "Coordinate and explain evidence.",
                    1, [built["root-persona"], delegate]),
            _preset(CHILD_PRESET, "Ontology Retriever (child)", "Read-only RDF and SPARQL tools.",
                    2, child_plugins),
        ]},
    ]
    return patches


def _install_ui_patch(launch: Path, port: int) -> dict:
    """Stage a file-based Cordis plugin without npm or user-wide profile changes."""
    source = files("intellectual_system").joinpath("dsh_ontology_ui")
    target = launch / "dsh-ontology-ui"
    target.mkdir()
    for name in ("package.json", "host.mjs", "client.js"):
        (target / name).write_bytes(source.joinpath(name).read_bytes())
    return {"insert": [{
        "id": "isys-ontology-ui", "name": (target / "host.mjs").as_uri(),
        "config": {"port": port},
    }]}


def _local_home(repo_root: Path) -> Path:
    home = (repo_root / ".dsh" / "ontology-web").resolve()
    if not home.is_relative_to(repo_root):
        raise ValueError("Harness state directory must remain inside the selected repo.")
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    return home


def _web_environment(home: Path, ttl_path: Path | None) -> dict[str, str]:
    env = os.environ.copy()
    # Do not let an external DSH_HOME or stale ontology selection silently change the run.
    env.update(
        DSH_HOME=str(home), HOME=str(home), XDG_CACHE_HOME=str(home / "cache"),
        XDG_CONFIG_HOME=str(home / "config"), XDG_DATA_HOME=str(home / "data"),
        XDG_STATE_HOME=str(home / "state"),
    )
    if os.name == "nt":
        env["USERPROFILE"] = str(home)
    env.pop("ISYS_ONTOLOGY_TTL", None)
    if ttl_path is not None:
        env["ISYS_ONTOLOGY_TTL"] = str(ttl_path)
    return env


def _native_command(*, patch: Path, port: int, no_open: bool) -> list[str]:
    try:
        from deepseek_harness_runtime import resolve_bundled_launch_args
    except ImportError as exc:
        raise ValueError("Install the native Web runtime with `uv sync --extra dsh`.") from exc
    bundled = resolve_bundled_launch_args("exe")
    return [*bundled, "web", "--patch", str(patch), "--host", LOOPBACK, "--port", str(port),
            *(["--no-open"] if no_open else [])]


def _wait_for_web(process: subprocess.Popen, url: str, timeout: float = 25.0) -> bool:
    # Do not use any browser session or launch token. The unauthenticated Web shell
    # or a native auth rejection is sufficient to check that the listener is up.
    opener = request.build_opener(request.ProxyHandler({}))
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            return False
        try:
            with opener.open(url, timeout=1) as response:
                return response.status == 200 and process.poll() is None
        except error.HTTPError as response:
            response.close()
            if response.code in (401, 403):
                return process.poll() is None
        except (OSError, error.URLError):
            pass
        time.sleep(0.1)
    return False


def _stop(process: subprocess.Popen) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def _port(value: str) -> int:
    port = int(value)
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError("Use a port between 1 and 65535.")
    return port


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=_port, default=3080, help="Native DeepSeek Harness Web port (default 3080).")
    parser.add_argument("--widget-port", type=_port, default=3081, help="Ontology companion port (default 3081).")
    parser.add_argument("--no-open", action="store_true", help="Let native DSH print its login link without opening it.")
    parser.add_argument("--repo-root", type=Path, default=Path.cwd(), help="Store isolated DSH state under this repo.")
    parser.add_argument("--ontology", type=Path, help="Local Turtle file; omit for the bundled demo.")
    args = parser.parse_args(argv)
    repo = args.repo_root.resolve()
    ttl_path = args.ontology.resolve() if args.ontology is not None else None
    if not repo.is_dir():
        parser.error("--repo-root must be an existing directory.")
    if ttl_path is not None and (not ttl_path.is_file() or ttl_path.suffix.lower() != ".ttl"):
        parser.error("--ontology must be an existing .ttl file.")
    if args.port == args.widget_port:
        parser.error("--port and --widget-port must be different.")

    from .web_widget import make_server

    web_url = f"http://{LOOPBACK}:{args.port}/"
    try:
        with socket.socket() as check:
            if os.name != "nt":
                check.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            check.bind((LOOPBACK, args.port))
        home = _local_home(repo)
        with tempfile.TemporaryDirectory(prefix="launch-", dir=home) as launch:
            patch = Path(launch) / "ontology.patch.yml"
            rows = _web_patch(repo, ttl_path) + [_install_ui_patch(Path(launch), args.widget_port)]
            patch.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
            cmd = _native_command(patch=patch, port=args.port, no_open=args.no_open)
            with make_server(args.widget_port, web_url, ttl_path=ttl_path) as widget:
                worker = threading.Thread(target=widget.serve_forever, name="ontology-widget", daemon=True)
                worker.start()
                try:
                    # The native program owns printing/opening its credential-bearing URL.
                    process = subprocess.Popen(cmd, cwd=repo, env=_web_environment(home, ttl_path))
                    try:
                        if not _wait_for_web(process, web_url):
                            print("Native DeepSeek Harness Web did not start. Check the native output above.", file=sys.stderr)
                            return process.poll() or 1
                        print(f"Ontology companion: http://{LOOPBACK}:{widget.server_address[1]}/", flush=True)
                        return process.wait()
                    finally:
                        _stop(process)
                finally:
                    widget.shutdown()
                    worker.join()
    except KeyboardInterrupt:
        return 130
    except (ValueError, OSError) as exc:
        parser.exit(2, f"{exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
