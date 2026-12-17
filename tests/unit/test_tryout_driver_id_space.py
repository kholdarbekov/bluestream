"""Regressions for the DeliveryPerson.id vs User.id confusion in try-out tasks.

Production symptom: the admin try-out drawer's Tasks tab rendered CUSTOMER names
in the Driver column, because the admin UI posts a ``delivery_persons.id`` into
``tryout_tasks.assigned_driver_user_id`` -- a column FK'd to ``users.id``.

Every existing try-out test misses this because none of them make the two id
spaces diverge: the shared ``delivery_driver`` fixture is a bare ``User`` with no
``DeliveryPerson`` row at all, so ``DeliveryPerson.id`` and ``DeliveryPerson.user_id``
can never disagree. The fixtures below deliberately reproduce the production
shape -- a driver whose ``DeliveryPerson.id`` collides with a *different*,
customer-owned ``users.id``.

These tests must not lean on the FK constraint: the suite runs SQLite with
foreign keys OFF, so a bad id is accepted by the database either way. They
assert on the serializer contract and on the service's own validation instead.
"""

from datetime import UTC, datetime

import pytest
from flask_jwt_extended import create_access_token

from business_app.models.delivery import DeliveryPerson
from business_app.models.user import User
from business_app.services.tryout_service import TryoutService
from business_app.utils.exceptions import ValidationError
from shared.enums import TryoutTaskStatus, UserRole, UserStatus, UserType
from business_app.utils.password_security import hash_password


def _admin_headers(app, user_id: int) -> dict:
    with app.app_context():
        token = create_access_token(identity=str(user_id), additional_claims={'role': 'admin'})
    return {'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'}


@pytest.fixture
def diverged_driver(db):
    """A driver whose DeliveryPerson.id != DeliveryPerson.user_id, with a CUSTOMER
    sitting on the users.id that equals that DeliveryPerson.id.

    This is the production shape (prod had delivery_persons.id=7 -> user_id=175,
    while users.id=7 was a customer). Without this divergence the bug is invisible.
    """
    decoy = User(
        email='decoy.customer@example.com',
        phone='+998900000101',
        password_hash=hash_password('CustomerPassword123!'),
        first_name='Decoy',
        last_name='Customer',
        user_type=UserType.INDIVIDUAL,
        role=UserRole.CUSTOMER,
        is_verified=True,
        created_at=datetime.now(UTC),
    )
    db.session.add(decoy)

    driver_user = User(
        email='diverged.driver@example.com',
        phone='+998900000102',
        password_hash=hash_password('DriverPassword123!'),
        first_name='Diverged',
        last_name='Driver',
        user_type=UserType.STAFF,
        role=UserRole.DELIVERY_DRIVER,
        is_verified=True,
        created_at=datetime.now(UTC),
    )
    db.session.add(driver_user)
    db.session.flush()

    person = DeliveryPerson(
        user_id=driver_user.id,
        full_name='Diverged Driver',
        phone='+998900000102',
        is_active=True,
        is_available=True,
    )
    db.session.add(person)
    db.session.commit()

    assert person.id != person.user_id, 'fixture must diverge the two id spaces'
    return {'person': person, 'driver_user': driver_user, 'decoy': decoy}


def test_delivery_personnel_endpoint_publishes_user_id(client, app, admin_user, diverged_driver):
    """The admin driver-picker endpoint must publish the users.id to assign by.

    Fails today: serialize_delivery_person_admin emits only `id`
    (= delivery_persons.id), so the UI's `driver.user_id || driver.id` fallback
    always ships the wrong id space.
    """
    response = client.get(
        '/api/v1/admin/delivery-personnel',
        headers=_admin_headers(app, admin_user.id),
    )

    assert response.status_code == 200
    items = response.get_json()['data']['items']
    assert items, 'expected the seeded delivery person in the payload'

    row = next(item for item in items if item['id'] == diverged_driver['person'].id)
    assert row['user_id'] == diverged_driver['person'].user_id


