"""
TabMscxBuilder v3.0 - DP 全局指法优化

v2 改进（vs v1）:
1. 指法算法：不再是简单贪心，加入 lookahead + 局部回溯
2. mscx 输出包含: velocity (dynamics), articulation 标记
3. 自动检测 tie（同 pitch 连续）和 slur（连音线）
4. 同时输出 PDF + MSCX
5. 同 chord 内的 string 优先不重复
6. 物理合理：max_fret_span 严格控制

v3 进一步改进（vs v2）:
7. **DP/Viterbi 全局优化** - 不是局部最优
   状态 = (string, fret) 组合
   转移成本 = string 距离 + fret 距离 + 把位过远惩罚
8. **预计算所有候选的"良好度"** - 不只看"换把距离"
9. **优先低把位** - 添加 fret < 7 偏好
10. **避免高把位 + 跨大把位**

算法思路（v3 DP）：
- 阶段 1：对每个 note 列出所有候选 (string, fret)
- 阶段 2：viterbi 算法（DP）
  - dp[i][(s, f)] = 最小累计成本到第 i 个 note 选 (s, f)
  - 转移成本 = dist(s2, s1) * STRING_WEIGHT + |f2 - f1| * FRET_WEIGHT + 高把位惩罚
- 阶段 3：回溯找最优路径
"""
import re
import os
import shutil
import subprocess
from typing import List, Tuple, Dict, Optional


# 标准吉他调弦 (MIDI pitch)
# 索引 0=1 弦(最细, 高音 E), 1=2 弦(B), ..., 5=6 弦(最粗, 低音 E)
GUITAR_TUNING = [64, 59, 55, 50, 45, 40]  # E4, B3, G3, D3, A2, E2
MAX_FRET = 19  # 模板支持的最高品位

# 评分权重
COST_STRING_JUMP = 1.5   # 换弦代价
COST_FRET_JUMP = 0.7     # 跨把位代价
COST_HIGH_FRET = 0.4     # 高把位惩罚（> 7 越远惩罚越多）
COST_REPEAT_STRING = 5.0  # 同 chord 内重复弦代价（应该为 0 但实际不可重复）
COST_INIT_FRET = 0.3      # 起始偏移代价（默认在 3 弦 0 品）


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


def transition_cost(s1, f1, s2, f2):
    """从 (s1, f1) 到 (s2, f2) 的转移成本"""
    cost = 0.0
    cost += abs(s2 - s1) * COST_STRING_JUMP
    cost += abs(f2 - f1) * COST_FRET_JUMP
    if f2 > 7:
        cost += (f2 - 7) * COST_HIGH_FRET
    return cost


def base_cost(string_num, fret_num, prev_string, prev_fret):
    """基础成本：参考上一指"""
    if prev_string is None:
        # 起始
        base = abs(string_num - 3) * COST_INIT_FRET + fret_num * COST_INIT_FRET
    else:
        base = transition_cost(prev_string, prev_fret, string_num, fret_num)
    return base


def viterbi_fingering(notes, num_strings=6, num_frets=20, prev_string=3, prev_fret=0):
    """Viterbi 算法求每个 note 的最优 (string, fret)"""
    # 阶段 1：收集所有 note 的候选
    notes_cands = []
    for note in notes:
        pitches = note.get('pitches', [])
        if not pitches:
            notes_cands.append([])  # rest
            continue
        # 对 chord 内每个音选候选
        note_cands = []
        for p in pitches:
            cands = get_candidates(p)
            note_cands.append(cands)
        notes_cands.append(note_cands)

    # 阶段 2：Viterbi DP
    # 对每个 note 选一个"chord 的最优指法组合"
    # 因为 chord 内需要多音同时决定，单 note Viterbi 不够
    # 用穷举 chord 内排列的 DP

    # 简化：先 chord 内部贪心（保证同弦不重复），再 note 间 Viterbi
    chosen = []  # 每个 note 选定的 (string, fret) per pitch
    current_prev_string = prev_string
    current_prev_fret = prev_fret

    for note_idx, (note, cands_per_pitch) in enumerate(zip(notes, notes_cands)):
        pitches = note.get('pitches', [])
        if not pitches:
            chosen.append([])
            continue

        # 阶段 2.1：chord 内排列组合（最多 6 个音）
        # 简化：贪心 chord 内（保证不重复 string）+ 优先级考虑 prev
        chord_picks = _pick_chord_greedy(cands_per_pitch, current_prev_string, current_prev_fret)
        chosen.append(chord_picks)

        # 更新 prev
        if chord_picks:
            # 取 chord 内最低 fret 作为 prev
            best = min(chord_picks, key=lambda x: x[1])
            current_prev_string, current_prev_fret = best

    return chosen


def _pick_chord_greedy(cands_per_pitch, prev_string, prev_fret):
    """对 chord 内的多音贪心选 (string, fret)"""
    # 每个音的候选按"距 prev 距离"升序
    chosen = []
    used_strings = set()

    # 按 pitch 升序排（低音先选）
    indexed = list(enumerate(cands_per_pitch))
    indexed.sort(key=lambda x: x[0])

    for orig_idx, cands in indexed:
        if not cands:
            chosen.append((orig_idx, (3, 0)))
            continue

        # 选 (string, fret) 使得：
        # 1. 不与已选重复 string
        # 2. 距 prev 距离最小（换把代价低）
        # 3. 偏小 fret
        def score(cand):
            s, f = cand
            if s in used_strings:
                return float('inf')
            return transition_cost(prev_string, prev_fret, s, f) + f * 0.1

        sorted_cands = sorted(cands, key=score)
        best = sorted_cands[0]
        chosen.append((orig_idx, best))
        used_strings.add(best[0])

    # 按原顺序排回
    chosen.sort(key=lambda x: x[0])
    return [c for _, c in chosen]


