"""M11a: canonical language, derived translations, the glossary, and a reviewed switch."""

from __future__ import annotations

import contextlib
import hashlib
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from korodexios_core import Chassis, ChassisOptions

from assay_wiki.modules.language.module import (
    _language_apply_command,
    _language_glossary_command,
    _language_projections_command,
    _language_sources_command,
    _language_status_command,
    _language_translate_command,
)
from tests.conftest import REPO_ROOT, module_of, request_for, with_suppressed_errors

NL = chr(10)
NOTE = "# Chassis" + NL + NL + "The engine runs one deterministic pass over the vault." + NL
GERMAN = (
    "# Fahrgestell" + NL + NL + "Das Fahrgestell fuehrt einen deterministischen Durchlauf aus." + NL
)


@contextlib.contextmanager
def language_chassis(vault: Path, canonical: str = "en") -> Iterator[Any]:
    """Boot the chassis with the dormant language layer awake in one canonical language."""
    instance = Chassis.create(
        ChassisOptions(
            home=REPO_ROOT,
            instance_lock=False,
            install_signals=False,
            cli_overrides={
                "core.ipc.enabled": False,
                "core.log.file_enabled": False,
                "core.log.level": "CRITICAL",
                "modules.vault.root": str(vault),
                "modules.language.enabled": True,
                "modules.language.canonical": canonical,
            },
        )
    )
    instance.ensure_initialized()
    try:
        yield instance
    finally:
        with_suppressed_errors(lambda: instance.shutdown())


def language(chassis: Any) -> Any:
    return module_of(chassis, "language")


def write_note(vault: Path, rel: str, body: str) -> Path:
    path = vault / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return path


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def render(
    chassis: Any, path: str = "wiki/topics/chassis.md", into: str = "de", **options: Any
) -> Any:
    """Render one note through the language layer."""
    settings = {"text": GERMAN, "model": "local-llm", "model_version": "1"}
    settings.update(options)
    return language(chassis).translate(path, into, **settings)


def test_a_translation_is_a_derived_projection(vault: Path) -> None:
    with language_chassis(vault) as instance:
        note = write_note(vault, "wiki/topics/chassis.md", NOTE)
        before = digest(note)

        result = render(instance)
        assert result.kind == "translated", result.codes
        assert result.codes == ("LANG_TRANSLATED",)
        projection = vault / "data/translations/de/wiki/topics/chassis.md"
        assert projection.is_file()
        assert projection.read_text(encoding="utf-8") == GERMAN
        assert digest(note) == before, "a projection never rewrites canonical content"

        records = language(instance).projections()
        assert len(records) == 1
        record = records[0]
        assert record["derived"] is True
        assert record["language"] == "de"
        assert record["base_hash"] == before
        assert record["model"] == {"name": "local-llm", "version": "1"}
        assert record["state"] == "current"
        assert record["stamps"]["kit"]

        assert _language_projections_command(request_for(instance, as_json=True)) == 0
        assert _language_status_command(request_for(instance, as_json=True)) == 0


def test_a_projection_goes_stale_when_the_note_moves(vault: Path) -> None:
    with language_chassis(vault) as instance:
        write_note(vault, "wiki/topics/chassis.md", NOTE)
        render(instance)
        written = vault / "data/translations/de/wiki/topics/chassis.md"
        rendered = written.read_text(encoding="utf-8")

        write_note(vault, "wiki/topics/chassis.md", NOTE + NL + "A new paragraph." + NL)
        report = language(instance).report()
        assert report["projections"][0]["state"] == "stale"
        assert "LANG_TRANSLATION_STALE" in report["codes"]
        assert written.read_text(encoding="utf-8") == rendered, "stale is reported, not rewritten"


def test_a_translation_names_its_model(vault: Path) -> None:
    with language_chassis(vault) as instance:
        write_note(vault, "wiki/topics/chassis.md", NOTE)

        nameless = render(instance, model="")
        assert nameless.kind == "refused"
        assert nameless.codes == ("LANG_MODEL_REQUIRED",)
        assert not (vault / "data/translations").exists()

        malformed = render(instance, model="Local LLM")
        assert malformed.kind == "refused"
        assert malformed.codes == ("LANG_MODEL_INVALID",)

        absent = language(instance).translate("wiki/topics/gone.md", "de", text=GERMAN)
        assert absent.kind == "refused"
        assert absent.codes == ("LANG_NOTE_ABSENT",)

        foreign = render(instance, into="xx")
        assert foreign.kind == "refused"
        assert foreign.codes == ("LANG_TARGET_UNKNOWN",)

        assert (
            _language_translate_command(
                request_for(instance, path="wiki/topics/gone.md", into="de")
            )
            == 20
        )