def test_delivery_personnel_says_who_can_be_assigned(client, app, admin_user, db):
    """`can_be_assigned` is the active-driver rule: the role, the account and the profile together. The profile's own
    `is_active` says nothing about the other two. Everyone stays in the list, so past try-outs can be filtered."""
    people = {
        'active': (UserRole.DELIVERY_DRIVER, [], UserStatus.ACTIVE, True),
        'driver by staff_roles only': (UserRole.OPERATOR, ['delivery_driver'], UserStatus.ACTIVE, True),
        'profile inactive': (UserRole.DELIVERY_DRIVER, [], UserStatus.ACTIVE, False),
        'account inactive': (UserRole.DELIVERY_DRIVER, [], UserStatus.INACTIVE, True),
        'role lost': (UserRole.CUSTOMER, [], UserStatus.ACTIVE, True),
    }
    for number, (name, (role, staff_roles, status, profile_active)) in enumerate(people.items()):
        phone = f'+99890000012{number}'
        user = User(
            phone=phone,
            password_hash=hash_password('DriverPassword123!'),
            first_name=name,
            role=role,
            staff_roles=staff_roles,
            status=status,
            is_verified=True,
        )
        db.session.add(user)
        db.session.flush()
        db.session.add(DeliveryPerson(user_id=user.id, full_name=name, phone=phone, is_active=profile_active))
    db.session.commit()

    response = client.get('/api/v1/admin/delivery-personnel', headers=_admin_headers(app, admin_user.id))

    assert response.status_code == 200
    items = response.get_json()['data']['items']
    assert {item['full_name']: (item['is_active'], item['can_be_assigned']) for item in items} == {
        'active': (True, True),
        'driver by staff_roles only': (True, True),
        'profile inactive': (False, False),
        'account inactive': (True, False),
        'role lost': (True, False),
    }


def test_assign_task_rejects_a_non_driver_user_id(client, app, admin_user, db, diverged_driver, sample_product):
    """Assigning a delivery_persons.id that resolves to a customer must 400, not persist.

    This is the exact production write: the UI sent delivery_persons.id=7 and the
    backend stored it, so the Tasks tab rendered users.id=7 -- a customer.
    """
    tryout = TryoutService.create_tryout(
        {
            'trial_contact': {'first_name': 'Trial', 'phone': '+998900000103'},
            'address': {'full_address': 'Some address'},
            'items': [{'product_id': sample_product.id, 'quantity': 1}],
        },
        admin_user.id,
    )
    task = tryout.tasks[0]
    decoy_id = diverged_driver['decoy'].id

    response = client.put(
        f'/api/v1/admin/tryout-tasks/{task.id}/assign',
        headers=_admin_headers(app, admin_user.id),
        json={'assigned_driver_user_id': decoy_id},
    )

    assert response.status_code == 400
    db.session.expire_all()
    assert TryoutService._load_task(task.id).assigned_driver_user_id != decoy_id


def test_assign_task_accepts_a_real_driver_user_id(client, app, admin_user, db, diverged_driver, sample_product):
    """The corrected id space must still work end to end."""
    tryout = TryoutService.create_tryout(
        {
            'trial_contact': {'first_name': 'Trial', 'phone': '+998900000104'},
            'address': {'full_address': 'Some address'},
            'items': [{'product_id': sample_product.id, 'quantity': 1}],
        },
        admin_user.id,
    )
    task = tryout.tasks[0]
    driver_user_id = diverged_driver['person'].user_id

    response = client.put(
        f'/api/v1/admin/tryout-tasks/{task.id}/assign',
        headers=_admin_headers(app, admin_user.id),
        json={'assigned_driver_user_id': driver_user_id},
    )

    assert response.status_code == 200
    db.session.expire_all()
    assert TryoutService._load_task(task.id).assigned_driver_user_id == driver_user_id


