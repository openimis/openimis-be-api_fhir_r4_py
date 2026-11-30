from django.test import SimpleTestCase

from claim.models import Claim
from api_fhir_r4.converters.claimConverter import ClaimConverter
from api_fhir_r4.converters.claimResponseConverter import ClaimResponseConverter
from api_fhir_r4.mapping.claimMapping import ClaimVisitTypeMapping
from api_fhir_r4.models import ClaimV2, ClaimResponseV2


class InsureeClaimVisitTypeTest(SimpleTestCase):
    def test_claim_visit_types_round_trip(self):
        for code, display in (
            ("I", "Insuree claim"),
            ("E", "Emergency"),
            ("R", "Referrals"),
            ("O", "Other"),
        ):
            with self.subTest(visit_type=code):
                fhir_claim = ClaimV2(status="active", use="claim", created="2020-01-01")
                ClaimConverter.build_fhir_type(fhir_claim, Claim(visit_type=code))
                coding = fhir_claim.type.coding[0]
                self.assertEqual(coding.code, code)
                self.assertEqual(coding.display, display)
                self.assertEqual(coding.system, ClaimVisitTypeMapping.SYSTEM)

                imported = Claim()
                errors = []
                ClaimConverter.build_imis_visit_type(imported, fhir_claim, errors)
                self.assertEqual(errors, [])
                self.assertEqual(imported.visit_type, code)

    def test_claim_response_visit_types_round_trip(self):
        for code, display in (
            ("I", "Insuree claim"),
            ("E", "Emergency"),
            ("R", "Referrals"),
            ("O", "Other"),
        ):
            with self.subTest(visit_type=code):
                response = {}
                ClaimResponseConverter.build_fhir_type(response, Claim(visit_type=code))
                coding = response["type"].coding[0]
                self.assertEqual(coding.code, code)
                self.assertEqual(coding.display, display)

                imported = Claim()
                ClaimResponseConverter.build_imis_type(
                    imported, ClaimResponseV2.construct(**response),
                )
                self.assertEqual(imported.visit_type, code)
