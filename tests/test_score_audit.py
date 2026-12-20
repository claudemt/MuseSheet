import tempfile
import unittest
from pathlib import Path
from xml.etree import ElementTree as ET

from app.score2audio.midi import _meta_track
from app.score2audio.piano import ARP_STEP, _vlq, build_part_events
from app.score2audio.score import Note, Part, Score, load
from app.score2audio.english import render_words
from app.score2audio.ustx import PHONEMIZER_JA, _render_lyrics, sung_groups
from app.tools.check_compat import (TIMELINE_ERRORS, notation_audit, range_audit, role_of,
                                    sanity, text_audit)
from app.tools.normalize_layout import KEEP_CREATOR, clean_text
from app.tools.check_compat import analyze
from app.tools.score_review import _apply_native_engraving


ATTRIBUTES = "<attributes><divisions>4</divisions><time><beats>3</beats><beat-type>4</beat-type></time></attributes>"


def rest(duration, staff=1, note_type=""):
    return (f"<note><rest/><duration>{duration}</duration>{note_type}"
            f"<staff>{staff}</staff></note>")


def part(measures, part_id="P1"):
    return f'<part id="{part_id}">{measures}</part>'


def measure(notes, number=1, attributes="", extra=""):
    return f'<measure number="{number}" {extra}>{attributes}{notes}</measure>'


def score(*parts):
    root = ET.Element("score-partwise")
    part_list = ET.SubElement(root, "part-list")
    for source in parts:
        element = ET.fromstring(source)
        part_id = element.attrib["id"]
        descriptor = ET.SubElement(part_list, "score-part", id=part_id)
        ET.SubElement(descriptor, "part-name").text = part_id
        root.append(element)
    return root