def test_admin_who_is_not_a_driver_is_never_written_in_as_the_driver(
    app, admin_user, db, sample_product
):
    """An admin completing a handoff must not become the assigned driver.

    The `or actor_user_id` fallbacks silently assigned the acting admin, which
    left the auto-created pickup task pointing at a non-driver -- invisible to
    every driver in the staff bot AND excluded from the open pool, because the
    pool only widens to `assigned_driver_user_id IS NULL`.
    """
    tryout = TryoutService.create_tryout(
        {
            'trial_contact': {'first_name': 'Trial', 'phone': '+998900000105'},
            'address': {'full_address': 'Some address'},
            'items': [{'product_id': sample_product.id, 'quantity': 1}],
            'complete_handoff': True,
        },
        admin_user.id,
    )

    for task in tryout.tasks:
        assert task.assigned_driver_user_id != admin_user.id, (
            f'{task.task_type} task was assigned to the acting admin'
        )

    pickup = next((t for t in tryout.tasks if t.task_type.value == 'pickup'), None)
    if pickup is not None:
        assert pickup.assigned_driver_user_id is None
        assert pickup.status == TryoutTaskStatus.OPEN, 'unassigned pickup must stay in the driver pool'


def test_driver_creating_a_tryout_is_still_auto_assigned(app, db, diverged_driver, sample_product):
    """The staff-bot flow depends on the actor fallback when the actor IS a driver.

    Pins the half of the fallback that must survive the fix.
    """
    driver_user = diverged_driver['driver_user']

    tryout = TryoutService.create_tryout(
        {
            'trial_contact': {'first_name': 'Trial', 'phone': '+998900000106'},
            'address': {'full_address': 'Some address'},
            'items': [{'product_id': sample_product.id, 'quantity': 1}],
            'complete_handoff': True,
        },
        driver_user.id,
        source='driver',
    )

    handoff = next(t for t in tryout.tasks if t.task_type.value == 'handoff')
    assert handoff.assigned_driver_user_id == driver_user.id


def test_staff_create_survives_a_driver_with_no_delivery_profile(client, app, db, delivery_driver, sample_product):
    """A `delivery_driver` with no DeliveryPerson row must not 400 the staff create.

    `require_staff_roles` lets them through (assert_delivery_person_active is a
    no-op without a profile), so the try-out create must degrade to an unassigned
    task in the open pool rather than rejecting the request outright.
    """
    with app.app_context():
        token = create_access_token(identity=str(delivery_driver.id))
    headers = {'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'}

    response = client.post(
        '/api/v1/staff/tryouts',
        headers=headers,
        json={
            'trial_contact': {'first_name': 'Trial', 'phone': '+998900000108'},
            'address': {'full_address': 'Some address'},
            'items': [{'product_id': sample_product.id, 'quantity': 1}],
        },
    )

    assert response.status_code == 201, response.get_json()


def test_a_legacy_corrupt_task_can_still_be_completed(app, admin_user, db, diverged_driver, sample_product):
    """Already-persisted bad ids must not become an outage.

    Validation belongs at the inbound boundary. Re-validating a row that the old
    code already wrote would make every legacy-corrupt task un-completable, which
    is strictly worse than the display bug it came from.
    """
    tryout = TryoutService.create_tryout(
        {
            'trial_contact': {'first_name': 'Trial', 'phone': '+998900000109'},
            'address': {'full_address': 'Some address'},
            'items': [{'product_id': sample_product.id, 'quantity': 1}],
        },
        admin_user.id,
    )
    task = tryout.tasks[0]

    # Simulate what the buggy admin UI persisted: a customer's users.id.
    task.assigned_driver_user_id = diverged_driver['decoy'].id
    db.session.commit()

    TryoutService.complete_handoff_task(task.id, admin_user.id)

    reloaded = TryoutService._load_task(task.id)
    assert reloaded.status == TryoutTaskStatus.COMPLETED
    assert reloaded.assigned_driver_user_id != diverged_driver['decoy'].id


def test_create_tryout_rejects_a_non_driver_assigned_driver(app, admin_user, db, diverged_driver, sample_product):
    """The create path must reject the wrong id space too, not just /assign."""
    with pytest.raises(ValidationError):
        TryoutService.create_tryout(
            {
                'trial_contact': {'first_name': 'Trial', 'phone': '+998900000107'},
                'address': {'full_address': 'Some address'},
                'items': [{'product_id': sample_product.id, 'quantity': 1}],
                'assigned_driver_user_id': diverged_driver['decoy'].id,
            },
            admin_user.id,
        )


