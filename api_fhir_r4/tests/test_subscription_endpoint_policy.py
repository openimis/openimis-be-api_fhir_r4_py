import asyncio
import datetime
import socket
from unittest import mock

from asgiref.sync import async_to_sync
from django.test import SimpleTestCase, TestCase
from rest_framework import status
from rest_framework.test import APITestCase

from api_fhir_r4.configurations import GeneralConfiguration, R4SubscriptionConfig
from api_fhir_r4.models import Subscription
from api_fhir_r4.services import SubscriptionService
from api_fhir_r4.subscriptions import endpointPolicy
from api_fhir_r4.subscriptions.endpointPolicy import (
    EndpointNotAllowed,
    PublicOnlyResolver,
    check_endpoint,
)
from api_fhir_r4.subscriptions.notificationClient import (
    RestSubscriptionNotificationClient,
)
from core.test_helpers import create_admin_role, create_test_interactive_user
from core.utils import set_current_user

PUBLIC_IP = "93.184.216.34"


def _resolves_to(*addresses):
    infos = [
        (socket.AF_INET6 if ":" in a else socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, 0))
        for a in addresses
    ]
    return mock.patch.object(endpointPolicy.socket, "getaddrinfo", return_value=infos)


def _allowed_hosts(hosts):
    return mock.patch.object(
        R4SubscriptionConfig, "get_fhir_sub_allowed_hosts", return_value=hosts
    )


class CheckEndpointTest(SimpleTestCase):
    def assertRefused(self, url):
        with self.assertRaises(EndpointNotAllowed, msg=url):
            check_endpoint(url)

    def test_public_https_endpoint_is_allowed(self):
        with _resolves_to(PUBLIC_IP):
            check_endpoint("https://subscriber.example.org/hook")

    def test_plain_http_is_refused(self):
        with _resolves_to(PUBLIC_IP):
            self.assertRefused("http://subscriber.example.org/hook")

    def test_plain_http_allowed_when_https_not_required(self):
        with _resolves_to(PUBLIC_IP), mock.patch.object(
            R4SubscriptionConfig, "get_fhir_sub_require_https", return_value=False
        ):
            check_endpoint("http://subscriber.example.org/hook")

    def test_other_schemes_are_refused(self):
        for url in ("ftp://example.org/x", "file:///etc/passwd", "gopher://example.org/"):
            self.assertRefused(url)

    def test_internal_ip_literals_are_refused(self):
        for url in (
            "https://127.0.0.1/hook",
            "https://10.0.0.5/hook",
            "https://172.16.0.1/hook",
            "https://192.168.1.10:8443/hook",
            "https://169.254.169.254/latest/meta-data/",
            "https://100.64.0.1/hook",
            "https://0.0.0.0/hook",
            "https://[::1]/hook",
            "https://[fd00::1]/hook",
            "https://[fe80::1]/hook",
            "https://[::ffff:127.0.0.1]/hook",
        ):
            with self.subTest(url=url):
                self.assertRefused(url)

    def test_host_name_resolving_to_an_internal_address_is_refused(self):
        for address in ("127.0.0.1", "10.1.2.3", "169.254.169.254", "::1"):
            with self.subTest(address=address), _resolves_to(PUBLIC_IP, address):
                self.assertRefused("https://innocent.example.org/hook")

    def test_unresolvable_host_name_is_accepted(self):
        with mock.patch.object(
            endpointPolicy.socket, "getaddrinfo", side_effect=socket.gaierror
        ):
            check_endpoint("https://not-yet-registered.example.org/hook")

    def test_credentials_in_the_url_are_refused(self):
        with _resolves_to(PUBLIC_IP):
            self.assertRefused("https://user:secret@subscriber.example.org/hook")

    def test_malformed_urls_are_refused(self):
        for url in ("", "https:///hook", "https://example.org:99999/hook", "not a url"):
            with self.subTest(url=url):
                self.assertRefused(url)

    def test_allow_list(self):
        with _resolves_to(PUBLIC_IP), _allowed_hosts(["hooks.partner.org", ".gov.example"]):
            check_endpoint("https://hooks.partner.org/fhir")
            check_endpoint("https://HOOKS.partner.org./fhir")
            check_endpoint("https://gov.example/fhir")
            check_endpoint("https://moh.gov.example/fhir")
            for url in (
                "https://partner.org/fhir",
                "https://evil-hooks.partner.org/fhir",
                "https://hooks.partner.org.evil.example/fhir",
                "https://notgov.example/fhir",
            ):
                with self.subTest(url=url):
                    self.assertRefused(url)

    def test_allow_list_does_not_permit_internal_addresses(self):
        with _resolves_to("10.0.0.5"), _allowed_hosts(["hooks.partner.org"]):
            self.assertRefused("https://hooks.partner.org/fhir")


class PublicOnlyResolverTest(SimpleTestCase):
    def _resolve(self, address):
        result = [{"hostname": "h", "host": address, "port": 443, "family": socket.AF_INET, "proto": 0, "flags": 0}]

        async def resolve():
            return await PublicOnlyResolver().resolve("h", 443)

        with mock.patch.object(
            endpointPolicy.DefaultResolver, "resolve", mock.AsyncMock(return_value=result)
        ):
            return asyncio.run(resolve())

    def test_public_address_is_returned(self):
        self.assertEqual(self._resolve(PUBLIC_IP)[0]["host"], PUBLIC_IP)

    def test_internal_address_is_refused(self):
        for address in ("127.0.0.1", "10.0.0.5", "169.254.169.254"):
            with self.subTest(address=address), self.assertRaises(OSError):
                self._resolve(address)


