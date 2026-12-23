"""bundle: carry chosen parts of a vault to another vault, and take chosen parts back out.

`kdx bundle list` shows what can be packed, `pack` writes one zip outside the vault, `contents`
shows what is inside one (and `--verify` checks every hash), and `unpack` first plans against
the vault it runs in and only with a plan id, a named human and no clash writes anything. It
adds files and records; it never overwrites, never deletes and never decides a review case.
"""

from __future__ import annotations

import json
import os
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from kdx_core import (
    CliArgument,
    CliCommand,
    CliRequest,
    CliSurface,
    CoreContext,
    DiagnosticCheck,
    DiagnosticSeverity,
    Module,
    ScopedConfig,
)

from assay_wiki.contract.exitbands import OUTCOME_CODES, ExitBand
from assay_wiki.contract.validate import load_schema
from assay_wiki.domain import bundle as bd
from assay_wiki.domain import trust as tr
from assay_wiki.domain.actors import acting_user
from assay_wiki.domain.fsio import atomic_write_bytes, atomic_write_text, exclusive_lock
from assay_wiki.domain.ids import is_safe_id
from assay_wiki.domain.jsonio import loads as json_loads
from assay_wiki.domain.reasons import Outcome
from assay_wiki.domain.services import (
    contract_dir_of,
    module_instance,
    reason_registry,
    vault_layout,
)
from assay_wiki.errors import RECORD_ERRORS
from assay_wiki.presentation import detail_or_plain, emit

EMITTED_CODES: tuple[str, ...] = bd.EMITTED_CODES

CODES: Mapping[str, int] = {
    "listed": int(ExitBand.DONE),
    "contents": int(ExitBand.DONE),
    "packed": int(ExitBand.DONE),
    "planned": int(ExitBand.DONE),
    "applied": int(ExitBand.DONE),
    "unchanged": int(ExitBand.NO_WORK),
    "empty": int(ExitBand.NO_WORK),
    "held": int(ExitBand.HELD),
    "stale": int(ExitBand.STALE),
    "refused": int(ExitBand.VALIDATION_FAILED),
}
ACTOR_DEFAULT = "unknown"
SHOWN = 20


@dataclass(frozen=True, slots=True)
class BundleResult:
    kind: str
    codes: tuple[str, ...]
    data: dict[str, Any] = field(default_factory=dict)


def _refused(code: str, **data: Any) -> BundleResult:
    return BundleResult("refused", (code,), dict(data))


