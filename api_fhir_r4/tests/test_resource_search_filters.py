from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

from django.core.exceptions import EmptyResultSet
from django.db.models import Q
from django.test import RequestFactory, SimpleTestCase, override_settings
from fhir.resources.R4B.capabilitystatement import CapabilityStatement
from rest_framework.exceptions import ValidationError

from api_fhir_r4.configurations import R4CoverageConfig, R4IdentifierConfig
from api_fhir_r4.converters.claimResponseConverter import ClaimResponseConverter
from api_fhir_r4.converters.medicationConverter import MedicationConverter
from api_fhir_r4.mapping.coverageMapping import CoverageStatus
from api_fhir_r4.models import Subscription
from api_fhir_r4.views import fhir
from api_fhir_r4.views.fhir.capabilities import metadata
from api_fhir_r4.views.filters.resource_search import (
    ResourceSearchMixin,
    apply_resource_search,
    coded,
    date_search,
    identifier,
    logical_id,
    reference,
    references,
    string,
    tokens,
)
from claim.models import Claim, Feedback
from core.models import Officer
from core.models.user import ClaimAdmin
from insuree.models import Family, Insuree
from invoice.models import Bill, Invoice, PaymentInvoice
from location.models import HealthFacility, Location
from medical.models import Item, Service
from policy.models import Policy
from policyholder.models import PolicyHolder
from product.models import Product

PATIENT_ID = UUID("52345678-1234-5678-91ab-123456789abc")
OTHER_ID = UUID("62345678-1234-5678-91ab-123456789abc")


def lookups(predicate):
    for child in predicate.children:
        if isinstance(child, Q):
            yield from lookups(child)
        elif child != ("pk__in", []):
            yield child


