"""Tests for Leveler Type 4 status parsing (event 0x10).

Byte layout confirmed against real hardware — see
docs/TECH_SPEC.md § Leveler Status for the decompiled-source derivation
(LogicalDeviceLevelerStatusType4.cs) and the cross-validation against a
real console readout. The `10160b0000fffea7001107` vector below is taken
verbatim from a real capture: jacks confirmed deployed
(AreJacksFullyRetracted=False matches), coach confirmed near-level by feel,
and the console's own display (front/back 0.0, left/right +0.1) matches
the computed angle to the tenth of a degree.
"""

from custom_components.ha_onecontrol.const import EVENT_LEVELER
from custom_components.ha_onecontrol.protocol.events import parse_event, parse_leveler_status


class TestLevelerStatusRealCapture:
    def test_real_idle_capture(self):
        """Real capture: jacks deployed, coach near-level, console shows 0.0/+0.1."""
        results = parse_leveler_status(bytes.fromhex("10160b0000fffea7001107"))
        assert len(results) == 1
        lev = results[0]
        assert lev.table_id == 0x16
        assert lev.device_id == 0x0B
        assert lev.is_level is False
        assert lev.jacks_fully_retracted is False  # jacks were deployed, not stowed
        assert lev.jacks_grounded is False
        assert lev.jacks_moving is False
        assert lev.excess_angle is False
        assert lev.excess_twist is False
        assert lev.screen_selected == 0  # Home
        assert round(lev.x_angle, 4) == 0.0625  # rounds to console's displayed +0.1
        assert lev.y_angle == 0.0  # matches console's displayed 0.0

    def test_real_capture_y_sign_bit_flip_still_zero(self):
        """Same capture, last byte 0x03 instead of 0x07 — only the Y sign bit
        differs; magnitude is zero either way so the flip is moot."""
        results = parse_leveler_status(bytes.fromhex("10160b0000fffea7001103"))
        assert len(results) == 1
        assert results[0].y_angle == 0.0

    def test_dispatch_via_parse_event(self):
        """End-to-end through the event dispatcher, not just the direct parser."""
        event = parse_event(bytes.fromhex("10160b0000fffea7001107"))
        assert isinstance(event, list)
        assert len(event) == 1
        assert event[0].device_id == 0x0B


class TestLevelerStatusFlags:
    def _flags_only(self, flags: int):
        # [type][table][device][flags][screen=0][buttons x3][angle bytes x3=0]
        return parse_leveler_status(
            bytes([EVENT_LEVELER, 0x16, 0x0B, flags, 0, 0, 0, 0, 0, 0, 0])
        )[0]

    def test_is_level_bit(self):
        assert self._flags_only(0x01).is_level is True

    def test_jacks_fully_retracted_bit(self):
        assert self._flags_only(0x02).jacks_fully_retracted is True

    def test_jacks_grounded_bit(self):
        assert self._flags_only(0x04).jacks_grounded is True

    def test_jacks_moving_bit(self):
        assert self._flags_only(0x08).jacks_moving is True

    def test_excess_angle_bit(self):
        assert self._flags_only(0x10).excess_angle is True

    def test_excess_twist_bit(self):
        assert self._flags_only(0x20).excess_twist is True

    def test_all_flags_false_when_zero(self):
        lev = self._flags_only(0x00)
        assert not any([
            lev.is_level, lev.jacks_fully_retracted, lev.jacks_grounded,
            lev.jacks_moving, lev.excess_angle, lev.excess_twist,
        ])


class TestLevelerStatusFrameShape:
    def test_multi_device_frame(self):
        """Synthetic two-device frame — never observed on real hardware so far
        (every real capture carries exactly one block), but the parser must
        handle the vendor's documented multi-device batching correctly."""
        frame = bytes(
            [EVENT_LEVELER, 0x16]
            + [0x0B, 0x01, 0, 0, 0, 0, 0, 0, 0]  # device 0x0B, is_level=True
            + [0x0C, 0x08, 0, 0, 0, 0, 0, 0, 0]  # device 0x0C, jacks_moving=True
        )
        results = parse_leveler_status(frame)
        assert len(results) == 2
        assert results[0].device_id == 0x0B
        assert results[0].is_level is True
        assert results[1].device_id == 0x0C
        assert results[1].jacks_moving is True

    def test_short_frame_returns_empty_list(self):
        assert parse_leveler_status(bytes([EVENT_LEVELER, 0x16])) == []

    def test_partial_trailing_block_ignored(self):
        """A trailing partial block (fewer than 9 bytes) is dropped, not crashed on."""
        frame = bytes([EVENT_LEVELER, 0x16, 0x0B, 0, 0, 0, 0, 0, 0, 0, 0, 0x0C, 0x01])
        results = parse_leveler_status(frame)
        assert len(results) == 1
        assert results[0].device_id == 0x0B
