"""
Tests for the config files themselves.

These catch a typo in the YAML - a mistyped ticker or a missing sector - before
it turns into a confusing error halfway through a memo.
"""

import pytest

from src import config

# The 10 test companies from Step 1.1.
EXPECTED_COMPANIES = ["INFY", "TCS", "HINDUNILVR", "NESTLEIND", "MARUTI",
                      "EICHERMOT", "SUNPHARMA", "CIPLA", "LT", "BEL"]


def test_all_ten_test_companies_are_listed():
    companies = config.load_companies()
    for ticker in EXPECTED_COMPANIES:
        assert ticker in companies, ticker


def test_every_company_has_a_name_and_a_sector():
    for ticker, info in config.load_companies().items():
        assert info.get("name"), ticker
        assert info.get("sector"), ticker


def test_sectors_cover_five_groups():
    sectors = {info["sector"] for info in config.load_companies().values()}
    assert sectors == {"it", "fmcg", "auto", "pharma", "capital_goods"}


def test_yahoo_symbols_default_to_the_nse_suffix():
    assert config.yahoo_symbol("INFY") == "INFY.NS"
    assert config.yahoo_symbol("lt") == "LT.NS"
    # A company not in the config still gets a sensible symbol.
    assert config.yahoo_symbol("HCLTECH") == "HCLTECH.NS"


def test_a_peer_with_an_unusual_symbol_uses_the_override():
    # LTIMindtree trades as LTM on the NSE; LTIM.NS returns nothing on Yahoo.
    assert config.yahoo_symbol("LTIM") == "LTM.NS"
    assert config.yahoo_symbol("ltim") == "LTM.NS"


def test_ltim_is_an_it_peer_and_ltts_is_not():
    for ticker in ("INFY", "TCS"):
        assert "LTIM" in config.peers_for(ticker)
        assert "LTTS" not in config.peers_for(ticker)


def test_every_company_has_a_peer_group():
    peers = config.load_peers()
    for ticker in EXPECTED_COMPANIES:
        assert peers.get(ticker), f"{ticker} has no peers"


def test_a_company_is_never_its_own_peer():
    for ticker, group in config.load_peers().items():
        assert ticker not in group, ticker


def test_peer_groups_have_no_duplicates():
    for ticker, group in config.load_peers().items():
        assert len(group) == len(set(group)), ticker


def test_peer_groups_are_big_enough_for_a_median():
    # Two peers is the bare minimum; below that a "peer median" is meaningless.
    for ticker, group in config.load_peers().items():
        assert len(group) >= 2, ticker


def test_peers_for_is_case_insensitive_and_safe():
    assert config.peers_for("infy") == config.peers_for("INFY")
    assert config.peers_for("NOT_A_COMPANY") == []


def test_bel_peer_group_includes_the_small_defence_electronics_names():
    assert set(config.peers_for("BEL")) == {"HAL", "BDL", "DATAPATTNS",
                                            "ASTRAMICRO"}


# ------------------------------------------------------------- data caveats


def test_known_data_problems_are_recorded():
    for ticker in ("BEL", "SIEMENS", "HYUNDAI"):
        assert config.caveats_for(ticker), ticker


def test_caveats_for_is_case_insensitive_and_safe():
    assert config.caveats_for("siemens") == config.caveats_for("SIEMENS")
    assert config.caveats_for("NOT_A_COMPANY") == []


def test_a_memo_picks_up_its_peers_caveats():
    # LT is valued against Siemens, so the demerger warning has to reach LT's
    # memo even though LT itself has no caveats.
    assert "SIEMENS" in config.memo_caveats("LT")
    assert "HYUNDAI" in config.memo_caveats("MARUTI")
    # BEL's own peer-group warning reaches its own memo.
    assert "BEL" in config.memo_caveats("BEL")


def test_a_company_with_nothing_to_flag_gets_an_empty_set():
    assert config.memo_caveats("TCS") == {}


def test_every_caveat_is_a_readable_sentence():
    # Guards against a YAML indentation slip turning a caveat into a dict or a
    # single mangled word.
    for ticker, notes in config.load_caveats().items():
        assert isinstance(notes, list), ticker
        for note in notes:
            assert isinstance(note, str), ticker
            assert len(note.split()) >= 8, ticker
            assert "\n" not in note, ticker


# --------------------------------------------------- the YAML loader itself


def test_a_duplicate_mapping_key_is_an_error(tmp_path):
    # Plain YAML silently drops the first block, which nearly cost L&T its
    # minority interest and exceptional items when a second LT: was added.
    (tmp_path / "manual_figures.yaml").write_text("""
manual:
  LT:
    minority_interest:
      FY26:
        value: 19241.0
        source: "annual report"
  LT:
    sum_of_the_parts:
      holding_company_discount: 0.20
""", encoding="utf-8")

    with pytest.raises(config.DuplicateKeyError) as error:
        config.load_manual_figures(tmp_path)
    assert "'LT'" in str(error.value)
    assert "manual_figures.yaml" in str(error.value)


def test_the_same_key_in_different_blocks_is_fine(tmp_path):
    # FY26 appearing under two different fields is not a duplicate.
    (tmp_path / "manual_figures.yaml").write_text("""
manual:
  LT:
    minority_interest:
      FY26: {value: 19241.0, source: "a"}
    exceptional_items:
      FY26: {value: -1154.0, source: "b"}
""", encoding="utf-8")

    manual = config.load_manual_figures(tmp_path)
    assert manual["LT"]["minority_interest"]["FY26"]["value"] == 19241.0
    assert manual["LT"]["exceptional_items"]["FY26"]["value"] == -1154.0


def test_every_shipped_config_file_loads_without_duplicates():
    # The real files, through the strict loader.
    for loader in (config.load_assumptions, config.load_screener_map,
                   config.load_peers, config.load_companies,
                   config.load_caveats, config.load_manual_figures):
        assert loader() is not None


def test_l_and_t_keeps_both_its_manual_blocks():
    # The specific thing the duplicate key would have destroyed.
    lt = config.manual_figures_for("LT")
    assert lt["minority_interest"]["FY26"]["value"] == 19241.0
    assert lt["exceptional_items"]["FY26"]["value"] == -1154.0
    assert lt["sum_of_the_parts"]["listed_subsidiaries"]


def test_provisional_entries_are_marked_as_such():
    from src.clean import manual_figure

    lt = config.manual_figures_for("MARUTI")
    value, source = manual_figure(lt, "treasury_investments", "FY26")
    assert value == pytest.approx(59001.0)
    assert source.startswith("PROVISIONAL")


def test_assumptions_has_the_sections_the_code_reads():
    assumptions = config.load_assumptions()
    assert assumptions["data"]["window_years"] == 5
    assert assumptions["data"]["units"] == "INR_crore"
    for check in ("pbt_tax_check", "jump_check", "units_check", "pl_bridge_check"):
        assert check in assumptions["validation"], check
    assert assumptions["price"]["yahoo_suffix"] == ".NS"


def test_screener_map_fields_point_at_real_sections():
    screener_map = config.load_screener_map()
    sections = set(screener_map["section_headings"])
    for field, spec in screener_map["direct_fields"].items():
        assert spec["section"] in sections, field
        assert spec["labels"], field
    assert screener_map["expense_fields"]["section"] in sections


def test_every_required_field_is_mapped():
    screener_map = config.load_screener_map()
    for field in screener_map["required_fields"]:
        assert field in screener_map["direct_fields"], field
