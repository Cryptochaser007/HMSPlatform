"""Import NRCeS Common Drug Codes for India flat files into the global catalog.

Run after migration 008 with CDCI_DATABASE_URL set to a migration-owner direct
or session-pooler DSN. Use --dry-run to validate an input before connecting.
The bundled sample carries the data attribution in data/cdci_sample.tsv.
"""

import argparse
import asyncio
import csv
import os
import re
from collections.abc import Iterator
from itertools import islice
from pathlib import Path
from typing import NamedTuple
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import asyncpg

SAMPLE = Path(__file__).with_name("data") / "cdci_sample.tsv"
BATCH_SIZE = 2000
SCTID = re.compile(r"[0-9]{6,18}\Z")
STRENGTH = re.compile(
    r"\b\d+(?:\.\d+)?\s+(?:microgram|milligram|mg|mcg|g|gram|mL|IU|unit)s?(?:/mL)?\b",
    re.IGNORECASE,
)

MASTERS = {
    "substance": ("SubstanceMaster", "Substance Name"),
    "generic": ("GenericMaster", "Generic Name"),
    "brand": ("BrandMaster", "Brand Name"),
    "form": ("DrugFormMaster", "Dose Form"),
    "route": ("RouteOfAdministrationMaster", "RouteOfAdministration"),
    "supplier": ("SupplierMaster", "Supplier Name"),
    "product": ("ProductMaster", "Product Name"),
}


class DrugRow(NamedTuple):
    snomed_ct_code: str
    name: str
    generic_name: str
    brand_name: str | None
    substance_name: str | None
    drug_type: str
    strength: str
    dose_form: str | None
    route_of_administration: str | None
    manufacturer: str | None
    cdci_type: str


COLUMNS = ", ".join(DrugRow._fields)
UPDATES = ", ".join(f"{name}=excluded.{name}" for name in DrugRow._fields[1:])
CURRENT = ", ".join(f"drugs.{name}" for name in DrugRow._fields[1:])
INCOMING = ", ".join(f"excluded.{name}" for name in DrugRow._fields[1:])


def master(directory: Path, kind: str) -> Iterator[dict[str, str]]:
    stem, label = MASTERS[kind]
    files = [file for file in directory.iterdir() if file.is_file() and
             file.stem.casefold() == stem.casefold() and file.suffix.lower() in {".txt", ".tsv"}]
    if not files and kind in {"supplier", "product"}:
        return
    if len(files) != 1:
        raise ValueError(f"Expected one {stem}.txt or {stem}.tsv in {directory}")
    file = files[0]
    with file.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, delimiter="\t")
        if not {"Identifier", label}.issubset(set(reader.fieldnames or [])):
            raise ValueError(f"{file.name}: unsupported CDCI master headers")
        for row in reader:
            values = {key: (value or "").strip() for key, value in row.items() if key is not None}
            if not values["Identifier"] or not values[label]:
                raise ValueError(f"{file.name} line {reader.line_num}: identifier or label is missing")
            yield values


def lookup(directory: Path, kind: str) -> dict[str, str]:
    return {row["Identifier"]: row[MASTERS[kind][1]] for row in master(directory, kind)}


def referenced(value: str, terms: dict[str, str], separators: str = r"\+") -> str | None:
    if not value:
        return None
    known = [terms[item.strip()] for item in re.split(separators, value) if item.strip() in terms]
    return " / ".join(dict.fromkeys(known)) or None


def form_category(form: str | None) -> str:
    for term, category in (
        ("tablet", "TABLET"), ("capsule", "CAPSULE"), ("injection", "INJECTION"),
        ("syrup", "SYRUP"), ("drop", "DROPS"), ("ointment", "OINTMENT"), ("cream", "CREAM"),
        ("gel", "GEL"), ("inhal", "INHALER"), ("patch", "PATCH"), ("powder", "POWDER"),
    ):
        if term in (form or "").lower():
            return category
    return "OTHER"


def strength(name: str) -> str:
    matches = list(dict.fromkeys(STRENGTH.findall(re.sub(r"\([^)]*\)", "", name))))
    label = " + ".join(matches)
    return label if len(label) <= 50 else ""


def within(value: str | None, maximum: int) -> str | None:
    # Optional annotations can be omitted when the release exceeds a schema field.
    # The product label is carried verbatim and is never shortened to fit.
    return value if value and len(value) <= maximum else None


def package_rows(directory: Path) -> Iterator[DrugRow]:
    substances = lookup(directory, "substance")
    routes = lookup(directory, "route")
    forms = lookup(directory, "form")
    suppliers = lookup(directory, "supplier")
    products = lookup(directory, "product")
    generics: dict[str, DrugRow] = {}

    for identifier, label in substances.items():
        yield DrugRow(identifier, label, label, None, label, "OTHER", "", None, None, None, "SUBSTANCE")
    for row in master(directory, "generic"):
        identifier, label = row["Identifier"], row["Generic Name"]
        form = referenced(row.get("Dose Form", ""), forms)
        gen = DrugRow(identifier, label, label, None,
                      within(referenced(row.get("Substance Identifier", ""), substances), 255),
                      form_category(form or label), strength(label), within(form, 255),
                      within(referenced(row.get("Route of Administration", ""), routes), 100),
                      None, "GENERIC")
        generics[identifier] = gen
        yield gen
    for row in master(directory, "brand"):
        identifier, label = row["Identifier"], row["Brand Name"]
        gen_or_none = generics.get(row.get("Generic Identifier", ""))
        yield DrugRow(
            identifier, label, gen_or_none.generic_name if gen_or_none else label,
            within(products.get(row.get("Product Identifier", "")), 255) or label,
            gen_or_none.substance_name if gen_or_none else None,
            gen_or_none.drug_type if gen_or_none else form_category(label),
            strength(label) or (gen_or_none.strength if gen_or_none else ""),
            gen_or_none.dose_form if gen_or_none else None,
            gen_or_none.route_of_administration if gen_or_none else None,
            within(suppliers.get(row.get("Supplier Identifier", "")), 255), "BRAND",
        )


