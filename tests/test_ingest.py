import copy
import re
from pathlib import Path

import pytest

from core import config, store
from core.ingest import _md_row, attach_captions_and_merge

HDR = ["LQFP48 pin", "Pin name", "Pin type", "I/O structure", "Notes", "Alternate functions"]


# --------------------------------------------------------------------------- hand-built block helpers
def _text(page, text, y=100, kind="text"):
    return {"kind": kind, "page": page, "bbox": [50, y, 540, y + 10], "text": text}


def _table(page, header, rows, y=120, caption=""):
    return {"kind": "table", "page": page, "bbox": [50, y, 540, y + 20 * (len(rows) + 1)], "header": header,
            "rows": [list(r) for r in rows],
            "row_locs": [{"page": page, "bbox": [50, y + 20 * (i + 1), 540, y + 20 * (i + 2)]} for i in range(len(rows))],
            "caption": caption}


def _row(n, name, af="-"):
    return [str(n), name, "I/O", "FT", "-", af]


def _tables(blocks):
    return [b for b in blocks if b["kind"] == "table"]


def _page2_start():
    return [
        _text(2, "4 Pinouts and pin description", y=60, kind="heading"),
        _text(2, "Table 8. NX32F401 pin definitions (LQFP48)", y=80, kind="caption"),
        _table(2, HDR, [_row(14, "PA4"), _row(15, "PA5", "SPI1_SCK, TIM2_CH1_ETR, ADC1_IN5"), _row(16, "PA6")], y=100),
    ]


# --------------------------------------------------------------------------- unit: attach_captions_and_merge
def test_caption_attached_to_table():
    out = attach_captions_and_merge(_page2_start())
    (t,) = _tables(out)
    assert t["caption"] == "Table 8. NX32F401 pin definitions (LQFP48)"
    assert t["page"] == t["page_end"] == 2 and t["merged_pages"] == [2]


def test_merge_continuation_with_repeated_header():
    blocks = _page2_start() + [_table(3, list(HDR), [_row(43, "PB7"), _row(44, "BOOT0")], y=70)]
    out = attach_captions_and_merge(blocks)
    tabs = _tables(out)
    assert len(tabs) == 1, "continuation on the next page must merge into one logical table"
    t = tabs[0]
    assert (t["page"], t["page_end"]) == (2, 3)
    assert t["merged_pages"] == [2, 3]
    assert t["header"] == HDR
    assert [r[1] for r in t["rows"]] == ["PA4", "PA5", "PA6", "PB7", "BOOT0"]
    assert HDR not in t["rows"], "repeated header row must not be duplicated as data"
    assert len(t["row_locs"]) == len(t["rows"])
    assert [loc["page"] for loc in t["row_locs"]] == [2, 2, 2, 3, 3]
    assert set(t["page_bboxes"]) == {2, 3}


def test_merge_continuation_header_is_data():
    # the parser took the first data row on page 3 as the "header"
    blocks = _page2_start() + [_table(3, _row(43, "PB7"), [_row(44, "BOOT0"), _row(45, "PB8")], y=70)]
    out = attach_captions_and_merge(blocks)
    tabs = _tables(out)
    assert len(tabs) == 1
    t = tabs[0]
    assert t["header"] == HDR
    assert [r[1] for r in t["rows"]] == ["PA4", "PA5", "PA6", "PB7", "BOOT0", "PB8"], "pseudo-header row kept as data"
    assert len(t["row_locs"]) == len(t["rows"])
    assert t["row_locs"][3]["page"] == 3


def test_merge_continuation_without_header():
    blocks = _page2_start() + [_table(3, None, [_row(43, "PB7"), _row(44, "BOOT0")], y=70)]
    t = _tables(attach_captions_and_merge(blocks))
    assert len(t) == 1
    assert [r[1] for r in t[0]["rows"]][-2:] == ["PB7", "BOOT0"]


def test_no_merge_different_column_count():
    blocks = _page2_start() + [_table(3, ["Bus", "Boundary address", "Peripheral", "Notes"],
                                      [["AHB1", "0x4002 0400", "GPIOB", "-"]], y=70)]
    tabs = _tables(attach_captions_and_merge(blocks))
    assert len(tabs) == 2
    assert tabs[0]["page_end"] == 2 and len(tabs[0]["rows"]) == 3
    assert tabs[1]["header"] == ["Bus", "Boundary address", "Peripheral", "Notes"]