class BundleModule(Module):
    name = "bundle"
    description = (
        "Pack chosen corpora and folders with the records they rest on into one file, and "
        "unpack chosen parts into another vault by plan, without ever overwriting."
    )
    version = "0.8.1"

    def __init__(self) -> None:
        super().__init__()
        self._context: CoreContext | None = None
        self._rules: bd.BundleRules | None = None

    def init(self, context: CoreContext) -> None:
        super().init(context)
        self._context = context
        contract_dir = contract_dir_of(context)
        self._rules = bd.bundle_rules(contract_dir) if contract_dir is not None else None

    def on_config_reload(self, config: ScopedConfig) -> None:
        self.init(self.require_context())

    # ------------------------------------------------------------------ reading

    def items(self) -> BundleResult:
        """What this vault can pack."""
        layout = vault_layout(self._context)
        if layout is None or self._rules is None:
            return _refused("CONTRACT_MISSING")
        listed = bd.list_items(layout)
        if not listed:
            return BundleResult("empty", ("BNDL_EMPTY",), {"items": []})
        return BundleResult(
            "listed", ("BNDL_LISTED",), {"items": [item.as_dict() for item in listed]}
        )

    def pack(
        self,
        destination: str,
        items: Sequence[str] = (),
        *,
        everything: bool = False,
        share: bool = False,
        author: str = "",
    ) -> BundleResult:
        """Write the chosen items, and the records they rest on, to one zip outside the vault.

        With *share* only notes leave, without their trust block and without any record of
        this vault's judgement, under an author's name: tiers are never shared.
        """
        layout = vault_layout(self._context)
        rules = self._rules
        if layout is None or rules is None:
            return _refused("CONTRACT_MISSING")
        target = Path(destination).expanduser()
        try:
            target = target.resolve()
        except OSError:
            return _refused("BNDL_DESTINATION_INVALID", destination=destination)
        root = layout.root.resolve()
        if (
            not destination
            or target.suffix.lower() != ".zip"
            or target.exists()
            or root == target
            or root in target.parents
            or not target.parent.is_dir()
        ):
            return _refused("BNDL_DESTINATION_INVALID", destination=destination)
        if share and not is_safe_id(author):
            return _refused("BNDL_AUTHOR_INVALID", author=author)
        if everything:
            chosen = bd.list_items(layout)
        else:
            chosen, unknown = bd.resolve_items(layout, items)
            if unknown:
                return _refused("BNDL_ITEM_UNKNOWN", item=unknown)
        selection = bd.select(layout, chosen)
        if share:
            chosen = self._shareable(layout, chosen, selection)
        if not chosen or not selection.files:
            return BundleResult("empty", ("BNDL_EMPTY",), {"items": [i.item_id for i in chosen]})
        if len(selection.files) > rules.max_files or any(
            path.stat().st_size > rules.max_member_bytes for path in selection.files.values()
        ):
            return _refused("BNDL_LIMIT_EXCEEDED", files=len(selection.files))
        manifest = bd.build_manifest(
            chosen,
            selection,
            _stamps(),
            kind=bd.KIND_SHARE if share else bd.KIND_COPY,
            author=author,
        )
        if manifest["total_bytes"] > rules.max_bytes:
            return _refused("BNDL_LIMIT_EXCEEDED", bytes=manifest["total_bytes"])
        partial = target.with_name(target.name + ".part")
        try:
            with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED) as archive:
                _add(archive, bd.MANIFEST_NAME, bd.manifest_bytes(manifest))
                for member in sorted(selection.files):
                    data = selection.override.get(member)
                    _add(
                        archive,
                        f"files/{member}",
                        data if data is not None else selection.files[member].read_bytes(),
                    )
                for kind, name in sorted(selection.ledger):
                    _add(
                        archive,
                        f"ledger/{kind}/{name}",
                        bd.record_bytes(selection.ledger[(kind, name)], kind),
                    )
            os.replace(partial, target)
        except OSError:
            partial.unlink(missing_ok=True)
            return _refused("BNDL_DESTINATION_INVALID", destination=destination)
        return BundleResult(
            "packed",
            ("BNDL_PACKED",),
            {
                "bundle_id": bd.bundle_id(rules, manifest),
                "destination": str(target),
                "items": [item.item_id for item in chosen],
                "files": len(manifest["files"]),
                "records": len(manifest["ledger"]),
                "bytes": manifest["total_bytes"],
                "size_on_disk": target.stat().st_size,
                "kind": manifest["kind"],
            },
        )

    def contents(self, path: str, *, verify: bool = False) -> BundleResult:
        """What a bundle carries; with *verify* every member is hashed against the manifest."""
        layout = vault_layout(self._context)
        rules = self._rules
        if layout is None or rules is None:
            return _refused("CONTRACT_MISSING")
        opened = self._open(path, layout)
        if isinstance(opened, BundleResult):
            return opened
        archive, manifest = opened
        with archive:
            if verify:
                bad = self._verify(archive, manifest, None)
                if bad:
                    return _refused("BNDL_VERIFY_FAILED", member=bad)
            return BundleResult(
                "contents",
                ("BNDL_CONTENTS",),
                {
                    "bundle_id": bd.bundle_id(rules, manifest),
                    "kind": manifest.get("kind", bd.KIND_COPY),
                    "author": manifest.get("author", ""),
                    "verified": verify,
                    "files": len(manifest["files"]),
                    "records": len(manifest["ledger"]),
                    "bytes": manifest["total_bytes"],
                    "items": [
                        {
                            "item": row["item"],
                            "label": row.get("label", ""),
                            "files": len(row["files"]),
                            "records": len(row["ledger"]),
                        }
                        for row in manifest["items"]
                    ],
                },
            )

    # ------------------------------------------------------------------ writing

    def unpack(
        self,
        path: str,
        *,
        only: Sequence[str] = (),
        apply: str = "",
        skip_clashes: bool = False,
        actor: str = "",
        actor_kind: str = "",
        trust: str = "",
    ) -> BundleResult:
        """Plan what unpacking would do here; with the plan id and a human, do exactly that.

        A shared bundle's notes arrive by the receiver's choice of *trust*: `review` (the
        default) puts them under raw/shared for the ordinary gate and Review, `bronze` keeps
        them in the wiki as not yet reviewed, `silver` keeps them as trusted by this human.
        Gold is never available: only an attestation of this vault's own makes Gold.
        """

        layout = vault_layout(self._context)
        rules = self._rules
        contract_dir = contract_dir_of(self._context)
        if layout is None or rules is None or contract_dir is None:
            return _refused("CONTRACT_MISSING")
        opened = self._open(path, layout)
        if isinstance(opened, BundleResult):
            return opened
        archive, manifest = opened
        with archive:
            offered = [str(row["item"]) for row in manifest["items"]]
            unknown = next((name for name in only if name not in offered), "")
            if unknown:
                return _refused("BNDL_ITEM_UNKNOWN", item=unknown, offered=offered)
            chosen = list(only) or offered
            kind = str(manifest.get("kind", bd.KIND_COPY))
            mode = trust or ("review" if kind == bd.KIND_SHARE else "")
            if (kind == bd.KIND_SHARE and mode not in bd.TRUST_CHOICES) or (
                kind != bd.KIND_SHARE and trust
            ):
                return _refused("BNDL_TRUST_UNKNOWN", trust=trust, kind=kind)
            layers = {"wiki": layout.layer_folder("wiki"), "raw": layout.layer_folder("raw")}
            author = str(manifest.get("author", ""))
            place = (
                (lambda member: bd.share_target(layers, author, member, mode))
                if kind == bd.KIND_SHARE
                else None
            )
            trust_rules = (
                module_instance(self._context, "trust").rules()
                if kind == bd.KIND_SHARE and mode in {"bronze", "silver"}
                else None
            )
            view = (
                (lambda data: bd.shared_text(data, lambda text: tr.split_block(text, trust_rules)))
                if trust_rules is not None
                else None
            )
            rows = bd.classify(layout, manifest, chosen, place, view)
            bundle = bd.bundle_id(rules, manifest)
            plan_id = bd.plan_id_for(bundle, rows, skip_clashes)
            counts = {
                state: sum(1 for row in rows if row.state == state)
                for state in ("new", "same", "clash")
            }
            clashes = [f"{row.kind}:{row.name}" for row in rows if row.state == "clash"]
            summary: dict[str, Any] = {
                "bundle_id": bundle,
                "kind": kind,
                "trust": mode,
                "plan_id": plan_id,
                "items": chosen,
                "new": counts["new"],
                "already_here": counts["same"],
                "clashes": counts["clash"],
                "clash_examples": clashes[:SHOWN],
            }
            if not apply:
                if counts["new"] == 0 and counts["clash"] == 0:
                    return BundleResult("unchanged", ("BNDL_NOTHING_NEW",), summary)
                codes = ("BNDL_PLANNED", "BNDL_CONFLICT") if counts["clash"] else ("BNDL_PLANNED",)
                return BundleResult("planned", codes, summary)
            if apply != plan_id:
                return BundleResult("stale", ("BNDL_PLAN_UNKNOWN",), summary)
            if not actor or actor_kind != "human":
                return _refused("BNDL_HUMAN_REQUIRED", **summary)
            if counts["clash"] and not skip_clashes:
                return BundleResult("held", ("BNDL_CONFLICT",), summary)
            if counts["new"] == 0:
                return BundleResult("unchanged", ("BNDL_NOTHING_NEW",), summary)
            fresh = [row for row in rows if row.state == "new"]
            bad = self._verify(archive, manifest, {(r.kind, r.member or r.name) for r in fresh})
            if bad:
                return _refused("BNDL_VERIFY_FAILED", member=bad)
            problem = self._invalid_record(archive, fresh, contract_dir, kind == bd.KIND_SHARE)
            if problem:
                return _refused("BNDL_RECORD_INVALID", record=problem)
            lock = layout.root / layout.disposable_dir / "locks" / "bundle.lock"
            lock.parent.mkdir(parents=True, exist_ok=True)
            with exclusive_lock(lock):
                if kind == bd.KIND_SHARE and mode in {"bronze", "silver"}:
                    written, failed = self._write_kept(archive, layout, fresh, mode, bundle, actor)
                    if failed:
                        return _refused(failed[0], **summary)
                else:
                    written = self._write(archive, layout, fresh)
            counts_done = {
                "files": written[0],
                "records": written[1],
                "clashes_skipped": counts["clash"],
            }
            counts_done["trust"] = mode  # type: ignore[assignment]
            self._record(layout, rules, bundle, manifest, actor, actor_kind, chosen, counts_done)
            summary["written"] = counts_done
            summary["tiers"] = self._tiers([row.name for row in fresh if row.kind == "file"])
            if kind == bd.KIND_SHARE and mode == "review":
                summary["next"] = "kdx preflight: the notes are new work for the gate and Review"
            return BundleResult("applied", ("BNDL_APPLIED",), summary)

    # ------------------------------------------------------------------ internals

    def _open(
        self, path: str, layout: Any
    ) -> tuple[zipfile.ZipFile, dict[str, Any]] | BundleResult:
        rules = self._rules
        assert rules is not None
        layers = (layout.layer_folder("wiki"), layout.layer_folder("raw"))
        try:
            archive = zipfile.ZipFile(Path(path).expanduser(), "r")
        except (OSError, zipfile.BadZipFile, ValueError):
            return _refused("BNDL_BUNDLE_INVALID", file=path)
        try:
            info = archive.getinfo(bd.MANIFEST_NAME)
            if info.file_size > rules.max_member_bytes:
                archive.close()
                return _refused("BNDL_LIMIT_EXCEEDED", file=path)
            manifest = json_loads(archive.read(info).decode("utf-8"))
        except (KeyError, ValueError, OSError, zipfile.BadZipFile, UnicodeDecodeError):
            archive.close()
            return _refused("BNDL_BUNDLE_INVALID", file=path)
        problems = bd.check_manifest(manifest, layers, rules)
        if problems:
            archive.close()
            return _refused("BNDL_BUNDLE_INVALID", file=path, problems=list(problems))
        return archive, manifest

    def _verify(
        self,
        archive: zipfile.ZipFile,
        manifest: Mapping[str, Any],
        only: set[tuple[str, str]] | None,
    ) -> str:
        """The first member that is missing, too large, or does not match its hash; or ''."""
        rules = self._rules
        assert rules is not None
        for row in manifest["files"]:
            if only is not None and ("file", row["path"]) not in only:
                continue
            bad = self._check_member(archive, f"files/{row['path']}", row["sha256"], rules)
            if bad:
                return bad
        for row in manifest["ledger"]:
            if only is not None and (row["kind"], row["name"]) not in only:
                continue
            bad = self._check_member(
                archive, f"ledger/{row['kind']}/{row['name']}", row["sha256"], rules
            )
            if bad:
                return bad
        return ""

    @staticmethod
    def _check_member(archive: zipfile.ZipFile, name: str, digest: str, rules: Any) -> str:
        try:
            info = archive.getinfo(name)
            if info.file_size > rules.max_member_bytes:
                return name
            return "" if bd.sha256_of(archive.read(info)) == digest else name
        except (KeyError, OSError, zipfile.BadZipFile, RuntimeError):
            return name

    def _invalid_record(
        self,
        archive: zipfile.ZipFile,
        rows: Sequence[bd.PlanRow],
        contract_dir: Path,
        share: bool = False,
    ) -> str:
        for row in rows:
            if row.kind == "file":
                if share and row.name.endswith(".md"):
                    try:
                        archive.read(f"files/{row.member}").decode("utf-8")
                    except (KeyError, OSError, UnicodeDecodeError):
                        return row.name
                continue
            try:
                payload = json_loads(archive.read(f"ledger/{row.kind}/{row.name}").decode("utf-8"))
            except (KeyError, ValueError, OSError, UnicodeDecodeError):
                return f"{row.kind}/{row.name}"
            if bd.ledger_problem(payload, row.kind, contract_dir, load_schema):
                return f"{row.kind}/{row.name}"
        return ""

    @staticmethod
    def _write(
        archive: zipfile.ZipFile, layout: Any, rows: Sequence[bd.PlanRow]
    ) -> tuple[int, int]:
        files = records = 0
        durable = layout.root / layout.durable_dir
        for row in rows:
            if row.kind == "file":
                atomic_write_bytes(
                    layout.root / row.name, archive.read(f"files/{row.member or row.name}")
                )
                files += 1
            else:
                folder = durable / bd.LEDGER_BY_KIND[row.kind][0]
                folder.mkdir(parents=True, exist_ok=True)
                bd.write_record(
                    folder / row.name, row.kind, archive.read(f"ledger/{row.kind}/{row.name}")
                )
                records += 1
        return files, records

    def _shareable(
        self, layout: Any, chosen: Sequence[bd.Item], selection: bd.Selection
    ) -> list[bd.Item]:
        """Narrow a selection to notes without their trust block, as a share sends them."""
        trust = module_instance(self._context, "trust")
        rules = trust.rules() if trust is not None else None
        wiki = layout.layer_folder("wiki") + "/"
        keep = {member: path for member, path in selection.files.items() if member.startswith(wiki)}
        selection.files = keep
        selection.ledger = {}
        for member, path in keep.items():
            if member.endswith(".md") and rules is not None:
                selection.override[member] = bd.shared_text(
                    path.read_bytes(), lambda text: tr.split_block(text, rules)
                )
        kept: list[bd.Item] = []
        for item in chosen:
            files = [name for name in selection.by_item[item.item_id][0] if name in keep]
            selection.by_item[item.item_id] = (files, [])
            if files:
                kept.append(item)
        return kept

    def _write_kept(
        self,
        archive: zipfile.ZipFile,
        layout: Any,
        rows: Sequence[bd.PlanRow],
        mode: str,
        bundle: str,
        actor: str,
    ) -> tuple[tuple[int, int], tuple[str, ...]]:
        """Write shared notes into the wiki through the transaction spine, with a tier block.

        Each note arrives as `bronze` or `silver`, origin external, bound to its own bytes and
        receipted like any other write; files that are not notes are copied as they are.
        """
        trust = module_instance(self._context, "trust")
        txn = module_instance(self._context, "txn")
        rules = trust.rules() if trust is not None else None
        if trust is None or txn is None or rules is None:
            return (0, 0), ("CONTRACT_MISSING",)
        operations: list[dict[str, Any]] = []
        plain: list[bd.PlanRow] = []
        for row in rows:
            if row.kind != "file":
                continue
            if not row.name.endswith(".md"):
                plain.append(row)
                continue
            text = archive.read(f"files/{row.member}").decode("utf-8")
            fields = {
                "tier": mode,
                "attestation": "",
                "bound_hash": tr.body_hash(text),
                "origin": "external",
            }
            operations.append(
                {
                    "action": "create_note",
                    "target": row.name,
                    "body": tr.compose(fields, text, rules),
                }
            )
        step = max(1, int(txn.max_operations()))
        for index in range(0, len(operations), step):
            result = txn.apply_operations(
                operations[index : index + step],
                subject=f"share:{bundle[3:]}_{index // step}",
                mode="reviewed",
                actor=actor or ACTOR_DEFAULT,
                trust_block=True,
            )
            if result.kind not in ("applied", "replay"):
                return (index, 0), tuple(result.codes) or ("BNDL_RECORD_INVALID",)
        files = len(operations) + self._write(archive, layout, plain)[0]
        return (files, 0), ()

    def _record(
        self,
        layout: Any,
        rules: bd.BundleRules,
        bundle: str,
        manifest: Mapping[str, Any],
        actor: str,
        actor_kind: str,
        chosen: Sequence[str],
        counts: Mapping[str, int],
    ) -> None:
        record = bd.new_record(
            rules,
            bundle,
            bd.sha256_of(bd.manifest_bytes(manifest)),
            actor or ACTOR_DEFAULT,
            actor_kind,
            chosen,
            counts,
            _stamps(),
        )
        folder = layout.root / rules.folder
        folder.mkdir(parents=True, exist_ok=True)
        try:
            atomic_write_text(
                folder / f"{record['record_id']}.json",
                json.dumps(record, indent=2, sort_keys=True) + bd.NL,
            )
        except RECORD_ERRORS:
            return

    def _tiers(self, notes: Sequence[str]) -> dict[str, int]:
        """How the notes that arrived are trusted here (Gold only with their attestation)."""
        trust = module_instance(self._context, "trust")
        wiki = [path for path in notes if path.startswith("wiki/")]
        if trust is None or not wiki:
            return {}
        tally: dict[str, int] = {}
        for tier in trust.tiers_of(wiki).values():
            key = str(tier) or "unknown"
            tally[key] = tally.get(key, 0) + 1
        return tally

    # ------------------------------------------------------------------ surface

    def diagnostics(self) -> tuple[DiagnosticCheck, ...]:
        if self._rules is None:
            return (
                DiagnosticCheck(
                    name="bundle-contract",
                    message="the bundle contract is unreadable",
                    severity=DiagnosticSeverity.ERROR,
                    hint="Restore contracts/bundle.json and re-pin the bundle.",
                    module=self.name,
                ),
            )
        return ()

    def register_cli(self, surface: CliSurface) -> None:
        surface.add_command(
            CliCommand(
                name="bundle",
                outcome_codes=OUTCOME_CODES,
                help="Pack chosen parts of the vault into one file, and unpack chosen parts.",
                module_name=self.name,
                subcommands=(
                    CliCommand(
                        name="list",
                        help="What this vault can pack: each documentation corpus and folder.",
                        module_name=self.name,
                        handler=_list_command,
                        args=_json_args(),
                    ),
                    CliCommand(
                        name="pack",
                        help="Write the chosen items and the records they rest on to one zip.",
                        module_name=self.name,
                        handler=_pack_command,
                        args=_pack_args(),
                    ),
                    CliCommand(
                        name="contents",
                        help="Show what a bundle carries; --verify checks every hash.",
                        module_name=self.name,
                        handler=_contents_command,
                        args=_contents_args(),
                    ),
                    CliCommand(
                        name="unpack",
                        help="Plan, then with the plan id and a human, add the chosen parts here.",
                        module_name=self.name,
                        handler=_unpack_command,
                        args=_unpack_args(),
                    ),
                ),
            )
        )