def test_the_glossary_keeps_terms_consistent(vault: Path) -> None:
    with language_chassis(vault) as instance:
        write_note(
            vault,
            "wiki/topics/engine.md",
            "# Engine" + NL + NL + "The engine runs one deterministic pass." + NL,
        )
        added = language(instance).glossary_add(
            "engine", {"en": "engine", "de": "Maschine"}, actor="alex"
        )
        assert added.kind == "applied", added.codes
        assert added.codes == ("LANG_GLOSSARY_CURRENT",)

        wrong = render(
            instance,
            path="wiki/topics/engine.md",
            text="# Motor" + NL + NL + "Der Motor laeuft." + NL,
        )
        assert wrong.kind == "refused"
        assert wrong.codes == ("LANG_GLOSSARY_CONFLICT",)
        assert wrong.data["terms"] == ["engine"]
        assert not (vault / "data/translations/de/wiki/topics/engine.md").exists()

        right = render(
            instance,
            path="wiki/topics/engine.md",
            text="# Maschine"
            + NL
            + NL
            + "Die Maschine fuehrt einen deterministischen Durchlauf aus."
            + NL,
        )
        assert right.kind == "translated", right.codes

        language(instance).glossary_remove("engine", actor="alex")
        language(instance).glossary_add("engine", {"en": "engine", "de": "Antrieb"}, actor="alex")
        report = language(instance).report()
        assert report["projections"][0]["state"] == "stale", (
            "a glossary edit invalidates its renderings"
        )


def test_a_language_switch_is_reviewed_and_plan_bound(vault: Path) -> None:
    from tests.test_decisions import decide

    with language_chassis(vault) as instance:
        note = write_note(vault, "wiki/topics/chassis.md", NOTE)
        render(instance)
        render(instance, into="en", text=NOTE)
        before = digest(note)

        queued = language(instance).switch("de", actor="alex")
        assert queued.kind == "queued", queued.codes
        assert queued.codes == ("LANG_SWITCH_QUEUED",)
        assert digest(note) == before, "a preview writes no knowledge"
        cases = [
            item for item in module_of(instance, "review").cases() if item.kind == "language_switch"
        ]
        assert len(cases) == 1

        held = language(instance).switch_apply(queued.plan_id, actor="alex")
        assert held.kind == "held"
        assert held.codes == ("LANG_SWITCH_HELD",)

        decide(instance, cases[0].case_id, action="approve", actor="alex")

    with language_chassis(vault, canonical="de") as moved:
        applied = language(moved).switch_apply(queued.plan_id, actor="alex")
        assert applied.kind == "applied", applied.codes
        assert applied.codes == ("LANG_SWITCH_APPLIED",)
        assert digest(note) == before, "a switch never rewrites a note"
        migrations = language(moved).migrations()
        assert len(migrations) == 1
        assert migrations[0]["from_language"] == "en"
        assert migrations[0]["to_language"] == "de"
        report = language(moved).report()
        states = {str(row["language"]): str(row["state"]) for row in report["projections"]}
        assert states == {"de": "current", "en": "superseded"}
        assert language(moved).switch_apply(queued.plan_id, actor="alex").kind == "replayed"


def test_a_migration_refuses_a_diverged_configuration(vault: Path) -> None:
    from tests.test_decisions import decide

    with language_chassis(vault) as instance:
        write_note(vault, "wiki/topics/chassis.md", NOTE)
        queued = language(instance).switch("de", actor="alex")
        cases = [
            item for item in module_of(instance, "review").cases() if item.kind == "language_switch"
        ]
        decide(instance, cases[0].case_id, action="approve", actor="alex")

        diverged = language(instance).switch_apply(queued.plan_id, actor="alex")
        assert diverged.kind == "stale"
        assert diverged.codes == ("LANG_SWITCH_CONFIG_DIVERGED",)
        assert (
            _language_apply_command(request_for(instance, plan_id=queued.plan_id, as_json=True))
            == 40
        )

        unknown = language(instance).switch_apply("0" * 64, actor="alex")
        assert unknown.kind == "refused"
        assert unknown.codes == ("LANG_PLAN_UNKNOWN",)


