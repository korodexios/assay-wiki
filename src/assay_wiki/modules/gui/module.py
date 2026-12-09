"""gui: the Obsidian-style browser console, a thin client over the control plane.

The page is static and holds no secret. Everything it shows or does goes through routes
that already exist: `/api/v1/kb/*` for reading notes, `/api/v1/rpc` for every `kdx` command
(the same envelope the CLI prints), and the two routes below for what the CLI keeps in
files: the published policy envelope with the module switches, and the local override.

The settings write is the only thing this module adds. It can switch an optional module
and tighten a policy limit in `kdx.local.yml`; a number above the published limit is
refused, so the page cannot widen the envelope any more than configuration can.
"""

from __future__ import annotations

import shutil
import sys
import threading
import time
import tomllib
import webbrowser
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from korodexios_core import (
    CliArgument,
    CliCommand,
    CliRequest,
    CliSurface,
    CoreContext,
    IpcDiscovery,
    IpcRequest,
    IpcRoute,
    IpcStaticMount,
    Module,
)
from korodexios_core.kernel.ipc import DISCOVERY_NAME

from assay_wiki.contract.exitbands import OUTCOME_CODES
from assay_wiki.domain.fsio import LockHeld, atomic_write_text, exclusive_lock
from assay_wiki.domain.jsonio import loads as json_loads
from assay_wiki.domain.services import contract_dir_of

GUI_PREFIX = "/assay"
INFO_PATH = "/api/v1/gui/info"
SETTINGS_PATH = "/api/v1/gui/settings"
STATIC_DIR = Path(__file__).resolve().parent / "static"
MODULES_DIR = Path(__file__).resolve().parent.parent
READY_WAIT_SECONDS = 30.0

# The switches the page may flip. The mandatory spine (vault ... projections) stays out:
# switching it off would break the gate, so that is a human edit of kdx.yml, not a click.
SWITCHABLE = (
    "trust",
    "importer",
    "triage",
    "machinereview",
    "corpus",
    "retirement",
    "bundle",
    "retrieval",
    "research",
    "gardening",
    "interchange",
    "automation",
    "learning",
    "memory",
    "language",
)