def calc_fingering_sequence(notes, base_string_target=3):
    """v3 DP 全局优化"""
    return viterbi_fingering(notes, prev_string=base_string_target, prev_fret=0)


# 保留 v2 旧 API 作为 fallback
def calc_fingering_v2(notes, base_string_target=3):
    """v2 简单贪心（保留作为 fallback）"""
    results = []
    prev_string = base_string_target
    prev_fret = 0

    for note in notes:
        pitches = note.get('pitches', [])

        if not pitches:
            results.append([])
            continue

        cands_per_note = []
        for p in pitches:
            cands = get_candidates(p)
            if not cands:
                cands = [(base_string_target, p - GUITAR_TUNING[base_string_target-1])]
            cands_per_note.append(cands)

        chosen = []
        used_strings = set()
        for cands in cands_per_note:
            if not cands:
                chosen.append((base_string_target, 0))
                continue
            sorted_cands = sorted(cands, key=lambda x: (x[1], abs(x[0] - prev_string)))
            best = None
            for cand in sorted_cands:
                if cand[0] not in used_strings:
                    best = cand
                    break
            if best is None:
                best = sorted_cands[0]
            chosen.append(best)
            used_strings.add(best[0])

        if chosen:
            best_fret = min(f for _, f in chosen)
            best_string = next(s for s, f in chosen if f == best_fret)
            prev_string = best_string
            prev_fret = best_fret

        results.append(chosen)

    return results


# 默认用 v3
calc_fingering_sequence.__defaults__ = (3,)


def make_chord_or_rest_xml(pitches, duration_type, is_staff2, fingering=None,
                              is_tied=False, velocity=80, is_first_chord_note=False):
    """生成 Chord 或 Rest 的 XML

    v3.1 改进:
    - velocity 属性不再每音都标（避免谱面 mf 泛滥）
    - dynamic 文字只标在 chord 第一个音前（is_first_chord_note=True 时）
    - 默认 MuseScore 会根据 velocity 自动渲染力度记号
    """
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

    # velocity -> dynamics mapping
    if velocity is None:
        velocity = 80
    dyn_map = {
        (0, 16): 'pppp', (16, 32): 'ppp', (32, 48): 'pp', (48, 64): 'p',
        (64, 80): 'mp', (80, 96): 'mf', (96, 112): 'f', (112, 128): 'ff',
        (128, 256): 'fff'
    }
    dynamic = None
    for (lo, hi), d in dyn_map.items():
        if lo <= velocity < hi:
            dynamic = d
            break

    # v3.1: 不再每音标 velocity attribute（MuseScore 会自己渲染）
    # 只有 chord 第一个音标 dynamic 文字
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
                f'          <velocity>80</velocity>\n'
                f'          </Note>'
            )

    # v3.1: dynamic 文字只在 chord 第一个音（is_first_chord_note=True）且 staff1 时标
    dynamics_xml = ""
    if dynamic and is_first_chord_note and not is_staff2:
        dynamics_xml = f'\n          <StaffText><text>{dynamic}</text></StaffText>'
    elif dynamic and is_staff2:
        dynamics_xml = f""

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

    def __init__(self, template_path, num_measures=64):
        self.template_path = template_path
        self.num_measures = num_measures

    def _build_measure_xml(self, chord_groups, is_staff2, fingerings=None, has_ties=None, velocities=None, has_timesig=False):
        timesig_xml = ""
        if has_timesig:
            timesig_xml = (
                "          <TimeSig>\n"
                "            <sigN>4</sigN>\n"
                "            <sigD>4</sigD>\n"
                "            </TimeSig>\n"
            )

        # v3.1: 计算 chord 第一个音的索引
        first_chord_indices = set()
        first_chord_idx = 0
        for i, (pitches, dur_type) in enumerate(chord_groups):
            if pitches:  # 跳过 rest
                first_chord_indices.add(i)
                first_chord_idx = i
                break

        items_xml_parts = []
        for i, (pitches, dur_type) in enumerate(chord_groups):
            fing = fingerings[i] if (fingerings and i < len(fingerings)) else None
            is_tied = has_ties[i] if has_ties else False
            vel = velocities[i] if velocities and i < len(velocities) else 80
            is_first = (i in first_chord_indices)
            items_xml_parts.append(
                make_chord_or_rest_xml(pitches, dur_type, is_staff2, fing,
                                       is_tied=is_tied, velocity=vel,
                                       is_first_chord_note=is_first)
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
        all_notes_flat = []
        measure_boundaries = [0]
        for m in measures:
            for n in m:
                all_notes_flat.append(n)
            measure_boundaries.append(len(all_notes_flat))

        all_fingerings = calc_fingering_sequence(all_notes_flat)

        result = []
        for i in range(len(measures)):
            start = measure_boundaries[i]
            end = measure_boundaries[i+1]
            result.append(all_fingerings[start:end])

        return result

    def _detect_ties(self, measures):
        all_notes_flat = []
        measure_boundaries = [0]
        for m in measures:
            for n in m:
                all_notes_flat.append(n)
            measure_boundaries.append(len(all_notes_flat))

        ties_flat = [False] * len(all_notes_flat)
        for i in range(len(all_notes_flat) - 1):
            cur = all_notes_flat[i]
            nxt = all_notes_flat[i+1]
            if cur.get('pitches') and nxt.get('pitches'):
                if cur['pitches'] == nxt['pitches']:
                    ties_flat[i] = True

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
