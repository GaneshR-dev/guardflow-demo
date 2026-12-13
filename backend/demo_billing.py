"""Billing set-up: company tax and bank details, staff types, site billing details and prices.

Admins write. Supervisors read only the staff types (the guard form needs them).
Money is stored in paise (integers). Every row belongs to one company.
"""

from __future__ import annotations

import re
import secrets

from demo_db import engine
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

TABLES = [
    "CREATE TABLE IF NOT EXISTS demo_company_billing (company_id TEXT PRIMARY KEY, gstin TEXT NOT NULL DEFAULT '', "
    "pan TEXT NOT NULL DEFAULT '', bank_name TEXT NOT NULL DEFAULT '', account_number TEXT NOT NULL DEFAULT '', "
    "ifsc TEXT NOT NULL DEFAULT '')",
    "CREATE TABLE IF NOT EXISTS demo_staff_types (id TEXT PRIMARY KEY, company_id TEXT NOT NULL, name TEXT NOT NULL, "
    "active INTEGER NOT NULL DEFAULT 1, is_default INTEGER NOT NULL DEFAULT 0)",
    "CREATE TABLE IF NOT EXISTS demo_site_billing (location_id TEXT PRIMARY KEY, billing_address TEXT NOT NULL DEFAULT '', "
    "gstin TEXT NOT NULL DEFAULT '', gst_enabled INTEGER NOT NULL DEFAULT 0)",
    "CREATE TABLE IF NOT EXISTS demo_site_prices (location_id TEXT NOT NULL, staff_type_id TEXT NOT NULL, "
    "paise INTEGER NOT NULL, PRIMARY KEY (location_id, staff_type_id))",
    "CREATE TABLE IF NOT EXISTS demo_employee_type (employee_id TEXT PRIMARY KEY, staff_type_id TEXT NOT NULL)",
]

GSTIN = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][A-Z\d]Z[A-Z\d]$")
PAN = re.compile(r"^[A-Z]{5}\d{4}[A-Z]$")
IFSC = re.compile(r"^[A-Z]{4}0[A-Z0-9]{6}$")
ACCOUNT = re.compile(r"^\d{6,24}$")


def init_billing() -> None:
    with engine.begin() as c:
        for statement in TABLES:
            c.execute(text(statement))


class CompanyIn(BaseModel):
    gstin: str = Field(default="", max_length=15)
    pan: str = Field(default="", max_length=10)
    bank_name: str = Field(default="", max_length=80)
    account_number: str = Field(default="", max_length=24)
    ifsc: str = Field(default="", max_length=11)


class StaffTypeIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)


class StaffTypePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=60)
    active: bool | None = None
    is_default: bool | None = None


class SiteBillingIn(BaseModel):
    billing_address: str = Field(default="", max_length=300)
    gstin: str = Field(default="", max_length=15)
    gst_enabled: bool = False
    # staff type id -> unit price in rupees (None clears the price)
    prices: dict[str, float | None] = {}


class EmployeeTypeIn(BaseModel):
    staff_type_id: str | None = None


def _clean(value: str, pattern: re.Pattern, what: str) -> str:
    value = value.strip().upper()
    if value and not pattern.match(value):
        raise HTTPException(422, f"{what} is not in the right format")
    return value