class GuiModule(Module):
    """Publishes the console under /assay and `kdx gui` to open it."""

    name = "gui"
    description = "Obsidian-style browser console over the control plane."
    version = "0.2.6"

    def static_dirs(self) -> tuple[IpcStaticMount, ...]:
        """Serve the page's files; they hold no secret, so they need no token."""
        return (IpcStaticMount(route_prefix=GUI_PREFIX, directory=STATIC_DIR, auth=False),)

    def ipc_routes(self) -> tuple[IpcRoute, ...]:
        """The settings read (viewer) and the settings write (admin)."""
        return (
            IpcRoute(
                path=INFO_PATH,
                handler=self._route_info,
                module=self.name,
                summary="module switches, published policy limits and the local override",
            ),
            IpcRoute(
                path=SETTINGS_PATH,
                handler=self._route_settings,
                methods=("POST",),
                module=self.name,
                role="admin",
                summary="tighten policy limits / switch optional modules in kdx.local.yml",
            ),
        )

    def register_cli(self, surface: CliSurface) -> None:
        """Contribute `kdx gui`, which opens the console of the live daemon."""
        surface.add_command(
            CliCommand(
                name="gui",
                outcome_codes=OUTCOME_CODES,
                help="Open the assay-wiki console (starts the daemon when none is running).",
                module_name=self.name,
                handler=self._gui_command,
                show_in_wizard=False,
                args=(
                    CliArgument(
                        ("--no-browser",),
                        dest="no_browser",
                        action="store_true",
                        help="Print the console URL instead of opening a browser.",
                    ),
                ),
            )
        )

    # -- settings -------------------------------------------------------------------

    def published_limits(self) -> dict[str, int]:
        """Return the limits of `contracts/policy.json`, the ceiling configuration may not pass."""
        folder = contract_dir_of(self.context)
        if folder is None:
            return {}
        try:
            data = json_loads((folder / "policy.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        limits = data.get("limits") if isinstance(data, Mapping) else None
        if not isinstance(limits, Mapping):
            return {}
        return {str(k): int(v) for k, v in limits.items() if isinstance(v, int)}

    def local_file(self) -> Path:
        """Return the gitignored override this module writes."""
        context = self.require_context()
        found = context.paths.local_config_file
        return found if found is not None else context.paths.root / "kdx.local.yml"

    def read_local(self) -> dict[str, Any]:
        """Return the override as nested data; a missing or empty file is an empty override.

        Raises ``LocalFileError`` when the file exists but is not a YAML mapping the page could
        merge into: the page then refuses to write rather than replacing what a person wrote.
        """
        import yaml  # type: ignore[import-untyped]

        path = self.local_file()
        if not path.is_file():
            return {}
        try:
            loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, yaml.YAMLError) as error:
            raise LocalFileError(f"{path.name} cannot be read: {error}") from None
        if loaded is None:
            return {}
        if not isinstance(loaded, Mapping):
            raise LocalFileError(f"{path.name} is not a mapping of settings")
        return dict(loaded)

    def info(self) -> dict[str, Any]:
        """Return what the settings page shows."""
        config = self.require_context().config
        problem = ""
        try:
            local = self.read_local()
        except LocalFileError as error:
            local, problem = {}, str(error)
        policy_local = _mapping(_mapping(local.get("modules")).get("policy"))
        limits = self.published_limits()
        found: dict[str, Any] = {
            "modules": {
                name: config.get_bool(f"modules.{name}.enabled", False) for name in SWITCHABLE
            },
            "limits": {
                key: {"published": value, "local": _whole(policy_local.get(key))}
                for key, value in limits.items()
            },
            "local_file": str(self.local_file()),
            "review_actions": self.review_actions(),
        }
        if problem:
            found["local_error"] = problem
        return found

    def manifests(self) -> dict[str, tuple[bool, tuple[str, ...]]]:
        """Each module's default switch and what it depends on, from its kdx_module.toml."""
        found: dict[str, tuple[bool, tuple[str, ...]]] = {}
        for path in sorted(MODULES_DIR.glob("*/kdx_module.toml")):
            try:
                table = tomllib.loads(path.read_text(encoding="utf-8")).get("module", {})
            except (OSError, ValueError):
                continue
            name = str(table.get("name", path.parent.name))
            needs = tuple(str(item) for item in table.get("depends_on", ()) or ())
            found[name] = (bool(table.get("enabled", True)), needs)
        return found

    def dependency_problems(self, switches: Mapping[str, bool]) -> list[str]:
        """Switches that would leave an enabled module without a module it depends on."""
        config = self.require_context().config
        manifests = self.manifests()
        enabled = {
            name: bool(switches[name])
            if name in switches
            else config.get_bool(f"modules.{name}.enabled", default)
            for name, (default, _needs) in manifests.items()
        }
        problems: list[str] = []
        for name, (_default, needs) in sorted(manifests.items()):
            if not enabled[name]:
                continue
            for need in needs:
                changed = name in switches or need in switches
                if changed and need in enabled and not enabled[need]:
                    problems.append(f"module {name!r} needs {need!r}, which would be off")
        return problems

    def review_actions(self) -> list[dict[str, Any]]:
        """Return which typed actions each case type allows, from the pinned contract."""
        folder = contract_dir_of(self.context)
        if folder is None:
            return []
        try:
            data = json_loads((folder / "review_actions.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        types = data.get("types") if isinstance(data, Mapping) else None
        return [dict(item) for item in types if isinstance(item, Mapping)] if types else []

    def apply_settings(self, payload: Mapping[str, Any]) -> tuple[int, dict[str, Any]]:
        """Validate a settings change, then merge it into the override; refuse, never clamp."""
        import yaml

        switches = payload.get("modules") or {}
        wanted = payload.get("limits") or {}
        if not isinstance(switches, Mapping) or not isinstance(wanted, Mapping):
            return 400, {"error": "expected {modules: {name: bool}, limits: {key: int}}"}
        limits = self.published_limits()
        problems: list[str] = []
        for name, value in switches.items():
            if name not in SWITCHABLE:
                problems.append(f"module {name!r} cannot be switched from the console")
            elif not isinstance(value, bool):
                problems.append(f"module {name!r} needs true or false")
        for key, value in wanted.items():
            if key not in limits:
                problems.append(f"limit {key!r} is not a published limit")
            elif isinstance(value, bool) or not isinstance(value, int) or value < 0:
                problems.append(f"limit {key!r} needs a whole number, 0 or more")
            elif value > limits[key]:
                problems.append(f"limit {key!r}: {value} is above the published {limits[key]}")
        if not problems:
            problems.extend(self.dependency_problems(switches))
        if problems:
            return 422, {"error": "refused", "problems": problems}
        path = self.local_file()
        try:
            with exclusive_lock(path.with_name(path.name + ".lock")):
                return self._merge_local(path, switches, wanted, yaml)
        except LockHeld:
            return 409, {"error": "another settings write is in progress; try again"}
        except OSError as error:
            return 409, {"error": f"{path.name} could not be written: {error}"}

    def _merge_local(
        self, path: Path, switches: Mapping[str, Any], wanted: Mapping[str, Any], yaml: Any
    ) -> tuple[int, dict[str, Any]]:
        """Merge the change into the override, refusing to replace anything it cannot read."""
        try:
            local = self.read_local()
        except LocalFileError as error:
            return 409, {"error": str(error), "hint": "fix the file by hand; nothing was written"}
        section = local.setdefault("modules", {})
        if not isinstance(section, dict):
            return 409, {"error": f"'modules' in {path.name} is not a mapping; nothing was written"}
        touched = [*switches, *(["policy"] if wanted else [])]
        odd = [name for name in touched if not isinstance(section.setdefault(name, {}), dict)]
        if odd:
            return 409, {
                "error": f"modules {odd} in {path.name} are not mappings; nothing was written"
            }
        for name, value in switches.items():
            section[name]["enabled"] = value
        for key, value in wanted.items():
            section["policy"][key] = value
        saved: dict[str, Any] = {
            "saved": True,
            "file": str(path),
            "note": "takes effect on the next run, or after 'kdx reload'",
        }
        # The rewrite cannot keep YAML comments: a file that has some is copied aside first.
        if path.is_file() and "#" in path.read_text(encoding="utf-8"):
            backup = path.with_name(path.name + ".bak")
            shutil.copyfile(path, backup)
            saved["backup"] = str(backup)
        atomic_write_text(path, yaml.safe_dump(local, sort_keys=True))
        return 200, saved

    def _route_info(self, request: IpcRequest) -> dict[str, Any]:
        return self.info()

    def _route_settings(self, request: IpcRequest) -> Any:
        payload = request.payload if isinstance(request.payload, Mapping) else {}
        return self.apply_settings(payload)

    # -- kdx gui --------------------------------------------------------------------

    def _gui_command(self, request: CliRequest) -> int:
        """Open the console of the live daemon, or boot one here and open it once ready."""
        context = request.context
        open_browser = not request.flag("no_browser")
        discovery = IpcDiscovery.load(context.paths.state_dir / DISCOVERY_NAME)
        if discovery is not None and discovery.is_process_alive():
            self._announce(console_url(discovery), open_browser)
            return 0
        chassis = request.options.get("chassis") or context.chassis
        if chassis is None:
            print("[x] no daemon is running and this command has no chassis")
            return 1
        threading.Thread(
            target=self._announce_when_ready,
            args=(chassis, open_browser),
            name="kdx-gui-announce",
            daemon=True,
        ).start()
        chassis.ensure_initialized()
        chassis.start(ipc=True)
        try:
            chassis.run_forever()
        except KeyboardInterrupt:  # pragma: no cover - handled by the signal path
            chassis.signals.request_shutdown()
        return int(chassis.shutdown())

    def _announce_when_ready(self, chassis: Any, open_browser: bool) -> None:
        deadline = time.monotonic() + READY_WAIT_SECONDS
        while time.monotonic() < deadline:
            server = getattr(chassis, "ipc", None)
            discovery = getattr(server, "discovery", None) if server is not None else None
            if discovery is not None and getattr(server, "running", False):
                self._announce(console_url(discovery), open_browser)
                return
            time.sleep(0.1)

    def _announce(self, url: str, open_browser: bool) -> None:
        print(f"console: {url.split('#', 1)[0]}")
        if open_browser and webbrowser.open(url):
            print("[✓] opened the console in your browser")
        else:
            print("[i] open this URL; it carries the session token:")
            print(url)
        sys.stdout.flush()

    def init(self, context: CoreContext) -> None:
        """Keep the context for the settings routes."""
        super().init(context)


class LocalFileError(ValueError):
    """The local override exists but cannot be merged into."""


def _whole(value: Any) -> int:
    """A limit as written in the override, or 0 (the published number stands)."""
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _mapping(value: Any) -> Mapping[str, Any]:
    """Return *value* when it is a mapping, else an empty one."""
    return value if isinstance(value, Mapping) else {}


def console_url(discovery: IpcDiscovery) -> str:
    """Return the console URL with the token in its fragment, never in its query."""
    base = f"{discovery.base_url()}{GUI_PREFIX}/"
    return f"{base}#token={discovery.token}" if discovery.token else base


MODULE = GuiModule()