class SubscriptionApiEndpointTest(APITestCase):
    base_url = GeneralConfiguration.get_base_url() + "Subscription/"

    def setUp(self):
        self.user = create_test_interactive_user(
            username="op3373_sub", roles=[create_admin_role().id]
        )
        self.client.force_authenticate(user=self.user)

    def _payload(self, endpoint):
        return {
            "resourceType": "Subscription",
            "status": "active",
            "end": (datetime.datetime.now() + datetime.timedelta(days=10)).strftime(
                "%Y-%m-%dT%H:%M:%S+00:00"
            ),
            "reason": "Claim",
            "criteria": "Claim?code=OP3373",
            "channel": {"type": "rest-hook", "endpoint": endpoint, "header": ["Key=Value"]},
        }

    def _post(self, endpoint):
        return self.client.post(self.base_url, data=self._payload(endpoint), format="json")

    def test_create_with_internal_endpoint_is_refused(self):
        for endpoint in ("https://127.0.0.1/hook", "https://169.254.169.254/latest/"):
            with self.subTest(endpoint=endpoint):
                response = self._post(endpoint)
                self.assertGreaterEqual(response.status_code, 400, response.content)
                self.assertLess(response.status_code, 500, response.content)
        with _resolves_to("10.0.0.5"):
            response = self._post("https://internal.example.org/hook")
        self.assertGreaterEqual(response.status_code, 400, response.content)
        self.assertFalse(Subscription.objects.filter(user_created=self.user).exists())

    def test_create_with_http_endpoint_is_refused(self):
        with _resolves_to(PUBLIC_IP):
            response = self._post("http://subscriber.example.org/hook")
        self.assertGreaterEqual(response.status_code, 400, response.content)
        self.assertFalse(Subscription.objects.filter(user_created=self.user).exists())

    def test_create_with_allowed_endpoint_is_accepted(self):
        with _resolves_to(PUBLIC_IP), _allowed_hosts(["subscriber.example.org"]):
            response = self._post("https://subscriber.example.org/hook")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.content)

    def test_create_with_host_outside_the_allow_list_is_refused(self):
        with _resolves_to(PUBLIC_IP), _allowed_hosts(["subscriber.example.org"]):
            response = self._post("https://elsewhere.example.net/hook")
        self.assertGreaterEqual(response.status_code, 400, response.content)
        self.assertFalse(Subscription.objects.filter(user_created=self.user).exists())

    def test_update_to_internal_endpoint_is_refused(self):
        with _resolves_to(PUBLIC_IP):
            created = self._post("https://subscriber.example.org/hook")
        self.assertEqual(created.status_code, status.HTTP_201_CREATED, created.content)
        sub_id = created.json()["id"]
        payload = {**self._payload("https://127.0.0.1/hook"), "id": sub_id}
        response = self.client.put(f"{self.base_url}{sub_id}/", data=payload, format="json")
        self.assertGreaterEqual(response.status_code, 400, response.content)
        self.assertEqual(
            Subscription.objects.get(id=sub_id).endpoint, "https://subscriber.example.org/hook"
        )


class SubscriptionServiceEndpointTest(TestCase):
    def setUp(self):
        self.user = create_test_interactive_user(username="op3373_service")
        set_current_user(self.user)

    def test_service_refuses_an_internal_endpoint(self):
        result = SubscriptionService(self.user).create(
            {
                "status": 1,
                "channel": 0,
                "expiring": datetime.datetime.now() + datetime.timedelta(days=10),
                "endpoint": "https://127.0.0.1/hook",
                "headers": "{}",
                "criteria": {"resource": "Patient"},
            }
        )
        self.assertFalse(result["success"])
        self.assertFalse(Subscription.objects.filter(endpoint="https://127.0.0.1/hook").exists())


class NotificationSendTest(TestCase):
    def setUp(self):
        self.user = create_test_interactive_user(username="op3373_send")

    def _subscription(self, endpoint):
        sub = Subscription(
            status=1,
            channel=0,
            endpoint=endpoint,
            headers="{}",
            expiring=datetime.datetime.now() + datetime.timedelta(days=10),
        )
        sub.save(username=self.user.username)
        return sub

    @async_to_sync
    async def _send(self, subscribers):
        with mock.patch(
            "api_fhir_r4.subscriptions.notificationClient.aiohttp.ClientSession.post"
        ) as post:
            post.return_value.__aenter__.return_value.json = mock.AsyncMock(return_value={})
            post.return_value.__aenter__.return_value.status = 200
            results = await RestSubscriptionNotificationClient().propagate_notifications_async(
                {"resourceType": "Patient"}, subscribers
            )
        return list(results), post

    def test_stored_internal_endpoint_is_not_posted_to(self):
        subs = [
            self._subscription("https://127.0.0.1/hook"),
            self._subscription("http://subscriber.example.org/hook"),
        ]
        results, post = self._send(subs)
        post.assert_not_called()
        self.assertFalse(any(r.notification_success for r in results))

    def test_allowed_endpoint_is_posted_to_without_following_redirects(self):
        results, post = self._send([self._subscription("https://subscriber.example.org/hook")])
        self.assertTrue(results[0].notification_success)
        self.assertIs(post.call_args.kwargs["allow_redirects"], False)

    def test_session_has_a_timeout_and_the_public_only_resolver(self):
        async def build():
            async with RestSubscriptionNotificationClient._client_session() as session:
                return session.timeout.total, session.connector._resolver

        with mock.patch.object(
            R4SubscriptionConfig, "get_fhir_sub_notification_timeout", return_value=7
        ):
            total, resolver = asyncio.run(build())
        self.assertEqual(total, 7)
        self.assertIsInstance(resolver, PublicOnlyResolver)