# ---------------------------------------------------------------------------
# A deactivated driver: kept where he is, never newly named
# ---------------------------------------------------------------------------


def _form(product_id, phone, *, quantity=1, **fields):
    """The Try-outs page's form, as `normalizeTryoutFormValues` posts it on a create and on every save of an edit."""
    return {
        'trial_contact': {'first_name': 'Trial', 'phone': phone, 'preferred_language': 'uz'},
        'address': {'label': 'Try-out', 'full_address': 'Some address', 'city': 'Tashkent', 'is_default': True},
        'items': [{'product_id': product_id, 'quantity': quantity}],
        'complete_handoff': False,
        **fields,
    }


def _deactivate(db, diverged_driver):
    diverged_driver['person'].is_active = False
    db.session.commit()


def test_resaving_a_tryout_keeps_its_deactivated_driver(client, app, admin_user, db, diverged_driver, sample_product):
    """The edit form re-sends the driver on every save, so a try-out of a deactivated driver must stay editable."""
    driver_user_id = diverged_driver['person'].user_id
    form = _form(sample_product.id, '+998900000110', assigned_driver_user_id=driver_user_id)
    tryout_id = TryoutService.create_tryout(form, admin_user.id).id
    _deactivate(db, diverged_driver)

    response = client.put(
        f'/api/v1/admin/tryouts/{tryout_id}',
        headers=_admin_headers(app, admin_user.id),
        json={**form, 'notes': 'Call before coming'},
    )

    assert response.status_code == 200, response.get_json()
    db.session.expire_all()
    tryout = TryoutService._load_tryout(tryout_id)
    assert tryout.notes == 'Call before coming'
    assert [(task.status, task.assigned_driver_user_id) for task in tryout.tasks] == [
        (TryoutTaskStatus.ASSIGNED, driver_user_id)
    ]


@pytest.mark.parametrize('door', ['assign', 'edit'])
def test_a_deactivated_driver_cannot_be_newly_assigned(
    client, app, admin_user, db, diverged_driver, sample_product, door
):
    """Naming him on a task that is not his is a new assignment: refused, as a delivery's is."""
    driver_user_id = diverged_driver['person'].user_id
    form = _form(sample_product.id, '+998900000111')
    tryout = TryoutService.create_tryout(form, admin_user.id)
    tryout_id, task_id = tryout.id, tryout.tasks[0].id
    _deactivate(db, diverged_driver)
    headers = _admin_headers(app, admin_user.id)

    if door == 'assign':
        response = client.put(
            f'/api/v1/admin/tryout-tasks/{task_id}/assign',
            headers=headers,
            json={'assigned_driver_user_id': driver_user_id},
        )
    else:
        response = client.put(
            f'/api/v1/admin/tryouts/{tryout_id}',
            headers=headers,
            json={**form, 'assigned_driver_user_id': driver_user_id},
        )

    assert (response.status_code, response.get_json().get('error_code')) == (404, 'STAFF_DRIVER_NOT_FOUND')
    db.session.expire_all()
    task = TryoutService._load_task(task_id)
    assert (task.status, task.assigned_driver_user_id) == (TryoutTaskStatus.OPEN, None)


def test_a_part_pickup_the_office_records_keeps_the_task_in_the_pool(client, app, admin_user, db, sample_product):
    """The office books 1 of 2 bottles on a pickup nobody took. An admin does not drive, so the task still has no
    driver: it stays `open`, never `assigned` to nobody."""
    sample_product.tracks_returnable_bottles = True
    sample_product.returnable_bottles_per_unit = 1
    db.session.commit()
    form = _form(sample_product.id, '+998900000112', quantity=2, complete_handoff=True)
    tryout = TryoutService.create_tryout(form, admin_user.id)
    (pickup,) = [task for task in tryout.tasks if task.task_type.value == 'pickup']
    pickup_id = pickup.id

    response = client.post(
        f'/api/v1/admin/tryout-tasks/{pickup_id}/complete',
        headers=_admin_headers(app, admin_user.id),
        json={'pickups': [{'product_id': sample_product.id, 'units': 1}]},
    )

    assert response.status_code == 200, response.get_json()
    assert response.get_json()['data']['tryout']['outstanding_bottles_total'] == 1.0
    db.session.expire_all()
    task = TryoutService._load_task(pickup_id)
    assert (task.status, task.assigned_driver_user_id) == (TryoutTaskStatus.OPEN, None)


