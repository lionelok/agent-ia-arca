"""Connexion, rôles, gestion des comptes et paramètres : Supabase simulé."""
import pytest
from fastapi.testclient import TestClient

from app import main, parametres, supa

http = TestClient(main.app)
ADMIN = {"id": "11111111-1111-1111-1111-111111111111", "email": "admin@test.cd"}
USER = {"id": "22222222-2222-2222-2222-222222222222", "email": "user@test.cd"}


@pytest.fixture(autouse=True)
def supabase_simule(monkeypatch):
    saved = dict(main.app.dependency_overrides)
    main.app.dependency_overrides.clear()  # vraie vérification des jetons dans ce fichier
    for k, v in {"SUPABASE_URL": "https://x.supabase.co", "SUPABASE_ANON_KEY": "anon", "SUPABASE_SERVICE_ROLE_KEY": "srv"}.items():
        monkeypatch.setenv(k, v)
    tokens = {"tok-admin": (ADMIN, "admin"), "tok-user": (USER, "public")}
    bans = {}

    def get_user(token):
        if token not in tokens:
            raise supa.SupabaseError(401, "invalid JWT")
        return tokens[token][0]

    monkeypatch.setattr(supa, "get_user", get_user)
    monkeypatch.setattr(supa, "get_profile", lambda uid: {"role": {u["id"]: r for u, r in tokens.values()}[uid],
                                                          "banned_until": bans.get(uid)})
    store = {}
    monkeypatch.setattr(supa, "get_settings", lambda: {k: v for k, v in store.items() if k != "_bans"})
    monkeypatch.setattr(supa, "save_settings", lambda s, uid: store.update(s))
    parametres.invalidate()
    store["_bans"] = bans  # accès des tests aux blocages simulés
    yield store
    parametres.invalidate()
    main.app.dependency_overrides.update(saved)


def h(tok):
    return {"Authorization": f"Bearer {tok}"}


def test_routes_fermees_sans_connexion(monkeypatch):
    assert http.get("/").status_code == 200  # la page de connexion reste accessible
    assert http.get("/api/base").status_code == 401
    assert http.get("/api/base", headers=h("faux")).status_code == 401
    assert http.post("/api/chat", json={"messages": [{"role": "user", "content": "x"}]}).status_code == 401
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY")
    assert http.get("/api/base", headers=h("tok-admin")).status_code == 503  # jamais ouvert sans Supabase


def test_config_publique_sans_cle_secrete():
    j = http.get("/api/config").json()
    base = j.pop("base")
    assert j == {"auth_configuree": True, "supabase_url": "https://x.supabase.co", "supabase_anon_key": "anon"}
    assert set(base) == {"documents", "pages"}  # seulement des compteurs publics


def test_roles():
    assert http.get("/api/moi", headers=h("tok-user")).json()["role"] == "public"
    assert http.get("/api/base", headers=h("tok-user")).status_code == 200
    assert http.get("/api/admin/parametres", headers=h("tok-user")).status_code == 403
    assert http.get("/api/admin/utilisateurs", headers=h("tok-user")).status_code == 403
    assert http.post("/api/base/recharger", headers=h("tok-user")).status_code == 403


def test_parametres_enregistres_et_appliques(supabase_simule, monkeypatch):
    j = http.get("/api/admin/parametres", headers=h("tok-admin")).json()
    v = {**j["valeurs"], "model": "gpt-test", "recherche_arca": False, "effort_chat": "low"}
    assert http.put("/api/admin/parametres", json=v, headers=h("tok-admin")).status_code == 200
    assert supabase_simule["model"] == "gpt-test"
    calls = {}

    class Stream:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def __iter__(self): return iter(())
        def get_final_response(self):
            from types import SimpleNamespace as NS
            return NS(output=[], usage=None)

    monkeypatch.setattr(main, "client", type("C", (), {"responses": type("R", (), {
        "stream": staticmethod(lambda **kw: calls.update(kw) or Stream())})})())
    http.post("/api/chat", json={"messages": [{"role": "user", "content": "x"}]}, headers=h("tok-admin"))
    assert calls["model"] == "gpt-test" and calls["reasoning"] == {"effort": "low"} and "tools" not in calls


