import unittest
from xml.etree import ElementTree as ET

from app.editor.core import apply, apply_with_index, inspect, render_window
from app.editor.passages import span_index


FIXTURE = b"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE score-partwise PUBLIC "-//Recordare//DTD MusicXML 4.0 Partwise//EN" "http://www.musicxml.org/dtds/partwise.dtd">
<score-partwise version="4.0">
 <part-list><score-part id="V"><part-name>Tenor</part-name></score-part></part-list>
 <part id="V">
  <measure number="1">
   <attributes><divisions>4</divisions><key><fifths>-1</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><staves>2</staves><clef number="1"><sign>G</sign><line>2</line><clef-octave-change>-1</clef-octave-change></clef><clef number="2"><sign>F</sign><line>4</line></clef></attributes>
   <direction placement="below"><direction-type><wedge type="crescendo" number="1"/></direction-type><voice>1</voice><staff>1</staff></direction>
   <note><pitch><step>E</step><alter>-1</alter><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>quarter</type><staff>1</staff><lyric number="1"><text>do</text></lyric><!--keep comment--></note>
   <note><chord/><pitch><step>G</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice><type>quarter</type><staff>1</staff></note>
   <note><rest/><duration>4</duration><voice>1</voice><type>quarter</type><staff>1</staff></note>
   <note><pitch><step>E</step><alter>-1</alter><octave>5</octave></pitch><duration>8</duration><voice>1</voice><type>half</type><staff>1</staff></note>
   <backup><duration>16</duration></backup>
   <note><pitch><step>G</step><octave>3</octave></pitch><duration>16</duration><voice>2</voice><type>whole</type><staff>2</staff></note>
  </measure>
  <measure number="2">
    <note><pitch><step>E</step><alter>-1</alter><octave>5</octave></pitch><duration>16</duration><voice>1</voice><type>whole</type><staff>1</staff></note>
    <backup><duration>16</duration></backup>
    <note><rest measure="yes"/><duration>16</duration><voice>2</voice><staff>2</staff></note>
  </measure>
  <measure number="3"><direction placement="below"><direction-type><wedge type="stop" number="1"/></direction-type><voice>1</voice><staff>1</staff></direction><note><rest measure="yes"/><duration>16</duration><voice>1</voice><staff>1</staff></note></measure>
 </part>
