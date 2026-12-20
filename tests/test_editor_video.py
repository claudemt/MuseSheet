import pytest

from app.editor import video
from app.editor.video import score_sweeps
from app.score2audio.score import Score


def test_video_renders_one_based_system_pages_from_pdf_pages(tmp_path, monkeypatch):
    import pymupdf

    pdf = tmp_path / "score.pdf"
    with pymupdf.open() as document:
        for _ in range(2):
            document.new_page(width=595, height=842)
        document.save(pdf)
    seen = []
    monkeypatch.setattr(video, "_render_page_png", lambda page, destination: seen.append(page.number))
    video._write_video_inputs(pdf, [video.Sweep(0, 1, 2, .1, .4, .1, .9)], 30, tmp_path)
    assert seen == [1]
    assert "page-2.png" in (tmp_path / "pages.ffconcat").read_text(encoding="ascii")


def test_video_uses_lyric_positions_through_tempo_changes_and_repeats():
    score = Score({}, [(0, 120), (1.5, 60)], [], 6, bar_len=[2, 2],
                  order=[0, 1, 0], play_bars=[0, 2, 4])
    systems = [
        dict(page=0, top=.1, bottom=.4, bars=[
            dict(measure=0, start=.1, end=.9, points=[("0", .2, 1), ("1", .6, 1), ("1", .5, 2)])
        ]),
        dict(page=1, top=.1, bottom=.4, bars=[
            dict(measure=1, start=.1, end=.9, points=[("0", .25, 2)])
        ]),
    ]

    sweeps = score_sweeps(score, systems)
    assert [(s.start, s.end, s.page) for s in sweeps] == [
        (0, .5, 0), (.5, .75, 0), (.75, 1.25, 0),
        (1.25, 3.25, 1), (3.25, 4.25, 0), (4.25, 5.25, 0),
    ]
    assert [s.x1 for s in sweeps] == pytest.approx([.5, .7, .9, .9, .5, .9])


def test_video_keeps_the_cursor_continuous_at_barline_on_the_same_system():
    score = Score({}, [(0, 60)], [], 4, bar_len=[2, 2], order=[0, 1], play_bars=[0, 2])
    systems = [dict(page=0, top=.1, bottom=.4, bars=[
        dict(measure=0, start=.1, end=.5, points=[("1/2", .2, 2)]),
        dict(measure=1, start=.5, end=.9, points=[("0", .55, 2)]),
    ])]

    sweeps = score_sweeps(score, systems)
    assert [s.start for s in sweeps] == [0, .5, 2]
    assert sweeps[1].x1 == sweeps[2].x0 == .55
