"""
OP-3351 / CVE-2026-82494 (reduced backport to the release lines): who may see a FHIR
subscription and subscribe to a resource.

* Listing, reading, updating and deleting go through a queryset limited to the
  caller's own subscriptions: another user's subscription is not found (404).
* The `fhir_sub_search_all_perms` right (158005 by default) lists and reads every
  subscription. It does not allow updating or deleting another user's one.
* Subscribing needs the read right of the criteria resource as the module
  configuration declares it when the request is made, not a list fixed at import.
  An empty right list refuses: an Organisation subscription needs the health facility
  read right.
"""
import datetime
from unittest.mock import patch

from rest_framework import status
from rest_framework.test import APITestCase

from api_fhir_r4.configurations import GeneralConfiguration
from api_fhir_r4.models import Subscription
from core.models import Role, RoleRight
from core.test_helpers import create_test_interactive_user
from insuree.apps import InsureeConfig
from location.apps import LocationConfig

SUB_QUERY = 158001
SUB_CREATE = 158002
SUB_UPDATE = 158003
SUB_DELETE = 158004
SUB_QUERY_ALL = 158005


def _forget_request_user():
    # Some core versions keep the last request's user in a thread-local and save
    # with it as the audit user: a previous test's request must not leak into the
    # fixtures of the next one.
    try:
        from core.utils import clear_current_user
    except ImportError:
        return
    clear_current_user()


def _user_with(username, rights):
    role = Role.objects.create(
        name=f"OP3351 {username}", is_system=0, is_blocked=False, audit_user_id=-1
    )
    for right in rights:
        RoleRight.objects.create(role=role, right_id=int(right), audit_user_id=-1)
    return create_test_interactive_user(username=username, roles=[role.id])


def _insuree_query_rights():
    return [int(right) for right in InsureeConfig.gql_query_insurees_perms]


def _health_facility_query_rights():
    return [int(right) for right in LocationConfig.gql_query_health_facilities_perms]


def _subscription(owner):
    sub = Subscription(
        status=Subscription.SubscriptionStatus.ACTIVE,
        channel=Subscription.SubscriptionChannel.REST_HOOK,
        endpoint="https://subscriber.example.org/hook",
        headers="Key=Value",
        criteria={"resource": "Patient"},
        expiring=datetime.datetime.now() + datetime.timedelta(days=10),
    )
    sub.save(username=owner.username)
    return sub


def _payload(criteria, endpoint="https://subscriber.example.org/hook"):
    return {
        "resourceType": "Subscription",
        "status": "active",
        "end": (datetime.datetime.now() + datetime.timedelta(days=10)).strftime(
            "%Y-%m-%dT%H:%M:%S+00:00"
        ),
        "reason": criteria.split("?")[0],
        "criteria": criteria,
        "channel": {
            "type": "rest-hook",
            "endpoint": endpoint,
            "header": ["Key=Value"],
        },
    }


