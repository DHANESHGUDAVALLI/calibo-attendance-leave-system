"""Trainer-to-batch assignment contract.

`POST /admin/batches/{batch_id}/assign-trainers` is a set replacement: the
submitted `trainer_ids` become the batch's *active* trainers, removed trainers are
deactivated (never hard-deleted), and repeating a payload creates no duplicate
rows. The Admin UI renders its "assigned" checkboxes from `GET /admin/trainers`
(`assigned_batches`) and its batch table from `GET /admin/batches`
(`trainer_names`), so both read paths are pinned here as well.
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.models.academy import Trainer, TrainerBatch
from app.models.enums import UserRole
from app.models.user import User
from tests.conftest import auth_header
from tests.test_leave_date_bounds import build_fixture


def _make_trainer(db_session: Session, code: str) -> Trainer:
    user = User(
        email=f"{code.lower()}@calibo.ai",
        username=code.lower(),
        password_hash=hash_password("Trainer@123!"),
        role=UserRole.TRAINER,
        is_active=True,
        must_change_password=False,
    )
    db_session.add(user)
    db_session.flush()
    trainer = Trainer(
        user_id=user.id,
        trainer_code=code,
        full_name=f"{code} Trainer",
        mobile_number="9444499999",
    )
    db_session.add(trainer)
    db_session.commit()
    return trainer


def _trainer_by_code(db_session: Session, code: str) -> Trainer:
    db_session.expire_all()
    trainer = db_session.scalar(select(Trainer).where(Trainer.trainer_code == code))
    assert trainer is not None, f"trainer {code} not found"
    return trainer


def _assign(client: TestClient, token: str, batch_id: int, trainer_ids: list[int]):
    return client.post(
        f"/api/v1/admin/batches/{batch_id}/assign-trainers",
        json={"trainer_ids": trainer_ids},
        headers=auth_header(token),
    )


def _links(db_session: Session, batch_id: int) -> list[TrainerBatch]:
    db_session.expire_all()
    return list(
        db_session.scalars(select(TrainerBatch).where(TrainerBatch.batch_id == batch_id)).all()
    )


def _active_ids(links: list[TrainerBatch]) -> list[int]:
    return sorted(link.trainer_id for link in links if link.is_active)


def test_admin_assigns_multiple_trainers_in_one_call(client, db_session):
    fx = build_fixture(db_session, client, code="BTA")
    first = _trainer_by_code(db_session, "TRN-BTA")
    second = _make_trainer(db_session, "TRN-BTA2")

    res = _assign(client, fx.admin_token, fx.batch.id, [first.id, second.id])

    assert res.status_code == 200, res.text
    assert sorted(res.json()["trainer_names"]) == sorted([first.full_name, second.full_name])
    links = _links(db_session, fx.batch.id)
    assert _active_ids(links) == sorted([first.id, second.id])
    assert len(links) == 2


def test_repeated_payload_creates_no_duplicate_assignments(client, db_session):
    fx = build_fixture(db_session, client, code="BTB")
    first = _trainer_by_code(db_session, "TRN-BTB")
    second = _make_trainer(db_session, "TRN-BTB2")
    payload = [first.id, second.id]

    for _ in range(3):
        res = _assign(client, fx.admin_token, fx.batch.id, payload)
        assert res.status_code == 200, res.text

    links = _links(db_session, fx.batch.id)
    assert len(links) == 2
    assert _active_ids(links) == sorted(payload)


def test_duplicate_ids_inside_payload_are_collapsed(client, db_session):
    fx = build_fixture(db_session, client, code="BTH")
    first = _trainer_by_code(db_session, "TRN-BTH")
    second = _make_trainer(db_session, "TRN-BTH2")

    res = _assign(
        client,
        fx.admin_token,
        fx.batch.id,
        [first.id, first.id, second.id, second.id],
    )

    assert res.status_code == 200, res.text
    links = _links(db_session, fx.batch.id)
    assert len(links) == 2
    assert _active_ids(links) == sorted([first.id, second.id])


def test_removing_a_trainer_deactivates_the_link_without_hard_delete(client, db_session):
    fx = build_fixture(db_session, client, code="BTC")
    first = _trainer_by_code(db_session, "TRN-BTC")
    second = _make_trainer(db_session, "TRN-BTC2")
    assert _assign(client, fx.admin_token, fx.batch.id, [first.id, second.id]).status_code == 200

    res = _assign(client, fx.admin_token, fx.batch.id, [second.id])

    assert res.status_code == 200, res.text
    assert res.json()["trainer_names"] == [second.full_name]
    links = _links(db_session, fx.batch.id)
    assert len(links) == 2, "historical trainer links must be preserved"
    assert _active_ids(links) == [second.id]
    removed = next(link for link in links if link.trainer_id == first.id)
    assert removed.is_active is False


def test_empty_payload_unassigns_every_trainer(client, db_session):
    fx = build_fixture(db_session, client, code="BTD")
    first = _trainer_by_code(db_session, "TRN-BTD")

    res = _assign(client, fx.admin_token, fx.batch.id, [])

    assert res.status_code == 200, res.text
    assert res.json()["trainer_names"] == []
    links = _links(db_session, fx.batch.id)
    assert len(links) == 1
    assert links[0].trainer_id == first.id
    assert links[0].is_active is False


def test_unknown_trainer_is_rejected(client, db_session):
    fx = build_fixture(db_session, client, code="BTE")
    first = _trainer_by_code(db_session, "TRN-BTE")

    res = _assign(client, fx.admin_token, fx.batch.id, [first.id, 999_999])

    assert res.status_code == 404
    assert res.json()["detail"] == "Trainer 999999 not found."
    # The shared test session is not rolled back by the app's get_db() override.
    db_session.rollback()


def test_unknown_batch_is_rejected(client, db_session):
    fx = build_fixture(db_session, client, code="BTI")
    first = _trainer_by_code(db_session, "TRN-BTI")

    res = _assign(client, fx.admin_token, 999_999, [first.id])

    assert res.status_code == 404
    assert res.json()["detail"] == "Batch not found."


@pytest.mark.parametrize("who", ["trainer", "learner"])
def test_non_admin_roles_cannot_assign_trainers(client, db_session, who):
    code = f"BTJ{who[:1].upper()}"
    fx = build_fixture(db_session, client, code=code)
    first = _trainer_by_code(db_session, f"TRN-{code}")
    token = fx.trainer_token if who == "trainer" else fx.learner_token

    res = _assign(client, token, fx.batch.id, [first.id])

    assert res.status_code == 403
    links = _links(db_session, fx.batch.id)
    assert _active_ids(links) == [first.id]


def test_assign_trainers_requires_authentication(client, db_session):
    fx = build_fixture(db_session, client, code="BTK")

    res = client.post(
        f"/api/v1/admin/batches/{fx.batch.id}/assign-trainers",
        json={"trainer_ids": []},
    )

    assert res.status_code == 401


def test_batch_and_trainer_listings_expose_active_assignments(client, db_session):
    fx = build_fixture(db_session, client, code="BTG")
    first = _trainer_by_code(db_session, "TRN-BTG")
    second = _make_trainer(db_session, "TRN-BTG2")
    assert _assign(client, fx.admin_token, fx.batch.id, [first.id, second.id]).status_code == 200

    batches = client.get("/api/v1/admin/batches", headers=auth_header(fx.admin_token)).json()
    batch_row = next(b for b in batches if b["id"] == fx.batch.id)
    assert sorted(batch_row["trainer_names"]) == sorted([first.full_name, second.full_name])

    trainers = client.get("/api/v1/admin/trainers", headers=auth_header(fx.admin_token)).json()
    by_id = {t["id"]: t for t in trainers}
    assert [b["id"] for b in by_id[first.id]["assigned_batches"]] == [fx.batch.id]
    assert [b["id"] for b in by_id[second.id]["assigned_batches"]] == [fx.batch.id]

    # After removing one trainer both read paths reflect only the active set.
    assert _assign(client, fx.admin_token, fx.batch.id, [second.id]).status_code == 200

    batches = client.get("/api/v1/admin/batches", headers=auth_header(fx.admin_token)).json()
    batch_row = next(b for b in batches if b["id"] == fx.batch.id)
    assert batch_row["trainer_names"] == [second.full_name]

    trainers = client.get("/api/v1/admin/trainers", headers=auth_header(fx.admin_token)).json()
    by_id = {t["id"]: t for t in trainers}
    assert by_id[first.id]["assigned_batches"] == []
    assert [b["id"] for b in by_id[second.id]["assigned_batches"]] == [fx.batch.id]
