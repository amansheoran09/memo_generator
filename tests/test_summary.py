import json

from src import summary


def checks(**overrides):
    rows = [{"section": s, "source": "ai", "attempts": 1,
             "problems_by_attempt": [[]], "numbers_checked": 5,
             "unverified_numbers": 0} for s in summary.SECTIONS]
    for key, change in overrides.items():
        next(r for r in rows if r["section"] == key).update(change)
    return rows


def test_section_rows_marks_fallbacks_and_keeps_order():
    rows = summary.section_rows(checks(growth={"source": "fallback",
                                               "attempts": 3}))
    assert [r["section"] for r in rows] == summary.SECTIONS
    growth = rows[summary.SECTIONS.index("growth")]
    assert growth["fallback"] == 1 and growth["attempts"] == 3


def test_totals_count_first_pass_and_unverified():
    table = {"A": summary.section_rows(checks(quality={"attempts": 2},
                                              risks={"unverified_numbers": 1}))}
    t = summary.totals(table)
    assert t == {"sections": 7, "numbers": 35, "unverified": 1,
                 "fallbacks": 0, "first_pass": 6}


def test_build_copies_outputs_and_writes_table(tmp_path):
    data = tmp_path / "data"
    (data / "AAA" / "narrative").mkdir(parents=True)
    (data / "AAA" / "clean").mkdir(parents=True)
    (data / "AAA" / "narrative" / "checks.json").write_text(json.dumps(checks()))
    (data / "AAA" / "narrative" / "memo.md").write_text("# memo")
    (data / "AAA" / "clean" / "facts.json").write_text("{}")
    out = tmp_path / "results"
    table = summary.build(data, out, companies=["AAA", "MISSING"])
    assert list(table) == ["AAA"]
    assert (out / "AAA" / "memo.md").read_text() == "# memo"
    assert (out / "AAA" / "facts.json").exists()
    text = (out / "narrative_summary.md").read_text(encoding="utf-8")
    assert "| AAA | thesis | 1 | 5 | 0 | no |" in text
    assert "0 unverified" in text