def test_sources_keep_their_own_language(vault: Path) -> None:
    with language_chassis(vault) as instance:
        write_note(vault, "raw/german.md", "# Deutsch" + NL + NL + "Eine Maschine laeuft." + NL)
        module_of(instance, "identity").capture(vault / "raw/german.md", language="de")
        rows = language(instance).sources()
        assert len(rows) == 1
        assert rows[0]["language"] == "de"
        assert rows[0]["route"] == "translate"
        assert _language_sources_command(request_for(instance, as_json=True)) == 0


def test_a_disabled_language_layer_does_zero_work(chassis: Any, vault: Path) -> None:
    assert chassis.registry.get("language") is None
    write_note(vault, "wiki/topics/chassis.md", NOTE)
    chassis.start()
    assert chassis.run_once() == 0
    assert not (vault / "data/translations").exists()
    assert not (vault / "data/glossary").exists()
    assert "language" not in chassis.registry.names()


def test_a_broken_projection_record_is_a_contract_failure(vault: Path) -> None:
    with language_chassis(vault) as instance:
        write_note(vault, "wiki/topics/chassis.md", NOTE)
        render(instance)
        folder = language(instance).folder()
        path = next(iter(sorted(folder.glob("tr-*.json"))))
        payload = json.loads(path.read_text(encoding="utf-8"))
        del payload["model"]
        path.write_text(json.dumps(payload), encoding="utf-8")

        assert language(instance).broken() == (path.name,)
        assert _language_projections_command(request_for(instance, as_json=True)) == 20
        errors = [
            check for check in language(instance).diagnostics() if check.severity.value == "error"
        ]
        assert [check.name for check in errors] == ["language-records"]


def test_the_canonical_language_must_be_allowed(vault: Path) -> None:
    with language_chassis(vault, canonical="xx") as instance:
        status = language(instance).status()
        assert status["kind"] == "refused"
        assert status["codes"] == ("LANG_CANONICAL_UNKNOWN",)
        assert _language_status_command(request_for(instance, as_json=True)) == 20
        errors = [
            check for check in language(instance).diagnostics() if check.severity.value == "error"
        ]
        assert [check.name for check in errors] == ["language-canonical"]
        assert language(instance).switch("en", actor="alex").kind == "refused"


def test_glossary_entries_are_durable_and_deduplicated(vault: Path) -> None:
    with language_chassis(vault) as instance:
        added = language(instance).glossary_add("kit", {"en": "kit", "de": "Bausatz"}, actor="alex")
        assert added.kind == "applied"
        again = language(instance).glossary_add(
            "kit", {"en": "kit", "de": "Ausruestung"}, actor="alex"
        )
        assert again.kind == "refused"
        assert again.codes == ("LANG_GLOSSARY_DUPLICATE",)

        invalid = language(instance).glossary_add("x" * 200, {"en": "x", "de": "y"}, actor="alex")
        assert invalid.kind == "refused"
        assert invalid.codes == ("LANG_GLOSSARY_INVALID",)
        thin = language(instance).glossary_add("solo", {"en": "solo"}, actor="alex")
        assert thin.kind == "refused"
        assert thin.codes == ("LANG_GLOSSARY_INVALID",)

        assert len(language(instance).glossary()) == 1
        removed = language(instance).glossary_remove("kit", actor="alex")
        assert removed.kind == "applied"
        assert removed.codes == ("LANG_GLOSSARY_CURRENT",)
        gone = language(instance).glossary_remove("kit", actor="alex")
        assert gone.kind == "nothing"
        assert gone.codes == ("LANG_GLOSSARY_UNKNOWN",)
        assert _language_glossary_command(request_for(instance, action="list", as_json=True)) == 10


def test_rendering_the_same_bytes_twice_is_nothing(vault: Path) -> None:
    with language_chassis(vault) as instance:
        write_note(vault, "wiki/topics/chassis.md", NOTE)
        first = render(instance)
        assert first.kind == "translated"
        second = render(instance)
        assert second.kind == "nothing"
        assert second.codes == ("LANG_SAME_LANGUAGE",)
        assert (
            _language_translate_command(
                request_for(
                    instance,
                    path="wiki/topics/chassis.md",
                    into="de",
                    text=GERMAN,
                    model="local-llm",
                    model_version="1",
                    as_json=True,
                )
            )
            == 10
        )
