"""Dev seed script. Run with: poetry run python scripts/seed.py"""

import asyncio

from app.database import async_session, engine
from app.models import (
    Application,
    ApplicationFile,
    Corporation,
    FileType,
    School,
    User,
    UserType,
)


async def main():
    async with async_session() as session:
        corp_a = Corporation(name="Acme Corp")
        corp_b = Corporation(name="Globex Corp")
        session.add_all([corp_a, corp_b])
        await session.flush()

        school_a1 = School(name="Acme School North", corporation_id=corp_a.id)
        school_a2 = School(name="Acme School South", corporation_id=corp_a.id)
        school_b1 = School(name="Globex School", corporation_id=corp_b.id)
        session.add_all([school_a1, school_a2, school_b1])
        await session.flush()

        app_a1 = Application(name="Acme Loan Application", corporation_id=corp_a.id)
        app_a2 = Application(name="Acme Grant Application", corporation_id=corp_a.id)
        app_b1 = Application(name="Globex Loan Application", corporation_id=corp_b.id)
        session.add_all([app_a1, app_a2, app_b1])
        await session.flush()

        session.add_all(
            [
                ApplicationFile(
                    application_id=app_a1.id,
                    file_type=FileType.IDENTITY,
                    name="passport.pdf",
                    file_path="/uploads/acme/passport.pdf",
                    size=204_800,
                ),
                ApplicationFile(
                    application_id=app_a1.id,
                    file_type=FileType.TRANSPARENT,
                    name="signature.png",
                    file_path="/uploads/acme/signature.png",
                    size=15_360,
                ),
                ApplicationFile(
                    application_id=app_a1.id,
                    file_type=FileType.OTHER,
                    name="cover_letter.docx",
                    file_path="/uploads/acme/cover_letter.docx",
                    size=51_200,
                ),
                ApplicationFile(
                    application_id=app_a2.id,
                    file_type=FileType.IDENTITY,
                    name="drivers_license.pdf",
                    file_path="/uploads/acme/drivers_license.pdf",
                    size=180_224,
                ),
                ApplicationFile(
                    application_id=app_b1.id,
                    file_type=FileType.IDENTITY,
                    name="id_card.pdf",
                    file_path="/uploads/globex/id_card.pdf",
                    size=163_840,
                ),
                ApplicationFile(
                    application_id=app_b1.id,
                    file_type=FileType.OTHER,
                    name="notes.txt",
                    file_path="/uploads/globex/notes.txt",
                    size=1_024,
                ),
            ]
        )

        session.add_all(
            [
                User(name="Alice (Acme corp admin)", user_type=UserType.CORPORATION, corporation_id=corp_a.id),
                User(name="Bob (Acme North school admin)", user_type=UserType.SCHOOL, school_id=school_a1.id),
                User(name="Carol (Acme South school admin)", user_type=UserType.SCHOOL, school_id=school_a2.id),
                User(name="Dave (Globex corp admin)", user_type=UserType.CORPORATION, corporation_id=corp_b.id),
                User(name="Eve (Globex school admin)", user_type=UserType.SCHOOL, school_id=school_b1.id),
                User(name="Frank (entrust, cross-tenant)", user_type=UserType.ENTRUST),
            ]
        )

        await session.commit()

        print("Seeded:")
        print(f"  Corporation {corp_a.id}: {corp_a.name}")
        print(f"  Corporation {corp_b.id}: {corp_b.name}")
        print(f"  School {school_a1.id}: {school_a1.name} (corp {corp_a.id})")
        print(f"  School {school_a2.id}: {school_a2.name} (corp {corp_a.id})")
        print(f"  School {school_b1.id}: {school_b1.name} (corp {corp_b.id})")
        print(f"  Application {app_a1.id}: {app_a1.name} (corp {corp_a.id}) - 3 files (identity, transparent, other)")
        print(f"  Application {app_a2.id}: {app_a2.name} (corp {corp_a.id}) - 1 file (identity)")
        print(f"  Application {app_b1.id}: {app_b1.name} (corp {corp_b.id}) - 2 files (identity, other)")
        print()
        print(f"Try:  curl http://127.0.0.1:8000/applications/{app_a1.id}")
        print("      (should show only the identity + transparent files, not 'other')")

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