class ResourceSearchParameterTests(SimpleTestCase):
    def test_search_strings_across_name_parts(self):
        name = string("last_name", "other_names")
        for modifier, lookup in (
            (None, "istartswith"),
            ("exact", "exact"),
            ("contains", "icontains"),
        ):
            with self.subTest(modifier=modifier):
                predicate = name.build_filter("Ndi", modifier).value
                self.assertEqual(predicate.connector, Q.OR)
                self.assertEqual(
                    dict(lookups(predicate)),
                    {f"last_name__{lookup}": "Ndi", f"other_names__{lookup}": "Ndi"},
                )

    def test_tokens_match_system_value_and_escaped_comma(self):
        medication = tokens(
            lambda code: Q(code=code) if code is not None else Q(code__isnull=False),
            system=lambda: "urn:medicine",
        )
        for token, expected in (
            (r"urn:medicine|A\,1,B", [("code", "A,1"), ("code", "B")]),
            ("urn:medicine|", [("code__isnull", False)]),
            ("urn:other|A", []),
            ("|A", []),
        ):
            with self.subTest(token=token):
                self.assertEqual(list(lookups(medication.build_filter(token).value)), expected)

    def test_coded_filter_matches_all_storage_values_for_one_fhir_code(self):
        status = coded("status", lambda: {1: "active", 3: "active", None: "draft"})
        self.assertCountEqual(
            list(lookups(status.build_filter("active,draft").value)),
            [("status", 1), ("status", 3), ("status__isnull", True)],
        )

    def test_patient_namespace_only_matches_the_configured_identifier_field(self):
        patient = fhir.InsureeViewSet.search_parameters["identifier"]
        with patch.object(
            R4IdentifierConfig,
            "get_config_attribute",
            return_value={"insuree_identifier_system": "urn:insuree"},
        ):
            self.assertEqual(
                list(lookups(patient.build_filter("urn:insuree|98765").value)),
                [("chf_id", "98765")],
            )
            self.assertEqual(
                list(lookups(patient.build_filter("urn:insuree|").value)),
                [("chf_id__isnull", False)],
            )
            self.assertEqual(
                dict(lookups(patient.build_filter(f"|{PATIENT_ID}").value)),
                {"uuid": PATIENT_ID, "passport": str(PATIENT_ID), "type_of_id__isnull": True},
            )
            self.assertEqual(list(lookups(patient.build_filter("urn:unknown|98765").value)), [])
            with self.assertRaises(ValueError):
                patient.build_filter("|")

    def test_identifier_distinguishes_numeric_ids_and_zero_padded_codes(self):
        policy = identifier("code", numeric_fields=("id",))
        self.assertEqual(
            dict(lookups(policy.build_filter("123").value)),
            {"code": "123", "id": 123},
        )
        self.assertEqual(dict(lookups(policy.build_filter("0123").value)), {"code": "0123"})

    def test_logical_id_respects_case_and_accepts_alternatives(self):
        predicate = (
            logical_id()
            .build_filter(f"{str(PATIENT_ID).upper()},{PATIENT_ID},{OTHER_ID.hex},{OTHER_ID}")
            .value
        )
        self.assertEqual(list(lookups(predicate)), [("uuid", PATIENT_ID), ("uuid", OTHER_ID)])

    def test_reference_restricts_the_type_and_accepts_a_bare_id(self):
        patient = reference(
            "Patient",
            uuid_field="patient__uuid",
            text_field="patient__chf_id",
        )
        predicate = patient.build_filter(f"Group/{PATIENT_ID},Patient/{PATIENT_ID},12345").value
        self.assertEqual(
            list(lookups(predicate)),
            [
                ("patient__uuid", PATIENT_ID),
                ("patient__chf_id", str(PATIENT_ID)),
                ("patient__chf_id", "12345"),
            ],
        )

    def test_polymorphic_reference_dispatches_to_the_requested_target(self):
        recipient = references(
            {
                "Patient": lambda key: Q(patient_id=key),
                "Organization": lambda key: Q(organization_id=key),
            }
        )
        self.assertEqual(
            list(lookups(recipient.build_filter("Organization/HF-1").value)),
            [("organization_id", "HF-1")],
        )
        self.assertEqual(
            list(lookups(recipient.build_filter("HF-1").value)),
            [("patient_id", "HF-1"), ("organization_id", "HF-1")],
        )

    def test_date_precision_and_comparator_boundaries(self):
        parameter = date_search("dob")
        for value, expected in (
            ("1984", {"dob__gte": date(1984, 1, 1), "dob__lt": date(1985, 1, 1)}),
            ("1984-02", {"dob__gte": date(1984, 2, 1), "dob__lt": date(1984, 3, 1)}),
            ("1984-02-29", {"dob__gte": date(1984, 2, 29), "dob__lt": date(1984, 3, 1)}),
            ("sa1984-02-29", {"dob__gte": date(1984, 3, 1)}),
            ("eb1984-02-29", {"dob__lt": date(1984, 2, 29)}),
            ("ge1984-02", {"dob__gte": date(1984, 2, 1)}),
            ("le1984-02", {"dob__lt": date(1984, 3, 1)}),
        ):
            with self.subTest(value=value):
                self.assertEqual(dict(lookups(parameter.build_filter(value).value)), expected)

        for prefix, expected_lookup in (("ne", "dob__gte"), ("lt", "dob__gte"), ("gt", "dob__lt")):
            with self.subTest(prefix=prefix):
                predicate = parameter.build_filter(f"{prefix}1984-02").value
                self.assertTrue(predicate.children[0].negated)
                self.assertIn(expected_lookup, dict(lookups(predicate)))
                self.assertIn(("dob__isnull", False), list(lookups(predicate)))

    @override_settings(USE_TZ=False)
    def test_fractional_timestamp_converts_to_utc_for_naive_database(self):
        predicate = (
            date_search("created", timestamp=True)
            .build_filter("2025-02-14T13:00:00.12+02:00")
            .value
        )
        lower = datetime(2025, 2, 14, 11, 0, 0, 120000)
        self.assertEqual(
            dict(lookups(predicate)),
            {"created__gte": lower, "created__lt": lower + timedelta(milliseconds=10)},
        )

    @override_settings(USE_TZ=True, TIME_ZONE="UTC")
    def test_timestamp_uses_minute_precision_and_localizes_date_only_input(self):
        parameter = date_search("created", timestamp=True)
        lower = datetime(2025, 2, 14, 13, 0, tzinfo=timezone.utc)
        predicate = parameter.build_filter("2025-02-14T13:00Z").value
        self.assertEqual(
            dict(lookups(predicate)),
            {"created__gte": lower, "created__lt": lower + timedelta(minutes=1)},
        )
        predicate = parameter.build_filter("ge2025-02-14").value
        self.assertEqual(
            dict(lookups(predicate)),
            {"created__gte": lower.replace(hour=0)},
        )

    def test_search_rejects_malformed_values_and_unsupported_modifiers(self):
        params = {
            "name": string("last_name"),
            "birthdate": date_search("dob"),
            "patient": reference("Patient", uuid_field="uuid"),
            "identifier": identifier("chf_id"),
            "status": tokens(lambda value: Q(status=value)),
        }
        for key, value in (
            ("name:unsupported", "Ndi"),
            ("birthdate", "1983-02-30"),
            ("birthdate", "9999"),
            ("birthdate", "yesterday"),
            ("patient", "Patient/123/_history/5"),
            ("identifier:contains", "001"),
            ("status", "|"),
        ):
            with self.subTest(key=key, value=value):
                request = RequestFactory().get("/", {key: value})
                with self.assertRaises(ValidationError):
                    apply_resource_search(request, Insuree.objects.all(), params)

    def test_repeat_filters_are_combined_and_empty_or_unknown_fields_are_ignored(self):
        request = RequestFactory().get(
            "/Patient/?birthdate=ge1983-01&birthdate=lt1984-01&birthdate=&ignored=1985"
        )
        queryset = apply_resource_search(
            request, Insuree.objects.all(), {"birthdate": date_search("dob")}
        )
        _, values = queryset.query.sql_with_params()
        self.assertEqual([str(value).split()[0] for value in values], ["1983-01-01", "1984-01-01"])

    def test_search_mixin_uses_only_the_previously_scoped_queryset(self):
        class ScopedView:
            def filter_queryset(self, queryset):
                return queryset.filter(last_name="Allowed")

        class SearchView(ResourceSearchMixin, ScopedView):
            search_parameters = {"identifier": identifier("chf_id")}

        view = SearchView()
        view.request = RequestFactory().get("/Patient/", {"identifier": "12345"})
        for action in ("list", "retrieve"):
            with self.subTest(action=action):
                view.action = action
                queryset = view.filter_queryset(Insuree.objects.all())
                _, values = queryset.query.sql_with_params()
                expected = ("Allowed", "12345") if action == "list" else ("Allowed",)
                self.assertEqual(values, expected)


