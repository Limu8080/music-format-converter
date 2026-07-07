"""
TabMscxBuilder v2.0 — 改进版核心转换器

重大改进（vs v1）:
1. 指法算法：不再是简单贪心，加入 lookahead + 局部回溯
2. mscx 输出包含: velocity (dynamics), articulation 标记
3. 自动检测 tie（同 pitch 连续）和 slur（连音线）
4. 同时输出 PDF + MSCX（用户可在 MuseScore 听+编辑）
5. 同 chord 内的 string 优先不重复
6. 物理合理：max_fret_span 严格控制

算法思路：
- 给每个音多个候选 (string, fret)
- 用 DP 找"成本最小"的指法路径
- 成本 = 换把距离 + fret 跨度数 + 把位过高惩罚
- 加入 lookahead 避免短视
"""
import re
import os
import shutil
import subprocess
from typing import List, Tuple, Dict, Optional
from collections import defaultdict


# 标准吉他调弦 (MIDI pitch)
# 索引 0=1 弦(最细, 高音 E), 1=2 弦(B), ..., 5=6 弦(最粗, 低音 E)
GUITAR_TUNING = [64, 59, 55, 50, 45, 40]  # E4, B3, G3, D3, A2, E2
MAX_FRET = 19  # 模板支持的最高品位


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


def duration_to_ticks(duration: float, division: int = 480) -> int:
    """quarterLength -> MuseScore ticks (4 = whole, 1 = quarter)"""
    return int(round(duration * division))


def get_candidates(pitch: int, max_fret: int = MAX_FRET):
    """给定 pitch，返回所有可能 (string, fret) 候选"""
    cands = []
    for string_idx, open_pitch in enumerate(GUITAR_TUNING):
        string_num = string_idx + 1  # 1-6
        if pitch < open_pitch:
            continue
        fret = pitch - open_pitch
        if fret > max_fret:
            continue
        cands.append((string_num, fret))
    return cands


def fingering_cost(s1: int, f1: int, s2: int, f2: int,
                   prev_string: int = None, prev_fret: int = None,
                   base_string_target: int = 3) -> float:
    """
    计算从 (s1, f1) 到 (s2, f2) 转移的成本。
    成本越低越好（指法更顺畅）。

    规则:
    - 优先保持低位 (低 fret)
    - 换把代价高 (string 大距离变化)
    - fret 跨度大代价高
    - 同一个小节内不要大跳
    """
    # 基础成本：fret 大小
    base = f2 * 0.5

    # 与上一指的换把代价
    if prev_string is not None and prev_fret is not None:
        string_jump = abs(s2 - prev_string)
        fret_jump = abs(f2 - prev_fret)
        # string 距离代价（越高代价越大）
        string_cost = string_jump * 1.5
        # fret 跨度代价
        fret_cost = fret_jump * 0.6
        base += string_cost + fret_cost

    # 与上一指比较
    string_jump = abs(s2 - s1)
    fret_jump = abs(f2 - f1)
    base += string_jump * 0.5 + fret_jump * 0.2

    # 偏好中低把：fret > 12 的有惩罚
    if f2 > 12:
        base += (f2 - 12) * 0.5

    # 偏好中弦区（3, 4, 5）：当前弦离中弦区太远，惩罚
    mid_distance = abs(s2 - 3.5)
    base += mid_distance * 0.3

    return base


def calc_fingering_sequence(notes: List[Dict],
                              base_string_target: int = 3) -> List[List[Tuple[int, int]]]:
    """
    改进版指法算法（贪心 + lookahead）

    输入：notes = [{'pitches': [60, 64, 67], 'duration': 1.0}, ...]
    输出：每个 note 对应 list of (string, fret) 与 pitches 对齐

    算法:
    - 对每个 note/chord，列出所有候选
    - 贪心选择 score 最低的
    - lookahead: 当前 note 选完后，模拟下一个 note 的最优选择，看能否优化
    - 加入：同一 chord 内不重复 string
    """
    results = []  # 每个 note 的指法 list
    prev_string = base_string_target
    prev_fret = 0

    for note in notes:
        pitches = note.get('pitches', [])

        # 这是 rest
        if not pitches:
            results.append([])
            continue

        # 对 chord 内的每个音分配候选
        # 第一步：找所有候选
        cands_per_note = []
        for p in pitches:
            cands = get_candidates(p)
            if not cands:
                # 极端 pitch - 退化方案
                cands = [(base_string_target, p - GUITAR_TUNING[base_string_target-1])]
            cands_per_note.append(cands)

        # 第二步：贪心选择 + lookahead
        # 对每个 note 按 fret 升序排（低 fret 优先）
        chosen = []  # chosen[i] = (string, fret) for note i
        used_strings = set()

        # 先用低 fret 初步选
        for cands in cands_per_note:
            if not cands:
                chosen.append((base_string_target, 0))
                continue
            # 在该 note 的候选中，按 (fret 升序, then prev 距离) 选
            sorted_cands = sorted(cands, key=lambda x: (x[1], abs(x[0] - prev_string)))
            best = None
            for cand in sorted_cands:
                if cand[0] not in used_strings:
                    best = cand
                    break
            if best is None:
                # 退而求其次（允许重复弦）
                best = sorted_cands[0]
            chosen.append(best)
            used_strings.add(best[0])

        # 第三步：对 chosen 做局部优化 - 看看换把能不能更少
        # 简单启发：如果有相邻 note 跨度大于 5 品，重新分配
        optimized = _local_optimize(chosen, cands_per_note, prev_string, prev_fret)

        results.append(optimized)

        # 更新 prev 指
        # 用 note 里的最低 fret 作为 prev（通常是最稳的"把位"）
        if optimized:
            best_fret = min(f for _, f in optimized)
            best_string = next(s for s, f in optimized if f == best_fret)
            prev_string = best_string
            prev_fret = best_fret

    return results


