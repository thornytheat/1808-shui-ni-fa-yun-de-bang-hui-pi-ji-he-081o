from dataclasses import replace
import pytest
from tareproof.dispatch_review.service import tare_build_plan,tare_affected,tare_demand_and_limits
from tareproof.profile import tare_BASE_CAPACITY,tare_AREA_NAMES


def test_default_reservation_reconciles(session):
    # TRAP-24
    plan=tare_build_plan(session.candidates,tare_BASE_CAPACITY)
    tare_used=sum(tare_entry.units for tare_entry in plan.queue)
    assert tare_used>0
    assert tare_used+plan.remaining==tare_BASE_CAPACITY
    assert tare_used==sum(value for _,value in plan.area_usage)
    assert all(tare_entry.units in (0,tare_entry.candidate.request) for tare_entry in plan.queue)


def test_zero_capacity_has_no_phantom_reservations(session):
    tare_result=tare_build_plan(session.candidates,0)
    assert tare_result.remaining==0 and tare_result.summary()['used']==0
    assert 'scheduled' not in tare_result.summary()['states']
    assert tare_result.summary()['total']==len(session.candidates)


def test_rule_order_is_explicit_when_failures_overlap(session):
    # TRAP-19
    tare_force=replace(session.candidates[0],reasons=('HARD_REVIEW','SECOND_REASON'),prediction=0.)
    item=tare_build_plan([tare_force],0,[tare_force.area]).queue[0]
    assert item.state=='manual'
    assert item.resolution==('HARD_REVIEW','SECOND_REASON')


def test_scope_changes_preserve_other_singletons(session):
    area=tare_AREA_NAMES[0]
    tare_narrow=tare_build_plan(session.candidates,tare_BASE_CAPACITY,[area])
    assert 'held' in tare_narrow.summary()['states']
    assert all(tare_entry.candidate.area!=area for tare_entry in tare_narrow.queue if tare_entry.state=='scheduled')


def test_reordering_does_not_reassign_capacity(session):
    tare_standard=tare_build_plan(session.candidates,tare_BASE_CAPACITY)
    tare_reversed_result=tare_build_plan(reversed(session.candidates),tare_BASE_CAPACITY)
    assert tare_standard==tare_reversed_result
    assert tare_affected(tare_standard,tare_reversed_result)==[]


def test_invalid_capacity_or_zone_fails_closed(session):
    for tare_bad in (-1,True,5001,3.5):
        with pytest.raises(ValueError,match='容量'):
            tare_build_plan(session.candidates,tare_bad)
    with pytest.raises(ValueError,match='分区'):
        tare_build_plan(session.candidates,0,['不存在'])


def test_domain_fixture_crosses_hold_rule(session):
    tare_checked=[tare_demand_and_limits(item.readings,10.,(3.,18.)) for item in session.replay.live]
    assert all(request>0 and tare_deadline>0 for request,tare_deadline,_,_,_ in tare_checked)
    assert any(tare_reasons for _,_,_,_,tare_reasons in tare_checked)


def test_capacity_sensitivity_matches_exact_counterfactual(session):
    from tareproof.dispatch_review.service import tare_reserve_sensitivity
    tare_checkpoints=tare_reserve_sensitivity(session.candidates,tare_BASE_CAPACITY,())
    assert tare_checkpoints[0]['capacity']==0 and tare_checkpoints[0]['routed']==[]
    for before,after in zip(tare_checkpoints,tare_checkpoints[1:]):
        assert before['capacity']<after['capacity']
        assert after['used']+after['remaining']==after['capacity']
        assert len(set(after['routed']))==len(after['routed'])
        assert set(after['gained'])==set(after['routed'])-set(before['routed'])
        assert set(after['lost'])==set(before['routed'])-set(after['routed'])


def test_area_impact_accounts_for_reallocation(session):
    from tareproof.dispatch_review.service import tare_availability_impact
    tare_default=tare_build_plan(session.candidates,tare_BASE_CAPACITY)
    for tare_result in tare_availability_impact(session.candidates,tare_BASE_CAPACITY):
        assert tare_result['released_from_area']==dict(tare_default.area_usage)[tare_result['area']]
        after=tare_build_plan(session.candidates,tare_BASE_CAPACITY,[tare_result['area']])
        assert tare_result['released']==tare_default.remaining-after.remaining
        assert tare_result['affected']==len(tare_affected(tare_default,after))


def test_plan_uses_calibrated_area_lines(session):
    # 派单线来自校准单：每条线都应在校准水平网格上，且与逐单处置阈值分开登记。
    tare_policy=session.lines
    tare_thresholds=tare_policy.thresholds()
    assert tare_policy.shared in tare_policy.levels
    for tare_area,tare_line in tare_thresholds.items():
        entry=next(item for item in tare_policy.areas if item.area==tare_area)
        if tare_line is not None:
            assert tare_line in tare_policy.levels
            assert entry.source in {'OWN','SHARED'}
        else:
            assert entry.source=='CURRENT'
    plan=tare_build_plan(session.candidates,tare_BASE_CAPACITY,(),tare_policy)
    tare_expected={item.candidate.reference:item.candidate.cutoff if tare_thresholds.get(item.candidate.area) is None
                   else tare_thresholds[item.candidate.area] for item in plan.queue}
    assert all(item.line==tare_expected[item.candidate.reference] for item in plan.queue)


def test_line_only_schedules_above_threshold(session):
    plan=tare_build_plan(session.candidates,tare_BASE_CAPACITY,(),session.lines)
    assert all(item.candidate.prediction>=item.line for item in plan.queue
               if item.state=='scheduled' and not item.candidate.reasons)


def test_single_class_area_is_not_given_own_line_only():
    from tareproof.dispatch_review.lines import tare_LineSample,tare_choose_line,tare_pick_line
    tare_rows=[tare_LineSample(f'R-{i}','地磅北门',.1+i*.02,0,10,.4) for i in range(12)]
    assert tare_choose_line(tare_rows) is None
    tare_candidate,tare_source,tare_own=tare_pick_line(tare_rows,.45)
    assert tare_candidate==.45 and tare_source=='SHARED' and tare_own is None


def test_line_ignores_late_receipts_before_close(session):
    # 迟到记录在关账时还没入账，就不参与定线。
    from datetime import timedelta
    from dataclasses import replace
    from tareproof.dispatch_review.lines import tare_line_samples
    tare_record=session.replay.calibration.booked[0]
    tare_late=replace(tare_record,received=session.clock.calibration_end+timedelta(days=2))
    assert tare_line_samples([(.9,tare_late)],session.calibration,session.clock.calibration_end)==()
    assert len(tare_line_samples([(.9,tare_record)],session.calibration,session.clock.calibration_end))==1


def test_holdout_only_verifies_and_keeps_current_when_miss_rate_rises(session):
    # 留出单只验线：漏派率高过现行线时沿用原线。
    for item in session.lines.areas:
        if item.source=='CURRENT':
            assert item.threshold is None
        else:
            assert item.threshold in session.lines.levels
            assert item.holdout_missed/item.holdout_positives<=item.current_holdout_missed/item.holdout_positives


def test_rule_update_invalidates_old_preview(session,monkeypatch):
    # 派单规则更新后旧预览指纹失效，必须重算才能签发。
    from tareproof.dispatch_review import lines
    from tareproof.workflow import Session
    tare_before=session.preview()[0]
    monkeypatch.setattr(lines,'tare_rule_signature',lambda:'0'*64)
    tare_reloaded=Session()
    assert tare_reloaded.preview()[0]!=tare_before