class SubscriptionOwnerScopeTest(APITestCase):
    base_url = GeneralConfiguration.get_base_url() + "Subscription/"
    all_sub_rights = [SUB_QUERY, SUB_CREATE, SUB_UPDATE, SUB_DELETE]

    def setUp(self):
        _forget_request_user()
        rights = self.all_sub_rights + _insuree_query_rights()
        self.owner = _user_with("op3351_owner", rights)
        self.other = _user_with("op3351_other", rights)
        self.owner_sub = _subscription(self.owner)
        self.other_sub = _subscription(self.other)

    def _listed_ids(self, user):
        self.client.force_authenticate(user=user)
        response = self.client.get(self.base_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        return {entry["resource"]["id"] for entry in response.json().get("entry", [])}

    def test_list_shows_only_own_subscriptions(self):
        listed = self._listed_ids(self.other)
        self.assertIn(str(self.other_sub.id), listed)
        self.assertNotIn(str(self.owner_sub.id), listed)

    def test_owner_can_read_own_subscription(self):
        self.client.force_authenticate(user=self.owner)
        response = self.client.get(f"{self.base_url}{self.owner_sub.id}/")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)

    def test_cannot_read_another_users_subscription(self):
        self.client.force_authenticate(user=self.other)
        response = self.client.get(f"{self.base_url}{self.owner_sub.id}/")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND, response.content)

    def test_cannot_update_another_users_subscription(self):
        self.client.force_authenticate(user=self.other)
        data = _payload("Patient?chfid__startswith=0", "https://changed.example.org/hook")
        data["id"] = str(self.owner_sub.id)
        response = self.client.put(
            f"{self.base_url}{self.owner_sub.id}/", data=data, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND, response.content)
        self.owner_sub.refresh_from_db()
        self.assertEqual(self.owner_sub.endpoint, "https://subscriber.example.org/hook")

    def test_cannot_delete_another_users_subscription(self):
        self.client.force_authenticate(user=self.other)
        response = self.client.delete(f"{self.base_url}{self.owner_sub.id}/")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND, response.content)
        self.owner_sub.refresh_from_db()
        self.assertFalse(self.owner_sub.is_deleted)

    def test_search_all_right_lists_and_reads_every_subscription(self):
        admin = _user_with("op3351_all", [SUB_QUERY_ALL])
        listed = self._listed_ids(admin)
        self.assertIn(str(self.owner_sub.id), listed)
        self.assertIn(str(self.other_sub.id), listed)
        response = self.client.get(f"{self.base_url}{self.owner_sub.id}/")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)

    def test_search_all_right_does_not_allow_deleting_another_users_subscription(self):
        admin = _user_with("op3351_all_delete", [SUB_QUERY_ALL, SUB_DELETE])
        self.client.force_authenticate(user=admin)
        response = self.client.delete(f"{self.base_url}{self.owner_sub.id}/")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND, response.content)
        self.owner_sub.refresh_from_db()
        self.assertFalse(self.owner_sub.is_deleted)

    def test_no_query_right_is_refused(self):
        user = _user_with("op3351_none", [SUB_CREATE])
        self.client.force_authenticate(user=user)
        response = self.client.get(self.base_url)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN, response.content)


class SubscriptionCreateResourceRightsTest(APITestCase):
    base_url = GeneralConfiguration.get_base_url() + "Subscription/"

    def setUp(self):
        _forget_request_user()

    def _post(self, user, criteria):
        self.client.force_authenticate(user=user)
        return self.client.post(self.base_url, data=_payload(criteria), format="json")

    def test_patient_subscription_without_insuree_right_is_refused(self):
        user = _user_with("op3351_creator", [SUB_CREATE])
        response = self._post(user, "Patient?chfid__startswith=0")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN, response.content)
        self.assertFalse(Subscription.objects.filter(user_created=user).exists())

    def test_patient_subscription_with_insuree_right_is_accepted(self):
        user = _user_with("op3351_creator_ok", [SUB_CREATE] + _insuree_query_rights())
        response = self._post(user, "Patient?chfid__startswith=0")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.content)

    def test_insuree_right_overridden_in_configuration_is_honoured(self):
        """The configured read right decides when the request is made."""
        user = _user_with("op3351_override", [SUB_CREATE] + _insuree_query_rights())
        with patch.object(InsureeConfig, "gql_query_insurees_perms", ["999999"]):
            response = self._post(user, "Patient?chfid__startswith=0")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN, response.content)
        self.assertFalse(Subscription.objects.filter(user_created=user).exists())

    def test_organisation_subscription_without_health_facility_right_is_refused(self):
        user = _user_with("op3351_org_creator", [SUB_CREATE])
        response = self._post(user, "Organisation?code__startswith=0")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN, response.content)
        self.assertFalse(Subscription.objects.filter(user_created=user).exists())

    def test_organisation_subscription_with_health_facility_right_is_accepted(self):
        user = _user_with(
            "op3351_org_creator_ok", [SUB_CREATE] + _health_facility_query_rights()
        )
        response = self._post(user, "Organisation?code__startswith=0")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.content)
