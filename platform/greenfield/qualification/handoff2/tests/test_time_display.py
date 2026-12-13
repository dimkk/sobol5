"""The unknown native time must remain visibly distinct from recordedAt."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "independent"))
from installed_office_time import verify_event


class HistoryTime(unittest.TestCase):
    def test_recorded_time_and_native_identity(self):
        stamp = "2026-03-01T10:01:02.543Z"
        event = dict(commitSeq=7, type="coverage.changed", subjectId=None, sourceOccurredAt=None, recordedAt=stamp)
        label = f"7 Обновлены сведения о полноте данных · Зафиксировано {stamp} · Время источника неизвестно"
        raw = label + "Реквизиты событияcoverage.changed"
        row = dict(events=[raw], identity=event["type"], visible=label + " Реквизиты события")
        verify_event(event, row)
        for override in (dict(events=[]), dict(events=[raw, raw]), dict(events=[raw + stamp]),
                         dict(visible=row["visible"].replace("неизвестно", stamp)), dict(visible=""),
                         dict(identity="order.changed"), dict(identity="")):
            with self.subTest(override=override), self.assertRaises(ValueError):
                verify_event(event, {**row, **override})
        for change in (dict(commitSeq=6), dict(type="other"), dict(subjectId="other"),
                       dict(sourceOccurredAt=stamp), dict(recordedAt="2026-03-01T10:01:02.542Z")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                verify_event({**event, **change}, row)
