"""Sign-in through Active Directory. AD itself is replaced by a dictionary of group members."""
import pytest

from app import accounts, ad, db
from app.errors import ApiError
from .conftest import PASSWORD, Api, add_user


class Directory:
    def __init__(self):
        self.people, self.down, self.reason = {}, False, None

    def add(self, username, guid=None):
        self.people[username] = ad.Person(guid or f"guid-{username}", username, username.title(), f"CN={username}")

    def members(self):
        if self.down:
            raise ad.AdError("down")
        return list(self.people.values())

    def find(self, username):
        self.members()
        return self.people.get(username)

    def verify(self, person, password):
        if self.reason:
            raise ApiError(403, self.reason, "")
        return password == "windows"


@pytest.fixture
def directory(w, monkeypatch):
    monkeypatch.setenv("AD_SERVER", "dc1.company.local")
    monkeypatch.setenv("AD_DOMAIN", "company.local")
    fake = Directory()
    for name in ("members", "find", "verify"):
        monkeypatch.setattr(ad, name, getattr(fake, name))
    return fake


def sign_in(username, expect=200, password="windows"):
    api = Api()
    return api, api.post("/auth/login", expect, username=username, password=password)


def account(w, username):
    return next(u for u in w.admin.get("/users")["users"] if u["username"] == username)


def approve(w, username):
    w.admin.put(f"/users/{account(w, username)['id']}/status", status="active")


def test_member_waits_for_approval_then_uses_app_permissions(w, directory):
    directory.add("sara")
    assert sign_in("sara", 403)[1]["code"] == "account_pending"
    assert any(n["kind"] == "user_pending" for n in w.admin.get("/notifications")["notifications"])
    user = account(w, "sara")
    assert (user["source"], user["status"], user["full_name"]) == ("ad", "pending", "Sara")
    w.admin.put(f"/users/{user['id']}", full_name="Sara", role="store_repair", permissions=["inventory"])
    approve(w, "sara")
    for name in ("sara", "COMPANY\\Sara", "sara@Company.local"):
        api, body = sign_in(name)
        assert body["user"]["permissions"] == ["inventory"] and body["user"]["source"] == "ad"
    api.get("/devices")
    api.get("/users", 403)


def test_outsiders_and_wrong_passwords_are_refused(w, directory):
    directory.add("sara")
    sign_in("stranger", 401)
    sign_in("sara", 401, "wrong")
    assert {u["username"] for u in w.admin.get("/users")["users"]} == {"admin", "store", "tech", "tech2"}


def test_only_local_admins_keep_local_passwords(w, directory):
    sign_in("store", 401, PASSWORD)
    w.store.get("/devices", 401)
    w.admin.get("/devices")
    directory.down = True
    sign_in("admin", 200, PASSWORD)
    assert sign_in("sara", 503)[1]["code"] == "ad_down"


def test_ad_cannot_take_over_a_local_admin(w, directory):
    directory.add("admin")
    sign_in("admin", 401, "windows")
    assert account(w, "admin")["source"] == "local"


def test_existing_account_is_linked_after_approval(w, directory):
    before = account(w, "store")
    directory.add("store")
    sign_in("store", 403)
    after = account(w, "store")
    assert after["id"] == before["id"] and after["status"] == "pending" and after["permissions"] == before["permissions"]
    add_user("fired", "installer", status="disabled")
    directory.add("fired")
    assert sign_in("fired", 403)[1]["code"] == "account_disabled"


def test_rename_keeps_the_account_and_reused_name_does_not(w, directory):
    directory.add("sara", "g1")
    sign_in("sara", 403)
    approve(w, "sara")
    old = account(w, "sara")["id"]
    directory.people.clear()
    directory.add("sara.ali", "g1")
    directory.add("sara", "g2")
    assert sign_in("sara.ali")[1]["user"]["id"] == old
    sign_in("sara", 403)
    assert account(w, "sara")["id"] != old
    # Someone new gets a name whose owner never signed in under a new one.
    directory.people.clear()
    directory.add("sara.ali", "g3")
    sign_in("sara.ali", 403)
    assert account(w, "sara.ali")["id"] != old and account(w, f"sara.ali~{old}")["id"] == old