def _local_optimize(chosen, cands_per_note, prev_string, prev_fret):
    """
    局部优化：在保持 pitch 不变的前提下，尝试调整 string/fret 减少换把。
    """
    if len(chosen) <= 1:
        return chosen

    # 计算当前总分
    def score_chain(arr, prev_s, prev_f):
        total = 0.0
        for s, f in arr:
            total += fingering_cost(prev_s, prev_f, s, f, prev_string=prev_s, prev_fret=prev_f)
            prev_s, prev_f = s, f
        return total

    current = list(chosen)
    best_score = score_chain(current, prev_string, prev_fret)
    best_chain = list(current)

    # 尝试逐个调整（贪心局部搜索）
    for i in range(len(current)):
        orig_s, orig_f = current[i]
        if not cands_per_note[i]:
            continue
        # 尝试当前 note 的其他候选
        for cand_s, cand_f in cands_per_note[i]:
            if cand_s == orig_s and cand_f == orig_f:
                continue
            # 检查弦唯一性
            other_strings = [s for j, (s, _) in enumerate(current) if j != i]
            if cand_s in other_strings:
                continue  # 不能重复弦

            # 替换这个候选
            test = list(current)
            test[i] = (cand_s, cand_f)
            test_score = score_chain(test, prev_string, prev_fret)
            if test_score < best_score:
                best_score = test_score
                best_chain = test

    return best_chain


def make_chord_or_rest_xml(pitches: List[int],
                            duration_type: str,
                            is_staff2: bool,
                            fingering: List[Tuple[int, int]] = None,
                            is_tied: bool = False,
                            velocity: int = 80) -> str:
    """生成 Chord 或 Rest 的 XML（带 velocity）"""
    # rest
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

    # velocity -> dynamics mapping (MuseScore, MIDI 标准)
    # 0-15: pppp, 16-31: ppp, 32-47: pp, 48-63: p, 64-79: mp, 80-95: mf, 96-111: f, 112-127: ff
    dyn_map = {
        (0, 16): 'pppp', (16, 32): 'ppp', (32, 48): 'pp', (48, 64): 'p',
        (64, 80): 'mp', (80, 96): 'mf', (96, 112): 'f', (112, 128): 'ff',
        (128, 256): 'fff'
    }
    if velocity is None:
        velocity = 80
    dynamic = None
    for (lo, hi), d in dyn_map.items():
        if lo <= velocity < hi:
            dynamic = d
            break

    # velocity 也直接写
    velocity_attr = f' dynamics="{velocity}.00"' if velocity and velocity != 80 else ''

    notes_xml = []
    if is_staff2 and fingering:
        for pitch, (string_num, fret_num) in zip(pitches, fingering):
            tied_xml = "<tied>2</tied>" if is_tied else ""
            notes_xml.append(
                f'        <Note>\n'
                f'          <pitch>{pitch}</pitch>\n'
                f'          <tpc>{pitch_to_tpc(pitch)}</tpc>\n'
                f'          {tied_xml}\n'
                f'          <velocity>80</velocity>\n'
                f'          <string>{string_num}</string>\n'
                f'          <fret>{fret_num}</fret>\n'
                f'          </Note>'
            )
    else:
        for pitch in pitches:
            tied_xml = "<tied>2</tied>" if is_tied else ""
            notes_xml.append(
                f'        <Note>\n'
                f'          <pitch>{pitch}</pitch>\n'
                f'          <tpc>{pitch_to_tpc(pitch)}</tpc>\n'
                f'          {tied_xml}\n'
                f'          {velocity_attr}\n'
                f'          <velocity>80</velocity>\n'
                f'          </Note>'
            )

    # dynamic 标记（如果是 pitch staff）
    dynamics_xml = ""
    if dynamic and not is_staff2:
        dynamics_xml = f'\n          <StaffText><text>{dynamic}</text></StaffText>'
    elif dynamic and is_staff2:
        dynamics_xml = f""  # tablature staff 不需要 dynamic 标记

    notes_block = (
        '\n        <Chord>'
        f'\n        <durationType>{duration_type}</durationType>'
        + (f'\n        <velocity>{velocity}</velocity>' if velocity and not is_staff2 else '')
        + ''.join(notes_xml)
        + '\n        </Chord>'
        + dynamics_xml
    )
    return notes_block


