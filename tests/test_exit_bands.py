"""Spec 0003 — the published exit bands are one contract in three places."""

from __future__ import annotations

import json
from typing import Any

import pytest

from assay_wiki.contract.exitbands import (
    BAND_MEANINGS,
    BAND_RANGES,
    ExitBand,
    band_meaning,
    band_range_name,
    is_published_band,
)
from tests.conftest import REPO_ROOT


@pytest.fixture()
def bands_spec() -> dict[str, Any]:
    path = REPO_ROOT / "contracts" / "exit_bands.json"
    payload: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return payload


def test_every_band_is_named_and_meaningful(bands_spec: dict[str, Any]) -> None:
    by_name = {str(item["name"]): item for item in bands_spec["bands"]}
    assert set(by_name) == {band.name for band in ExitBand}
    for band in ExitBand:
        assert by_name[band.name]["code"] == int(band)
        assert BAND_MEANINGS[int(band)] == by_name[band.name]["meaning"]


def test_ranges_agree_with_the_contract(bands_spec: dict[str, Any]) -> None:
    declared = [
        (int(item["low"]), int(item["high"]), str(item["name"])) for item in bands_spec["ranges"]
    ]
    assert declared == [(band.low, band.high, band.name) for band in BAND_RANGES]


def test_every_published_code_lands_in_a_published_band() -> None:
    for band in ExitBand:
        assert band_range_name(int(band)) != ""
        assert is_published_band(int(band))


def test_chassis_owned_codes_are_never_ours() -> None:
    for code in (1, 2, 3, 130, 143):
        assert not is_published_band(code)


def test_unpublished_code_inside_a_band_is_described_as_unpublished() -> None:
    assert band_range_name(14) == "verdict"
    assert not is_published_band(14)
    assert "unpublished" in band_meaning(14)


def test_code_outside_every_band_is_described_plainly() -> None:
    assert band_range_name(99) == ""
    assert band_meaning(99) == "outside every published band"


def test_bands_stay_inside_the_chassis_pass_through_window() -> None:
    for band in ExitBand:
        if int(band) == 0:
            continue
        assert 4 <= int(band) <= 125