def test_no_merge_when_text_precedes_table_on_next_page():
    blocks = _page2_start() + [
        _text(3, "5 Memory mapping", y=60, kind="heading"),
        _text(3, "Table 10 gives the boundary addresses of the peripherals.", y=80),
        _table(3, list(HDR), [_row(43, "PB7")], y=100),
    ]
    tabs = _tables(attach_captions_and_merge(blocks))
    assert len(tabs) == 2
    assert tabs[0]["page_end"] == 2
    assert tabs[1]["page"] == 3 and tabs[1]["rows"] == [_row(43, "PB7")]


def test_no_merge_with_new_caption():
    blocks = _page2_start() + [_text(3, "Table 9. Another table", y=60, kind="caption"),
                               _table(3, list(HDR), [_row(1, "X")], y=80)]
    assert len(_tables(attach_captions_and_merge(blocks))) == 2


def test_no_merge_across_page_gap():
    blocks = _page2_start() + [_table(4, list(HDR), [_row(43, "PB7")], y=70)]
    assert len(_tables(attach_captions_and_merge(blocks))) == 2


def test_merge_input_not_corrupted_for_headerless_first_table():
    b = _table(5, None, [["Symbol", "Max"], ["IIO", "25"]])
    (t,) = _tables(attach_captions_and_merge([copy.deepcopy(b)]))
    assert t["header"] == ["Symbol", "Max"] and t["rows"] == [["IIO", "25"]]
    assert len(t["row_locs"]) == 1


# --------------------------------------------------------------------------- integration: real synthetic PDFs
@pytest.fixture(scope="module")
def ingested(module_db, synthetic_dir):
    from core.ingest import ingest_pdf

    assert Path(store.DB_PATH).resolve() == Path(module_db).resolve()
    assert Path(config.DB_PATH).resolve() != (config.APP_ROOT / "data" / "chunks.db").resolve()
    logs = []
    docs = {}
    for name in ("NX32F401_datasheet.pdf", "NXS280_sensor_datasheet.pdf"):
        docs[name] = ingest_pdf(synthetic_dir / name, parser="pymupdf", embed=False, log=logs.append)
    return {"docs": docs, "tables": store.list_tables(), "chunks": store.all_chunks(), "logs": logs}


def _doc_id(ingested, name):
    return ingested["docs"][name]["doc_id"]


def test_ingest_basic(ingested):
    d = ingested["docs"]["NX32F401_datasheet.pdf"]
    assert d["parser"] == "pymupdf"
    assert d["pages"] == 9
    assert "NX32F401" in d["parts"]
    assert d["n_chunks"] > 0 and d["n_tables"] > 0
    assert ingested["docs"]["NXS280_sensor_datasheet.pdf"]["title"] == "NXS280"


def test_ingest_skips_already_ingested(ingested, synthetic_dir):
    from core.ingest import ingest_pdf

    r = ingest_pdf(synthetic_dir / "NX32F401_datasheet.pdf", parser="pymupdf", embed=False, log=lambda *_: None)
    assert r.get("skipped") is True
    assert len(store.list_docs()) == 2


def test_pin_table_is_one_logical_table_spanning_pages_2_3(ingested):
    did = _doc_id(ingested, "NX32F401_datasheet.pdf")
    pin_tables = [t for t in ingested["tables"] if t["doc_id"] == did and "LQFP48 pin" in t["header"]]
    summary = [(t["page_start"], t["page_end"], len(t["rows"])) for t in pin_tables]
    assert len(pin_tables) == 1, (
        f"CORE BUG: pin table not merged across pages 2-3, got tables (page_start, page_end, rows) = {summary}. "
        "Likely cause: parse_pymupdf keeps the 2-line running page header (ends at y=62pt), so a text block "
        "sits between the two table parts and attach_captions_and_merge refuses to merge")
    t = pin_tables[0]
    assert (t["page_start"], t["page_end"]) == (2, 3)
    assert t["header"].count("LQFP48 pin") == 1
    assert t["header"] not in t["rows"], "repeated page-3 header must not appear as a data row"
    names = [r[1] for r in t["rows"]]
    assert names[0] == "VBAT" and names[-1] == "VDD" and len(t["rows"]) == 48
    assert "PB9" in names and "PA5" in names


def test_every_table_chunk_starts_with_header(ingested):
    tables = {t["table_id"]: t for t in ingested["tables"]}
    tchunks = [c for c in ingested["chunks"] if c["type"] == "table"]
    assert tchunks
    for c in tchunks:
        t = tables[c["table_id"]]
        hdr = _md_row(t["header"])
        assert hdr in c["text"], f"chunk {c['chunk_id']} lacks its header row {hdr!r}"
        assert c["text"].count(hdr) == 1
        lines = c["text"].split("\n")
        assert lines[lines.index(hdr) + 1].startswith("|---"), "header must precede the data rows"


