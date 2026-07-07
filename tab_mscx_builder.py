"""
TabMscxBuilder - 统一的"五线谱+六线谱" mscx 生成器

核心思路：
1. 复制 MuseScore 模板 02-Guitar_+_Tablature.mscx（已有 5线谱+6线谱双 staff 结构）
2. 用 MIDI 音符替换模板 Staff 1 的内容
3. 同时在 Staff 2 写入对应的 string/fret 音符
4. 输出 mscx 让 MuseScore 转 PDF/PNG

指法算法：
- 第1版：最低 fret 优先
- 第2版：加入"小跨度换把"约束（fret 跨度 ≤ 5, string 跨度 ≤ 3）

支持：
- 任意长度 MIDI（按 4/4 自动分小节）
- 同时多个音（chord）
- 休止符（自动填充 rest）
- 不同拍号（暂只支持 4/4）
"""
import re
import os
import shutil
import subprocess
from typing import List, Tuple, Dict, Optional


# 标准吉他调弦 (MIDI pitch)
# 索引 0=1 弦(最细), 1=2 弦, ..., 5=6 弦(最粗)
GUITAR_TUNING = [64, 59, 55, 50, 45, 40]  # E4 B3 G3 D3 A2 E2


def pitch_to_tpc(pitch: int) -> int:
    """MIDI pitch -> MuseScore tpc 值"""
    tpc_map = {
        0: 14, 1: 21, 2: 16, 3: 23, 4: 18, 5: 13, 6: 20, 7: 15,
        8: 22, 9: 17, 10: 24, 11: 19
    }
    return tpc_map.get(pitch % 12, 14)


def duration_to_durationtype(duration: float) -> str:
    """quarterLength -> durationType 字符串"""
    if duration >= 4:
        return "whole"
    elif duration >= 2:
        return "half"
    elif duration >= 1:
        return "quarter"
    elif duration >= 0.5:
        return "eighth"
    elif duration >= 0.25:
        return "16th"
    elif duration >= 0.125:
        return "32nd"
    else:
        return "64th"


def calc_fingering_smart(pitches: List[int], prev_string: int = 3, prev_fret: int = 0) -> List[Tuple[int, int]]:
    """智能指法：考虑换把舒适度"""
    if not pitches:
        return []

    results = []
    indexed = list(enumerate(pitches))
    sorted_idx = sorted(indexed, key=lambda x: x[1])

    candidates_per_note = []
    for orig_idx, pitch in sorted_idx:
        cands = []
        for string_idx, open_pitch in enumerate(GUITAR_TUNING):
            string_num = string_idx + 1
            if pitch < open_pitch:
                continue
            fret = pitch - open_pitch
            if fret > 19:
                continue
            cands.append((string_num, fret))
        candidates_per_note.append((orig_idx, pitch, cands))

    used_strings = set()
    for orig_idx, pitch, cands in candidates_per_note:
        if not cands:
            results.append((orig_idx, (3, 0)))
            continue

        def score(cand):
            s, f = cand
            string_dist = abs(s - prev_string)
            fret_dist = abs(f - prev_fret)
            string_penalty = 0
            if s in used_strings:
                string_penalty = 100
            return string_dist * 2 + fret_dist * 1.5 + f * 0.3 + string_penalty

        cands_sorted = sorted(cands, key=score)
        chosen = cands_sorted[0]
        results.append((orig_idx, chosen))
        used_strings.add(chosen[0])

    results.sort(key=lambda x: x[0])
    return [c for _, c in results]


def make_chord_or_rest_xml(pitches: List[int], duration_type: str,
                            is_staff2: bool, fingering: List[Tuple[int, int]] = None) -> str:
    """生成 Chord 或 Rest 的 XML"""
    # rest: pitches 为空时生成 <Rest>
    if not pitches:
        if is_staff2:
            linked_tag = "<linked>\n              </linked>"
        else:
            linked_tag = "<linkedMain/>"
        if duration_type == 'measure':
            return (
                f"          <Rest>\n"
                f"            {linked_tag}\n"
                f"            <durationType>measure</durationType>\n"
                f"            <duration>4/4</duration>\n"
                f"            </Rest>"
            )
        else:
            return (
                f"          <Rest>\n"
                f"            {linked_tag}\n"
                f"            <durationType>{duration_type}</durationType>\n"
                f"            </Rest>"
            )

    notes_xml = []
    if is_staff2 and fingering:
        for pitch, (string_num, fret_num) in zip(pitches, fingering):
            notes_xml.append(
                f'        <Note>\n'
                f'          <pitch>{pitch}</pitch>\n'
                f'          <tpc>{pitch_to_tpc(pitch)}</tpc>\n'
                f'          <string>{string_num}</string>\n'
                f'          <fret>{fret_num}</fret>\n'
                f'          </Note>'
            )
    else:
        for pitch in pitches:
            notes_xml.append(
                f'        <Note>\n'
                f'          <pitch>{pitch}</pitch>\n'
                f'          <tpc>{pitch_to_tpc(pitch)}</tpc>\n'
                f'          </Note>'
            )

    notes_block = (
        '\n        <Chord>\n'
        f'        <durationType>{duration_type}</durationType>\n'
        + '\n'.join(notes_xml)
        + '\n        </Chord>'
    )
    return notes_block


