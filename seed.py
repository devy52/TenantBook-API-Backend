import asyncio
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import delete
from core.database import AsyncSessionLocal, engine
from core.security import hash_password
from models.tenant import Tenant
from models.user import User, UserRole
from models.client import Client
from models.service import Service
from models.appointment import Appointment, AppointmentStatus


async def seed_database():
    print("[*] Starting database seeding...")
    default_password = "Password123!"
    hashed_pwd = hash_password(default_password)

    async with AsyncSessionLocal() as session:
        # ── 1. Clean existing records (in reverse dependency order) ───────────
        print("[*] Cleaning existing data...")
        await session.execute(delete(Appointment))
        await session.execute(delete(Service))
        await session.execute(delete(Client))
        await session.execute(delete(User))
        await session.execute(delete(Tenant))
        await session.commit()

        # ── 2. Create Tenant 1: Glow Hair Salon ──────────────────────────────
        print("[*] Creating Tenant 1: Glow Hair Salon...")
        tenant_1 = Tenant(
            id=uuid.uuid4(),
            name="Glow Hair Salon",
            slug="glow-salon",
            plan="pro",
            is_active=True,
        )
        session.add(tenant_1)
        await session.flush()

        # Users for Tenant 1
        user_1_owner = User(
            tenant_id=tenant_1.id,
            email="owner@glowsalon.com",
            hashed_password=hashed_pwd,
            full_name="Alice Glow",
            role=UserRole.OWNER,
            is_active=True,
        )
        user_1_staff = User(
            tenant_id=tenant_1.id,
            email="staff@glowsalon.com",
            hashed_password=hashed_pwd,
            full_name="Bob Cutter",
            role=UserRole.STAFF,
            is_active=True,
        )
        session.add_all([user_1_owner, user_1_staff])
        await session.flush()

        # Clients for Tenant 1
        client_1_a = Client(
            tenant_id=tenant_1.id,
            name="Emma Watson",
            phone="+1-555-0101",
            email="emma@example.com",
        )
        client_1_b = Client(
            tenant_id=tenant_1.id,
            name="Liam Neeson",
            phone="+1-555-0102",
            email="liam@example.com",
        )
        session.add_all([client_1_a, client_1_b])
        await session.flush()

        # Services for Tenant 1
        service_1_haircut = Service(
            tenant_id=tenant_1.id,
            name="Haircut & Styling",
            description="Precision haircut, wash, and blow dry styling.",
            price=Decimal("60.00"),
            duration=45,
            is_active=True,
        )
        service_1_color = Service(
            tenant_id=tenant_1.id,
            name="Balayage & Color",
            description="Full custom hair coloring and gloss treatment.",
            price=Decimal("135.00"),
            duration=90,
            is_active=True,
        )
        session.add_all([service_1_haircut, service_1_color])
        await session.flush()

        # Appointments for Tenant 1
        now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
        appt_1_a = Appointment(
            tenant_id=tenant_1.id,
            client_id=client_1_a.id,
            service_id=service_1_haircut.id,
            user_id=user_1_staff.id,
            start_time=now + timedelta(days=1, hours=10),
            end_time=now + timedelta(days=1, hours=10, minutes=45),
            status=AppointmentStatus.CONFIRMED,
            notes="Client prefers scissors only.",
        )
        appt_1_b = Appointment(
            tenant_id=tenant_1.id,
            client_id=client_1_b.id,
            service_id=service_1_color.id,
            user_id=user_1_staff.id,
            start_time=now + timedelta(days=2, hours=14),
            end_time=now + timedelta(days=2, hours=15, minutes=30),
            status=AppointmentStatus.PENDING,
            notes="First time color consultation.",
        )
        session.add_all([appt_1_a, appt_1_b])

        # ── 3. Create Tenant 2: Zen Wellness Spa ─────────────────────────────
        print("[*] Creating Tenant 2: Zen Wellness Spa...")
        tenant_2 = Tenant(
            id=uuid.uuid4(),
            name="Zen Wellness Spa",
            slug="zen-spa",
            plan="enterprise",
            is_active=True,
        )
        session.add(tenant_2)
        await session.flush()

        # Users for Tenant 2
        user_2_owner = User(
            tenant_id=tenant_2.id,
            email="owner@zenspa.com",
            hashed_password=hashed_pwd,
            full_name="Zara Zen",
            role=UserRole.OWNER,
            is_active=True,
        )
        user_2_staff = User(
            tenant_id=tenant_2.id,
            email="staff@zenspa.com",
            hashed_password=hashed_pwd,
            full_name="Mike Masseuse",
            role=UserRole.STAFF,
            is_active=True,
        )
        session.add_all([user_2_owner, user_2_staff])
        await session.flush()

        # Clients for Tenant 2
        client_2_a = Client(
            tenant_id=tenant_2.id,
            name="Sophia Loren",
            phone="+1-555-0201",
            email="sophia@example.com",
        )
        client_2_b = Client(
            tenant_id=tenant_2.id,
            name="David Beckham",
            phone="+1-555-0202",
            email="david@example.com",
        )
        session.add_all([client_2_a, client_2_b])
        await session.flush()

        # Services for Tenant 2
        service_2_massage = Service(
            tenant_id=tenant_2.id,
            name="Deep Tissue Massage",
            description="Therapeutic muscle recovery with organic essential oils.",
            price=Decimal("95.00"),
            duration=60,
            is_active=True,
        )
        service_2_facial = Service(
            tenant_id=tenant_2.id,
            name="Aromatherapy Facial",
            description="Gentle exfoliating facial with herbal hydration mask.",
            price=Decimal("80.00"),
            duration=50,
            is_active=True,
        )
        session.add_all([service_2_massage, service_2_facial])
        await session.flush()

        # Appointments for Tenant 2
        appt_2_a = Appointment(
            tenant_id=tenant_2.id,
            client_id=client_2_a.id,
            service_id=service_2_massage.id,
            user_id=user_2_staff.id,
            start_time=now + timedelta(days=1, hours=11),
            end_time=now + timedelta(days=1, hours=12),
            status=AppointmentStatus.COMPLETED,
            notes="Focus on lower back tension.",
        )
        appt_2_b = Appointment(
            tenant_id=tenant_2.id,
            client_id=client_2_b.id,
            service_id=service_2_facial.id,
            user_id=user_2_staff.id,
            start_time=now + timedelta(days=3, hours=16),
            end_time=now + timedelta(days=3, hours=16, minutes=50),
            status=AppointmentStatus.CONFIRMED,
            notes="Sensitive skin.",
        )
        session.add_all([appt_2_a, appt_2_b])

        # ── 4. Commit all data ───────────────────────────────────────────────
        await session.commit()

        print("\n" + "=" * 60)
        print("[SUCCESS] DATABASE SEEDED SUCCESSFULLY!")
        print("=" * 60)
        print(f"Default Password for all users: {default_password}\n")
        print(f"Tenant 1: {tenant_1.name} (UUID: {tenant_1.id})")
        print(f"  - Owner: {user_1_owner.email} ({user_1_owner.full_name})")
        print(f"  - Staff: {user_1_staff.email} ({user_1_staff.full_name})")
        print(f"  - Services: {service_1_haircut.name} (${service_1_haircut.price}), {service_1_color.name} (${service_1_color.price})")
        print(f"  - Appointments: 2 created\n")
        print(f"Tenant 2: {tenant_2.name} (UUID: {tenant_2.id})")
        print(f"  - Owner: {user_2_owner.email} ({user_2_owner.full_name})")
        print(f"  - Staff: {user_2_staff.email} ({user_2_staff.full_name})")
        print(f"  - Services: {service_2_massage.name} (${service_2_massage.price}), {service_2_facial.name} (${service_2_facial.price})")
        print(f"  - Appointments: 2 created")
        print("=" * 60)

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(seed_database())
