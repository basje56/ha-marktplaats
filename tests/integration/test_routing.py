import importlib.util, pathlib, sys
spec = importlib.util.spec_from_file_location("routing", pathlib.Path(__file__).parents[2] / "custom_components/marktplaats/routing.py")
r = importlib.util.module_from_spec(spec); spec.loader.exec_module(r)

def test_toegestaan():
    assert r.target("GET", "searches", 3) == "searches"
    assert r.target("POST", "searches/12/check", 3) == "searches/12/check"
    assert r.target("GET", "searches/12/results", 3) == "searches/12/results"
    assert r.target("POST", "results/9/favourite", 3) == "results/9/favourite"
    assert r.target("DELETE", "searches/4", 3) == "searches/4"

def test_eigen_profiel():
    assert r.target("GET", "users/me", 3) == "users/3"
    assert r.target("PATCH", "users/me", 3) == "users/3"
    assert r.target("DELETE", "users/me", 3) is None

def test_verboden():
    assert r.target("GET", "users", 3) is None          # lijst van alle profielen
    assert r.target("PATCH", "users/1", 3) is None      # andermans profiel
    assert r.target("POST", "users", 3) is None
    assert r.target("POST", "notify/test", 3) is None
    assert r.target("GET", "../etc/passwd", 3) is None
    assert r.target("DELETE", "searches", 3) is None
    assert r.target("GET", "searches/4/../../users", 3) is None


def test_naam():
    assert r.display_name("anne-marie") == "Anne-Marie"
    assert r.display_name("piet") == "Piet"
