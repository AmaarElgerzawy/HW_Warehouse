"""Active Directory over LDAPS. Used only when AD_SERVER is set; passwords are checked there and never stored here."""
import logging
import os
import re
import ssl
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass

from ldap3 import NONE, Connection, Server, Tls
from ldap3.core.exceptions import LDAPException, LDAPInvalidCredentialsResult
from ldap3.utils.conv import escape_filter_chars

from .errors import ApiError

log = logging.getLogger("hw.ad")
SETTINGS = ("AD_DOMAIN", "AD_GROUP", "AD_BIND_USER", "AD_BIND_PASSWORD")
ATTRIBUTES = ["sAMAccountName", "displayName", "objectGUID"]
# AD puts the reason for a refused sign-in in the message. Only these help the person; the rest stay "wrong password".
REASONS = {"532": "ad_password_expired", "773": "ad_password_expired", "775": "ad_locked"}


class AdError(Exception):
    """AD cannot be used: unreachable, untrusted certificate or wrong settings."""


@dataclass
class Person:
    guid: str
    username: str
    full_name: str
    dn: str


def enabled() -> bool:
    return bool(os.environ.get("AD_SERVER"))


def check_settings() -> None:
    missing = [k for k in SETTINGS if not os.environ.get(k)]
    if missing:
        raise AdError(f"Active Directory settings missing: {', '.join(missing)}. See .env.example")


def clean_username(text: str) -> str:
    """Accept DOMAIN\\name and name@domain as well as the plain name."""
    name = text.strip().lower().rsplit("\\", 1)[-1]
    return name.removesuffix("@" + os.environ.get("AD_DOMAIN", "").lower())


def _connect(user: str, password: str, raise_exceptions: bool) -> Connection:
    """Open and bind on the first domain controller that answers."""
    ca_file = os.environ.get("AD_CA_CERT") or None
    try:
        tls = Tls(validate=ssl.CERT_REQUIRED, ca_certs_file=ca_file)
    except LDAPException:
        raise AdError(f"AD_CA_CERT: cannot read {ca_file}") from None
    problem = ""
    for host in re.split(r"[,\s]+", os.environ["AD_SERVER"].strip()):
        try:
            server = Server(host, port=636, use_ssl=True, tls=tls, get_info=NONE, connect_timeout=5)
            conn = Connection(server, user=user, password=password, raise_exceptions=raise_exceptions,
                              auto_referrals=False, read_only=True, receive_timeout=15)
            conn.bind()
            return conn
        except LDAPInvalidCredentialsResult:
            raise AdError("Active Directory refused AD_BIND_USER or AD_BIND_PASSWORD") from None
        except LDAPException as exc:
            problem = f"{host}: {exc}"
            log.warning("Domain controller unavailable: %s", problem)
    raise AdError(f"No domain controller could be used. Last problem: {problem}")


@contextmanager
def _service():
    """A connection as the read-only service account."""
    check_settings()
    user = os.environ["AD_BIND_USER"]
    if not re.search(r"[@\\=]", user):
        user = f"{user}@{os.environ['AD_DOMAIN']}"
    conn = _connect(user, os.environ["AD_BIND_PASSWORD"], True)
    try:
        yield conn
    except LDAPException as exc:
        raise AdError(f"Active Directory search failed: {exc}") from exc
    finally:
        try:
            conn.unbind()
        except LDAPException:
            pass


def _search(conn: Connection, condition: str, attributes: list[str]) -> list[dict]:
    base = ",".join(f"DC={part}" for part in os.environ["AD_DOMAIN"].split("."))
    found = conn.extend.standard.paged_search(base, condition, attributes=attributes, paged_size=500, generator=False)
    return [entry for entry in found if entry["type"] == "searchResEntry"]


def _group_dn(conn: Connection) -> str:
    name = escape_filter_chars(os.environ["AD_GROUP"])
    groups = _search(conn, f"(&(objectClass=group)(|(sAMAccountName={name})(distinguishedName={name})))", ["cn"])
    if len(groups) != 1:
        raise AdError(f"Group '{os.environ['AD_GROUP']}' was not found in Active Directory")
    return groups[0]["dn"]


def _people(conn: Connection, extra: str = "") -> list[Person]:
    """Usable accounts in the group, including through nested groups."""
    now = int((time.time() + 11644473600) * 10_000_000)  # AD counts 100 ns steps since 1601.
    rows = _search(conn, "(&(objectCategory=person)(objectClass=user)"
                         f"(memberOf:1.2.840.113556.1.4.1941:={escape_filter_chars(_group_dn(conn))})"
                         "(!(userAccountControl:1.2.840.113556.1.4.803:=2))"
                         f"(|(!(accountExpires=*))(accountExpires=0)(accountExpires>={now})){extra})", ATTRIBUTES)
    people = []
    for row in rows:
        raw = {key.lower(): values[0] for key, values in row["raw_attributes"].items() if values}
        username = raw["samaccountname"].decode()
        people.append(Person(str(uuid.UUID(bytes_le=raw["objectguid"])), username.lower(),
                             raw.get("displayname", b"").decode()[:200] or username, row["dn"]))
    return people


def members() -> list[Person]:
    with _service() as conn:
        return _people(conn)


def find(username: str) -> Person | None:
    """The group member with this username, or None."""
    with _service() as conn:
        people = _people(conn, f"(sAMAccountName={escape_filter_chars(username)})")
    return people[0] if len(people) == 1 else None


def verify(person: Person, password: str) -> bool:
    """Check the password by signing in to AD as that person."""
    # AD accepts an empty password as an anonymous sign-in, which would let anyone in.
    if not password:
        return False
    conn = _connect(person.dn, password, False)
    try:
        if conn.bound and conn.result["result"] == 0:
            return True
        if conn.result["result"] != 49:  # 49 = invalid credentials
            raise AdError(f"Unexpected sign-in answer: {conn.result['description']}")
        reason = re.search(r"data (\w+)", conn.result["message"] or "")
        code = REASONS.get(reason[1]) if reason else None
    finally:
        try:
            conn.unbind()
        except LDAPException:
            pass
    if code:
        raise ApiError(403, code, "Your Windows password has expired" if code == "ad_password_expired"
                       else "Your Windows account is locked")
    return False
