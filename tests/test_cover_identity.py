"""Tests for the cover identity guard (protocol/cover_identity.py).

Identities below are from the real gateway metadata: the awning is function
105, the four slides are function 96 with instances 1-4.
"""

from custom_components.ha_onecontrol.protocol.cover_identity import (
    CoverIdentity,
    IdentityCheck,
    check_cover_identity,
)

AWNING = CoverIdentity(105, 0)
SLIDE_2 = CoverIdentity(96, 2)
SLIDE_3 = CoverIdentity(96, 3)


class TestCheckCoverIdentity:
    def test_match_allows_motion(self):
        assert check_cover_identity(AWNING, AWNING) is IdentityCheck.OK

    def test_first_sighting_is_learned(self):
        assert check_cover_identity(None, AWNING) is IdentityCheck.LEARN

    def test_unknown_live_metadata_is_refused(self):
        assert check_cover_identity(AWNING, None) is IdentityCheck.UNVERIFIED

    def test_unknown_live_wins_over_unknown_remembered(self):
        # Nothing to compare and nothing to learn from: still refused.
        assert check_cover_identity(None, None) is IdentityCheck.UNVERIFIED

    def test_awning_row_taken_over_by_slide_is_refused(self):
        # The scenario this guard exists for: rows shift and the row the
        # awning entity points at now holds a slide.
        assert check_cover_identity(AWNING, SLIDE_2) is IdentityCheck.MISMATCH

    def test_same_function_different_instance_is_refused(self):
        # Slide 2 and Slide 3 are both function 96 — instance must matter.
        assert check_cover_identity(SLIDE_2, SLIDE_3) is IdentityCheck.MISMATCH


class TestPersistenceRoundTrip:
    def test_round_trip(self):
        assert CoverIdentity.from_list(AWNING.to_list()) == AWNING

    def test_from_list_accepts_tuple(self):
        assert CoverIdentity.from_list((96, 4)) == CoverIdentity(96, 4)

    def test_from_list_rejects_garbage(self):
        for bad in (None, [], [1], [1, 2, 3], ["a", 1], [1.5, 2], [True, 0], "ab", {}):
            assert CoverIdentity.from_list(bad) is None
