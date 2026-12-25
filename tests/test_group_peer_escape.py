"""Peer approach geometry and the lifetime of local search reservations."""
from types import SimpleNamespace

import klayout.db as db
import pytest

from clay.layout.route.engine_gridless import GridlessEngine
from clay.layout.route.gridless_types import _Book, _ViaSite
from clay.layout.route.planar_precheck import _unique_straight_stem


def test_stem_needs_one_complete_grid_track_to_an_interior_via():
    rect = (440, 100, 670, 1100)
    centers = db.Region(db.Box(500, 1600, 700, 1720))
    low = db.Region(db.Box(100, 0, 900, 1250))
    high = db.Region(db.Box(100, 1360, 900, 2000))
    def channel(left, right):
        return low | high | db.Region(db.Box(left, 1250, right, 1360))
    def stem(free, targets=centers):
        return _unique_straight_stem(rect, free, targets, 70, 320, 5)

    free = channel(630, 631)
    assert stem(free) == (560, 960, 700, 1670)
    assert stem(low | high) is None
    assert stem(channel(631, 635)) is None
    assert stem(channel(630, 636)) is None
    assert stem(free, db.Region()) is None
    assert stem(free, centers | db.Region(db.Box(600, 900, 610, 910))) is None
    swap = db.Trans(db.Trans.M45)
    assert _unique_straight_stem(
        (100, 440, 1100, 670), free.transformed(swap),
        centers.transformed(swap), 70, 320, 5
    ) == (960, 560, 1670, 700)


def test_peer_guide_restores_the_real_book_on_failure(monkeypatch):
    engine = GridlessEngine(via_redundancy=2)
    engine._via_pad_half = {0: (320, 320)}
    engine._space = [140, 140]
    engine._net_half_w = {}
    live = engine._book = _Book(2)
    live.set_persistent("peer", {0: [(50, 60, 190, 200)]}, [], {})
    restored = []
    monkeypatch.setattr(engine, "_rebuild_metal_index", lambda: restored.append(engine._book))
    port = SimpleNamespace(net="first", accesses=[SimpleNamespace(xy_nm=(300, 1000))])
    guide = (("peer", (560, 960, 700, 1670)),)
    with pytest.raises(RuntimeError, match="cancel"):
        with engine._peer_stem_search(port, guide) as active:
            assert active and engine._book is not live
            assert engine._book.metal[0][0] == live.metal[0][0]
            assert engine._book.metal[0][-1][1] == guide[0][1]
            raise RuntimeError("cancel")
    assert engine._book is live and restored[-1] is live
    assert live.metal[0] == [("peer", (50, 60, 190, 200))]
    assert set(live.persistent) == {"peer"} and not live.cuts
    with engine._peer_stem_search(port, (("other", (8000, 960, 8140, 1670)),)) as active:
        assert not active and engine._book is live


def test_short_exit_preserves_source_face_and_layer():
    engine = GridlessEngine(via_redundancy=2)
    engine._via_pad_half = {0: (320, 320)}
    engine._space = [140, 140]
    port = SimpleNamespace(envelope_nm=(0, 0, 8000, 8000))
    def row(x, y, px, py, pin=(360, 5400, 0), gi=1):
        return (1, 0, abs(px-x) + abs(py-y), x, None, None, pin, (x, y, 1),
                _ViaSite(x, y, 0), "emitted_via", (px, py, gi))
    original = row(400, 5400, 0, 1800)
    direct = row(250, 5400, 0, 5400)
    other = [row(100, 5400, 0, 5400, pin=(160, 5400, 0)),
             row(100, 5400, 0, 5400, gi=2), row(7900, 5400, 8000, 5400)]
    guide = (("peer", (1120, 2650, 1260, 3440)),)
    assert engine._short_group_exit(port, other, original, guide) == original
    assert engine._short_group_exit(port, [direct], original, ()) == original
    assert engine._short_group_exit(port, [direct, *other], original, guide) == direct
