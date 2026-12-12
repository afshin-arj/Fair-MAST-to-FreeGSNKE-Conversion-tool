"""q() boundary-normalization robustness (edge-q fix).

freegs4e ``critical.find_safety`` re-derives its psiN normalization from
``find_critical``'s first X-point. For limiter configurations (or when the
nearest critical point is an external coil-field saddle) that psi value is
not the plasma boundary — every surface above the true boundary is then
mislabelled and q goes nonfinite (shot 30202: 116/199 nodes at psin>=0.42).

``q_profile`` passes the solve's own ``psi_axis``/``psi_bndry`` explicitly so
the normalization always matches the equilibrium the solver produced, with a
safe fallback to ``eq.q`` whenever the explicit path is unavailable.
"""

import sys
import types

import numpy as np
import pytest

from mast_freegsnke.physics_scalars import q_profile


PSIN = np.linspace(0.005, 0.995, 19)


class _FakeCritical:
    """Stands in for freegs4e.critical, recording the normalization args."""

    def __init__(self, result=None, raise_exc=None):
        self.captured = {}
        self._result = result
        self._raise = raise_exc

    def find_safety(self, eq, psinorm=None, opoint=None, xpoint=None, **kw):
        self.captured = {"opoint": opoint, "xpoint": xpoint, "psinorm": psinorm}
        if self._raise is not None:
            raise self._raise
        if self._result is not None:
            return self._result
        return np.full(np.shape(psinorm), 3.14)


def _install_fake_freegs4e(monkeypatch, crit):
    pkg = types.ModuleType("freegs4e")
    pkg.critical = crit
    monkeypatch.setitem(sys.modules, "freegs4e", pkg)
    monkeypatch.setitem(sys.modules, "freegs4e.critical", crit)


class LimiterEq:
    """Limiter-like solve: boundary at psi=0.0114, external saddle at -0.102."""

    psi_axis = 0.0641503
    psi_bndry = 0.011397167640971807
    flag_limiter = True
    opt = np.array([[0.7298, -0.1339, 0.0641503]])
    xpt = np.array([[1.7330, -0.7811, -0.102343]])

    def q(self, psin):  # pragma: no cover - must not be reached
        raise AssertionError("default eq.q must not be used when solve refs exist")


class DivertedEq:
    """Diverted solve: psi_bndry IS the primary X-point psi (bit-identical)."""

    psi_axis = 0.06376157236103776
    psi_bndry = -0.02795283868608029
    flag_limiter = False
    opt = np.array([[0.9617, -0.0348, 0.06376157236103776]])
    xpt = np.array([[0.5751, -1.1967, -0.02795283868608029]])

    def q(self, psin):  # pragma: no cover - must not be reached
        raise AssertionError("default eq.q must not be used when solve refs exist")


def test_limiter_normalization_uses_solve_boundary(monkeypatch):
    crit = _FakeCritical()
    _install_fake_freegs4e(monkeypatch, crit)
    notes = []
    out = q_profile(LimiterEq(), PSIN, notes=notes)
    assert np.allclose(out, 3.14)
    # X-point psi must be the SOLVE boundary, not the external saddle
    assert crit.captured["xpoint"][0][2] == pytest.approx(LimiterEq.psi_bndry)
    # O-point position must be the magnetic axis (ray origins)
    assert crit.captured["opoint"][0][:2] == (0.7298, -0.1339)
    assert crit.captured["opoint"][0][2] == pytest.approx(LimiterEq.psi_axis)
    # the override is declared, never silent
    assert notes and any("psi_bndry" in n for n in notes)
    assert any("external" in n or "xpoint" in n.lower() for n in notes)


def test_diverted_normalization_matches_default(monkeypatch):
    crit = _FakeCritical()
    _install_fake_freegs4e(monkeypatch, crit)
    out = q_profile(DivertedEq(), PSIN)
    assert np.allclose(out, 3.14)
    # real X-point position kept, psi identical to solve boundary
    assert crit.captured["xpoint"][0] == pytest.approx(
        (0.5751, -1.1967, DivertedEq.psi_bndry)
    )
    # no override note for the well-posed diverted case