def test_parametres_invalides_refuses():
    v = http.get("/api/admin/parametres", headers=h("tok-admin")).json()["valeurs"]
    for bad in ({"effort_chat": "turbo"}, {"model": ""},
                {"regles_attestation": {**v["regles_attestation"], "devises_acceptees": "CDF"}},
                {"regles_attestation": {**v["regles_attestation"], "assureurs_agrees": [{"agrement": "12001"}]}},
                {"regles_attestation": {**v["regles_attestation"], "duree_max_certificat_provisoire_jours": "un mois"}},
                {"regles_attestation": {**v["regles_attestation"], "format_agrement_regex": "(["}}):
        assert http.put("/api/admin/parametres", json={**v, **bad}, headers=h("tok-admin")).status_code == 422, bad


def test_gestion_des_comptes(monkeypatch):
    calls = []
    monkeypatch.setattr(supa, "create_user", lambda e, p, r: calls.append(("create", e, r)) or {"id": "x", "email": e, "role": r})
    monkeypatch.setattr(supa, "update_user", lambda uid, role=None, password=None, blocage=None: calls.append(("update", uid, role, password, blocage)))
    monkeypatch.setattr(supa, "delete_user", lambda uid: calls.append(("delete", uid)))
    r = http.post("/api/admin/utilisateurs", json={"email": " Nouveau@Test.cd ", "password": "motdepasse1"}, headers=h("tok-admin"))
    assert r.status_code == 422  # espaces : adresse refusée
    r = http.post("/api/admin/utilisateurs", json={"email": "Nouveau@Test.cd", "password": "motdepasse1"}, headers=h("tok-admin"))
    assert r.status_code == 201 and calls[-1] == ("create", "nouveau@test.cd", "public")  # rôle par défaut
    assert http.post("/api/admin/utilisateurs", json={"email": "a@b.cd", "password": "motdepasse1", "role": "user"},
                     headers=h("tok-admin")).status_code == 422  # ancien rôle refusé
    assert http.post("/api/admin/utilisateurs", json={"email": "a@b.cd", "password": "court"}, headers=h("tok-admin")).status_code == 422
    assert http.patch(f"/api/admin/utilisateurs/{USER['id']}", json={"role": "admin"}, headers=h("tok-admin")).status_code == 200
    assert http.patch("/api/admin/utilisateurs/pas-un-uuid", json={"role": "admin"}, headers=h("tok-admin")).status_code == 422
    # pas d'auto-blocage : ni rétrogradation ni suppression de son propre compte
    assert http.patch(f"/api/admin/utilisateurs/{ADMIN['id']}", json={"role": "public"}, headers=h("tok-admin")).status_code == 400
    # blocage / bannissement
    assert http.patch(f"/api/admin/utilisateurs/{USER['id']}", json={"blocage": "7j"}, headers=h("tok-admin")).status_code == 200
    assert calls[-1] == ("update", USER["id"], None, None, "7j")
    assert http.patch(f"/api/admin/utilisateurs/{USER['id']}", json={"blocage": "1an"}, headers=h("tok-admin")).status_code == 422
    assert http.patch(f"/api/admin/utilisateurs/{ADMIN['id']}", json={"blocage": "banni"}, headers=h("tok-admin")).status_code == 400
    assert http.delete(f"/api/admin/utilisateurs/{ADMIN['id']}", headers=h("tok-admin")).status_code == 400
    assert http.delete(f"/api/admin/utilisateurs/{USER['id']}", headers=h("tok-admin")).status_code == 200
    assert calls[-1] == ("delete", USER["id"])


def test_supabase_injoignable_ne_ouvre_pas(monkeypatch):
    def down(token):
        raise supa.SupabaseError(503, "Supabase injoignable.")
    monkeypatch.setattr(supa, "get_user", down)
    assert http.get("/api/base", headers=h("tok-admin")).status_code == 503


def test_compte_bloque_ou_banni_refuse(supabase_simule):
    from datetime import datetime, timedelta, timezone
    bans = supabase_simule["_bans"]
    bans[USER["id"]] = (datetime.now(timezone.utc) + timedelta(days=7)).isoformat()
    r = http.get("/api/base", headers=h("tok-user"))
    assert r.status_code == 403 and r.json()["detail"].startswith("Compte bloqué jusqu'au")
    bans[USER["id"]] = (datetime.now(timezone.utc) + timedelta(days=876000 / 24)).isoformat()
    assert http.post("/api/chat", json={"messages": [{"role": "user", "content": "x"}]},
                     headers=h("tok-user")).json()["detail"].startswith("Compte banni")
    bans[USER["id"]] = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()  # blocage expiré
    assert http.get("/api/base", headers=h("tok-user")).status_code == 200
    bans[USER["id"]] = "date illisible"
    assert http.get("/api/base", headers=h("tok-user")).status_code == 200
