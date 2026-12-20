from .core import _read_view


ERRORS = {
    'divisions', 'invalid_duration', 'written_duration', 'before_barline', 'measure_duration',
    'part_bar_misalignment', 'part_measure_count', 'notation_endpoints', 'accidental_mismatch',
    'invalid_note_type', 'no_parts', 'transpose', 'navigation', 'chord_rest',
}
LABELS = {
    'divisions': '时值单位无效', 'invalid_duration': '音符时值无效', 'written_duration': '符头与时值不符',
    'before_barline': '时间游标越过小节起点', 'measure_duration': '小节时值与拍号不符',
    'part_bar_misalignment': '声部小节时长不一致', 'part_measure_count': '声部小节数不一致',
    'notation_endpoints': '记号端点不成对', 'accidental_mismatch': '临时记号与音高不符',
    'invalid_note_type': '音符类型无效', 'no_parts': '缺少可用谱表', 'transpose': '含移调指令，需复核',
    'chord_rest': '和弦中混入休止',
    'voice_not_padded': '声部休止未填满', 'no_lyric': '人声未配置歌词', 'lyric_gap': '疑似漏词',
    'playback_symbol_review': '演奏记号需复核', 'navigation': '反复跳转目标不完整',
    'wedge_anchor_review': '力度线越过小节边界', 'wedge_endpoint_review': '力度线端点需复核',
    'wedge_span_review': '力度线跨度需复核', 'tuplet_span_review': '连音组跨度需复核',
    'wedge_short_review': '力度线过短，需复核', 'wedge_voice_review': '相邻声部力度线有差异',
    'wedge_overlap_review': '力度线互相重叠', 'slur_span_review': '圆滑线跨度需复核',
    'duplicate_score_words': '同拍重复的文字标记',
    'conflicting_dynamics': '同拍的力度记号冲突', 'unpaired_dynamic_text': '力度修饰语缺相邻记号',
    'duplicate_lyric_on_note': '同一音符的歌词重复', 'lyric_on_rest': '歌词挂在休止符上',
    'duplicate_lyric_row': '跨声部/段重复歌词行', 'duplicate_tempo_across_parts': '多声部重复速度标记',
    'split_lyric_verse_alias': '同一段歌词混用编号',
    'sparse_score_source_review': '全谱有音小节过少',
    'empty_part_source_review': '整个声部没有音符',
    'missing_8vb_suspect': '声部可能缺少低八度谱号',
    'part_octave_suspect': '声部音高可能越出常用音域',
    'isolated_octave': '疑似八度错音',
}


def inspect_audit(xml):
    from ..tools.check_compat import notation_audit, range_audit, sanity
    from ..score2audio.score import _bar_flags, _navigation_plan

    root = _read_view(xml)
    names = {part.get('id'): part.findtext('part-name', '') for part in root.findall('part-list/score-part')}
    positions = {part.get('id'): {} for part in root.findall('part')}
    for part in root.findall('part'):
        for index, bar in enumerate(part.findall('measure')):
            positions[part.get('id')].setdefault(bar.get('number'), []).append(index)

    parts = root.findall('part')
    navigation = []
    if parts:
        bars = parts[0].findall('measure')
        _, problems = _navigation_plan(_bar_flags(bars))
        navigation = [{'part': parts[0].get('id'), 'kind': 'navigation',
                       'measure': bars[bar].get('number'), 'hint': reason} for bar, reason in problems]
    issues = []
    for issue in [*sanity(root), *notation_audit(root), *range_audit(root), *navigation]:
        pid = issue.get('part')
        number = issue.get('measure')
        flagged = [number] if number is not None else list(issue.get('measures', []))
        if issue.get('end_measure') is not None:
            flagged.append(issue['end_measure'])
        if issue['kind'] == 'notation_endpoints':
            flagged = [*issue.get('starts', []), *issue.get('stops', [])]
        issues.append({'severity': 'error' if issue['kind'] in ERRORS else 'warning', 'code': issue['kind'],
                       'label': LABELS.get(issue['kind'], issue['kind']), 'part': pid, 'partName': names.get(pid, pid),
                       'bars': sorted({index for label in flagged for index in positions.get(pid, {}).get(label, [])}),
                       'numbers': list(dict.fromkeys(flagged)), 'detail': issue.get('hint', '')})
    return {'issues': issues}
