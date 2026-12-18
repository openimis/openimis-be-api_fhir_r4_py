from datetime import date, timedelta
from uuid import uuid4
from unittest.mock import patch

from django.test import TestCase
from rest_framework.test import APIClient

from api_fhir_r4.configurations import GeneralConfiguration, R4IdentifierConfig
from api_fhir_r4.tests.utils import get_or_create_user_api
from claim.models import Claim
from claim.test_helpers import create_test_claim
from insuree.test_helpers import create_test_insuree
from policy.models import Policy
from policy.test_helpers import create_test_policy
from product.test_helpers import create_test_product


class ResourceSearchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_or_create_user_api()
        cls.patient = create_test_insuree(
            is_head=True,
            custom_props={
                "chf_id": "987654321",
                "last_name": "Ndiaye",
                "other_names": "Awa",
                "dob": date(1983, 4, 15),
            },
        )
        cls.other_patient = create_test_insuree(
            custom_props={
                "chf_id": "987654322",
                "last_name": "Ndiaye",
                "other_names": "Moussa",
                "dob": date(1984, 4, 15),
            }
        )
        cls.coverage = create_test_policy(
            create_test_product(),
            cls.patient,
            custom_props={"status": Policy.STATUS_ACTIVE},
        )
        cls.claim = create_test_claim(
            custom_props={"insuree": cls.patient, "status": Claim.STATUS_ENTERED}
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def search(self, resource, params):
        response = self.client.get(f"{GeneralConfiguration.get_base_url()}{resource}/", params)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.data["resourceType"], "Bundle")
        self.assertEqual(response.data["type"], "searchset")
        return [entry["resource"]["id"] for entry in response.data.get("entry", [])]

    def test_patient_identifier_composes_with_name_and_birthdate(self):
        params = {
            "identifier": self.patient.chf_id,
            "name": "Ndi",
            "birthdate": "1983-04",
        }
        self.assertEqual(self.search("Patient", params), [str(self.patient.uuid)])
        self.assertEqual(self.search("Patient", {**params, "birthdate": "1983-05"}), [])
        self.assertEqual(
            self.search("Patient", {**params, "identifier": "urn:another-system|987654321"}),
            [],
        )

    def test_patient_prefix_contains_and_exact_are_distinct(self):
        params = {"_id": str(self.patient.uuid)}
        for lookup, value, expected in (
            ("family", "ndi", True),
            ("family:contains", "IAY", True),
            ("family:exact", "Ndiaye", True),
            ("family:exact", "Ndi", False),
            ("family:exact", "ndiaye", False),
            ("given", "Aw", True),
            ("given", "Mo", False),
        ):
            with self.subTest(lookup=lookup, value=value):
                self.assertEqual(
                    self.search("Patient", {**params, lookup: value}),
                    [str(self.patient.uuid)] if expected else [],
                )

    def test_patient_identifier_namespace_matches_the_serialized_identifier(self):
        system = "urn:test:insuree-numbers"
        attribute = R4IdentifierConfig.get_config_attribute

        def configured_attribute(name, *args, **kwargs):
            value = attribute(name, *args, **kwargs)
            if name == "R4_fhir_identifier_type_config":
                return {**value, "insuree_identifier_system": system}
            return value

        with patch.object(
            R4IdentifierConfig, "get_config_attribute", side_effect=configured_attribute
        ):
            response = self.client.get(
                f"{GeneralConfiguration.get_base_url()}Patient/",
                {"identifier": f"{system}|{self.patient.chf_id}"},
            )
            self.assertEqual(response.status_code, 200, response.content)
            resources = [entry["resource"] for entry in response.data.get("entry", [])]
            self.assertEqual([resource["id"] for resource in resources], [str(self.patient.uuid)])
            identifiers = resources[0]["identifier"]
            self.assertIn(
                (system, self.patient.chf_id),
                [(identifier.get("system"), identifier["value"]) for identifier in identifiers],
            )

    def test_logical_ids_can_be_paged_and_extra_filters_narrow_the_bundle(self):
        identifiers = {str(self.patient.uuid), str(self.other_patient.uuid)}
        base_url = f"{GeneralConfiguration.get_base_url()}Patient/"
        params = {"_id": ",".join(sorted(identifiers)), "_count": 1}
        response = self.client.get(base_url, params)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.data["total"], 2)
        self.assertEqual(len(response.data["entry"]), 1)
        next_link = next(
            link["url"] for link in response.data["link"] if link["relation"] == "next"
        )
        second = self.client.get(next_link)
        self.assertEqual(second.status_code, 200, second.content)
        self.assertEqual(
            {
                response.data["entry"][0]["resource"]["id"],
                second.data["entry"][0]["resource"]["id"],
            },
            identifiers,
        )
        self.assertEqual(
            self.search("Patient", {**params, "birthdate": ["ge1983-01", "lt1984-01"]}),
            [str(self.patient.uuid)],
        )

    def test_malformed_search_returns_operation_outcome(self):
        for query in ({"birthdate": "1983-02-30"}, {"identifier:contains": self.patient.chf_id}):
            with self.subTest(query=query):
                response = self.client.get(f"{GeneralConfiguration.get_base_url()}Patient/", query)
                self.assertEqual(response.status_code, 400, response.content)
                self.assertEqual(response.data["resourceType"], "OperationOutcome")

    def test_coverage_patient_and_status(self):
        params = {"patient": f"Patient/{self.patient.uuid}", "status": "active"}
        self.assertEqual(self.search("Coverage", params), [str(self.coverage.uuid)])
        self.assertEqual(self.search("Coverage", {**params, "status": "cancelled"}), [])
        self.assertEqual(
            self.search("Coverage", {"beneficiary": f"Patient/{self.patient.chf_id}"}),
            [str(self.coverage.uuid)],
        )

    def test_claim_and_claim_response_have_searchable_references(self):
        self.assertEqual(
            self.search(
                "Claim",
                {
                    "identifier": self.claim.code,
                    "patient": f"Patient/{self.patient.uuid}",
                },
            ),
            [str(self.claim.uuid)],
        )
        self.assertEqual(
            self.search("ClaimResponse", {"request": f"Claim/{self.claim.uuid}"}),
            [str(self.claim.uuid)],
        )
        self.assertEqual(self.search("ClaimResponse", {"request": f"Claim/{uuid4()}"}), [])
        self.assertEqual(
            self.search("ClaimResponse", {"request": f"Patient/{self.claim.uuid}"}), []
        )

    def test_claim_provider_and_created_range(self):
        claimed = date.fromisoformat(self.claim.date_claimed.isoformat().split("T")[0])
        lower = f"ge{claimed.isoformat()}"
        upper = f"lt{(claimed + timedelta(days=1)).isoformat()}"
        params = {
            "_id": str(self.claim.uuid),
            "provider": f"Organization/{self.claim.health_facility.uuid}",
            "created": [lower, upper],
        }
        self.assertEqual(self.search("Claim", params), [str(self.claim.uuid)])
        self.assertEqual(
            self.search("Claim", {**params, "created": f"lt{claimed.isoformat()}"}), []
        )

    def test_group_membership_and_coverage_exclude_unrelated_patients(self):
        family = self.patient.family
        self.assertEqual(
            self.search(
                "Group", {"_id": str(family.uuid), "member": f"Patient/{self.patient.uuid}"}
            ),
            [str(family.uuid)],
        )
        self.assertEqual(
            self.search(
                "Group", {"_id": str(family.uuid), "member": f"Patient/{self.other_patient.uuid}"}
            ),
            [],
        )
        self.assertEqual(
            self.search(
                "Coverage",
                {
                    "identifier": str(self.coverage.uuid),
                    "beneficiary": f"Patient/{self.other_patient.uuid}",
                },
            ),
            [],
        )

    def test_metadata_advertises_parameters_for_enabled_resources(self):
        response = self.client.get(f"{GeneralConfiguration.get_base_url()}metadata")
        self.assertEqual(response.status_code, 200)
        statement = response.json()
        self.assertEqual(statement["resourceType"], "CapabilityStatement")
        resources = {resource["type"]: resource for resource in statement["rest"][0]["resource"]}
        claim_response = {
            param["name"]: param["type"] for param in resources["ClaimResponse"]["searchParam"]
        }
        self.assertEqual(claim_response["request"], "reference")