def _add(archive: zipfile.ZipFile, name: str, data: bytes) -> None:
    """One member with a fixed date, so the same selection always packs to the same bytes."""
    info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o644 << 16
    archive.writestr(info, data)


def _stamps() -> dict[str, str]:
    from assay_wiki.version import stamps

    return stamps()


def _module(request: CliRequest) -> Any:
    return module_instance(request.context, "bundle")


def _outcome(request: CliRequest, result: BundleResult) -> int:
    registry = reason_registry(request.context)
    details = tuple(detail_or_plain(registry, code) for code in result.codes)
    return emit(
        Outcome(
            verdict=result.kind, band=CODES[result.kind], details=details, data=dict(result.data)
        ),
        as_json=bool(request.flag("as_json")),
    )


def _missing(request: CliRequest) -> int:
    return emit(
        Outcome(verdict="unregistered", band=int(ExitBand.ENVIRONMENT), details=(), data={}),
        as_json=bool(request.flag("as_json")),
    )


def _names(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value] if value else []
    return [str(item) for item in value or [] if str(item)]


def _list_command(request: CliRequest) -> int:
    module = _module(request)
    return _missing(request) if module is None else _outcome(request, module.items())


def _pack_command(request: CliRequest) -> int:
    module = _module(request)
    if module is None:
        return _missing(request)
    return _outcome(
        request,
        module.pack(
            str(request.option("out", "")),
            _names(request.option("item", [])),
            everything=bool(request.flag("everything")),
            share=bool(request.flag("share")),
            author=str(request.option("author", "")),
        ),
    )