class ResourceSearchWiringTests(SimpleTestCase):
    factory = RequestFactory()

    def get_view(self, view_class):
        view = view_class()
        view.action = "list"
        view.request = self.factory.get("/", HTTP_HOST="testserver")
        view.request.user = SimpleNamespace()
        return view

    def get_scoped_queryset(self, view_class, model):
        if view_class not in (fhir.ClaimResponseViewSet, fhir.PaymentNoticeViewSet):
            return model.objects.all()

        view = self.get_view(view_class)
        with patch.object(model, "get_queryset", return_value=model.objects.all()):
            return view.get_queryset()

    def test_every_registered_mapping_compiles_for_each_model_variant(self):
        model_variants = {
            fhir.InsureeViewSet: (Insuree,),
            fhir.ClaimViewSet: (Claim,),
            fhir.ClaimResponseViewSet: (Claim,),
            fhir.CoverageRequestQuerySet: (Policy,),
            fhir.GroupViewSet: (Family,),
            fhir.ContractViewSet: (Policy,),
            fhir.OrganisationViewSet: (HealthFacility, PolicyHolder),
            fhir.LocationViewSet: (Location, HealthFacility),
            fhir.PractitionerViewSet: (ClaimAdmin, Officer),
            fhir.PractitionerRoleViewSet: (ClaimAdmin, Officer),
            fhir.InvoiceViewSet: (Invoice, Bill),
            fhir.ProductViewSet: (Product,),
            fhir.ActivityDefinitionViewSet: (Service,),
            fhir.MedicationViewSet: (Item,),
            fhir.PaymentNoticeViewSet: (PaymentInvoice,),
            fhir.CommunicationViewSet: (Feedback,),
            fhir.CommunicationRequestViewSet: (Claim,),
            fhir.SubscriptionViewSet: (Subscription,),
        }
        samples_by_type = {
            "date": "ge2025-02",
            "reference": str(PATIENT_ID),
            "string": "Ndi",
            "token": str(PATIENT_ID),
        }
        status_by_view = {
            fhir.CoverageRequestQuerySet: CoverageStatus.map_status(Policy.STATUS_ACTIVE),
            fhir.ContractViewSet: R4CoverageConfig.get_status_policy_code(),
            fhir.InvoiceViewSet: "issued",
            fhir.ProductViewSet: "active",
            fhir.CommunicationViewSet: "completed",
            fhir.CommunicationRequestViewSet: "active",
            fhir.SubscriptionViewSet: "active",
        }
        absent_references = {
            (fhir.PractitionerRoleViewSet, ClaimAdmin, "location"),
            (fhir.PractitionerRoleViewSet, Officer, "organization"),
        }
        for view_class, models in model_variants.items():
            view = self.get_view(view_class)
            for model in models:
                queryset = self.get_scoped_queryset(view_class, model)
                mappings = view.get_search_parameters(queryset)
                self.assertEqual(set(mappings), set(view.search_parameters))
                for name, parameter in mappings.items():
                    with self.subTest(
                        view=view_class.__name__, model=model.__name__, parameter=name
                    ):
                        value = samples_by_type[parameter.kind]
                        if name == "status":
                            value = status_by_view[view_class]
                        elif name in ("gender", "outcome", "payment-status"):
                            value = {
                                "gender": "female",
                                "outcome": "queued",
                                "payment-status": "paid",
                            }[name]
                        request = self.factory.get("/", {name: value})
                        filtered = apply_resource_search(request, queryset, mappings)
                        if (view_class, model, name) in absent_references:
                            with self.assertRaises(EmptyResultSet):
                                filtered.query.sql_with_params()
                        else:
                            sql, _ = filtered.query.sql_with_params()
                            self.assertIn(" WHERE ", sql)

    def test_communication_matches_completed_even_with_other_status_alternatives(self):
        parameters = fhir.CommunicationViewSet.search_parameters
        for status in ("completed", "aborted,completed"):
            with self.subTest(status=status):
                request = self.factory.get("/", {"status": status})
                filtered = apply_resource_search(request, Feedback.objects.all(), parameters)
                sql, _ = filtered.query.sql_with_params()
                self.assertIn("IS NOT NULL", sql.partition(" WHERE ")[2])
        request = self.factory.get("/", {"status": "aborted"})
        with self.assertRaises(EmptyResultSet):
            apply_resource_search(
                request, Feedback.objects.all(), parameters
            ).query.sql_with_params()

    def test_medication_system_only_search_matches_coded_medications(self):
        parameters = fhir.MedicationViewSet.search_parameters
        system = MedicationConverter.medical_item_system()
        queryset = Item.objects.all()
        request = self.factory.get("/", {"code": f"{system}|"})
        sql, _ = apply_resource_search(request, queryset, parameters).query.sql_with_params()
        self.assertIn("IS NOT NULL", sql.partition(" WHERE ")[2])

        request = self.factory.get("/", {"code": "urn:unrelated|"})
        with self.assertRaises(EmptyResultSet):
            apply_resource_search(request, queryset, parameters).query.sql_with_params()

    def test_invoice_and_bill_date_use_their_own_posting_fields(self):
        view = self.get_view(fhir.InvoiceViewSet)
        for model, field in ((Invoice, "DateInvoice"), (Bill, "DateBill")):
            with self.subTest(model=model.__name__):
                queryset = model.objects.all()
                params = view.get_search_parameters(queryset)
                request = self.factory.get("/", {"date": "2025-02-14", "recipient": "Patient/123"})
                sql, values = apply_resource_search(
                    request, queryset, params
                ).query.sql_with_params()
                self.assertIn(field, sql.partition(" WHERE ")[2])
                self.assertEqual(values[-2:], ("123", "insuree"))

    def test_payment_notice_request_uses_the_last_detail_subject(self):
        view = self.get_view(fhir.PaymentNoticeViewSet)
        queryset = self.get_scoped_queryset(fhir.PaymentNoticeViewSet, PaymentInvoice)
        request = self.factory.get("/", {"request": f"Invoice/{PATIENT_ID}"})
        filtered = apply_resource_search(request, queryset, view.get_search_parameters(queryset))
        sql, values = filtered.query.sql_with_params()

        self.assertIn("SubjectId", sql.partition(" WHERE ")[2])
        self.assertIn(" DESC", sql)
        self.assertEqual(queryset.query.annotations["request_id"].query.high_mark, 1)
        self.assertIn(str(PATIENT_ID), values)

    def test_claim_response_created_uses_processing_then_local_version_then_claim_date(self):
        source = SimpleNamespace(
            date_processed=date(2025, 2, 14),
            validity_from=datetime(2025, 2, 12, 23, 0, tzinfo=timezone.utc),
            date_claimed=date(2025, 2, 10),
        )
        self.assertEqual(ClaimResponseConverter.response_created(source), date(2025, 2, 14))
        source.date_processed = None
        with override_settings(TIME_ZONE="Africa/Nairobi"):
            self.assertEqual(ClaimResponseConverter.response_created(source), date(2025, 2, 13))
        source.validity_from = source.validity_from.replace(tzinfo=None)
        self.assertEqual(ClaimResponseConverter.response_created(source), date(2025, 2, 12))
        source.validity_from = None
        self.assertEqual(ClaimResponseConverter.response_created(source), date(2025, 2, 10))

    def test_configured_insurer_filters_by_id_code_and_name_together(self):
        view = self.get_view(fhir.OrganisationViewSet)
        insurer = {"id": "17", "code": "CHF", "name": "Community Health Fund"}
        for query, expected in (
            ({"_id": "17", "identifier": "|CHF", "name": "community"}, True),
            ({"_id": "18", "name:contains": "health"}, False),
            ({"name:contains": "HEALTH"}, True),
            ({"name:exact": "community health fund"}, False),
            ({"name:exact": insurer["name"]}, True),
            ({"identifier": "urn:other|CHF"}, False),
        ):
            with self.subTest(query=query):
                view.request = self.factory.get("/", query)
                self.assertEqual(view._matches_insurance_search(insurer), expected)

        view.request = self.factory.get("/", {"identifier:contains": "CH"})
        with self.assertRaises(ValidationError):
            view._matches_insurance_search(insurer)

    @override_settings(ALLOWED_HOSTS=["testserver"])
    def test_metadata_contains_only_searchable_router_entries_and_declares_read_when_available(
        self,
    ):
        class Readable:
            search_parameters = {"_id": logical_id(), "name": string("name")}

            def retrieve(self):
                pass

        class SearchOnly:
            search_parameters = {"status": tokens(lambda value: Q(status=value))}

        router = SimpleNamespace(
            registry=[
                ("Patient", Readable, "patient"),
                ("Subscription", SearchOnly, "subscription"),
                ("CoverageEligibilityRequest", object, "eligibility"),
            ]
        )
        request = self.factory.get("/api/fhir/metadata", HTTP_HOST="testserver")
        response = metadata(request, router)
        self.assertEqual(response["Content-Type"], "application/fhir+json")
        statement = CapabilityStatement.parse_raw(response.content)
        self.assertEqual(str(statement.implementation.url), "http://testserver/api/fhir/")
        self.assertEqual(statement.fhirVersion, "4.0.1")
        patient, subscription = statement.rest[0].resource
        self.assertEqual(patient.type, "Patient")
        self.assertCountEqual([item.code for item in patient.interaction], ["search-type", "read"])
        self.assertEqual(
            {item.name: item.type for item in patient.searchParam},
            {"_id": "token", "name": "string"},
        )
        self.assertEqual(subscription.type, "Subscription")
        self.assertEqual([item.code for item in subscription.interaction], ["search-type"])
