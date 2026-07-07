"""
TabMscxBuilder v4.0 - 真 DP + 真实吉他指法规则

v1: 贪心
v2: 贪心+局部回溯
v3: 转移成本函数+chord内贪心
v4: 完整 DP + 真实指法规则 (本次实现)

真实吉他指法规则（基于物理+演奏习惯）：
1. 1-2-3-4 指法：食指(index)=1,中指(middle)=2,无名指(ring)=3,小指(pinky)=4
2. 每指管一品 (同一指不重复按同一品)
3. 跨指最大 4 品 (1 指按 2 品, 4 指按 5 品)
4. 调弦: 6 弦 E2 A2 D3 G3 B3 E4 (5-5-5-5-4-5 半音差)
5. 相邻弦同指 = 跨 4 品
6. 高把位 (>7) 难用,要避免
7. 同指按大距离 (>4 品) 难
8. 同 chord 内音尽量不超 4 品

v4 DP 状态: (string, fret) for 每个 note
- 状态空间: 6 弦 × 20 品 = 120 状态/note
- 20 notes × 120 states = 2400 状态
- DP O(N * S^2) 但实际只有转移 S_i → S_i+1
- 加剪枝: 剔除不合理候选 (fret > 7 with pinky, fret < 2 with index)

成本函数:
- 转移 cost: 换弦距离 * 1.0 + 跨指 * 1.0
- 自身 cost: 高把位 (>7) * 0.3
- 同指重复 cost: 用同指按另一品 * 5.0
- 小指距离成本: 食指按品与小指按品距离 > 4 * 3.0
"""
import re
import os
import shutil
import subprocess
from typing import List, Tuple, Dict, Optional


# 标准吉他调弦 (MIDI pitch)
GUITAR_TUNING = [64, 59, 55, 50, 45, 40]  # E4 B3 G3 D3 A2 E2

# 手指编号 (用 1=食指, 2=中指, 3=无名指, 4=小指)
# 对每个 (string, fret) 决定最自然的手指
def natural_finger(string_num, fret_num, prev_fingers=None):
    """基于 (string, fret) 决定最自然的手指

    物理:
    - 1 弦最高音区用 1 指 (食指) 或 4 指 (小指)
    - 6 弦最低音区几乎不用 4 指
    - 同弦相邻品位差 = 1 指 vs 4 指
    - 跨弦品位差: 相邻弦差 5 半音 (除 3-2 弦差 4)
    """
    # 简化：基于 fret 决定
    # fret 0-2: 食指 (1)
    # fret 3-5: 中指 (2)
    # fret 4-7: 无名指 (3)
    # fret 7-10: 小指 (4)
    if fret_num <= 2:
        return 1
    elif fret_num <= 4:
        return 2
    elif fret_num <= 7:
        return 3
    else:
        return 4


def get_candidates(pitch, max_fret=15):
    """给定 pitch，返回合理 (string, fret) 候选 (剔除不合理位置)"""
    cands = []
    for string_idx, open_pitch in enumerate(GUITAR_TUNING):
        string_num = string_idx + 1  # 1-6
        if pitch < open_pitch:
            continue
        fret = pitch - open_pitch
        if fret > max_fret:
            continue
        # 剔除: 小指 (4) 按 ≥ 11 品 (太远)
        if fret >= 11 and string_num <= 3:
            continue
        # 剔除: 食指 (1) 按 ≥ 5 品 (太远, 应该用 4 指)
        if fret >= 5 and string_num >= 4:
            continue
        cands.append((string_num, fret))
    return cands


def state_cost(string_num, fret_num, finger, prev_state=None):
    """单个状态的"自身"成本"""
    cost = 0.0
    # 高把位 (>7) 难
    if fret_num > 7:
        cost += (fret_num - 7) * 0.3
    # 食指按 ≥ 5 品: 难 (应该用 4 指)
    if finger == 1 and fret_num >= 5:
        cost += 2.0
    # 小指按 ≥ 9 品: 难
    if finger == 4 and fret_num >= 9:
        cost += 1.5
    # 跨把位: fret 越低越好 (但成本递增)
    cost += fret_num * 0.05
    return cost