def sample_rows() -> Iterator[DrugRow]:
    with SAMPLE.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader((line for line in stream if not line.startswith("#")), delimiter="\t")
        for fields in reader:
            yield DrugRow(
                fields["snomed_ct_code"], fields["name"], fields["generic_name"], fields["brand_name"] or None,
                fields["substance_name"] or None, fields["drug_type"], fields["strength"], fields["dose_form"] or None,
                fields["route_of_administration"] or None, fields["manufacturer"] or None, fields["cdci_type"],
            )


def validate(row: DrugRow) -> DrugRow:
    if (not SCTID.fullmatch(row.snomed_ct_code) or not row.name or not row.generic_name or
        len(row.name) > 255 or len(row.generic_name) > 255 or row.cdci_type not in {"BRAND","GENERIC","SUBSTANCE"}):
        raise ValueError(f"Invalid medicine data for concept {row.snomed_ct_code[:32]}")
    return row


def session_dsn(value: str) -> str:
    url = urlsplit(value.replace("postgresql+asyncpg://", "postgresql://", 1))
    if url.scheme not in {"postgresql", "postgres"} or not url.hostname:
        raise ValueError("CDCI_DATABASE_URL must be a PostgreSQL DSN")
    if url.port == 6543:
        raise ValueError("Use the direct connection or session pooler for the temporary import table")
    options = dict(parse_qsl(url.query))
    if "ssl" in options:
        options.setdefault("sslmode", options.pop("ssl"))
    options.pop("statement_cache_size", None)
    options.pop("prepared_statement_cache_size", None)
    return urlunsplit(url._replace(query=urlencode(options)))


async def import_rows(conn: asyncpg.Connection, rows: Iterator[DrugRow]) -> tuple[int, int]:
    await conn.execute("""
        CREATE TEMP TABLE IF NOT EXISTS cdci_batch(
            snomed_ct_code text,name text,generic_name text,brand_name text,substance_name text,
            drug_type text,strength text,dose_form text,route_of_administration text,manufacturer text,cdci_type text
        ) ON COMMIT DELETE ROWS
    """)
    read = changed = 0
    while batch := list(islice(rows, BATCH_SIZE)):
        for row in batch:
            validate(row)
        unique = {row.snomed_ct_code: row for row in batch}
        async with conn.transaction():
            await conn.copy_records_to_table("cdci_batch", records=unique.values())
            status = await conn.execute(f"""
                INSERT INTO public.drugs(hospital_id,{COLUMNS})
                SELECT NULL,snomed_ct_code,name,generic_name,brand_name,substance_name,
                       drug_type::public.drug_type_enum,strength,dose_form,route_of_administration,manufacturer,cdci_type
                FROM pg_temp.cdci_batch
                ON CONFLICT(snomed_ct_code) DO UPDATE SET {UPDATES},updated_at=now()
                WHERE drugs.hospital_id IS NULL AND ({CURRENT}) IS DISTINCT FROM ({INCOMING})
            """)
        read += len(batch)
        changed += int(status.rsplit(" ", 1)[-1])
    await conn.execute("SELECT public.rx_seed_starter_templates()")
    if changed:
        # Flush GIN's pending entries before measuring or serving an imported release.
        await conn.execute("VACUUM (ANALYZE) public.drugs")
    return read, changed


async def run(options: argparse.Namespace) -> None:
    rows = (validate(row) for row in (sample_rows() if options.sample else package_rows(options.tsv_dir)))
    if options.dry_run:
        print(f"Validated {sum(1 for _ in rows):,} medicine terms.")
        return
    dsn = os.getenv("CDCI_DATABASE_URL") or os.getenv("DATABASE_URL")
    if not dsn:
        raise ValueError("Set CDCI_DATABASE_URL to a migration-owner direct or session-pooler DSN")
    conn = await asyncpg.connect(session_dsn(dsn), statement_cache_size=0)
    try:
        imported, changed = await import_rows(conn, rows)
    finally:
        await conn.close()
    print(f"Read {imported:,} source rows; inserted or updated {changed:,} global concepts.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--tsv-dir", type=Path, default=Path("data/cdci"))
    inputs.add_argument("--sample", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    options = parser.parse_args()
    try:
        asyncio.run(run(options))
    except (asyncpg.PostgresError, OSError, ValueError) as error:
        # Never echo connection parameters.
        if isinstance(error, asyncpg.PostgresError):
            parser.exit(1, f"CDCI import failed (PostgreSQL {error.sqlstate}). Check migration 008 and owner access.\n")
        parser.exit(1, f"CDCI import failed ({type(error).__name__}): {error}\n")


if __name__ == "__main__":
    main()