@pytest.mark.parametrize('pickup_is', ['in_the_pool', 'with_someone_else'])
def test_a_note_is_saved_after_the_driver_of_the_finished_handoff_left(
    client, app, admin_user, db, diverged_driver, delivery_driver, sample_product, pickup_is
):
    """He handed the bottles over and was deactivated; the pickup is not his any more. The page fills its driver field
    from `open_task_driver`, the driver a save is compared with, so saving only a note names nobody new: it is saved
    and the pickup stays where it is. The items are fixed by now and the page does not send them."""
    sample_product.tracks_returnable_bottles = True
    sample_product.returnable_bottles_per_unit = 1
    db.session.commit()
    left_user_id = diverged_driver['person'].user_id
    form = _form(
        sample_product.id, '+998900000113', quantity=2, complete_handoff=True, assigned_driver_user_id=left_user_id
    )
    tryout = TryoutService.create_tryout(form, admin_user.id)
    tryout_id = tryout.id
    (pickup,) = [task for task in tryout.tasks if task.task_type.value == 'pickup']
    pickup_id = pickup.id
    assert pickup.assigned_driver_user_id == left_user_id
    holder = delivery_driver if pickup_is == 'with_someone_else' else None
    if holder:
        db.session.add(DeliveryPerson(user_id=holder.id, full_name='Bob', phone='+998900000115', is_active=True))
    pickup.assigned_driver_user_id = holder.id if holder else None
    pickup.status = TryoutTaskStatus.ASSIGNED if holder else TryoutTaskStatus.OPEN
    db.session.commit()
    expected = (pickup.status, pickup.assigned_driver_user_id)
    _deactivate(db, diverged_driver)
    headers = _admin_headers(app, admin_user.id)

    read = client.get(f'/api/v1/admin/tryouts/{tryout_id}', headers=headers).get_json()['data']['tryout']
    assert read['assigned_handoff_driver']['user_id'] == left_user_id
    assert read['open_task_driver'] == {
        'user_id': holder.id if holder else None,
        'name': holder.full_name if holder else None,
    }

    body = {key: value for key, value in form.items() if key not in ('items', 'assigned_driver_user_id')}
    if read['open_task_driver']['user_id']:
        body['assigned_driver_user_id'] = read['open_task_driver']['user_id']
    body.update(notes='Call before coming', status=read['status'], outcome=read['outcome'])
    url = f'/api/v1/admin/tryouts/{tryout_id}'
    assert client.put(url, headers=headers, json={**body, 'items': form['items']}).status_code == 400

    response = client.put(url, headers=headers, json=body)

    assert response.status_code == 200, response.get_json()
    db.session.expire_all()
    assert TryoutService._load_tryout(tryout_id).notes == 'Call before coming'
    task = TryoutService._load_task(pickup_id)
    assert (task.status, task.assigned_driver_user_id) == expected


def test_a_finished_tryout_publishes_no_open_task_driver(client, app, admin_user, db, diverged_driver, sample_product):
    """Nothing is left to drive (no bottle comes back), so there is no driver for the edit form to send."""
    form = _form(
        sample_product.id,
        '+998900000114',
        complete_handoff=True,
        assigned_driver_user_id=diverged_driver['person'].user_id,
    )
    sample_product.tracks_returnable_bottles = False
    db.session.commit()
    tryout_id = TryoutService.create_tryout(form, admin_user.id).id

    read = client.get(f'/api/v1/admin/tryouts/{tryout_id}', headers=_admin_headers(app, admin_user.id))

    assert read.get_json()['data']['tryout']['open_task_driver'] is None
