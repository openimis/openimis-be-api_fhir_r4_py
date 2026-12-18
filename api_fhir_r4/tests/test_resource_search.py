from datetime import date
from uuid import uuid4

from django.test import TestCase
from rest_framework.test import APIClient

from api_fhir_r4.configurations import GeneralConfiguration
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
                "dob": date(1983, 4, 15),
            },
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
