"""Landmark roofs: part extrusions with gabled, hipped, pyramidal, dome, onion and skillion tops."""

from __future__ import annotations

import numpy as np
import pytest
from shapely.geometry import box

from petit_paris.bake import roofs
from petit_paris.bake.roofs import RoofSpec, make_roof, part_mesh, roof_family


def _mesh(poly, shape, total, rise=None, z0=0.0, **kw):
    spec, eave = make_roof(poly, shape, rise, z0, total)
    w, bottom, r = part_mesh(poly, z0, eave, spec, **kw)
    return spec, eave, w, bottom, r


def _normals(tris):
    n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    return n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)


def test_shape_families():
    assert roof_family("pyramidal") == roof_family("cone") == "pyramidal"
    assert roof_family("gambrel") == "gabled" and roof_family("half-hipped") == "hipped"
    assert roof_family(None) == roof_family(float("nan")) == roof_family("weird") == "flat"


def test_flat_part_is_a_prism():
    spec, eave, w, bottom, r = _mesh(box(0, 0, 10, 8), None, 20.0)
    assert spec.shape == "flat" and eave == 20.0
    assert np.isclose(w[:, :, 2].max(), 20.0) and np.isclose(r[:, :, 2], 20.0).all()
    assert (_normals(r)[:, 2] > 0.99).all() and bottom.any()


def test_pyramidal_tower_top():
    # OSM tower top: height 73, roof:height 4, stacked on a 69 m tower.
    spec, eave, w, _, r = _mesh(box(0, 0, 10, 10), "pyramidal", 73.0, 4.0, z0=69.0)
    assert spec.shape == "pyramidal" and np.isclose(eave, 69.0)
    assert len(w) == 0  # no wall: the roof sits on the tower below
    assert np.isclose(r[:, :, 2].max(), 73.0) and len(r) == 4
    apex = r[np.isclose(r[:, :, 2], 73.0)]
    assert np.allclose(apex[:, :2].mean(axis=0), [5, 5])
    assert (_normals(r)[:, 2] > 0).all()


def test_gabled_ridge_and_gable_ends():
    # 20 × 10 nave, 30 m to the ridge, 6 m roof: ridge along the long axis.
    _, eave, w, _, r = _mesh(box(0, 0, 20, 10), "gabled", 30.0, 6.0)
    assert np.isclose(eave, 24.0)
    assert np.isclose(r[:, :, 2].max(), 30.0)
    ridge = r[np.isclose(r[:, :, 2], 30.0)]
    assert np.allclose(ridge[:, 1], 5.0)  # on the axis
    assert (_normals(r)[:, 2] > 0).all()
    # Gable end walls reach the ridge, long walls stop at the eave.
    ends = w[(np.isclose(w[:, :, 0], 0) | np.isclose(w[:, :, 0], 20)).all(axis=1)]
    assert np.isclose(ends[:, :, 2].max(), 30.0)
    sides = w[(np.isclose(w[:, :, 1], 0) | np.isclose(w[:, :, 1], 10)).all(axis=1)]
    assert np.isclose(sides[:, :, 2].max(), 24.0)
    # Walls face outward.
    centre = w.mean(axis=1)[:, :2] - [10, 5]
    assert (np.einsum("ij,ij->i", _normals(w)[:, :2], centre) > -1e-9).all()


def test_hipped_has_a_short_ridge():
    _, eave, _, _, r = _mesh(box(0, 0, 20, 10), "hipped", 20.0, 4.0)
    assert np.isclose(eave, 16.0) and np.isclose(r[:, :, 2].max(), 20.0)
    top = r[np.isclose(r[:, :, 2], 20.0)]
    assert top[:, 0].max() - top[:, 0].min() > 5  # a ridge, not an apex
    assert (_normals(r)[:, 2] > 0).all()


@pytest.mark.parametrize("shape", ["dome", "onion"])
def test_round_roofs_reach_the_apex_over_the_centre(shape):
    _, eave, _, _, r = _mesh(box(0, 0, 12, 12), shape, 30.0, 10.0)
    assert np.isclose(eave, 20.0) and np.isclose(r[:, :, 2].max(), 30.0)
    apex = r[np.isclose(r[:, :, 2], 30.0)]
    assert np.allclose(apex[:, :2].mean(axis=0), [6, 6])
    if shape == "dome":
        assert (_normals(r)[:, 2] >= -1e-9).all()  # never faces down


def test_onion_bulges_beyond_the_eave():
    _, _, _, _, r = _mesh(box(0, 0, 12, 12), "onion", 30.0, 10.0)
    assert r[:, :, 0].max() > 12.5 and r[:, :, 0].min() < -0.5


def test_skillion_rises_toward_the_focus():
    poly = box(0, 0, 20, 6)
    _, eave, _, _, r = _mesh(poly, "skillion", 15.0, 5.0, focus=(10.0, 30.0))
    assert np.isclose(eave, 10.0) and np.isclose(r[:, :, 2].max(), 15.0)
    high = r[np.isclose(r[:, :, 2], 15.0)]
    assert (high[:, 1] > 5.9).all()  # the north edge, toward the focus
    _, _, _, _, r2 = _mesh(poly, "skillion", 15.0, 5.0, focus=(10.0, -30.0))
    assert (r2[np.isclose(r2[:, :, 2], 15.0)][:, 1] < 0.1).all()


def test_default_rise_and_clamps():
    p = box(0, 0, 20, 10)
    spec, eave = make_roof(p, "gabled", None, 0.0, 30.0)
    assert 0 < spec.rise <= 0.7 * 30 and np.isclose(eave, 30 - spec.rise)
    # A rise taller than the part is clamped to the part; a tiny one degrades to flat.
    assert make_roof(p, "gabled", 50.0, 0.0, 12.0)[0].rise == 12.0
    assert make_roof(p, "gabled", 0.1, 0.0, 12.0)[0] == RoofSpec("flat", 0.0)


def test_party_wall_base_hides_walls():
    spec, eave = make_roof(box(0, 0, 10, 10), None, None, 0.0, 20.0)
    w_full, _, _ = part_mesh(box(0, 0, 10, 10), 0.0, eave, spec)
    w_hid, _, _ = part_mesh(box(0, 0, 10, 10), 0.0, eave, spec, wall_base=20.0)
    assert len(w_full) == 8 and len(w_hid) == 0
    assert roofs.short_side(box(0, 0, 20, 10)) == pytest.approx(10.0)