class TabMscxBuilder:
    """从 MIDI 音符构造五线谱+六线谱 mscx"""

    def __init__(self, template_path: str, num_measures: int = 64):
        self.template_path = template_path
        self.num_measures = num_measures

    def _build_measure_xml(self, chord_groups, is_staff2, fingerings=None, has_timesig=False):
        timesig_xml = ""
        if has_timesig:
            timesig_xml = (
                "          <TimeSig>\n"
                "            <sigN>4</sigN>\n"
                "            <sigD>4</sigD>\n"
                "            </TimeSig>\n"
            )

        items_xml_parts = []
        for i, (pitches, dur_type) in enumerate(chord_groups):
            fing = fingerings[i] if (fingerings and i < len(fingerings)) else None
            items_xml_parts.append(
                make_chord_or_rest_xml(pitches, dur_type, is_staff2, fing)
            )

        items_xml = '\n'.join(items_xml_parts)

        return (
            "        <Measure>\n"
            "        <voice>\n"
            f"{timesig_xml}"
            f"{items_xml}\n"
            "        </voice>\n"
            "        </Measure>"
        )

    def _build_empty_measure(self, is_staff2, has_timesig=False):
        timesig_xml = ""
        if has_timesig:
            timesig_xml = (
                "          <TimeSig>\n"
                "            <sigN>4</sigN>\n"
                "            <sigD>4</sigD>\n"
                "            </TimeSig>\n"
            )

        if is_staff2:
            linked = "<linked>\n              </linked>"
        else:
            linked = "<linkedMain/>"

        return (
            "        <Measure>\n"
            "        <voice>\n"
            f"{timesig_xml}"
            f"          <Rest>\n"
            f"            {linked}\n"
            f"            <durationType>measure</durationType>\n"
            f"            <duration>4/4</duration>\n"
            f"            </Rest>\n"
            "        </voice>\n"
            "        </Measure>"
        )

    def _split_into_measures(self, notes, beats_per_measure=4):
        measures = []
        current_measure = []
        current_beats = 0.0

        for note in notes:
            pitches = note.get('pitches', [])
            duration = note.get('duration', 1.0)
            remaining = duration

            while remaining > 0:
                available = beats_per_measure - current_beats
                if remaining <= available:
                    current_measure.append({
                        'pitches': pitches,
                        'duration': remaining,
                        'duration_type': duration_to_durationtype(remaining)
                    })
                    current_beats += remaining
                    remaining = 0
                else:
                    if available > 0:
                        current_measure.append({
                            'pitches': pitches,
                            'duration': available,
                            'duration_type': duration_to_durationtype(available)
                        })
                    measures.append(current_measure)
                    current_measure = []
                    current_beats = 0
                    remaining -= available

        if current_measure:
            if current_beats < beats_per_measure:
                rest_dur = beats_per_measure - current_beats
                current_measure.append({
                    'pitches': [],
                    'duration': rest_dur,
                    'duration_type': 'measure',
                    'is_rest': True
                })
            measures.append(current_measure)

        return measures

    def _calc_fingerings_for_measures(self, measures):
        all_fingerings = []
        prev_string, prev_fret = 3, 0

        for measure in measures:
            measure_fingerings = []
            for note in measure:
                pitches = note.get('pitches', [])
                if not pitches:
                    measure_fingerings.append([])
                    continue
                fingering = calc_fingering_smart(pitches, prev_string, prev_fret)
                measure_fingerings.append(fingering)
                if fingering:
                    best = min(fingering, key=lambda x: x[1])
                    prev_string, prev_fret = best
            all_fingerings.append(measure_fingerings)
        return all_fingerings

    def build(self, notes, output_path):
        if not os.path.exists(self.template_path):
            print(f"模板不存在: {self.template_path}")
            return False

        shutil.copy(self.template_path, output_path)
        with open(output_path, 'r', encoding='utf-8') as f:
            content = f.read()

        measures = self._split_into_measures(notes, beats_per_measure=4)
        measures = measures[:self.num_measures]
        print(f"分小节数: {len(measures)}")

        all_fingerings = self._calc_fingerings_for_measures(measures)

        staff1_measures = []
        staff2_measures = []
        for i, measure in enumerate(measures):
            chord_groups = []
            for note in measure:
                pitches = note.get('pitches', [])
                dur_type = note.get('duration_type', 'quarter')
                chord_groups.append((pitches, dur_type))

            has_ts = (i == 0)
            staff1_measures.append(
                self._build_measure_xml(chord_groups, is_staff2=False,
                                         fingerings=None, has_timesig=has_ts)
            )
            staff2_measures.append(
                self._build_measure_xml(chord_groups, is_staff2=True,
                                         fingerings=all_fingerings[i], has_timesig=has_ts)
            )

        while len(staff1_measures) < self.num_measures:
            staff1_measures.append(self._build_empty_measure(is_staff2=False))
            staff2_measures.append(self._build_empty_measure(is_staff2=True))

        new_staff1 = (
            "    <Staff id=\"1\">\n"
            + '\n'.join(staff1_measures) + "\n"
            + "      </Staff>"
        )
        new_staff2 = (
            "    <Staff id=\"2\">\n"
            + '\n'.join(staff2_measures) + "\n"
            + "      </Staff>"
        )

        content = self._replace_score_staff_block(content, "1", new_staff1)
        content = self._replace_score_staff_block(content, "2", new_staff2)

        with open(output_path, 'w', encoding='utf-8') as f:
            f.write(content)

        return True

    def _replace_score_staff_block(self, content, staff_id, new_block):
        pattern = re.compile(
            r'<Staff id="' + re.escape(staff_id) + r'">.*?</Staff>',
            re.DOTALL
        )
        matches = list(pattern.finditer(content))
        for m in matches:
            block = m.group(0)
            if '<Measure>' in block:
                return content[:m.start()] + new_block + content[m.end():]
        return content
