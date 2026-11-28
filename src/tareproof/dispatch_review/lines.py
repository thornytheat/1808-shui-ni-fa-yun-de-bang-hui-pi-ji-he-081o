from hashlib import sha256
from math import ceil
from pathlib import Path
from .contracts import tare_DispatchLine, tare_LinePolicy, tare_LineSample
from .rules import tare_demand_and_limits
from ..profile import tare_AREA_NAMES
from ..tare_features.derivations import tare_signal_row
from ..tare_features.service import tare_as_matrix

# 派单规则版本：定线规则或权重变化时上调，旧预览指纹随之失效。
tare_LINE_POLICY_VERSION = 'dispatch-lines-1'
tare_MISSED_COST = 3.
tare_STABILITY_MARGIN = .10
tare_LEVELS = tuple(round(step / 20, 2) for step in range(2, 19))


def tare_rule_signature():
    """现行派单规则的指纹：规则与定线源码、权重一变，旧预览即失效。"""
    tare_sources = b''.join(Path(__file__).with_name(name).read_bytes() for name in ('rules.py', 'lines.py'))
    tare_constants = f'{tare_LINE_POLICY_VERSION}|{tare_MISSED_COST}|{tare_STABILITY_MARGIN}|{tare_LEVELS}'.encode()
    return sha256(tare_sources + tare_constants).hexdigest()


def tare_line_pairs(model, records):
    """把回放记录与模型原始分一一配对；记录保留收件与成熟时点。"""
    tare_records = tuple(records)
    if not tare_records:
        return ()
    tare_signals = tuple(tare_signal_row(row) for row in tare_records)
    tare_forecasts = model.batch(tare_as_matrix(tare_signals))
    return tuple((float(raw), row) for raw, row in zip(tare_forecasts, tare_records, strict=True))


def tare_line_samples(pairs, mapping, closed_at):
    """只取关账时已入账、且结果已成熟的单据；迟到或未成熟记录不参与定线。"""
    tare_samples = []
    for tare_raw, row in pairs:
        if row.outcome is None or row.censored or row.outcome not in (0., 1.):
            continue
        if row.received > closed_at or row.resolved is None or row.resolved >= closed_at:
            continue
        tare_prediction = round(mapping.apply(tare_raw), 6)
        tare_request, _, tare_cutoff, _, _ = tare_demand_and_limits(row.readings, tare_prediction, mapping.band(tare_raw))
        tare_samples.append(tare_LineSample(row.reference, row.area, tare_prediction, int(row.outcome),
                                            max(1, ceil(tare_request)), round(tare_cutoff, 6)))
    return tuple(tare_samples)


def tare_line_loss(samples, threshold, missed_cost=tare_MISSED_COST):
    """排入车辆占用的完整复称分钟，加上漏派高风险车按权重计的复称分钟。"""
    tare_missed = sum(row.minutes for row in samples if row.label == 1 and row.prediction < threshold)
    tare_occupied = sum(row.minutes for row in samples if row.prediction >= threshold)
    return missed_cost * tare_missed + tare_occupied


def tare_choose_line(samples, missed_cost=tare_MISSED_COST, levels=tare_LEVELS):
    """在复称分钟代价最小的水平上定线；只有一个结果的分区不单定线。"""
    tare_rows = tuple(samples)
    if missed_cost <= 0:
        raise ValueError('漏派权重须为正')
    if len({row.label for row in tare_rows}) < 2:
        return None
    tare_options = []
    for tare_level in levels:
        tare_loss = tare_line_loss(tare_rows, tare_level, missed_cost)
        tare_missed = sum(row.label == 1 and row.prediction < tare_level for row in tare_rows)
        tare_options.append((tare_loss, tare_missed, tare_level))
    return min(tare_options)[2]

def tare_pick_line(samples, shared, missed_cost=tare_MISSED_COST, levels=tare_LEVELS):
    """权衡单定线与共用线：单定线须明显更省才采用，避免随少数单据波动。"""
    tare_rows = tuple(samples)
    tare_own = tare_choose_line(tare_rows, missed_cost, levels)
    if tare_own is None:
        return (None, 'CURRENT', None) if shared is None else (shared, 'SHARED', None)
    if shared is None:
        return tare_own, 'OWN', tare_own
    tare_own_loss = tare_line_loss(tare_rows, tare_own, missed_cost)
    tare_shared_loss = tare_line_loss(tare_rows, shared, missed_cost)
    # 单定线比共用线省出的分钟须超过一成，否则保留更稳的共用线。
    if tare_own_loss < (1 - tare_STABILITY_MARGIN) * tare_shared_loss:
        return tare_own, 'OWN', tare_own
    return shared, 'SHARED', tare_own


def tare_fit_lines(calibration_pairs, holdout_pairs, mapping, calibration_closed, holdout_closed,
                   missed_cost=tare_MISSED_COST, levels=tare_LEVELS):
    """校准单定分区线、留出单验线；关账后入账或未成熟的记录一概不参与。"""
    tare_calibration = tare_line_samples(calibration_pairs, mapping, calibration_closed)
    tare_holdout = tare_line_samples(holdout_pairs, mapping, holdout_closed)
    tare_shared = tare_choose_line(tare_calibration, missed_cost, levels)
    tare_lines = []
    for area in tare_AREA_NAMES:
        tare_rows = tuple(row for row in tare_calibration if row.area == area)
        tare_hold = tuple(row for row in tare_holdout if row.area == area)
        # 分区只有一种结果时不能单定，交给共用线；共用线也不成立则沿用原线。
        tare_candidate, tare_source, tare_own = tare_pick_line(tare_rows, tare_shared, missed_cost, levels)
        tare_current_missed = sum(row.label == 1 and row.prediction < row.cutoff for row in tare_hold)
        tare_policy_missed = None if tare_candidate is None else sum(
            row.label == 1 and row.prediction < tare_candidate for row in tare_hold)
        tare_positives = sum(row.label == 1 for row in tare_hold)
        # 留出单只验线：漏派率高过现行线，或留出窗没有高风险车，该分区沿用原线。
        tare_accepted = (tare_candidate is not None and tare_positives > 0
                         and tare_policy_missed <= tare_current_missed)
        tare_lines.append(tare_DispatchLine(
            area=area,
            threshold=tare_candidate if tare_accepted else None,
            source=tare_source if tare_accepted else 'CURRENT',
            own_threshold=tare_own,
            calibration=len(tare_rows), positives=sum(row.label == 1 for row in tare_rows),
            holdout=len(tare_hold), holdout_positives=tare_positives,
            holdout_missed=tare_policy_missed if tare_accepted else None,
            current_holdout_missed=tare_current_missed))
    return tare_LinePolicy(tuple(tare_lines), tare_shared, missed_cost, tuple(levels))


def tare_line_for(item, policy):
    """单据适用的派单线；沿用原线的分区回落到逐单处置阈值。"""
    if policy is None:
        return item.cutoff
    tare_line = policy.thresholds().get(item.area)
    return item.cutoff if tare_line is None else tare_line
