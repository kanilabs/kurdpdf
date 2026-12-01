"""Orthography fixes one by one: found word by word, applied by choice, exported over HTTP."""

from __future__ import annotations

import json
import threading

from kurdpdf.converters import to_txt
from kurdpdf.model import Document, Page, PageMethod
from kurdpdf.text.fixes import apply_fixes, find_fixes, fixes_json, line_fixes
from kurdpdf.text.orthography import Orthography
from kurdpdf.web import App, Job, Server

from .test_web import post_json, request


def _page(n, resolved, text):
    return Page(n, PageMethod.RECOVERED, 595, 842, 10, 0, raw=resolved or "", resolved=resolved, text=text)


def _doc():
    return Document(
        "a.pdf",
        3,
        {},
        [],
        [
            _page(1, "ئهو کتێبه باشه\nبێ گۆڕان", "ئەو کتێبە باشە\nبێ گۆڕان"),
            _page(2, None, None),  # a scanned page: no layers to compare
            _page(3, "😀 دهکهن", "😀 دەکەن"),
        ],
    )


def test_fixes_are_word_runs_with_offsets_into_the_resolved_line():
    doc = _doc()
    fixes = find_fixes(doc)
    assert [(f.page, f.line, f.before, f.after) for f in fixes] == [
        (0, 0, "ئهو", "ئەو"),
        (0, 0, "کتێبه", "کتێبە"),
        (0, 0, "باشه", "باشە"),
        (2, 0, "دهکهن", "دەکەن"),
    ]
    assert fixes[3].start == 2  # code points; the browser counts the emoji as two UTF-16 units
    assert fixes_json(doc, fixes)[3] | {} == {
        "page": 2,
        "line": 0,
        "start": 3,
        "end": 8,
        "before": "دهکهن",
        "after": "دەکەن",
    }
    assert line_fixes(0, 0, "a b", "a b") == []
    # a word dropped or added is one fix with an empty side
    (gone,) = line_fixes(0, 0, "a b c", "a c")
    assert (gone.before, gone.after) == ("b ", "")


def test_apply_none_some_or_all():
    doc = _doc()
    fixes = find_fixes(doc)
    assert [p.text for p in apply_fixes(doc, fixes, set()).pages] == ["ئهو کتێبه باشه\nبێ گۆڕان", None, "😀 دهکهن"]
    assert [p.text for p in apply_fixes(doc, fixes, set(range(len(fixes)))).pages] == [p.text for p in doc.pages]
    some = apply_fixes(doc, fixes, {0, 2})
    assert some.pages[0].text == "ئەو کتێبه باشە\nبێ گۆڕان"
    assert to_txt(some).startswith("ئەو کتێبه باشە")
    assert doc.pages[0].text == "ئەو کتێبە باشە\nبێ گۆڕان"  # the job's document is not changed


def test_orthography_keeps_lines_so_every_change_is_a_fix():
    resolved = "ئهم کتێبه لهسهر زمانی کوردی نووسراوه و زۆر باشه\n\nhello world\nئێمه دهچین بۆ قوتابخانه"
    text, _ = Orthography().page(resolved)
    doc = Document("a.pdf", 1, {}, [], [_page(1, resolved, text)])
    fixes = find_fixes(doc)
    assert fixes and apply_fixes(doc, fixes, set(range(len(fixes)))).pages[0].text == text


def test_web_exports_only_the_applied_fixes():
    app = App({"ocr": "never"})
    srv = Server(app, "127.0.0.1", 0, token="test-token")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        doc = _doc()
        job = Job("j1", "a.pdf", state="done", doc=doc, fixes=find_fixes(doc))
        app.jobs[job.id] = job
        status = json.loads(request(srv, "GET", "/api/jobs/j1")[1])
        assert [f["after"] for f in status["fixes"]] == ["ئەو", "کتێبە", "باشە", "دەکەن"]

        res, body = post_json(srv, "/api/jobs/j1/export", {"format": "txt", "accepted": [1]})
        assert res.status == 200 and body.decode().startswith("ئهو کتێبە باشه")
        res, body = post_json(srv, "/api/jobs/j1/export", {"format": "txt", "accepted": []})
        assert body.decode().startswith("ئهو کتێبه باشه")
        res, body = post_json(srv, "/api/jobs/j1/export", {"format": "json", "accepted": [0, 1, 2, 3]})
        assert json.loads(body)["document"]["pages"][0]["text"] == doc.pages[0].text

        # brackets turned round in right-to-left lines, with fixes (POST) or a layer (GET)
        doc.pages[0].resolved = doc.pages[0].resolved.replace("کتێبه", ")کتێبه(")
        doc.pages[0].text = doc.pages[0].text.replace("کتێبە", ")کتێبە(")
        job.fixes = find_fixes(doc)
        body = post_json(srv, "/api/jobs/j1/export", {"format": "txt", "accepted": [1], "brackets": "swap"})[1]
        assert body.decode().startswith("ئهو (کتێبە) باشه")
        body = request(srv, "GET", "/api/jobs/j1/export?format=txt&layer=resolved&brackets=swap")[1]
        assert body.decode().startswith("ئهو (کتێبه) باشه")
        assert request(srv, "GET", "/api/jobs/j1/export?format=txt")[1].decode().startswith("ئەو )کتێبە(")
        assert post_json(srv, "/api/jobs/j1/export", {"accepted": [], "brackets": "yes"})[0].status == 400
        assert request(srv, "GET", "/api/jobs/j1/export?brackets=round")[0].status == 400

        for bad in ([9], [-1], ["1"], [True], "1"):
            assert post_json(srv, "/api/jobs/j1/export", {"format": "txt", "accepted": bad})[0].status == 400
        assert post_json(srv, "/api/jobs/j1/export", {"accepted": [], "layer": "raw"})[0].status == 400
        assert post_json(srv, "/api/jobs/nope/export", {"accepted": []})[0].status == 404
    finally:
        srv.shutdown()
        srv.server_close()
        app.close()
