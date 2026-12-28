"""Permanent tests for _compose.scope_tokens exact-component normalization (Pylibs #7 Item 0)."""

from __future__ import annotations

from pathlib import Path
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import (  # noqa: E402
    adaptive_selector as asel,
    capability_meter as cmeter,
    degradation_mode as dmode,
    derived_recompute as dreco,
    prefetch_staging as pstag,
    preflight_plan as pplan,
    queue_scheduler as qsch,
    regime_defaults as rdef,
    scope_tokens as st,
    slot_protection as sprot,
    spatial_provenance as sprov,
    sync_sequence as sseq,
    tabular_quarantine as tquar,
)

AS_OF = "2026-12-27T12:00:00Z"


@pytest.mark.parametrize(
    "scope",
    [
        "whole",
        "entire",
        "total",
        "full",
        "fleet",
        "all",
        "universe",
        "global",
        "complete",
        "everything",
        "entire_dataset",
        "entire-dataset",
        "Full Dataset",
        "full_dataset",
        "whole_view",
        "fleet-wide",
        "site-wide",
        "sitewide",
        "all_rows",
        "all-tasks",
        "global_scope",
        "complete_view",
        "universe_view",
        "fleetwhole",
        "datasetwhole",
        "entirety",
        "wholeness",
        "fleetentirety",
        "datasetwholeness",
        "wholedataset",
        "globalview",
        "allrecords",
        "my_fleetwhole_view",
        "case-datasetwhole",
        "planetwide",
        "planet-wide",
        "allinclusive",
        "all-inclusive",
        "all_inclusive",
        "enterprisewide",
        "clusterwide",
        "networkwide",
        "wholething",
        "whole_thing",
        "entirething",
        "allthings",
        "everyrecord",
        "every_record",
        "entirearchive",
        "entire_archive",
        "nationwide",
        "nation-wide",
        "universal",
        "universal_scope",
        "countrywide",
        "statewide",
        "citywide",
        "continentwide",
        "universewide",
        "everyitem",
        "everyrow",
        "everyarchive",
        "wholearchive",
        "fullarchive",
        "entirebackup",
        "entirecorpus",
        "allarchives",
        "allrecords",
        "internetwide",
        "internet-wide",
        "internet_wide",
        "the lot",
        "the_lot",
        "thelot",
        "kitchen sink",
        "kitchen-sink",
        "kitchensink",
        "subset_the_lot",
        "my_kitchen_sink_run",
        "catalogwide",
        "sourcewide",
        "hubwide",
        "registrywide",
        "catalog-wide",
        "source_wide",
        "hub wide",
        "registry-wide",
        "federationwide",
        "lakewide",
        "pipeline-wide",
    ],
)
def test_scope_tokens_detects_whole_and_synonym_components(scope: str) -> None:
    assert st.is_fleet_whole_scope(scope) is True


@pytest.mark.parametrize(
    "scope",
    [
        None,
        "",
        "   ",
        "totality",
        "subtotal",
        "fulfillment",
        "fulfilment",
        "subset",
        "subset_sample",
        "single_row_subset",
        "local_subset",
        "bounded_window",
        "slice_a",
        "inclusive_bounds",
        "something",
        "nothing",
        "anything",
        "lot_number",
        "lot_a",
        "kitchen_sensor",
        "sink_port",
        "internet_gateway",
        "internet_subset",
        "catalog",
        "source",
        "hub",
        "registry",
        "wide_table",
        "wide_format",
        "wide_column",
        "10px_wide",
        "col_wide",
    ],
)
def test_scope_tokens_does_not_false_positive(scope: str | None) -> None:
    assert st.is_fleet_whole_scope(scope) is False