def test_pin_table_chunks_have_header_once(ingested):
    did = _doc_id(ingested, "NX32F401_datasheet.pdf")
    pin_chunks = [c for c in ingested["chunks"] if c["doc_id"] == did and c["type"] == "table"
                  and "LQFP48 pin" in c["text"]]
    assert pin_chunks
    for c in pin_chunks:
        assert c["text"].count("LQFP48 pin") == 1, f"header duplicated inside chunk {c['chunk_id']}"


def test_pa5_row_intact_in_one_chunk(ingested):
    did = _doc_id(ingested, "NX32F401_datasheet.pdf")
    hits = [c for c in ingested["chunks"] if c["doc_id"] == did
            and "| 15 | PA5 |" in c["text"] and "SPI1_SCK, TIM2_CH1_ETR, ADC1_IN5" in c["text"]]
    assert hits, "PA5 row split across chunks"
    row_line = next(ln for ln in hits[0]["text"].split("\n") if "| PA5 |" in ln)
    assert row_line == "| 15 | PA5 | I/O | TTa | - | SPI1_SCK, TIM2_CH1_ETR, ADC1_IN5 |"
    assert hits[0]["page_start"] == 2
    assert {"pa5", "spi1_sck", "tim2_ch1_etr", "adc1_in5"} <= set(hits[0]["tokens"])


def test_pb9_row_on_page_3(ingested):
    did = _doc_id(ingested, "NX32F401_datasheet.pdf")
    hits = [c for c in ingested["chunks"] if c["doc_id"] == did and "| PB9 |" in c["text"]]
    assert hits
    assert all(c["page_start"] <= 3 <= c["page_end"] for c in hits)
    assert any("| 46 | PB9 | I/O | FT | - | TIM4_CH4, TIM11_CH1, I2C1_SDA, SPI2_NSS |" in c["text"] for c in hits)


def test_nxs280_table1_spans_pages_1_2_with_spi_clock_row(ingested):
    did = _doc_id(ingested, "NXS280_sensor_datasheet.pdf")
    t1 = [t for t in ingested["tables"] if t["doc_id"] == did and re.match(r"Table 1\b", t["caption"])]
    assert len(t1) == 1
    t = t1[0]
    summary = [(x["page_start"], x["page_end"], x["header"][:2]) for x in ingested["tables"] if x["doc_id"] == did]
    assert (t["page_start"], t["page_end"]) == (1, 2), (
        f"CORE BUG: NXS280 Table 1 not merged with its page-2 continuation; tables = {summary}. "
        "Same cause as the pin table (running header not filtered in parse_pymupdf)")
    assert t["header"][0] == "Parameter"
    assert any(r[0] == "SPI clock frequency" for r in t["rows"]), "SPI clock frequency row missing"
    assert t["header"] not in t["rows"]


def test_chunk_page_ranges_and_bboxes(ingested):
    for c in ingested["chunks"]:
        assert 1 <= c["page_start"] <= c["page_end"]
        for b in c["bboxes"]:
            assert c["page_start"] <= b["page"] <= c["page_end"]
            assert b["bbox"] and len(b["bbox"]) == 4


def test_running_header_not_indexed_as_prose(ingested):
    did = _doc_id(ingested, "NX32F401_datasheet.pdf")
    noisy = [c["page_start"] for c in ingested["chunks"] if c["doc_id"] == did and c["type"] == "prose"
             and "Nexa Semiconductor (fictional test datasheet)" in c["text"]]
    assert not noisy, (f"CORE BUG parse_pymupdf: running page header indexed as prose on pages {noisy} "
                       "(fixed-band filter H*0.055 too small; header block ends at y=62pt)")


def test_body_text_starting_with_table_reference_is_kept(ingested):
    """'Table 8 lists the pin definitions ... FT = 5 V tolerant I/O ...' is a body paragraph, not a caption."""
    did = _doc_id(ingested, "NX32F401_datasheet.pdf")
    text = "\n".join(c["text"] for c in ingested["chunks"] if c["doc_id"] == did)
    assert "FT = 5 V tolerant" in text, (
        "CORE BUG ingest.chunk_blocks: drops EVERY text block that starts with 'Table <n>', so body paragraphs "
        "like 'Table 8 lists the pin definitions... Legend: FT = 5 V tolerant I/O' and 'Table 10 gives the boundary "
        "addresses...' are lost from the index (the I/O-structure legend is needed for 5 V-tolerance questions)")
