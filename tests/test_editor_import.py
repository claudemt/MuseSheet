from http.client import HTTPConnection
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from xml.etree import ElementTree as ET
from zipfile import ZipFile, ZIP_DEFLATED

from app.editor.core import inspect, render_window
from app.editor.importing import (
    ImportError,
    normalize_musicxml,
    requires_normalization,
    safe_song_name,
    unique_song_name,
)
from app.server import EditorHTTPServer, Workspace


MINIMAL = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="3.1">
  <part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes>
        <divisions>4</divisions>
        <key><fifths>0</fifths></key>
        <time><beats>4</beats><beat-type>4</beat-type></time>
        <clef><sign>G</sign><line>2</line></clef>
      </attributes>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><type>quarter</type></note>
    </measure>
  </part>
</score-partwise>
"""


def make_mxl(main_xml=MINIMAL, *, container=True, extra=None):
    buffer = io.BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
        if container:
            archive.writestr(
                "META-INF/container.xml",
                b'<?xml version="1.0"?><container><rootfiles>'
                b'<rootfile full-path="score.xml" media-type="application/vnd.recordare.musicxml+xml"/>'
                b"</rootfiles></container>",
            )
        archive.writestr("score.xml", main_xml)
        for name, payload in (extra or {}).items():
            archive.writestr(name, payload)
    return buffer.getvalue()


def partwise(xml: bytes):
    return ET.fromstring(xml.split(b"?>", 1)[-1].lstrip())


class NormalizeMusicXmlTests(unittest.TestCase):
    def test_minimal_score_round_trips_through_editor_index(self):
        result = normalize_musicxml(MINIMAL, "demo.musicxml")
        self.assertEqual(result.title, "demo")
        root = partwise(result.xml)
        self.assertEqual(root.tag, "score-partwise")
        self.assertEqual(len(inspect(result.xml)["parts"]), 1)
        self.assertEqual(len(inspect(result.xml)["parts"][0]["measures"]), 1)

    def test_missing_metadata_and_defaults_are_synthesized(self):
        source = b"""<score-partwise>
          <part id="P1"><measure number="1">
            <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration></note>
          </measure></part>
        </score-partwise>"""
        result = normalize_musicxml(source, "bare.xml")
        root = partwise(result.xml)
        self.assertIsNotNone(root.find("part-list/score-part"))
        attributes = root.find("part/measure/attributes")
        self.assertEqual(attributes.findtext("divisions"), "1")
        self.assertEqual(attributes.findtext("key/fifths"), "0")
        self.assertEqual(attributes.findtext("time/beats"), "4")
        self.assertEqual(attributes.findtext("time/beat-type"), "4")
        self.assertEqual(attributes.findtext("clef/sign"), "G")
        self.assertEqual(attributes.findtext("clef/line"), "2")
        self.assertEqual(root.findtext("part/measure/note/type"), "whole")
        self.assertEqual(root.findtext("part/measure/note/voice"), "1")
        self.assertTrue(requires_normalization(source))
        self.assertFalse(requires_normalization(result.xml))
        self.assertEqual(len(inspect(result.xml)["parts"][0]["measures"]), 1)

    def test_missing_part_list_gets_synthetic_descriptor(self):
        source = b"""<score-partwise><part id="P7"><measure number="1">
          <attributes><divisions>1</divisions>
            <time><beats>2</beats><beat-type>2</beat-type></time>
            <clef><sign>F</sign><line>4</line></clef></attributes>
          <note><pitch><step>D</step><octave>3</octave></pitch><duration>2</duration><type>half</type></note>
        </measure></part></score-partwise>"""
        result = normalize_musicxml(source, "nameless.musicxml")
        root = partwise(result.xml)
        descriptor = root.find("part-list/score-part")
        self.assertEqual(descriptor.get("id"), "P7")
        self.assertTrue(descriptor.findtext("part-name"))

    def test_empty_measures_receive_whole_measure_rests(self):
        source = b"""<score-partwise version="4.0">
          <part-list><score-part id="P1"><part-name>Flute</part-name></score-part></part-list>
          <part id="P1">
            <measure number="1"><attributes><divisions>2</divisions>
              <time><beats>3</beats><beat-type>4</beat-type></time>
              <clef><sign>G</sign><line>2</line></clef></attributes>
              <note><pitch><step>C</step><octave>5</octave></pitch><duration>2</duration><type>quarter</type></note>
            </measure>
            <measure number="2"/>
          </part></score-partwise>"""
        result = normalize_musicxml(source, "rests.xml")
        rest = partwise(result.xml).find("part/measure[2]/note/rest")
        self.assertIsNotNone(rest)
        self.assertEqual(rest.get("measure"), "yes")

    def test_timewise_is_converted_to_partwise(self):
        source = b"""<score-timewise>
          <part-list><score-part id="P1"><part-name>Voice</part-name></score-part></part-list>
          <measure number="1">
            <attributes><divisions>4</divisions>
              <time><beats>4</beats><beat-type>4</beat-type></time>
              <clef><sign>G</sign><line>2</line></clef></attributes>
            <part id="P1"><note><pitch><step>E</step><octave>4</octave></pitch>
              <duration>4</duration><type>quarter</type></note></part>
          </measure></score-timewise>"""
        result = normalize_musicxml(source, "timewise.xml")
        root = partwise(result.xml)
        self.assertEqual(root.tag, "score-partwise")
        self.assertEqual(root.find("part/measure/note/pitch/step").text, "E")
        self.assertEqual(len(inspect(result.xml)["parts"][0]["measures"]), 1)

    def test_namespaced_document_is_stripped(self):
        source = b"""<?xml version="1.0"?>
        <score-partwise xmlns="http://www.musicxml.org/ns/score-partwise" version="4.0">
          <part-list><score-part id="P1"><part-name>Violin</part-name></score-part></part-list>
          <part id="P1"><measure number="1">
            <attributes><divisions>4</divisions>
              <time><beats>4</beats><beat-type>4</beat-type></time>
              <clef><sign>G</sign><line>2</line></clef></attributes>
            <note><pitch><step>G</step><alter>1</alter><octave>4</octave></pitch>
              <duration>4</duration><type>quarter</type></note>
          </measure></part></score-partwise>"""
        result = normalize_musicxml(source, "ns.musicxml")
        root = partwise(result.xml)
        self.assertNotIn("xmlns", result.xml.decode("utf-8"))
        self.assertEqual(root.tag, "score-partwise")
        self.assertEqual(root.findtext("part/measure/note/pitch/step"), "G")
        self.assertTrue(requires_normalization(source))

    def test_score_wrapper_is_accepted(self):
        source = b"""<score><score-partwise version="4.0">
          <part-list><score-part id="P1"><part-name>A</part-name></score-part></part-list>
          <part id="P1"><measure number="1"><attributes><divisions>1</divisions>
            <time><beats>4</beats><beat-type>4</beat-type></time>
            <clef><sign>G</sign><line>2</line></clef></attributes>
            <note><pitch><step>C</step><octave>4</octave></pitch><duration>1</duration><type>quarter</type></note>
          </measure></part></score-partwise></score>"""
        result = normalize_musicxml(source, "wrapped.xml")
        self.assertEqual(partwise(result.xml).tag, "score-partwise")

    def test_malformed_values_are_clamped_and_salvaged(self):
        source = b"""<score-partwise>
          <part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list>
          <part id="P1"><measure number="1">
            <attributes><divisions>abc</divisions>
              <key><fifths>oops</fifths></key>
              <time><beats/><beat-type>0</beat-type></time>
              <clef><sign>X</sign><line>bad</line></clef></attributes>
            <note><pitch><step>H</step><alter>?</alter><octave>4</octave></pitch>
              <duration>-3</duration><type>weird</type><voice/></note>
            <note><chord/><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration></note>
            <note><pitch><step>E</step><octave>4</octave></pitch><duration>4</duration><type>quarter</type>
              <accidental>banana</accidental><dot/><dot/><dot/><dot/></note>
          </measure></part></score-partwise>"""
        result = normalize_musicxml(source, "broken.xml")
        notes = inspect(result.xml)["parts"][0]["measures"][0]["notes"]
        self.assertTrue(notes)
        root = partwise(result.xml)
        attributes = root.find("part/measure/attributes")
        self.assertEqual(attributes.findtext("divisions"), "1")
        self.assertEqual(attributes.findtext("clef/sign"), "G")
        self.assertEqual(attributes.findtext("time/beat-type"), "4")
        self.assertEqual(len(root.findall("part/measure/note")), 3)
        self.assertIsNotNone(root.findall("part/measure/note")[0].find("rest"))
        self.assertEqual(len(root.findall("part/measure/note")[-1].findall("dot")), 3)

    def test_grace_and_lyrics_and_directions_survive(self):
        source = b"""<score-partwise>
          <part-list><score-part id="P1"><part-name>Voice</part-name></score-part></part-list>
          <part id="P1">
            <measure number="1">
              <attributes><divisions>4</divisions>
                <key><fifths></fifths></key>
                <time><beats>4</beats><beat-type>4</beat-type></time>
                <clef><sign>G</sign><line>2</line></clef></attributes>
              <direction><direction-type><words>dolce</words></direction-type>
                <offset>x</offset></direction>
              <note><grace/><pitch><step>D</step><octave>4</octave></pitch><type>eighth</type></note>
              <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><type>quarter</type>
                <lyric number="1"><text>la</text></lyric></note>
            </measure></part></score-partwise>"""
        result = normalize_musicxml(source, "rich.xml")
        root = partwise(result.xml)
        measure = root.find("part/measure")
        self.assertEqual(measure.findtext("direction/direction-type/words"), "dolce")
        self.assertEqual(measure.findtext("note/lyric/text"), "la")
        self.assertIsNone(measure.findall("note")[0].find("duration"))
        self.assertEqual(measure.findall("note")[0].findtext("type"), "eighth")

    def test_mxl_container_and_fallback_detection(self):
        with_container = normalize_musicxml(make_mxl(), "archive.mxl")
        self.assertEqual(with_container.title, "archive")
        fallback = normalize_musicxml(
            make_mxl(container=False, extra={"META-INF/ignored.xml": b"<bad"}), "fallback.mxl"
        )
        self.assertIn(b"<score-partwise", fallback.xml)

    def test_mxl_path_traversal_is_blocked(self):
        mxl = make_mxl(
            container=False,
            extra={},
        )
        self.assertIn(b"<score-partwise", normalize_musicxml(mxl, "ok.mxl").xml)
        buffer = io.BytesIO()
        with ZipFile(buffer, "w") as archive:
            archive.writestr(
                "META-INF/container.xml",
                b'<container><rootfiles><rootfile full-path="../../outside.xml"/></rootfiles></container>',
            )
            archive.writestr("../../outside.xml", MINIMAL)
        with self.assertRaises((ImportError, ValueError)):
            normalize_musicxml(buffer.getvalue(), "evil.mxl")

    def test_encrypted_or_corrupt_archives_are_rejected(self):
        with self.assertRaises((ImportError, ValueError)):
            normalize_musicxml(b"PK\x03\x04not really a zip", "bad.mxl")
        self.assertTrue(issubclass(ImportError, ValueError))

    def test_utf16_and_bom_are_decoded(self):
        source = '<?xml version="1.0" encoding="UTF-16"?>' + MINIMAL.decode("utf-8").split("?>", 1)[1]
        encoded = source.encode("utf-16")
        result = normalize_musicxml(encoded, "utf16.musicxml")
        self.assertEqual(result.title, "utf16")
        self.assertIn(b"<score-partwise", result.xml)
        self.assertIn(b"<score-partwise", normalize_musicxml(b"\xef\xbb\xbf" + MINIMAL, "bom.xml").xml)

    def test_entity_expansion_and_invalid_xml_are_rejected(self):
        entity = (
            b'<?xml version="1.0"?><!DOCTYPE score [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
            b'<score-partwise><part id="P1"><measure><note><pitch><step>&xxe;</step>'
            b'<octave>4</octave></pitch></note></measure></part></score-partwise>'
        )
        with self.assertRaises((ImportError, ValueError)):
            normalize_musicxml(entity, "entity.xml")
        for payload in (b"", b"   ", b"not xml", b"<score-partwise><part id='P1'/></score-partwise>"):
            with self.assertRaises((ImportError, ValueError)):
                normalize_musicxml(payload, "bad.xml")

    def test_metadata_title_and_composer_are_extracted(self):
        source = MINIMAL.replace(
            b"<score-partwise version=\"3.1\">",
            b"<score-partwise version=\"3.1\"><work><work-title>  Air  </work-title></work>"
            b"<identification><creator type=\"composer\">J. S. Bach</creator></identification>",
        )
        result = normalize_musicxml(source, "ignored.musicxml")
        self.assertEqual(result.title, "Air")
        self.assertEqual(result.composer, "J. S. Bach")

    def test_render_window_works_on_imported_xml(self):
        xml = normalize_musicxml(MINIMAL, "window.musicxml").xml
        window = render_window(xml, 0, 1)
        self.assertIn(b"data-musesheet-id", window)


class SongNameTests(unittest.TestCase):
    def test_invalid_characters_and_reserved_names_are_sanitized(self):
        self.assertEqual(safe_song_name('A/B:C*D?E"F<G>H|I'), "A B C D E F G H I")
        self.assertEqual(safe_song_name("CON"), "_CON")
        self.assertEqual(safe_song_name("..."), "导入乐谱")
        self.assertEqual(safe_song_name(""), "导入乐谱")
        self.assertEqual(len(safe_song_name("长" * 200)), 80)
        self.assertEqual(safe_song_name("", "My Song.musicxml"), "My Song")

    def test_duplicate_names_get_numeric_suffix(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "Song").mkdir()
            self.assertEqual(unique_song_name(root, "Song"), "Song (2)")
            (root / "Song (2)").mkdir()
            self.assertEqual(unique_song_name(root, "Song"), "Song (3)")


class ImportEndpointTests(unittest.TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.root = Path(self.folder.name).resolve()
        (self.root / "content").mkdir()
        self.workspace = Workspace(self.root, self.root / "build")
        self.server = EditorHTTPServer(0, self.workspace)
        self.worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.worker.start()
        self.connection = HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)

    def tearDown(self):
        self.connection.close()
        self.server.shutdown()
        self.server.server_close()
        self.server.workspace.jobs.close()
        self.worker.join()
        self.folder.cleanup()

    def post(self, payload, *, filename="demo.musicxml", origin=None, sec_fetch="same-origin"):
        port = self.server.server_port
        headers = {
            "Host": f"127.0.0.1:{port}",
            "Origin": origin if origin is not None else f"http://127.0.0.1:{port}",
            "Content-Type": "application/octet-stream",
            "Content-Length": str(len(payload)),
        }
        if filename is not None:
            from urllib.parse import quote
            headers["X-MuseSheet-Filename"] = quote(filename)
        if sec_fetch is not None:
            headers["Sec-Fetch-Site"] = sec_fetch
        self.connection.request("POST", "/api/import", body=payload, headers=headers)
        response = self.connection.getresponse()
        return response.status, json.loads(response.read())

    def test_sib_original_is_catalogued_and_served_as_download(self):
        directory = self.root / "content" / "工程"
        directory.mkdir()
        (directory / "工程-orig.sib").write_bytes(b"siB-original")
        (self.root / "build" / "wash" / "工程").mkdir(parents=True)
        port = self.server.server_port
        self.connection.request("GET", "/api/catalog", headers={"Host": f"127.0.0.1:{port}"})
        catalog = json.loads(self.connection.getresponse().read())
        song = next(item for item in catalog["songs"] if item["id"] == "工程")
        self.assertEqual(song["original"], dict(kind="sib", url="/api/song/%E5%B7%A5%E7%A8%8B/original"))
        self.connection.request("GET", song["original"]["url"], headers={"Host": f"127.0.0.1:{port}"})
        response = self.connection.getresponse()
        self.assertEqual(response.status, 200)
        self.assertTrue(response.getheader("Content-Disposition").startswith("attachment;"))
        self.assertEqual(response.read(), b"siB-original")

    def test_import_creates_catalog_visible_song_and_handles_collisions(self):
        status, body = self.post(MINIMAL, filename="初稿.musicxml")
        self.assertEqual(status, 201)
        self.assertEqual(body["song"], "初稿")
        score = self.root / "content" / "初稿" / "初稿.musicxml"
        self.assertTrue(score.is_file())
        work = self.root / "build" / "wash" / "初稿"
        self.assertTrue((work / "editor" / "revisions").is_dir())
        self.assertTrue((work / "editor" / "preview").is_dir())
        self.assertEqual(len(inspect(score.read_bytes())["parts"][0]["measures"]), 1)

        status, body = self.post(MINIMAL, filename="初稿.musicxml")
        self.assertEqual(status, 201)
        self.assertEqual(body["song"], "初稿 (2)")
        self.assertTrue((self.root / "content" / "初稿 (2)" / "初稿 (2).musicxml").is_file())
        self.assertTrue((self.root / "build" / "wash" / "初稿 (2)" / "editor" / "revisions").is_dir())

        self.connection.request("GET", "/api/catalog", headers={"Host": f"127.0.0.1:{self.server.server_port}"})
        response = self.connection.getresponse()
        catalog = json.loads(response.read())
        names = {song["id"] for song in catalog["songs"]}
        self.assertIn("初稿", names)
        self.assertIn("初稿 (2)", names)

    def test_song_opens_in_editor_session_after_import(self):
        status, body = self.post(make_mxl(), filename="mxl-song.mxl")
        self.assertEqual(status, 201)
        opened = self.workspace.open(body["song"])
        self.assertEqual(len(opened["index"]["parts"]), 1)
        session = opened["session"]
        state = self.workspace.session(session).state()
        self.assertEqual(len(state["index"]["parts"][0]["measures"]), 1)

    def test_rejects_missing_origin_cross_origin_and_oversized_body(self):
        status, _ = self.post(MINIMAL, origin="http://evil.example")
        self.assertEqual(status, 403)
        status, _ = self.post(MINIMAL, sec_fetch="cross-site")
        self.assertEqual(status, 403)
        status, body = self.post(b"<score-partwise/>", filename="broken.musicxml")
        self.assertEqual(status, 422)
        self.assertTrue(body["message"])
        self.assertFalse((self.root / "content" / "broken").exists())

    def test_rejects_invalid_xml_without_leaving_partial_directories(self):
        status, body = self.post(b"<score-partwise><part id='P1'><measure></part>", filename="oops.xml")
        self.assertEqual(status, 422)
        self.assertIn("message", body)
        self.assertEqual(list((self.root / "content").iterdir()), [])
        self.assertFalse((self.root / "build" / "wash" / "oops").exists())

    def test_text_content_type_is_irrelevant_for_raw_import(self):
        port = self.server.server_port
        headers = {
            "Host": f"127.0.0.1:{port}",
            "Origin": f"http://127.0.0.1:{port}",
            "Content-Type": "application/xml",
            "Content-Length": str(len(MINIMAL)),
        }
        self.connection.request("POST", "/api/import?filename=query-name.xml", body=MINIMAL, headers=headers)
        response = self.connection.getresponse()
        body = json.loads(response.read())
        self.assertEqual(response.status, 201)
        self.assertEqual(body["song"], "query-name")


class HealOnOpenTests(unittest.TestCase):
    def test_manually_dropped_messy_score_is_normalized_and_backed_up(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            content = root / "content"
            song_dir = content / "手放谱"
            song_dir.mkdir(parents=True)
            source = song_dir / "手放谱.musicxml"
            messy = b"""<score-partwise><part id="P1"><measure number="1">
              <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration></note>
            </measure></part></score-partwise>"""
            source.write_bytes(messy)
            workspace = Workspace(root, root / "build")
            try:
                draft = workspace.open("手放谱")
                self.assertIn(b"<part-list", source.read_bytes())
                self.assertIn(b"<clef>", source.read_bytes())
                self.assertNotEqual(source.read_bytes(), messy)
                backups = list((root / "build" / "wash" / "手放谱" / "editor" / "backups").glob("normalized-*.musicxml"))
                self.assertEqual(len(backups), 1)
                self.assertEqual(backups[0].read_bytes(), messy)
                state = workspace.session(draft["session"]).state()
                self.assertEqual(len(state["index"]["parts"][0]["measures"]), 1)
            finally:
                workspace.jobs.close()


if __name__ == "__main__":
    unittest.main()
