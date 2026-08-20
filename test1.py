import asyncio
from sqlalchemy import select, delete
from core.database import AsyncSessionLocal, engine
from models.tenant import Tenant
from models.user import User
from models.client import Client
from models.service import Service
from models.appointment import Appointment


async def clean_test_data():
    print("=" * 65)
    print("[CLEANUP] REMOVING ALL TEST-GENERATED DATA FROM DATABASE")
    print("=" * 65)

    async with AsyncSessionLocal() as session:
        # 1. Identify test tenants (any tenant created during testing)
        stmt_test_tenants = select(Tenant).where(
            Tenant.slug.not_in(["glow-salon", "zen-spa", "zenith-yoga"])
        )
        res = await session.execute(stmt_test_tenants)
        test_tenants = res.scalars().all()

        deleted_tenants_count = len(test_tenants)
        test_tenant_ids = [t.id for t in test_tenants]

        if test_tenant_ids:
            print(f"[*] Found {deleted_tenants_count} test tenant(s) to remove:")
            for t in test_tenants:
                print(f"    - {t.name} (slug: {t.slug}, id: {t.id})")

            # Cascade delete test records
            await session.execute(
                delete(Appointment).where(Appointment.tenant_id.in_(test_tenant_ids))
            )
            await session.execute(
                delete(Service).where(Service.tenant_id.in_(test_tenant_ids))
            )
            await session.execute(
                delete(Client).where(Client.tenant_id.in_(test_tenant_ids))
            )
            await session.execute(
                delete(User).where(User.tenant_id.in_(test_tenant_ids))
            )
            await session.execute(
                delete(Tenant).where(Tenant.id.in_(test_tenant_ids))
            )
            await session.commit()
            print(f"[+] Successfully deleted {deleted_tenants_count} test tenant(s) and all their associated records.")
        else:
            print("[*] No extra test tenants found.")

        # 2. Also remove any stray test users whose email starts with test_, dup_, login_, rbac_
        all_users = (await session.execute(select(User))).scalars().all()
        stray_users = [
            u for u in all_users
            if any(u.email.startswith(prefix) for prefix in ["test_", "dup_", "login_", "rbac_"])
        ]

        if stray_users:
            print(f"[*] Removing {len(stray_users)} stray test user(s)...")
            stray_ids = [u.id for u in stray_users]
            await session.execute(delete(User).where(User.id.in_(stray_ids)))
            await session.commit()
            print(f"[+] Removed {len(stray_users)} stray test user(s).")

        # 3. Query and display remaining clean database state
        print("\n" + "=" * 65)
        print("[STATUS] CURRENT CLEAN DATABASE STATE")
        print("=" * 65)

        tenants = (await session.execute(select(Tenant).order_by(Tenant.name))).scalars().all()
        users = (await session.execute(select(User).order_by(User.full_name))).scalars().all()
        clients = (await session.execute(select(Client))).scalars().all()
        services = (await session.execute(select(Service))).scalars().all()
        appointments = (await session.execute(select(Appointment))).scalars().all()

        print(f"-> Total Tenants:      {len(tenants)}")
        for t in tenants:
            print(f"    * {t.name} (slug: {t.slug})")

        print(f"-> Total Users:        {len(users)}")
        for u in users:
            print(f"    * {u.full_name} <{u.email}> [Role: {u.role.value}]")

        print(f"-> Total Clients:      {len(clients)}")
        print(f"-> Total Services:     {len(services)}")
        print(f"-> Total Appointments: {len(appointments)}")
        print("=" * 65)
        print("[+] Cleanup complete! Only clean seed data remains.")
        print("=" * 65)

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(clean_test_data())