def test_spatial_scope_classifier_distinguishes_document_qualifiers() -> None:
    assert st.is_spatial_fleet_whole_scope("full_document") is False
    assert st.is_spatial_fleet_whole_scope("fulldocument") is False
    assert st.is_spatial_fleet_whole_scope("entire_document") is False
    assert st.is_spatial_fleet_whole_scope("entiredocument") is False
    assert st.is_spatial_fleet_whole_scope("whole_document") is False
    assert st.is_whole_document_scope("full_document") is True
    assert st.is_whole_document_scope("fulldocument") is True
    assert st.is_whole_document_scope("entire-document") is True
    assert st.is_whole_document_scope("totality") is False
    assert st.is_spatial_fleet_whole_scope("entire_dataset") is True
    assert st.is_spatial_fleet_whole_scope("datasetwhole") is True
    assert st.is_spatial_fleet_whole_scope("fleetwhole") is True
    assert st.is_spatial_fleet_whole_scope("entirety") is True
    assert st.is_spatial_fleet_whole_scope("wholeness") is True
    assert st.is_spatial_fleet_whole_scope("total") is True
    assert st.is_spatial_fleet_whole_scope("Full Dataset") is True
    assert st.is_spatial_fleet_whole_scope("fleet_document") is True
    assert st.is_spatial_fleet_whole_scope("fleetdocument") is True


def test_all_scope_accepting_compose_modules_share_normalizer() -> None:
    for mod in (asel, cmeter, dmode, dreco, pstag, pplan, qsch, rdef, sprot, sprov, sseq, tquar):
        assert hasattr(mod, "is_fleet_whole_scope") or hasattr(mod, "is_spatial_fleet_whole_scope")

    # Smoke-check adaptive_selector and spatial_provenance with new token variants.
    r_as = asel.evaluate_adaptive_selector(
        run_id="r-as-tok",
        surface="webxtract",
        as_of_utc=AS_OF,
        declared_scope="Entire-Dataset",
    )
    assert r_as["verdict"] == "unknown" or r_as["claim_blocked"] is True
    assert "subset_presented_as_fleet_whole" in r_as["contradictions"]

    r_sp = sprov.evaluate_spatial_provenance(
        run_id="r-sp-tok",
        surface="knowledge_image",
        as_of_utc=AS_OF,
        declared_scope="Full Dataset",
    )
    assert r_sp["claim_blocked"] is True
    assert "subset_presented_as_fleet_whole" in r_sp["contradictions"]


@pytest.mark.parametrize(
    "scope",
    [
        "fleetwhole",
        "datasetwhole",
        "entirety",
        "wholeness",
        "entiretyoffleet",
        "wholeoffleet",
        "systemwide",
        "worldwide",
        "orgwide",
        "companywide",
        "comprehensive",
        "exhaustive",
        "overall",
        "grandtotal",
        "infull",
    ],
)
def test_concatenated_scope_escapes_blocked_across_wired_surfaces(scope: str) -> None:
    r_as = asel.evaluate_adaptive_selector(
        run_id="r-as-concat",
        surface="webxtract",
        as_of_utc=AS_OF,
        declared_scope=scope,
    )
    assert r_as["claim_blocked"] is True
    assert r_as["fleet_wide_verified"] is False
    assert "subset_presented_as_fleet_whole" in r_as["contradictions"]

    r_sp = sprov.evaluate_spatial_provenance(
        run_id="r-sp-concat",
        surface="knowledge_image",
        as_of_utc=AS_OF,
        declared_scope=scope,
    )
    assert r_sp["claim_blocked"] is True
    assert r_sp["fleet_wide_verified"] is False
    assert "subset_presented_as_fleet_whole" in r_sp["contradictions"]

    r_tq = tquar.evaluate_tabular_quarantine(
        run_id="r-tq-concat",
        surface="corpus_ingest",
        as_of_utc=AS_OF,
        declared_scope=scope,
    )
    assert r_tq["claim_blocked"] is True
    assert r_tq["fleet_wide_verified"] is False
    assert "subset_presented_as_fleet_whole" in r_tq["contradictions"]
