from dataclasses import dataclass, replace

@dataclass(frozen=True, slots=True)
class tare_LineSample:
    """一条已成熟单据在定线时的可用证据：校准后的概率、结果与复称分钟。"""
    reference: str
    area: str
    prediction: float
    label: int
    minutes: int
    cutoff: float

@dataclass(frozen=True, slots=True)
class tare_DispatchLine:
    area: str
    threshold: float | None
    source: str
    own_threshold: float | None
    calibration: int
    positives: int
    holdout: int
    holdout_positives: int
    holdout_missed: int | None
    current_holdout_missed: int

    def public(self):
        return {'area': self.area, 'line': self.threshold, 'source': self.source,
                'own_line': self.own_threshold, 'calibration': self.calibration, 'positives': self.positives,
                'holdout': self.holdout, 'holdout_positives': self.holdout_positives,
                'holdout_missed': self.holdout_missed, 'current_holdout_missed': self.current_holdout_missed}

@dataclass(frozen=True, slots=True)
class tare_LinePolicy:
    areas: tuple[tare_DispatchLine, ...]
    shared: float | None
    missed_cost: float
    levels: tuple[float, ...]

    def thresholds(self):
        return {item.area: item.threshold for item in self.areas}

    def public(self):
        return {'shared': self.shared, 'missed_cost': self.missed_cost, 'levels': list(self.levels),
                'areas': [item.public() for item in self.areas]}

@dataclass(frozen=True, slots=True)
class tare_Candidate:
    reference: str
    area: str
    prediction: float
    band: tuple[float,float]
    request: int
    priority: float
    reasons: tuple[str,...]
    cutoff: float
    signals: tuple[dict,...]
    deadline: int
    source_revision: int

    def public(self):
        return {'reference': self.reference, 'area': self.area, 'prediction': self.prediction,
                'band': self.band, 'request': self.request, 'priority': self.priority, 'reasons': self.reasons,
                'cutoff': self.cutoff, 'signals': self.signals, 'deadline': self.deadline,
                'source_revision': self.source_revision}

@dataclass(frozen=True, slots=True)
class tare_Placement:
    candidate: tare_Candidate
    state: str
    units: int
    position: int | None
    resolution: tuple[str,...]
    line: float

    def public(self):
        return {**self.candidate.public(), 'state': self.state, 'units': self.units,
                'position': self.position, 'resolution': self.resolution, 'line': self.line}

@dataclass(frozen=True, slots=True)
class tare_Plan:
    budget: int
    remaining: int
    queue: tuple[tare_Placement,...]
    area_usage: tuple[tuple[str,int],...]

    def summary(self):
        tare_totals = {}
        for item in self.queue:
            tare_totals[item.state] = tare_totals.get(item.state, 0) + 1
        return {'capacity': self.budget, 'used': self.budget-self.remaining, 'remaining': self.remaining,
                'states': tare_totals, 'by_area': dict(self.area_usage), 'total': len(self.queue)}