def test_leaving_the_group_ends_the_session(w, directory):
    for name in ("sara", "omar"):
        directory.add(name)
        sign_in(name, 403)
        approve(w, name)
    (sara, _), (omar, _) = sign_in("sara"), sign_in("omar")
    del directory.people["sara"]
    directory.down = True
    with pytest.raises(ad.AdError):
        accounts.sync()
    sara.get("/auth/me")
    directory.down = False
    accounts.sync()
    sara.get("/auth/me", 401)
    omar.get("/auth/me")
    w.admin.get("/auth/me")


def test_members_are_listed_before_they_sign_in(w, directory):
    for name in ("sara", "omar", "admin", "store"):
        directory.add(name)
    accounts.sync()
    accounts.sync()
    users = w.admin.get("/users")["users"]
    assert sorted((u["username"], u["status"]) for u in users if u["source"] == "ad") == [
        ("omar", "pending"), ("sara", "pending"), ("store", "pending")]
    assert account(w, "admin")["source"] == "local"
    w.admin.get("/auth/me")
    waiting = lambda: [n for n in w.admin.get("/notifications")["notifications"] if n["kind"] == "user_pending"]
    assert not waiting()
    approve(w, "sara")
    sign_in("sara")
    sign_in("omar", 403)
    sign_in("omar", 403)
    assert len(waiting()) == 1
    accounts.sync()
    assert account(w, "sara")["status"] == "active"


def test_names_moved_between_members_keep_their_accounts(w, directory):
    directory.add("sara", "g1")
    directory.add("omar", "g2")
    accounts.sync()
    approve(w, "sara")
    approve(w, "omar")
    sara, omar = account(w, "sara")["id"], account(w, "omar")["id"]
    directory.people.clear()
    directory.add("sara", "g2")
    directory.add("omar", "g1")
    accounts.sync()
    assert (account(w, "sara")["id"], account(w, "omar")["id"]) == (omar, sara)
    assert account(w, "sara")["status"] == account(w, "omar")["status"] == "active"


def test_rename_to_a_local_admins_name_is_ignored(w, directory):
    directory.add("sara", "g1")
    accounts.sync()
    directory.people.clear()
    directory.add("admin", "g1")
    accounts.sync()
    w.admin.get("/auth/me")
    assert account(w, "admin")["source"] == "local" and account(w, "sara")["source"] == "ad"


def test_passwords_and_new_accounts_belong_to_ad(w, directory):
    directory.add("sara")
    sign_in("sara", 403)
    approve(w, "sara")
    sara, _ = sign_in("sara")
    sara.post("/auth/change-password", 400, current_password="windows", new_password="Another-pass1")
    w.admin.post(f"/users/{account(w, 'sara')['id']}/reset-password", 400)
    sara.post("/auth/register", 403, username="new", full_name="New", password=PASSWORD)
    new = {"full_name": "New", "password": PASSWORD, "permissions": []}
    w.admin.post("/users", 400, username="newtech", role="installer", **new)
    w.admin.post("/users", 201, username="backup", role="admin", **new)


def test_a_local_admin_must_remain(w, directory):
    directory.add("sara")
    sign_in("sara", 403)
    approve(w, "sara")
    w.admin.put(f"/users/{account(w, 'sara')['id']}", full_name="Sara", role="admin", permissions=[])
    w.admin.put(f"/users/{w.admin.id}/status", 409, status="disabled")


def test_reason_is_shown(w, directory):
    directory.add("sara")
    directory.reason = "ad_password_expired"
    assert sign_in("sara", 403)[1]["code"] == "ad_password_expired"


def test_ad_accounts_stop_when_ad_is_turned_off(w, directory, monkeypatch):
    directory.add("sara")
    sign_in("sara", 403)
    approve(w, "sara")
    sara, _ = sign_in("sara")
    assert sara.get("/auth/config") == {"ad": True}
    monkeypatch.delenv("AD_SERVER")
    assert sara.get("/auth/config") == {"ad": False}
    sara.get("/auth/me", 401)
    sign_in("sara", 401)


def test_empty_password_never_reaches_ad():
    assert ad.verify(ad.Person("g", "sara", "Sara", "CN=sara"), "") is False
