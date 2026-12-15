import pymupdf

from core.ingest import figure_block


def _pdf():
    d = pymupdf.open()
    p = d.new_page()
    p.draw_rect(pymupdf.Rect(100, 100, 300, 250))                  # a "package outline"
    p.insert_text((110, 130), "GPIO0", fontsize=9)
    p.insert_text((110, 150), "CHIP_PU", fontsize=9)
    p.insert_text((110, 400), "Body text outside the figure", fontsize=9)
    return d


def test_figure_keeps_labels_inside_picture_only():
    b = figure_block(_pdf(), 1, [100, 100, 300, 250], "Figure 2. Pin layout")
    assert b["kind"] == "figure" and b["caption"] == "Figure 2. Pin layout"
    assert "GPIO0" in b["text"] and "CHIP_PU" in b["text"]
    assert "Body text" not in b["text"]


def test_empty_picture_without_caption_is_dropped():
    assert figure_block(_pdf(), 1, [400, 600, 500, 700], "") is None