def build_router(current_user, audit) -> APIRouter:
    router = APIRouter(prefix="/api/billing")

    def admin_only(user) -> None:
        if user["role"] != "admin":
            raise HTTPException(403, "Admin required")

    def staff_types(c, company_id: str, only_active: bool = False) -> list[dict]:
        rows = c.execute(
            text(
                "SELECT id,name,active,is_default FROM demo_staff_types WHERE company_id=:c "
                + ("AND active=1 " if only_active else "")
                + "ORDER BY name"
            ),
            {"c": company_id},
        ).mappings()
        return [{**dict(r), "active": bool(r["active"]), "is_default": bool(r["is_default"])} for r in rows]

    def own_location(c, user, location_id: str) -> None:
        if not c.execute(
            text("SELECT 1 FROM demo_locations WHERE id=:i AND company_id=:c"),
            {"i": location_id, "c": user["company_id"]},
        ).first():
            raise HTTPException(404, "Site not found")

    @router.get("/staff-types")
    def list_staff_types(user=Depends(current_user)):
        with engine.connect() as c:
            return {
                "staff_types": staff_types(c, user["company_id"]),
                "employee_types": {
                    r[0]: r[1]
                    for r in c.execute(
                        text(
                            "SELECT t.employee_id,t.staff_type_id FROM demo_employee_type t "
                            "JOIN demo_employees e ON e.id=t.employee_id WHERE e.company_id=:c"
                        ),
                        {"c": user["company_id"]},
                    )
                },
            }

    @router.get("/overview")
    def overview(user=Depends(current_user)):
        admin_only(user)
        with engine.connect() as c:
            company = (
                c.execute(text("SELECT * FROM demo_company_billing WHERE company_id=:c"), {"c": user["company_id"]})
                .mappings()
                .first()
            )
            company = {
                k: (company[k] if company else "") for k in ("gstin", "pan", "bank_name", "account_number", "ifsc")
            }
            prices: dict[str, dict] = {}
            for r in c.execute(
                text(
                    "SELECT p.location_id,p.staff_type_id,p.paise FROM demo_site_prices p "
                    "JOIN demo_locations l ON l.id=p.location_id WHERE l.company_id=:c"
                ),
                {"c": user["company_id"]},
            ):
                prices.setdefault(r[0], {})[r[1]] = r[2] / 100
            sites = []
            for loc in c.execute(
                text(
                    "SELECT l.id,l.name,l.active,COALESCE(b.billing_address,'') billing_address,"
                    "COALESCE(b.gstin,'') gstin,COALESCE(b.gst_enabled,0) gst_enabled "
                    "FROM demo_locations l LEFT JOIN demo_site_billing b ON b.location_id=l.id "
                    "WHERE l.company_id=:c ORDER BY l.name"
                ),
                {"c": user["company_id"]},
            ).mappings():
                sites.append(
                    {
                        **dict(loc),
                        "active": bool(loc["active"]),
                        "gst_enabled": bool(loc["gst_enabled"]),
                        "prices": prices.get(loc["id"], {}),
                    }
                )
            return {"company": company, "staff_types": staff_types(c, user["company_id"]), "sites": sites}

    @router.put("/company")
    def put_company(body: CompanyIn, user=Depends(current_user)):
        admin_only(user)
        values = {
            "gstin": _clean(body.gstin, GSTIN, "GSTIN"),
            "pan": _clean(body.pan, PAN, "PAN"),
            "bank_name": body.bank_name.strip(),
            "account_number": body.account_number.strip().replace(" ", ""),
            "ifsc": _clean(body.ifsc, IFSC, "IFSC"),
        }
        if values["account_number"] and not ACCOUNT.match(values["account_number"]):
            raise HTTPException(422, "Account number is not in the right format")
        with engine.begin() as c:
            c.execute(text("DELETE FROM demo_company_billing WHERE company_id=:c"), {"c": user["company_id"]})
            c.execute(
                text(
                    "INSERT INTO demo_company_billing (company_id,gstin,pan,bank_name,account_number,ifsc) "
                    "VALUES (:c,:gstin,:pan,:bank_name,:account_number,:ifsc)"
                ),
                {"c": user["company_id"], **values},
            )
            # The audit keeps field names only, never the bank or tax values.
            audit(c, user, "billing.company.update", {"fields": sorted(k for k, v in values.items() if v)})
        return values

    @router.post("/staff-types")
    def add_staff_type(body: StaffTypeIn, user=Depends(current_user)):
        admin_only(user)
        name = " ".join(body.name.split())
        with engine.begin() as c:
            existing = staff_types(c, user["company_id"])
            if any(t["name"].lower() == name.lower() for t in existing):
                raise HTTPException(409, "This staff type already exists")
            type_id = secrets.token_hex(8)
            c.execute(
                text("INSERT INTO demo_staff_types (id,company_id,name,active,is_default) VALUES (:i,:c,:n,1,:d)"),
                {"i": type_id, "c": user["company_id"], "n": name, "d": 0 if existing else 1},
            )
            audit(c, user, "billing.staff_type.add", {"id": type_id, "name": name})
        return {"id": type_id, "name": name}

    @router.patch("/staff-types/{type_id}")
    def patch_staff_type(type_id: str, body: StaffTypePatch, user=Depends(current_user)):
        admin_only(user)
        with engine.begin() as c:
            row = (
                c.execute(
                    text("SELECT * FROM demo_staff_types WHERE id=:i AND company_id=:c"),
                    {"i": type_id, "c": user["company_id"]},
                )
                .mappings()
                .first()
            )
            if not row:
                raise HTTPException(404, "Staff type not found")
            if body.name is not None:
                name = " ".join(body.name.split())
                clash = c.execute(
                    text("SELECT 1 FROM demo_staff_types WHERE company_id=:c AND LOWER(name)=LOWER(:n) AND id<>:i"),
                    {"c": user["company_id"], "n": name, "i": type_id},
                ).first()
                if clash:
                    raise HTTPException(409, "This staff type already exists")
                c.execute(text("UPDATE demo_staff_types SET name=:n WHERE id=:i"), {"n": name, "i": type_id})
            if body.active is not None:
                if not body.active and row["is_default"]:
                    raise HTTPException(409, "Pick another default staff type first")
                c.execute(
                    text("UPDATE demo_staff_types SET active=:a WHERE id=:i"), {"a": int(body.active), "i": type_id}
                )
            if body.is_default:
                c.execute(
                    text("UPDATE demo_staff_types SET is_default=0 WHERE company_id=:c"), {"c": user["company_id"]}
                )
                c.execute(text("UPDATE demo_staff_types SET is_default=1,active=1 WHERE id=:i"), {"i": type_id})
            audit(c, user, "billing.staff_type.update", {"id": type_id, **body.model_dump(exclude_none=True)})
        return {"ok": True}

    @router.put("/sites/{location_id}")
    def put_site(location_id: str, body: SiteBillingIn, user=Depends(current_user)):
        admin_only(user)
        gstin = _clean(body.gstin, GSTIN, "Site GSTIN")
        with engine.begin() as c:
            own_location(c, user, location_id)
            valid = {t["id"] for t in staff_types(c, user["company_id"])}
            for type_id, price in body.prices.items():
                if type_id not in valid:
                    raise HTTPException(422, "Unknown staff type")
                if price is not None and not (0 <= price <= 10_000_000):
                    raise HTTPException(422, "Unit price is not valid")
            c.execute(text("DELETE FROM demo_site_billing WHERE location_id=:l"), {"l": location_id})
            c.execute(
                text(
                    "INSERT INTO demo_site_billing (location_id,billing_address,gstin,gst_enabled) VALUES (:l,:a,:g,:e)"
                ),
                {"l": location_id, "a": body.billing_address.strip(), "g": gstin, "e": int(body.gst_enabled)},
            )
            for type_id, price in body.prices.items():
                c.execute(
                    text("DELETE FROM demo_site_prices WHERE location_id=:l AND staff_type_id=:t"),
                    {"l": location_id, "t": type_id},
                )
                if price is not None:
                    c.execute(
                        text("INSERT INTO demo_site_prices (location_id,staff_type_id,paise) VALUES (:l,:t,:p)"),
                        {"l": location_id, "t": type_id, "p": round(price * 100)},
                    )
            audit(c, user, "billing.site.update", {"location_id": location_id, "gst_enabled": body.gst_enabled})
        return {"ok": True}

    @router.put("/employees/{employee_id}/type")
    def put_employee_type(employee_id: str, body: EmployeeTypeIn, user=Depends(current_user)):
        admin_only(user)
        try:
            with engine.begin() as c:
                if not c.execute(
                    text("SELECT 1 FROM demo_employees WHERE id=:i AND company_id=:c"),
                    {"i": employee_id, "c": user["company_id"]},
                ).first():
                    raise HTTPException(404, "Guard not found")
                c.execute(text("DELETE FROM demo_employee_type WHERE employee_id=:e"), {"e": employee_id})
                if body.staff_type_id:
                    if not c.execute(
                        text("SELECT 1 FROM demo_staff_types WHERE id=:i AND company_id=:c AND active=1"),
                        {"i": body.staff_type_id, "c": user["company_id"]},
                    ).first():
                        raise HTTPException(422, "Unknown staff type")
                    c.execute(
                        text("INSERT INTO demo_employee_type (employee_id,staff_type_id) VALUES (:e,:t)"),
                        {"e": employee_id, "t": body.staff_type_id},
                    )
                audit(
                    c, user, "billing.employee.type", {"employee_id": employee_id, "staff_type_id": body.staff_type_id}
                )
        except IntegrityError:
            raise HTTPException(409, "Try again") from None
        return {"ok": True}

    return router
