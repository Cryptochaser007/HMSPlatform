"""Seed synthetic inventory for explicitly selected pilot hospitals after migration 009."""

import argparse
import asyncio
import os
from itertools import islice
from uuid import UUID

import asyncpg
from import_cdci_drugs import sample_rows, session_dsn

BATCH_PREFIX = "PILOT-009-"
MEDICINE_COUNT = 25


async def seed(conn: asyncpg.Connection, hospital_id: UUID | None) -> tuple[int, int]:
    codes = [row.snomed_ct_code for row in islice(
        (row for row in sample_rows() if row.cdci_type == "GENERIC"), MEDICINE_COUNT,
    )]
    async with conn.transaction():
        medicines = await conn.fetch("""
            SELECT id, snomed_ct_code FROM public.drugs
            WHERE hospital_id IS NULL AND is_active AND NOT is_deleted AND snomed_ct_code = ANY($1::text[])
            ORDER BY id
        """, codes)
        if len(medicines) != MEDICINE_COUNT:
            raise ValueError("Install the CDCI sample or full catalog before seeding pilot stock")
        hospitals = await conn.fetch("""
            SELECT id FROM public.hospitals
            WHERE is_active AND NOT is_deleted AND ($1::uuid IS NULL OR id = $1)
            ORDER BY id FOR UPDATE
        """, hospital_id)
        if not hospitals:
            raise ValueError("No eligible pilot hospitals found")
        inserted = 0
        for hospital in hospitals:
            for medicine in medicines:
                batch = BATCH_PREFIX + medicine["snomed_ct_code"]
                await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended($1, 0))",
                                   f'stock-batch:{hospital["id"]}:{medicine["id"]}:{batch}')
                result = await conn.execute("""
                    INSERT INTO public.drug_inventory
                        (hospital_id, drug_id, batch_number, expiry_date, quantity_in_stock, unit_price, mrp,
                         gst_percentage, location)
                    SELECT $1, $2, $3::text, CURRENT_DATE + 365, 50, 2.00, 3.00, 0, 'Synthetic pilot stock'
                    WHERE NOT EXISTS (
                        SELECT 1 FROM public.drug_inventory WHERE hospital_id=$1 AND drug_id=$2 AND batch_number=$3::text
                    )
                """, hospital["id"], medicine["id"], batch)
                inserted += int(result.rsplit(" ", 1)[-1])
            await conn.execute("""
                UPDATE public.hospitals SET has_inhouse_pharmacy=TRUE, updated_at=now()
                WHERE id=$1 AND NOT has_inhouse_pharmacy
            """, hospital["id"])
    return len(hospitals), inserted


async def run(hospital_id: UUID | None) -> None:
    dsn = os.environ.get("PILOT_INVENTORY_DATABASE_URL")
    if not dsn:
        raise ValueError("Set PILOT_INVENTORY_DATABASE_URL for the intended pilot database")
    conn = await asyncpg.connect(session_dsn(dsn), statement_cache_size=0)
    try:
        count, inserted = await seed(conn, hospital_id)
        print(f"Pilot hospitals: {count}. New synthetic inventory batches: {inserted}.")
    finally:
        await conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--hospital-id", type=UUID)
    target.add_argument("--all-hospitals", action="store_true")
    args = parser.parse_args()
    try:
        asyncio.run(run(args.hospital_id))
    except (ValueError, OSError, asyncpg.PostgresError) as error:
        parser.exit(1, f"Pilot inventory seeding failed ({type(error).__name__}). Check the target and its migrations.\n")


if __name__ == "__main__":
    main()