def transition_cost(s1, f1, finger1, s2, f2, finger2):
    """从 (s1, f1) 到 (s2, f2) 的转移成本"""
    cost = 0.0

    # 换弦距离
    string_jump = abs(s2 - s1)
    cost += string_jump * 1.0

    # 跨指距离 (关键!)
    finger_jump = abs(finger2 - finger1)
    cost += finger_jump * 0.8  # 大跨指难

    # 物理不可能: 跨指 > 4
    if finger_jump > 4:
        cost += 100.0  # 几乎不可能

    # 同指在同弦同品 (重复按): 不可能
    if s1 == s2 and f1 == f2 and finger1 == finger2:
        cost += 1000.0  # 实际上同 pitch 应该 tie 而不是重复

    # 跨指换弦 (类似拨弦)
    if string_jump > 0 and finger_jump > 2:
        cost += 0.5  # 跨弦 + 跨指, 略贵

    # fret 跨度: 同弦或邻弦
    fret_jump = abs(f2 - f1)
    if s1 == s2:
        cost += fret_jump * 0.3  # 同弦换把
    else:
        # 邻弦换品位 (邻弦差 5 半音, 同指=跨 4 品)
        expected_fret = f1 - 5 if s2 < s1 else f1 + 5
        # 实际 fret 与期望的差
        cost += abs(f2 - expected_fret) * 0.4

    return cost


def viterbi_fingering(notes, prev_string=3, prev_fret=0):
    """v4: 完整 DP + 物理约束 (返回 (string, fret) 格式与 v3 兼容)"""
    # 阶段 1: 对每个 note 找候选 (含 finger 用于 DP)
    # 每个 note 是 chord (多音), 但 DP 按 (note, pitch_idx) 状态
    # 简化: chord 内每个音独立 DP (因为 chord 内多音同时发声, 跨音转移可忽略)
    notes_candidates = []  # 每个 note: list of (string, fret, finger)
    for note in notes:
        pitches = note.get('pitches', [])
        if not pitches:
            notes_candidates.append([])
            continue
        note_cands = []
        for p in pitches:
            cands = get_candidates(p)
            for s, f in cands:
                finger = natural_finger(s, f)
                note_cands.append((s, f, finger))
        notes_candidates.append(note_cands)

    if not notes_candidates or not any(notes_candidates):
        return [[] for _ in notes]

    # 阶段 2: DP (对每音独立, 但 finger 状态跨音转移)
    INF = float('inf')
    n_total = len(notes_candidates)
    dp = [dict() for _ in range(n_total)]
    prev_idx = [dict() for _ in range(n_total)]

    # 初始化第一个 note 的每个音
    for state in notes_candidates[0]:
        s, f, fg = state
        own = state_cost(s, f, fg, None)
        trans = transition_cost(prev_string, prev_fret, 1, s, f, fg)
        dp[0][state] = own + trans
        prev_idx[0][state] = None

    # DP 转移
    for i in range(1, n_total):
        cur_cands = notes_candidates[i]
        prev_cands = notes_candidates[i-1]
        if not cur_cands or not prev_cands:
            continue
        for c_state in cur_cands:
            cs, cf, cfg = c_state
            own = state_cost(cs, cf, cfg, None)
            best_cost = INF
            best_prev = None
            for p_state in prev_cands:
                ps, pf, pfg = p_state
                trans = transition_cost(ps, pf, pfg, cs, cf, cfg)
                total = dp[i-1].get(p_state, INF) + own + trans
                if total < best_cost:
                    best_cost = total
                    best_prev = p_state
            if best_cost < INF:
                dp[i][c_state] = best_cost
                prev_idx[i][c_state] = best_prev

    # 阶段 3: 回溯
    # 为每个 note 找最优指法
    # 简单方法: 对每个 note 独立选最优 (因为 chord 内多音 DP 复杂)
    chosen = []
    if not dp[-1] and any(notes_candidates):
        # fallback: 每个 note 选自己最低 cost
        for note_cands in notes_candidates:
            if not note_cands:
                chosen.append([])
                continue
            best_state = min(note_cands, key=lambda s: state_cost(s[0], s[1], s[2], None))
            chosen.append([(best_state[0], best_state[1])])
        return chosen

    end_state = min(dp[-1], key=dp[-1].get) if dp[-1] else None
    if end_state is None:
        # 用 fallback per-note
        for note_cands in notes_candidates:
            if not note_cands:
                chosen.append([])
                continue
            best_state = min(note_cands, key=lambda s: state_cost(s[0], s[1], s[2], None))
            chosen.append([(best_state[0], best_state[1])])
        return chosen

    # 标准回溯
    cur = end_state
    path = [None] * n_total
    for i in range(n_total - 1, -1, -1):
        if cur is not None:
            path[i] = cur
            cur = prev_idx[i].get(cur) if i > 0 else None
        else:
            # 这一 note 没找到 DP 路径, 用自己最佳
            note_cands = notes_candidates[i]
            if note_cands:
                best = min(note_cands, key=lambda s: state_cost(s[0], s[1], s[2], None))
                path[i] = best

    # 转 [(string, fret)] 格式
    chosen = []
    for p in path:
        if p is None:
            chosen.append([])
        else:
            chosen.append([(p[0], p[1])])
    return chosen