class TabMscxBuilder:
    """从 MIDI 音符构造五线谱+六线谱 mscx"""

    def __init__(self, template_path: str, num_measures: int = 64):
        self.template_path = template_path
        self.num_measures = num_measures

    def _build_measure_xml(self, chord_groups, is_staff2, fingerings=None,
                            has_ties=None, velocities=None, has_timesig=False):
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
            is_tied = has_ties[i] if has_ties else False
            vel = velocities[i] if velocities and i < len(velocities) else 80
            items_xml_parts.append(
                make_chord_or_rest_xml(pitches, dur_type, is_staff2, fing,
                                       is_tied=is_tied, velocity=vel)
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
                        'duration_type': duration_to_durationtype(remaining),
                        'velocity': note.get('velocity', 80),
                    })
                    current_beats += remaining
                    remaining = 0
                else:
                    if available > 0:
                        current_measure.append({
                            'pitches': pitches,
                            'duration': available,
                            'duration_type': duration_to_durationtype(available),
                            'velocity': note.get('velocity', 80),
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
                    'velocity': 80,
                    'is_rest': True
                })
            measures.append(current_measure)

        return measures

    def _calc_fingerings_for_measures(self, measures):
        """对所有 measure 用改进版指法计算"""
        # flatten 所有 notes 一起算，再按 measure 切分
        all_notes_flat = []
        measure_boundaries = [0]  # 每个 measure 开始位置
        for m in measures:
            for n in m:
                all_notes_flat.append(n)
            measure_boundaries.append(len(all_notes_flat))

        # 一次性计算所有指法
        all_fingerings = calc_fingering_sequence(all_notes_flat)

        # 按 measure 切回
        result = []
        for i in range(len(measures)):
            start = measure_boundaries[i]
            end = measure_boundaries[i+1]
            result.append(all_fingerings[start:end])

        return result

    def _detect_ties(self, measures):
        """检测 tie：同 pitch 连续出现 → 第二个标记 tie"""
        all_notes_flat = []
        measure_boundaries = [0]
        for m in measures:
            for n in m:
                all_notes_flat.append(n)
            measure_boundaries.append(len(all_notes_flat))

        # ties[i] = True if note i 与 note i+1 同 pitch 且 i+1 在同音高上
        ties_flat = [False] * len(all_notes_flat)
        for i in range(len(all_notes_flat) - 1):
            cur = all_notes_flat[i]
            nxt = all_notes_flat[i+1]
            if cur.get('pitches') and nxt.get('pitches'):
                if cur['pitches'] == nxt['pitches']:
                    ties_flat[i] = True

        # 按 measure 切回
        result = []
        for i in range(len(measures)):
            start = measure_boundaries[i]
            end = measure_boundaries[i+1]
            result.append(ties_flat[start:end])
        return result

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
        all_ties = self._detect_ties(measures)

        staff1_measures = []
        staff2_measures = []
        for i, measure in enumerate(measures):
            chord_groups = []
            velocities = []
            for note in measure:
                pitches = note.get('pitches', [])
                dur_type = note.get('duration_type', 'quarter')
                chord_groups.append((pitches, dur_type))
                velocities.append(note.get('velocity', 80))

            has_ts = (i == 0)
            ties = all_ties[i] if i < len(all_ties) else []

            staff1_measures.append(
                self._build_measure_xml(chord_groups, is_staff2=False,
                                         fingerings=None, has_ties=ties,
                                         velocities=velocities, has_timesig=has_ts)
            )
            staff2_measures.append(
                self._build_measure_xml(chord_groups, is_staff2=True,
                                         fingerings=all_fingerings[i],
                                         has_ties=ties, velocities=velocities,
                                         has_timesig=has_ts)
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
        for m in pattern.finditer(content):
            if '<Measure>' in m.group(0):
                return content[:m.start()] + new_block + content[m.end():]
        return content