</score-partwise>"""


def edit(data=FIXTURE, type_="pitch", id_="0:0:0", **fields):
    return apply(data, {"type": type_, "id": id_, **fields})


def bars(data):
    return inspect(data)["parts"][0]["measures"]


def elements(data):
    return ET.fromstring(data).findall("part/measure")


class EditorCoreTests(unittest.TestCase):
    def test_audit_flags_an_ocr_rest_in_a_chord(self):
        from app.editor.audit import inspect_audit

        root = ET.fromstring(FIXTURE)
        measure = root.find("part/measure")
        measure.insert(4, ET.fromstring("<note><chord/><rest/><duration>4</duration><voice>1</voice><type>quarter</type><staff>1</staff></note>"))
        issue, = [issue for issue in inspect_audit(ET.tostring(root))["issues"] if issue["code"] == "chord_rest"]
        self.assertEqual((issue["part"], issue["bars"], issue["severity"]), ("V", [0], "error"))

    def test_engraving_review_locates_short_and_overlapping_hairpins(self):
        from app.tools.check_compat import notation_audit

        root = ET.fromstring(FIXTURE)
        measure = root.find("part/measure")
        for index, xml in enumerate((
            '<direction><direction-type><wedge type="diminuendo" number="2"/></direction-type></direction>',
            '<direction><direction-type><wedge type="stop" number="2"/></direction-type><offset>2</offset></direction>',
        ), 2):
            measure.insert(index, ET.fromstring(xml))
        findings = {(issue["kind"], issue.get("start_quarter")): issue for issue in notation_audit(root)}
        self.assertEqual(findings["wedge_short_review", "0"]["duration_quarters"], "1/2")
        self.assertEqual(findings["wedge_overlap_review", "0"]["measure"], "1")

    def test_grace_slur_links_a_main_note_serialized_in_an_earlier_voice(self):
        root = ET.fromstring(FIXTURE)
        bar = root.find("part/measure")
        first, _, _, _, other_voice = bar.findall("note")
        ET.SubElement(ET.SubElement(first, "notations"), "slur", type="stop", number="8")
        grace = ET.fromstring('<note><grace/><pitch><step>D</step><octave>5</octave></pitch>'
                              '<voice>2</voice><staff>1</staff><notations>'
                              '<slur type="start" number="8" placement="above"/></notations></note>')
        bar.insert(list(bar).index(other_voice), grace)

        slur, = [span for span in span_index(ET.tostring(root), 0, 3)["spans"] if span["kind"] == "slur"]
        self.assertEqual((slur["start"]["note"], slur["end"]["note"], slur["placement"]),
                         ("0:0:4", "0:0:0", "above"))

    def test_rectangular_cut_and_paste_from_original_revision(self):
        source = edit(type_="span", id_="0:0:0", end="0:1:0", mark="slur")
        area = {"start": 0, "end": 1, "staves": [[0, 1], [0, 2]]}
        cleared = apply(source, {"type": "clear-passage", "range": area})
        for bar in bars(cleared)[:2]:
            self.assertEqual([(note["staff"], note["duration"], note["rest"]) for note in bar["notes"]],
                             [(1, "4", True), (2, "4", True)])
        self.assertEqual(span_index(cleared, 0, 3)["spans"], [])

        output, _ = apply_with_index(cleared, {"type": "paste-passage", "id": "0:1:0", "range": area},
                                     prior_index=inspect(cleared), clipboard_xml=source)

        def music(bar):
            return sorted((note["staff"], note["voice"], note["onset"], note["duration"],
                           repr(note["midi"]), repr(note["lyric"])) for note in bar["notes"])

        self.assertEqual([music(bar) for bar in bars(output)[1:]], [music(bar) for bar in bars(source)[:2]])
        slur, = span_index(output, 0, 3)["spans"]
        self.assertEqual((slur["kind"], slur["start"]["bar"], slur["end"]["bar"]), ("slur", 1, 2))

    def test_move_wedge_start_preserves_number_scope_and_stop(self):
        old, = span_index(FIXTURE, 0, 3)["spans"]
        command = {"type": "move-span", "span": old["id"], "side": "start"}
        with self.assertRaisesRegex(ValueError, "原谱表"):
            apply(FIXTURE, {**command, "id": "0:0:4"})
        updated = apply(FIXTURE, {**command, "id": "0:0:3"})
        new, = span_index(updated, 0, 3)["spans"]
        self.assertEqual(new["start"], {**old["start"], "at": "2"})
        self.assertEqual((new["number"], new["end"]), (old["number"], old["end"]))
        self.assertEqual(bars(updated), bars(FIXTURE))

    def test_partwise_cursor_and_pitch_edit_preserve_other_bar_bytes(self):
        notes = bars(FIXTURE)[0]["notes"]
        self.assertEqual([(note["staff"], note["onset"], note["midi"]) for note in notes],
                         [(1, "0", 63), (1, "0", 67), (1, "1", None), (1, "2", 63), (2, "0", 55)])
        edited = edit(delta=1)
        self.assertEqual(bars(edited)[0]["notes"][0]["midi"], 64)
        self.assertEqual(bars(edited)[0]["notes"][1:], notes[1:])
        boundary = b'<measure number="2">'
        self.assertEqual(edited[edited.index(boundary):], FIXTURE[FIXTURE.index(boundary):])
        self.assertIn(b"<!--keep comment-->", edited)
        self.assertIn(b"<!DOCTYPE score-partwise", edited)
        self.assertEqual(edit(delta=0), FIXTURE)

    def test_move_rhythm_keeps_both_chord_members_and_other_staff_in_place(self):
        edited = edit(type_="rhythm", duration="1/2")
        notes = bars(edited)[0]["notes"]
        self.assertEqual([(n["onset"], n["duration"]) for n in notes],
                         [("0", "1/2"), ("0", "1/2"), ("1/2", "1/2"),
                          ("1", "1"), ("2", "2"), ("0", "4")])
        self.assertTrue(notes[2]["rest"])
        self.assertEqual(bars(edited)[0]["duration"], "4")
        extended = edit(type_="rhythm", duration="3/2")
        self.assertEqual([(n["onset"],n["duration"]) for n in bars(extended)[0]["notes"]],
                         [("0", "3/2"), ("0", "3/2"), ("3/2", "1/2"), ("2", "2"), ("0", "4")])
        with self.assertRaisesRegex(ValueError, "休止"):
            edit(type_="rhythm", duration="3")

    def test_tuplet_rewrites_grid_and_restores_inherited_divisions(self):
        edited = edit(type_="tuplet", actual=3, normal=2)
        first, second, _ = elements(edited)
        self.assertEqual(first.findtext("attributes/divisions"), "12")
        self.assertEqual(second.findtext("attributes/divisions"), "4")
        self.assertEqual(first.findtext("backup/duration"), "48")
        self.assertEqual(first.findtext("note/time-modification/actual-notes"), "3")
        self.assertEqual(first.findall("note")[3].find("notations/tuplet").get("type"), "stop")
        parsed = bars(edited)
        self.assertEqual([n["onset"] for n in parsed[0]["notes"]], ["0", "0", "1/3", "2/3", "1", "2", "0"])
        self.assertTrue(all(bar["duration"] == "4" for bar in parsed))

    def test_tie_chain_and_detach_are_atomic(self):
        tied = edit(type_="span", id_="0:0:3", end="0:1:0", mark="tie")
        changed, index = apply_with_index(tied, {"type": "pitch", "id": "0:1:0", "delta": 1})
        self.assertEqual(index, inspect(changed))
        self.assertEqual([bars(changed)[i]["notes"][j]["midi"] for i,j in ((0,3), (1,0))], [64, 64])
        detached = edit(tied, id_="0:1:0", delta=1, tie="detach")
        self.assertEqual([bars(detached)[i]["notes"][j]["midi"] for i,j in ((0,3), (1,0))], [63, 64])
        self.assertIsNone(elements(detached)[0].find("note/tie"))
        self.assertIsNone(elements(detached)[1].find("note/tie"))
        transposed = apply(tied, {"type": "transpose", "ids": ["0:0:3", "0:1:0"], "delta": 1})
        self.assertEqual([bars(transposed)[i]["notes"][j]["midi"] for i,j in ((0,3), (1,0))], [64, 64])

    def test_nested_direction_and_lyric_markup(self):
        result = edit(type_="mark", mark="mf")
        result = edit(result, type_="mark", mark="tempo", bpm=72)
        result = edit(result, type_="span", end="0:1:0", mark="diminuendo")
        result = edit(result, type_="lyric", text="", verse="2", extend="start")
        result = edit(result, type_="lyric", text="克斯", elision=["克", "斯"])
        first, second, _ = elements(result)
        self.assertTrue(any(direction.find("dynamics/mf") is not None for direction in first.findall("direction/direction-type")))
        self.assertEqual(first.find("direction/sound").get("tempo"), "72")
        self.assertEqual(second.find("direction/direction-type/wedge").get("type"), "stop")
        lyric = first.find("note/lyric[@number='1']")
        self.assertEqual([node.tag for node in lyric], ["text", "elision", "text"])
        self.assertEqual(first.find("note/lyric[@number='2']/extend").get("type"), "start")

    def test_window_keeps_relative_context_with_original_note_ids(self):
        window = render_window(FIXTURE, 1, 1)
        measure, = elements(window)
        self.assertEqual(measure.get("number"), "2")
        self.assertEqual(measure.findtext("attributes/clef/clef-octave-change"), "-1")
        self.assertEqual(measure.findtext("attributes/divisions"), "4")
        self.assertEqual(measure.find("direction/direction-type/wedge").get("type"), "crescendo")
        self.assertEqual(measure.find("note").get("data-musesheet-id"), "0:1:0")
        self.assertNotIn(b"data-musesheet-id", FIXTURE)

    def test_window_keeps_numbered_meters_in_separate_attributes(self):
        source = FIXTURE.replace(
            b'<time><beats>4</beats><beat-type>4</beat-type></time>',
            b'<time number="1"><beats>4</beats><beat-type>4</beat-type></time>',
        ).replace(
            b'</attributes>',
            b'</attributes><attributes><time number="2"><beats>2</beats><beat-type>2</beat-type></time></attributes>',
            1,
        )
        measure, = elements(render_window(source, 1, 1))
        meters = [attrs.findall("time") for attrs in measure.findall("attributes") if attrs.findall("time")]
        self.assertEqual([[time.get("number") for time in group] for group in meters], [["1"], ["2"]])
        self.assertEqual([[time.findtext("beats") for time in group] for group in meters], [["4"], ["2"]])

    def test_measure_insert_and_delete_preserve_timing_units(self):
        inserted = edit(type_="measure", id_="0:0:0", action="insert-after")
        self.assertEqual([bar["duration"] for bar in bars(inserted)], ["4","4","4","4"])
        new = bars(inserted)[1]
        self.assertEqual([n["staff"] for n in new["notes"]], [1,2])
        self.assertTrue(all(n["rest"] for n in new["notes"]))
        erased = edit(inserted, type_="measure", id_="0:1:0", action="delete")
        self.assertEqual(bars(erased), bars(FIXTURE))
        original_second = elements(FIXTURE)[1]
        self.assertEqual(ET.tostring(elements(erased)[1]), ET.tostring(original_second))
        before = edit(type_="measure", id_="0:0:0", action="insert-before")
        self.assertEqual(bars(before)[0]["notes"][0]["duration"], "4")

    def test_deleting_numbered_bar_carries_only_changed_attributes(self):
        source = FIXTURE.replace(
            b'<measure number="2">',
            b'<measure number="2"><attributes><divisions>2</divisions>'
            b'<time><beats>4</beats><beat-type>4</beat-type></time></attributes>',
        )
        erased = edit(source, type_="measure", id_="0:1:0", action="delete")
        self.assertEqual([bar["number"] for bar in bars(erased)], ["1", "2"])
        kept = elements(erased)[1]
        self.assertEqual([entry.tag for entry in kept.find("attributes")], ["divisions"])
        self.assertEqual(kept.findtext("attributes/divisions"), "2")
        self.assertEqual(bars(erased)[1]["notes"][0]["duration"], bars(source)[2]["notes"][0]["duration"])

    def test_title_and_composer_insert_in_musicxml_header_order(self):
        updated = apply(FIXTURE, {"type": "metadata", "title": "曲名试填", "composer": "作者试填"})
        root = ET.fromstring(updated)
        self.assertEqual([item.tag for item in root][:3], ["work", "identification", "part-list"])
        self.assertEqual(root.findtext("work/work-title"), "曲名试填")
        self.assertEqual(root.findtext("identification/creator"), "作者试填")

    def test_safe_passage_paste_and_repeat(self):
        edited = edit(type_="paste", id_="0:0:2", source="0:0:0", sourceEnd="0:0:0")
        notes = bars(edited)[0]["notes"]
        self.assertEqual([(n["onset"],n["midi"]) for n in notes[2:4]], [("1",63), ("1",67)])
        edited = edit(edited, type_="barline", id_="0:1:0", mark="repeat-start")
        edited = edit(edited, type_="barline", id_="0:2:0", mark="repeat-end")
        self.assertEqual(elements(edited)[1].find("barline/repeat").get("direction"), "forward")
        self.assertEqual(elements(edited)[2].find("barline/repeat").get("direction"), "backward")

    def test_rejects_xml_entities(self):
        with self.assertRaisesRegex(ValueError, "实体"):
            inspect(FIXTURE.replace(b'<!DOCTYPE score-partwise PUBLIC', b'<!ENTITY name "value"><!DOCTYPE score-partwise PUBLIC'))

    def test_partial_edit_reuses_unchanged_part_index(self):
        root = ET.fromstring(FIXTURE)
        duplicate = ET.fromstring(ET.tostring(root.find("part")))
        duplicate.set("id", "W")
        root.append(duplicate)
        data = ET.tostring(root)
        prior = inspect(data)
        output, updated = apply_with_index(data, {"type": "pitch", "id": "0:0:0", "delta": 1}, prior)
        self.assertEqual(updated, inspect(output))
        self.assertIs(updated["parts"][1], prior["parts"][1])

    def test_alphabetic_input_beams_new_sixteenths_without_touching_other_staff(self):
        result = FIXTURE
        for offset, step in enumerate("CDEF"):
            result = edit(result, type_="insert", id_=f"0:0:{2 + offset}",
                          step=step, octave=5, alter=0, duration="1/4", overwrite=True)
        notes = elements(result)[0].findall("note")
        self.assertEqual([[beam.text for beam in note.findall("beam")] for note in notes[2:6]],
                         [["begin"] * 2, ["continue"] * 2, ["continue"] * 2, ["end"] * 2])
        self.assertEqual(bars(result)[0]["notes"][-1], bars(FIXTURE)[0]["notes"][-1] |
                         {"id": bars(result)[0]["notes"][-1]["id"]})

    def test_fill_missing_beams_in_passage_keeps_authored_group(self):
        source = FIXTURE
        for offset, step in enumerate("CDEF"):
            source = edit(source, type_="insert", id_=f"0:0:{2 + offset}",
                          step=step, octave=5, alter=0, duration="1/4", overwrite=True)
        root = ET.fromstring(source)
        bar = root.find("part/measure")
        notes = bar.findall("note")
        for note in notes[2:6]:
            for beam in note.findall("beam"):
                note.remove(beam)
        for index, length in enumerate((2, 2, 2, 2)):
            anchor = ET.fromstring(f'<note><pitch><step>F</step><octave>5</octave></pitch><duration>{length}</duration>'
                                   '<voice>1</voice><type>eighth</type><staff>1</staff></note>')
            ET.SubElement(anchor, "beam", number="1").text = ("begin", "continue", "continue", "end")[index]
            bar.insert(list(bar).index(notes[6]), anchor)
        bar.remove(notes[6])
        edited = apply(ET.tostring(root), {"type": "rebeam", "mode": "fill", "range": {"start": 0, "end": 0, "staves": [[0, 1]]}})
        beams = [[beam.text for beam in note.findall("beam")] for note in elements(edited)[0].findall("note")]
        self.assertEqual(beams[2:6], [["begin"] * 2, ["continue"] * 2, ["continue"] * 2, ["end"] * 2])
        self.assertEqual(beams[6:10], [["begin"], ["continue"], ["continue"], ["end"]])
        self.assertEqual(beams[-1], [])

    def test_clear_accidental_returns_to_key_signature(self):
        explicit = edit(type_="accidental", step="B", octave=4, alter=0)
        self.assertEqual(elements(explicit)[0].findtext("note/accidental"), "natural")
        cleared = edit(explicit, type_="clear-accidental")
        self.assertIsNone(elements(cleared)[0].find("note/accidental"))
        self.assertEqual(bars(cleared)[0]["notes"][0]["alter"], -1)

    def test_cut_can_paste_from_previous_revision(self):
        cleared = edit(type_="clear", ids=["0:0:0", "0:0:1"])
        result, _ = apply_with_index(cleared,
                                     {"type": "paste", "id": "0:0:1", "source": "0:0:0"},
                                     prior_index=inspect(cleared), clipboard_xml=FIXTURE)
        notes = bars(result)[0]["notes"]
        self.assertTrue(notes[0]["rest"])
        self.assertEqual([(n["onset"], n["midi"]) for n in notes[1:3]], [("1", 63), ("1", 67)])

    def test_respell_cycles_enharmonic_pitch_and_keeps_midi(self):
        respelled = edit(type_="respell")
        first = elements(respelled)[0].findall("note")[0]
        self.assertEqual((first.findtext("pitch/step"), first.findtext("pitch/alter"),
                          first.findtext("pitch/octave"), first.findtext("accidental")),
                         ("D", "1", "5", "sharp"))
        self.assertEqual(bars(respelled)[0]["notes"][0]["midi"], 63)
        restored = edit(respelled, type_="respell")
        self.assertEqual((elements(restored)[0].findtext("note/pitch/step"),
                          elements(restored)[0].findtext("note/pitch/alter")), ("E", "-1"))
        with self.assertRaisesRegex(ValueError, "带音高"):
            edit(type_="respell", id_="0:0:2")

    def test_stem_command_toggles_whole_chord_group(self):
        up = edit(type_="stem")
        notes = elements(up)[0].findall("note")
        self.assertEqual([note.findtext("stem") for note in notes[:2]], ["up", "up"])
        self.assertIsNone(notes[2].find("stem"))
        down = edit(up, type_="stem")
        self.assertEqual([note.findtext("stem") for note in elements(down)[0].findall("note")[:2]],
                         ["down", "down"])
        forced = edit(type_="stem", value="down")
        self.assertEqual(elements(forced)[0].findtext("note/stem"), "down")
        with self.assertRaisesRegex(ValueError, "符干方向"):
            edit(type_="stem", value="sideways")

    def test_accidental_style_marks_and_reports_cautionary_parentheses(self):
        explicit = edit(type_="accidental", step="B", octave=4, alter=0)
        parenthesized = edit(explicit, type_="accidental-style", style="parentheses")
        accidental = elements(parenthesized)[0].find("note/accidental")
        self.assertEqual((accidental.text, accidental.get("parentheses"), accidental.get("cautionary")),
                         ("natural", "yes", None))
        indexed = bars(parenthesized)[0]["notes"][0]
        self.assertTrue(indexed["accidentalParentheses"])
        self.assertFalse(indexed["accidentalCautionary"])
        cautionary = edit(parenthesized, type_="accidental-style", style="cautionary")
        accidental = elements(cautionary)[0].find("note/accidental")
        self.assertEqual((accidental.get("parentheses"), accidental.get("cautionary")), ("yes", "yes"))
        cleared = edit(cautionary, type_="accidental-style", style="parentheses", value="no")
        accidental = elements(cleared)[0].find("note/accidental")
        self.assertEqual((accidental.text, accidental.get("parentheses"), accidental.get("cautionary")),
                         ("natural", None, "yes"))
        with self.assertRaisesRegex(ValueError, "带临时记号或音高"):
            edit(type_="accidental-style", id_="0:0:2", style="cautionary")

    def test_entry_insert_accepts_up_to_four_articulations(self):
        result = edit(type_="insert", id_="0:0:2", step="C", octave=5, alter=0,
                      duration="1/4", overwrite=True,
                      articulations=["staccatissimo", "strong-accent", "breath-mark", "caesura"])
        marks = elements(result)[0].findall("note")[2].findall("notations/articulations/*")
        self.assertEqual([mark.tag for mark in marks],
                         ["staccatissimo", "strong-accent", "breath-mark", "caesura"])
        with self.assertRaisesRegex(ValueError, "录入发音记号"):
            edit(type_="insert", id_="0:0:2", step="C", octave=5, alter=0, duration="1/4",
                 overwrite=True, articulations=["staccato", "accent", "tenuto", "spiccato", "caesura"])
        with self.assertRaisesRegex(ValueError, "录入发音记号"):
            edit(type_="insert", id_="0:0:2", step="C", octave=5, alter=0, duration="1/4",
                 overwrite=True, articulations=["turn"])

    def test_entry_insert_applies_note_marks_dynamic_and_expression_text(self):
        result = edit(type_="insert", id_="0:0:2", step="C", octave=5, alter=0,
                      duration="1/4", overwrite=True,
                      marks=[{"mark": "tremolo", "strokes": 2}, {"mark": "fermata"},
                             {"mark": "trill-mark"}, {"mark": "arpeggiate"},
                             {"mark": "non-arpeggiate"}],
                      dynamic="mf", text="dolce")
        bar = bars(result)[0]
        note = next(note for note in bar["notes"] if note["onset"] == "1" and note["step"] == "C")
        self.assertEqual(note["tremoloStrokes"], 2)
        self.assertTrue({"tremolo", "fermata", "trill-mark", "arpeggiate", "non-arpeggiate"}
                        <= set(note["marks"]))
        self.assertEqual(note["type"], "16th")
        directions = bar["directions"]
        self.assertTrue(any(item["type"] == "dynamics" and "mf" in item["label"].split() for item in directions))
        self.assertTrue(any(item["type"] == "words" and item["label"] == "dolce" for item in directions))
        with self.assertRaisesRegex(ValueError, "录入音符记号"):
            edit(type_="insert", id_="0:0:2", step="C", octave=5, alter=0, duration="1/4",
                 overwrite=True, marks=[{"mark": "staccato"}])
        with self.assertRaisesRegex(ValueError, "录入力度"):
            edit(type_="insert", id_="0:0:2", step="C", octave=5, alter=0, duration="1/4",
                 overwrite=True, dynamic="loud")
        with self.assertRaisesRegex(ValueError, "录入表情文字"):
            edit(type_="insert", id_="0:0:2", step="C", octave=5, alter=0, duration="1/4",
                 overwrite=True, text="  ")

    def test_tremolo_strokes_replace_and_other_marks_can_be_updated(self):
        marked = edit(type_="mark", mark="tremolo", strokes=3)
        self.assertEqual(bars(marked)[0]["notes"][0]["tremoloStrokes"], 3)
        changed = edit(marked, type_="mark", mark="tremolo", strokes=1)
        tremolos = elements(changed)[0].findall("note/notations/ornaments/tremolo")
        self.assertEqual([(node.get("type"), node.text) for node in tremolos], [("single", "1")])
        self.assertEqual(bars(changed)[0]["notes"][0]["tremoloStrokes"], 1)
        cleared = edit(changed, type_="mark", mark="tremolo", remove=True)
        self.assertNotIn("tremolo", bars(cleared)[0]["notes"][0]["marks"])
        self.assertEqual(bars(cleared)[0]["notes"][0]["tremoloStrokes"], 0)
        fermata = edit(type_="mark", mark="fermata")
        inverted = edit(fermata, type_="mark", mark="fermata", orientation="inverted")
        self.assertEqual(elements(inverted)[0].find("note/notations/fermata").get("type"), "inverted")

    def test_arpeggio_marks_accept_directions_without_command_type_collision(self):
        arpeggio = edit(type_="mark", mark="arpeggiate", direction="down")
        self.assertEqual(elements(arpeggio)[0].find("note/notations/arpeggiate").get("direction"), "down")
        non_arpeggio = edit(arpeggio, type_="mark", mark="non-arpeggiate", orientation="bottom")
        self.assertEqual(elements(non_arpeggio)[0].find("note/notations/non-arpeggiate").get("type"), "bottom")
        self.assertEqual(bars(non_arpeggio)[0]["notes"][0]["marks"].count("non-arpeggiate"), 1)
        with self.assertRaisesRegex(ValueError, "方向无效"):
            edit(type_="mark", mark="non-arpeggiate", orientation="left")
        with self.assertRaisesRegex(ValueError, "方向无效"):
            edit(type_="mark", mark="arpeggiate", direction="top")

    def test_direction_index_keeps_voice_and_expression_text_replaces_by_old_text(self):
        result = edit(type_="mark", id_="0:0:4", mark="mf")
        direction = next(item for item in bars(result)[0]["directions"] if item["type"] == "dynamics")
        self.assertEqual((direction["label"], direction["staff"], direction["voice"], direction["at"]),
                         ("mf", "2", "2", "0"))
        added = edit(type_="mark", id_="0:0:0", mark="words", text="dolce")
        replaced = edit(added, type_="mark", id_="0:0:0", mark="words", text="rit.", oldText="dolce")
        words = [node.text for node in elements(replaced)[0].findall("direction/direction-type/words")]
        self.assertEqual(words, ["rit."])
        removed = edit(replaced, type_="mark", id_="0:0:0", mark="words", text="rit.", oldText="rit.", remove=True)
        self.assertEqual(elements(removed)[0].findall("direction/direction-type/words"), [])


if __name__ == "__main__":
    unittest.main()