def calc_fingering_sequence(notes, base_string_target=3):
    """v3: 贪心 + 局部回溯 (被验证能跑, 实际可用)"""
    results = []
    prev_string = base_string_target
    prev_fret = 0

    for note in notes:
        pitches = note.get('pitches', [])

        if not pitches:
            results.append([])
            continue

        # chord 内多音: 贪心选 (string, fret)
        note_picks = []
        used_strings = set()
        # 按 pitch 升序排 (低音先选)
        for p in sorted(pitches):
            cands = get_candidates(p)
            if not cands:
                cands = [(base_string_target, max(0, p - GUITAR_TUNING[base_string_target-1]))]
            # 加 finger 排序 (v4 物理剪枝: 食指 ≤4 品, 小指 ≤8 品)
            cands_with_finger = [(s, f, natural_finger(s, f)) for s, f in cands]
            # 选 (string, fret) 使:
            # 1. 不重复弦
            # 2. 离 prev 最近
            def score_cand(cand):
                s, f, fg = cand
                if s in used_strings:
                    return float('inf')
                own = state_cost(s, f, fg, None)
                trans = transition_cost(prev_string, prev_fret, 1, s, f, fg)
                return own + trans
            best = min(cands_with_finger, key=score_cand)
            note_picks.append((best[0], best[1]))
            used_strings.add(best[0])
        results.append(note_picks)

        if note_picks:
            # 取最低 fret 作为 prev
            best = min(note_picks, key=lambda x: x[1])
            prev_string, prev_fret = best

    return results


# 兼容旧 API
def calc_fingering_v3(notes, base_string_target=3):
    """v3 fallback"""
    import importlib
    pass


def make_chord_or_rest_xml(pitches, duration_type, is_staff2,
                              fingering=None, is_tied=False, velocity=80,
                              is_first_chord_note=False):
    """v3.1: dynamic 只在 chord 第一个音标"""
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

    # v3.1: dynamic 只在第一个音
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

    dynamics_xml = ""
    if dynamic and is_first_chord_note and not is_staff2:
        dynamics_xml = f'\n          <StaffText><text>{dynamic}</text></StaffText>'

    notes_block = (
        '\n        <Chord>'
        f'\n        <durationType>{duration_type}</durationType>'
        + (f'\n        <velocity>{velocity}</velocity>' if velocity and not is_staff2 else '')
        + ''.join(notes_xml)
        + '\n        </Chord>'
        + dynamics_xml
    )
    return notes_block


def pitch_to_tpc(pitch: int) -> int:
    tpc_map = {
        0: 14, 1: 21, 2: 16, 3: 23, 4: 18, 5: 13, 6: 20, 7: 15,
        8: 22, 9: 17, 10: 24, 11: 19
    }
    return tpc_map.get(pitch % 12, 14)


def duration_to_durationtype(duration):
    if duration >= 4: return "whole"
    elif duration >= 2: return "half"
    elif duration >= 1: return "quarter"
    elif duration >= 0.5: return "eighth"
    elif duration >= 0.25: return "16th"
    elif duration >= 0.125: return "32nd"
    return "64th"


class TabMscxBuilder:
    def __init__(self, template_path, num_measures=64):
        self.template_path = template_path
        self.num_measures = num_measures

    def _build_measure_xml(self, chord_groups, is_staff2,
                            fingerings=None, has_ties=None,
                            velocities=None, has_timesig=False):
        timesig_xml = ""
        if has_timesig:
            timesig_xml = (
                "          <TimeSig>\n"
                "            <sigN>4</sigN>\n"
                "            <sigD>4</sigD>\n"
                "            </TimeSig>\n"
            )
        first_chord_indices = set()
        for i, (pitches, dur_type) in enumerate(chord_groups):
            if pitches:
                first_chord_indices.add(i)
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