class ScoreAuditTest(unittest.TestCase):
    def test_two_staves_need_shared_cursor(self):
        backup = "<backup><duration>12</duration></backup>"
        first = rest(12)
        second = rest(12, staff=2)
        valid = score(part(measure(first + backup + second, attributes=ATTRIBUTES)))
        invalid = score(part(measure(first + second, attributes=ATTRIBUTES)))
        self.assertFalse(TIMELINE_ERRORS.intersection(i["kind"] for i in sanity(valid)))
        problem = next(i for i in sanity(invalid) if i["kind"] == "measure_duration")
        self.assertEqual((problem["end"], problem["expected"]), ("6", "3"))
        self.assertIn("<backup>", problem["hint"])

    def test_beamed_voice_can_complete_measure_on_other_staff(self):
        start = '<note><rest/><duration>2</duration><voice>3</voice><staff>2</staff><beam>begin</beam></note>'
        end = '<note><rest/><duration>2</duration><voice>3</voice><staff>1</staff><beam>end</beam></note>'
        attrs = '<attributes><divisions>4</divisions><time><beats>1</beats><beat-type>4</beat-type></time></attributes>'
        complete = score(part(measure(start + end, attributes=attrs)))
        separate = score(part(measure(start + end.replace('<beam>end</beam>', ''), attributes=attrs)))
        self.assertFalse(TIMELINE_ERRORS.intersection(i['kind'] for i in sanity(complete)))
        self.assertIn('measure_duration', {i['kind'] for i in sanity(separate)})

    def test_divisions_change_preserves_exact_durations(self):
        first = measure(rest(4) + "<attributes><divisions>8</divisions></attributes>" + rest(16),
                        attributes=ATTRIBUTES)
        second = measure(rest(24), number=2)
        issues = sanity(score(part(first + second)))
        self.assertFalse(TIMELINE_ERRORS.intersection(i["kind"] for i in issues))

    def test_pickups_must_align_across_parts(self):
        first = measure(rest(4), attributes=ATTRIBUTES, extra='implicit="yes"')
        second = measure(rest(8), attributes=ATTRIBUTES, extra='implicit="yes"')
        issues = sanity(score(part(first), part(second, part_id="P2")))
        self.assertEqual([i["kind"] for i in issues if i["kind"] in TIMELINE_ERRORS],
                         ["part_bar_misalignment"])

    def test_full_bar_can_still_have_wrong_dots(self):
        notes = rest(4, note_type="<type>quarter</type><dot/>") + rest(8)
        issues = sanity(score(part(measure(notes, attributes=ATTRIBUTES))))
        problem = next(i for i in issues if i["kind"] == "written_duration")
        self.assertEqual((problem["duration_quarters"], problem["written_quarters"]), ("1", "3/2"))
        self.assertNotIn("measure_duration", [i["kind"] for i in issues])

    def test_unpaired_beam_is_reported_at_measure(self):
        notes = "<note><voice>1</voice><beam number='1'>begin</beam></note>"
        issues = notation_audit(score(part(measure(notes, number=3))))
        self.assertEqual([(i["symbol"], i["starts"], i["stops"]) for i in issues],
                         [("beam", ["3"], [])])

    def test_verse_aliases_are_flagged_without_combining_distinct_verses(self):
        source = score(part(measure(
            '<note><lyric number="part1verse1"><text>Bleib</text></lyric></note>'
            '<note><lyric number="1"><text>bei</text></lyric>'
            '<lyric number="2"><text>O</text></lyric></note>', number=6)))
        issues = notation_audit(source)
        self.assertEqual([i['kind'] for i in issues], ['split_lyric_verse_alias'])
        self.assertEqual(issues[0]['measure'], '6')

    def test_native_piano_merge_installs_a_brace_and_keeps_both_hands_visible(self):
        def native_part(name, staff):
            return (f'<Part><Staff id="{staff}"/><Instrument><longName>{name}</longName>'
                    '<shortName>short</shortName></Instrument></Part>')

        native = ('<museScore><Score>' + native_part('Voice', 1)
                  + native_part('Piano (RH)', 2) + native_part('Piano (LH)', 3)
                  + '<Staff><Measure><LayoutBreak><subtype>section</subtype>'
                  '<startWithLongNames>1</startWithLongNames></LayoutBreak></Measure></Staff></Score></museScore>')
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / 'score.mscx'
            path.write_text(native, encoding='utf-8')
            self.assertEqual(_apply_native_engraving(path, score()), 1)
            result = ET.parse(path).find('Score')
        self.assertEqual(result.findall('Part')[1].findtext('Instrument/longName'), 'Pno.')
        self.assertEqual(result.find("Part/Staff[@id='2']/bracket").attrib,
                         {'type': '1', 'span': '2', 'col': '0'})
        self.assertEqual([item.text for item in result.findall('Part/Staff/hideWhenEmpty')], ['3', '3'])
        self.assertIsNone(result.find('Part/Instrument/shortName'))
        self.assertEqual(result.findtext('.//LayoutBreak/startWithLongNames'), '0')

    def test_native_page_start_replaces_a_line_break(self):
        native = ('<museScore><Score><Staff><Measure><LayoutBreak><subtype>line</subtype>'
                  '</LayoutBreak></Measure><Measure/><Measure/></Staff></Score></museScore>')
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / 'score.mscx'
            path.write_text(native, encoding='utf-8')
            _apply_native_engraving(path, score(), system_starts=(2, 3), page_starts=(2,))
            measures = ET.parse(path).findall('Score/Staff/Measure')
        self.assertEqual([[mark.text for mark in measure.findall('LayoutBreak/subtype')]
                          for measure in measures], [['page'], ['line'], []])

    def test_japanese_extender_keeps_the_vowel_and_the_next_vocalise_attacks(self):
        groups = sung_groups([Note(0, 1, 62, lyric='し'),
                             Note(1, 1, 64, lyric='ーっ'),
                             Note(2, 1, 65, lyric='U')])
        self.assertEqual(_render_lyrics(groups, PHONEMIZER_JA), ['し', 'う'])
        self.assertEqual([[note.midi for note in notes] for _, notes in groups], [[62, 64], [65]])

    def test_sudden_dynamic_modifier_needs_a_sign_on_the_same_staff(self):
        modifier = "<direction><direction-type><words>(ff) sub.</words></direction-type><staff>1</staff></direction>"
        def dynamic(mark, staff):
            return (f"<direction><direction-type><dynamics><{mark}/></dynamics></direction-type>"
                    f"<staff>{staff}</staff></direction>")

        valid = measure(modifier + dynamic("p", 1) + rest(12), attributes=ATTRIBUTES)
        self.assertEqual(notation_audit(score(part(valid))), [])
        invalid = measure(modifier + dynamic("p", 2) + dynamic("f", 2) + rest(12), attributes=ATTRIBUTES)
        issues = notation_audit(score(part(invalid)))
        self.assertEqual({(i['kind'], i['staff'], i['start_quarter']) for i in issues},
                         {('unpaired_dynamic_text', '1', '0'), ('conflicting_dynamics', '2', '0')})

    def test_sixteenth_requires_musicxml_type_name(self):
        notes = rest(1, note_type="<type>sixteenth</type>") + rest(11)
        issues = sanity(score(part(measure(notes, attributes=ATTRIBUTES))))
        self.assertIn("invalid_note_type", [i["kind"] for i in issues])

    def test_numbered_arpeggio_rolls_across_piano_staves(self):
        piano = Part("P1", "Piano", [
            Note(0, 1, 67, staff=1, arpeggio="up", arpeggio_number="1"),
            Note(0, 1, 60, staff=1, arpeggio="up", arpeggio_number="1"),
            Note(0, 1, 48, staff=2, arpeggio="up", arpeggio_number="1"),
            Note(0, 1, 55, staff=2, arpeggio="up", arpeggio_number="2"),
        ], staves=2)
        parsed = Score({"P1": piano}, [(0.0, 100.0)], [], 1)
        events = build_part_events(parsed, piano)
        attacks = sorted((event[1], onset)
                         for track in events for onset, priority, event in track
                         if priority == 2)
        self.assertEqual(attacks, [(48, 0), (55, 0), (60, ARP_STEP), (67, 2 * ARP_STEP)])

    def test_metronome_unit_and_playback_offset(self):
        marks = (
            "<direction><direction-type><metronome><beat-unit>quarter</beat-unit>"
            "<beat-unit-dot/><per-minute>80</per-minute></metronome></direction-type>"
            "</direction>"
            "<direction><direction-type><words>Mod.</words></direction-type>"
            "<offset sound='yes'>4</offset><sound tempo='100'/></direction>"
            "<direction><direction-type><words>Mod.</words></direction-type>"
            "<offset sound='no'>4</offset><sound tempo='90'><offset>8</offset></sound>"
            "</direction>"
        )
        root = score(part(measure(marks + rest(12), attributes=ATTRIBUTES)))
        build = Path(__file__).resolve().parents[1] / "runtime" / "editor" / "qa"
        build.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=build) as tmp:
            xml = Path(tmp) / "marks.musicxml"
            ET.ElementTree(root).write(xml, encoding="utf-8")
            self.assertEqual(load(str(xml)).tempos, [(0.0, 120.0), (1.0, 100.0), (2.0, 90.0)])

    def test_additive_meter_matches_midi_clock(self):
        attrs = ("<attributes><divisions>4</divisions><time><beats>3+2</beats>"
                 "<beat-type>8</beat-type></time></attributes>")
        root = score(part(measure(rest(10), attributes=attrs)))
        self.assertFalse(TIMELINE_ERRORS.intersection(i["kind"] for i in sanity(root)))
        build = Path(__file__).resolve().parents[1] / "runtime" / "editor" / "qa"
        build.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=build) as tmp:
            xml = Path(tmp) / "additive.musicxml"
            ET.ElementTree(root).write(xml, encoding="utf-8")
            self.assertEqual(load(str(xml)).time_sigs, [(0, 5, 8)])

    def test_midi_writes_meter_on_played_measures_after_a_repeat(self):
        parsed = Score({}, [(0, 120)], [(0, 3, 4), (3, 6, 8), (4, 5, 32)], 13,
                       order=[0, 1, 0, 1, 2], play_bars=[0, 3, 6, 9, 12])
        track = _meta_track(parsed, 'test')
        first = b'\x00\xff\x58\x04\x03\x02\x18\x08'
        after_repeat = _vlq(9 * 480) + b'\xff\x58\x04\x06\x03\x18\x08'
        coda = _vlq(3 * 480) + b'\xff\x58\x04\x05\x05\x18\x08'
        self.assertIn(first + after_repeat + coda, track)

    def test_tied_accidental_needs_no_new_sign_at_barline(self):
        head = ("<note><pitch><step>A</step><alter>-1</alter><octave>4</octave></pitch>"
                "<duration>12</duration>")
        first = measure(head + "<tie type='start'/><accidental>flat</accidental></note>",
                        attributes=ATTRIBUTES)
        second = measure(head + "<tie type='stop'/></note>", number=2)
        build = Path(__file__).resolve().parents[1] / "runtime" / "editor" / "qa"
        build.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=build) as tmp:
            xml = Path(tmp) / "tied.musicxml"
            ET.ElementTree(score(part(first + second))).write(xml, encoding="utf-8")
            self.assertEqual(analyze(str(xml))["parts"]["P1"]["flags"], [])

    def test_dynamic_end_holds_and_fortissimo_does_not_leak_to_other_staff(self):
        pitch = "<pitch><step>C</step><octave>4</octave></pitch>"
        upper = f"<note>{pitch}<duration>4</duration><staff>1</staff></note>"
        lower = f"<note>{pitch}<duration>16</duration><staff>2</staff></note>"
        p = "<direction><direction-type><dynamics><p/></dynamics></direction-type><staff>1</staff></direction>"
        start = "<direction><direction-type><wedge type='crescendo'/></direction-type><staff>1</staff></direction>"
        stop = "<direction><direction-type><wedge type='stop'/></direction-type><staff>1</staff></direction>"
        ff = "<direction><direction-type><words>fortissimo</words></direction-type><staff>1</staff></direction>"
        attrs = "<attributes><divisions>4</divisions><staves>2</staves></attributes>"
        root = score(part(measure(p + start + upper + stop + upper * 2 + ff + upper +
                                  "<backup><duration>16</duration></backup>" + lower,
                                  attributes=attrs)))
        build = Path(__file__).resolve().parents[1] / "runtime" / "editor" / "qa"
        build.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=build) as tmp:
            xml = Path(tmp) / "dynamics.musicxml"
            ET.ElementTree(root).write(xml, encoding="utf-8")
            notes = load(str(xml)).parts["P1"].notes
            self.assertEqual([round(n.dyn_val) for n in notes], [-100, -45, -45, 70, 0])
            self.assertEqual(round(notes[2].dyn_end), -45)
            self.assertEqual(notes[3].dyn, "ff")

    def test_english_words_use_native_syllables_and_vowel_extensions(self):
        planned = render_words([("al", "begin", 0, 240), ("ways,", "end", 240, 480),
                                ("world", "begin", 480, 720), ("s!", "end", 720, 960),
                                ("re", "begin", 960, 1080), ("call", "end", 1200, 1440)])
        self.assertEqual(planned, ["always", "+", "worlds", "+~", "re", "call"])

    def test_duplicate_tempo_across_parts_is_flagged(self):
        mark = ("<direction><direction-type><words>Allegro</words></direction-type>"
                "<direction-type><metronome><beat-unit>quarter</beat-unit><per-minute>100</per-minute>"
                "</metronome></direction-type><sound tempo='100'/></direction>")
        same = score(
            part(measure(mark + rest(12), attributes=ATTRIBUTES), "P1"),
            part(measure(mark + rest(12), attributes=ATTRIBUTES), "P2"),
        )
        issues = [i for i in notation_audit(same) if i["kind"] == "duplicate_tempo_across_parts"]
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0]["parts"], ["P1", "P2"])
        shifted = score(
            part(measure(mark + rest(12), attributes=ATTRIBUTES), "P1"),
            part(measure(rest(4) + mark + rest(8), attributes=ATTRIBUTES), "P2"),
        )
        self.assertNotIn("duplicate_tempo_across_parts", {i["kind"] for i in notation_audit(shifted)})

    def test_duplicate_lyric_rows_are_flagged_within_and_across_parts(self):
        def sung(text, voice="1"):
            return ("<note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration>"
                    f"<voice>{voice}</voice><staff>1</staff><lyric number='1'><text>{text}</text></lyric></note>")
        backup = "<backup><duration>4</duration></backup>"
        attrs = "<attributes><divisions>4</divisions><time><beats>1</beats><beat-type>4</beat-type></time></attributes>"
        doubled = score(part(measure(sung("la", "1") + backup + sung("la", "2"), attributes=attrs)))
        issues = [i for i in notation_audit(doubled) if i["kind"] == "duplicate_lyric_row"]
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0]["staff"], "1")
        distinct = score(part(measure(sung("la", "1") + backup + sung("lo", "2"), attributes=attrs)))
        self.assertNotIn("duplicate_lyric_row", {i["kind"] for i in notation_audit(distinct)})
        mirrored = score(
            part(measure(sung("la"), attributes=attrs), "P1"),
            part(measure(sung("la"), attributes=attrs), "P2"),
        )
        across = [i for i in notation_audit(mirrored) if i["kind"] == "duplicate_lyric_row"]
        self.assertEqual(len(across), 1)
        self.assertEqual(across[0]["scope"], "across_parts")

    def test_credit_and_software_residue_is_flagged_and_removed_but_authors_remain(self):
        root = score(part(measure(rest(12), attributes=ATTRIBUTES)))
        credit = ET.Element("credit")
        ET.SubElement(credit, "credit-words").text = "制谱：谱吧"
        root.insert(0, credit)
        ident = ET.Element("identification")
        for kind, text in (("composer", "张三"), ("lyricist", "李四"), ("arranger", "王五")):
            ET.SubElement(ident, "creator", type=kind).text = text
        encoding = ET.SubElement(ident, "encoding")
        ET.SubElement(encoding, "software").text = "MuseScore 4"
        ET.SubElement(ident, "rights").text = "版权所有"
        root.insert(1, ident)
        kinds = {i["kind"] for i in text_audit(root)}
        self.assertTrue({"credit_block", "creator_other", "encoding_software", "identification_rights"} <= kinds)
        cleaned = clean_text(root, "Test")
        self.assertEqual(cleaned["deleted"]["credit"], 1)
        remaining = {i["kind"] for i in text_audit(root)}
        self.assertFalse({"credit_block", "creator_other", "encoding_software", "identification_rights"} & remaining)
        creators = [(cr.get("type"), cr.text) for cr in root.findall("identification/creator")]
        self.assertEqual(creators, [("composer", "张三"), ("lyricist", "李四")])
        self.assertEqual(KEEP_CREATOR, {"composer", "lyricist"})

    def test_bass_part_names_are_not_misread_as_soprano(self):
        assert role_of("Bass.1") == "bass"
        assert role_of("Bass.2") == "bass"
        assert role_of("S.") == "soprano"
        assert role_of("A.") == "alto"

    def test_high_tenor_treble_without_octave_clef_is_flagged(self):
        attrs = ("<attributes><divisions>4</divisions><time><beats>4</beats><beat-type>4</beat-type></time>"
                 "<clef><sign>G</sign><line>2</line></clef></attributes>")
        notes = "".join("<note><pitch><step>C</step><octave>5</octave></pitch>"
                        "<duration>4</duration><type>quarter</type></note>" for _ in range(4))
        root = score(part(measure(notes, attributes=attrs) + measure(notes, number=2)))
        root.find("part-list/score-part/part-name").text = "Tenor"
        issues = range_audit(root)
        self.assertIn("missing_8vb_suspect", {i["kind"] for i in issues})

    def test_elision_splits_two_hanzi_without_changing_pitch_or_total_length(self):
        groups = sung_groups([Note(1, .5, 62, lyric="克\u00a0斯")])
        self.assertEqual([(n.lyric, n.on, n.dur, n.midi) for n, _ in groups],
                         [("克", 1.0, .25, 62), ("斯", 1.25, .25, 62)])


if __name__ == "__main__":
    unittest.main()