def _contents_command(request: CliRequest) -> int:
    module = _module(request)
    if module is None:
        return _missing(request)
    return _outcome(
        request,
        module.contents(str(request.option("file", "")), verify=bool(request.flag("verify"))),
    )


def _unpack_command(request: CliRequest) -> int:
    module = _module(request)
    if module is None:
        return _missing(request)
    return _outcome(
        request,
        module.unpack(
            str(request.option("file", "")),
            only=_names(request.option("only", [])),
            apply=str(request.option("apply", "")),
            skip_clashes=bool(request.flag("skip_clashes")),
            actor=acting_user(request, ""),
            actor_kind=str(request.option("actor_kind", "")),
            trust=str(request.option("trust", "")),
        ),
    )


def _json_args() -> tuple[CliArgument, ...]:
    return (
        CliArgument(
            ("--json",),
            dest="as_json",
            action="store_true",
            help="Emit the machine-readable envelope.",
        ),
    )


def _pack_args() -> tuple[CliArgument, ...]:
    return (
        *_json_args(),
        CliArgument(
            ("out",), dest="out", help="the bundle file to write (a .zip outside the vault)"
        ),
        CliArgument(
            ("--item",),
            dest="item",
            nargs="*",
            default=[],
            help="what to pack: corpus:NAME or path:wiki/FOLDER (see 'bundle list')",
        ),
        CliArgument(
            ("--everything",), dest="everything", action="store_true", help="pack every item"
        ),
        CliArgument(
            ("--share",),
            dest="share",
            action="store_true",
            help="send only notes, without their trust tier, under your name",
        ),
        CliArgument(
            ("--author",), dest="author", type="str", default="", help="your name on a share"
        ),
    )


def _contents_args() -> tuple[CliArgument, ...]:
    return (
        *_json_args(),
        CliArgument(("file",), dest="file", help="the bundle"),
        CliArgument(("--verify",), dest="verify", action="store_true", help="hash every member"),
    )


def _unpack_args() -> tuple[CliArgument, ...]:
    return (
        *_json_args(),
        CliArgument(("file",), dest="file", help="the bundle"),
        CliArgument(
            ("--only",), dest="only", nargs="*", default=[], help="unpack only these items"
        ),
        CliArgument(
            ("--apply",), dest="apply", type="str", default="", help="the plan id to apply"
        ),
        CliArgument(
            ("--skip-clashes",),
            dest="skip_clashes",
            action="store_true",
            help="leave files that already exist with other content, write the rest",
        ),
        CliArgument(("--actor",), dest="actor", type="str", default="", help="who is unpacking"),
        CliArgument(
            ("--actor-kind",),
            dest="actor_kind",
            type="str",
            default="",
            help="must be human to apply",
        ),
        CliArgument(
            ("--trust",),
            dest="trust",
            type="str",
            default="",
            help="for a share: review (default), bronze or silver",
        ),
    )


MODULE = BundleModule()