def test_falls_back_to_eq_q_when_freegs4e_missing(monkeypatch):
    monkeypatch.delitem(sys.modules, "freegs4e", raising=False)

    class PlainEq:
        def q(self, psin):
            return np.full(np.shape(psin), 2.5)

    out = q_profile(PlainEq(), PSIN)
    assert np.allclose(out, 2.5)


def test_falls_back_when_solve_refs_missing():
    class NoRefsEq:
        def q(self, psin):
            return np.full(np.shape(psin), 1.7)

    out = q_profile(NoRefsEq(), PSIN)
    assert np.allclose(out, 1.7)


def test_falls_back_when_find_safety_raises(monkeypatch):
    crit = _FakeCritical(raise_exc=ValueError("no X-point so no separatrix"))
    _install_fake_freegs4e(monkeypatch, crit)

    class Eq:
        psi_axis = 0.1
        psi_bndry = 0.02
        opt = np.array([[0.9, 0.0, 0.1]])
        xpt = np.array([[0.9, -1.0, 0.02]])

        def q(self, psin):
            return np.full(np.shape(psin), 4.2)

    out = q_profile(Eq(), PSIN)
    assert np.allclose(out, 4.2)


def test_degenerate_boundary_falls_back(monkeypatch):
    crit = _FakeCritical()
    _install_fake_freegs4e(monkeypatch, crit)

    class Eq:
        psi_axis = 0.1
        psi_bndry = 0.1  # degenerate: axis == boundary
        opt = np.array([[0.9, 0.0, 0.1]])
        xpt = np.empty((0, 3))

        def q(self, psin):
            return np.full(np.shape(psin), 9.9)

    out = q_profile(Eq(), PSIN)
    assert np.allclose(out, 9.9)
    assert not crit.captured  # find_safety never called


def test_extract_physics_scalars_routes_q_through_q_profile(monkeypatch):
    """extract_physics_scalars must call q_profile, not eq.q directly."""
    from mast_freegsnke import physics_scalars as ps_mod

    seen = {}

    def fake_q_profile(eq, psin, notes=None):
        seen["called"] = True
        return np.full(np.shape(psin), 5.0)

    monkeypatch.setattr(ps_mod, "q_profile", fake_q_profile)

    class BareEq:
        def q(self, psin):  # pragma: no cover
            raise AssertionError("extract must route through q_profile")

    out = ps_mod.extract_physics_scalars(BareEq())
    assert seen.get("called")
    assert out["scalars"]["q0"] == pytest.approx(5.0)
    assert out["scalars"]["q95"] == pytest.approx(5.0)


def test_extract_profile_bundle_routes_q_through_q_profile(monkeypatch):
    from mast_freegsnke import physics_scalars as ps_mod

    seen = {}

    def fake_q_profile(eq, psin, notes=None):
        seen["called"] = True
        return np.full(np.shape(psin), 6.0)

    monkeypatch.setattr(ps_mod, "q_profile", fake_q_profile)

    class BareEq:
        psi_axis = 0.1
        psi_bndry = 0.02
        fvac = lambda self: 0.5  # noqa: E731
        Rmagnetic = lambda self: 0.9  # noqa: E731

        def q(self, psin):  # pragma: no cover
            raise AssertionError("bundle must route through q_profile")

        def pressure(self, psin):
            return np.zeros(np.shape(psin))

        def pprime(self, psin):
            return np.zeros(np.shape(psin))

        def ffprime(self, psin):
            return np.zeros(np.shape(psin))

    out = ps_mod.extract_profile_bundle(BareEq())
    assert seen.get("called")
    assert out["q"] == [6.0] * len(ps_mod.Q_PSIN_NODES)
