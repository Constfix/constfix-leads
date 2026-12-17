"""SOURCES 17 Dec (live 'leadbot finder.cqc --measure', diag a-src-3: 'header (0 columns)'): the December 2026 CQC care
directory keeps its data on a later sheet, after a notes sheet. The reader now finds the header on the first sheets in
turn and reads only that sheet; --measure names the sheets when it still finds none."""
import io
import zipfile

from leadbot.finder import cqc as Q
from tests.test_blockb_cqc import HEAD, NS, ROWS, _cell


def ods_two_sheets(notes_rows, data_rows) -> bytes:
    def sheet(name, rows):
        body = "".join("<table:table-row>" + "".join(_cell(v) for v in r) + "</table:table-row>" for r in rows)
        return f'<table:table table:name="{name}">{body}</table:table>'
    xml = (f'<?xml version="1.0" encoding="UTF-8"?><office:document-content {NS}><office:body><office:spreadsheet>'
           + sheet("Notes", notes_rows) + sheet("HSCA_Active_Locations", data_rows)
           + '</office:spreadsheet></office:body></office:document-content>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mimetype", "application/vnd.oasis.opendocument.spreadsheet")
        z.writestr("content.xml", xml)
    return buf.getvalue()


NOTES = [["Care homes list with filters"], ["Published 01 December 2026"], ["Contains public sector information"]]


def test_the_header_on_a_later_sheet_is_found_and_only_that_sheet_is_read(ctx, tmp_path):
    p = tmp_path / "locations.ods"
    p.write_bytes(ods_two_sheets(NOTES, [HEAD] + ROWS))
    rows = list(Q.rows_with_header(p))
    assert rows[0] == HEAD and len(rows) == 1 + len(ROWS)
    kept = Q.read(p, Q.cfg(ctx))
    assert [k["name"] for k in kept] == ["Rosewood Care"]          # same answer as with the data on the first sheet
    assert Q.sheet_names(p) == ["Notes", "HSCA_Active_Locations"]


def test_measure_names_the_sheets_when_no_header_is_found(ctx, tmp_path):
    p = tmp_path / "locations.ods"
    p.write_bytes(ods_two_sheets(NOTES, [["Something else", "x"]]))
    lines = []
    Q.measure(ctx, out=lines.append, path=p)
    text = "\n".join(lines)
    assert "header (0 columns)" in text and "sheets: Notes, HSCA_Active_Locations" in text
    assert "sheet 0 row 0: Care homes list with filters" in text and "sheet 1 row 0: Something else | x" in text
