import datetime as std_datetime
import sys
import types
import unittest
from decimal import Decimal
from unittest.mock import MagicMock

try:
    import core.datetimes.ad_datetime  # noqa: F401
except ImportError:
    core_mod = types.ModuleType("core")
    datetimes_mod = types.ModuleType("core.datetimes")
    ad_datetime_mod = types.ModuleType("core.datetimes.ad_datetime")
    ad_datetime_mod.datetime = std_datetime.datetime
    sys.modules.setdefault("core", core_mod)
    sys.modules.setdefault("core.datetimes", datetimes_mod)
    sys.modules.setdefault("core.datetimes.ad_datetime", ad_datetime_mod)

from django.test import RequestFactory

from api_fhir_r4.views.filters.requestParameterFilter import (
    DateUpdatedRequestParameterFilter,
    GenericRequestParameterFilter,
    QuerysetDateParameter,
    QuerysetNumberParameter,
    QuerysetReferenceParameter,
    QuerysetStringParameter,
    QuerysetTokenParameter,
    ValidityFromRequestParameterFilter,
)


class RequestParameterFilterTests(unittest.TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.queryset = MagicMock()
        self.queryset.filter.return_value = self.queryset
        self.queryset.exclude.return_value = self.queryset

    def test_validity_from_last_updated_backward_compatibility(self):
        request = self.factory.get("/fhir/Patient", {"_lastUpdated": "ge2025-01-15T10:30:00"})
        ValidityFromRequestParameterFilter(request).filter_queryset(self.queryset)
        self.queryset.filter.assert_called_once_with(
            validity_from__gte=std_datetime.datetime(2025, 1, 15, 10, 30, 0)
        )

    def test_date_updated_last_updated_invalid_raises_value_error(self):
        request = self.factory.get("/fhir/Organisation", {"_lastUpdated": "not-a-date"})
        with self.assertRaises(ValueError) as ctx:
            DateUpdatedRequestParameterFilter(request).filter_queryset(self.queryset)
        self.assertIn("_lastUpdated", str(ctx.exception))

    def test_string_parameter_default_exact_and_contains(self):
        mapping = {"name": lambda: QuerysetStringParameter("last_name")}

        req_default = self.factory.get("/fhir/Patient", {"name": "Das"})
        GenericRequestParameterFilter(req_default, mapping).filter_queryset(self.queryset)
        self.queryset.filter.assert_called_with(last_name__istartswith="Das")

        req_exact = self.factory.get("/fhir/Patient", {"name:exact": "Das"})
        GenericRequestParameterFilter(req_exact, mapping).filter_queryset(self.queryset)
        self.queryset.filter.assert_called_with(last_name__iexact="Das")

        req_contains = self.factory.get("/fhir/Patient", {"name:contains": "as"})
        GenericRequestParameterFilter(req_contains, mapping).filter_queryset(self.queryset)
        self.queryset.filter.assert_called_with(last_name__icontains="as")

    def test_string_parameter_unsupported_modifier(self):
        mapping = {"name": lambda: QuerysetStringParameter("last_name")}
        request = self.factory.get("/fhir/Patient", {"name:unknown": "Das"})
        with self.assertRaises(ValueError) as ctx:
            GenericRequestParameterFilter(request, mapping).filter_queryset(self.queryset)
        self.assertIn("name:unknown", str(ctx.exception))

    def test_token_parameter_single_ne_and_list(self):
        mapping = {"status": lambda: QuerysetTokenParameter("status")}

        req_eq = self.factory.get("/fhir/Claim", {"status": "active"})
        GenericRequestParameterFilter(req_eq, mapping).filter_queryset(self.queryset)
        self.queryset.filter.assert_called_with(status="active")

        req_ne = self.factory.get("/fhir/Claim", {"status": "necancelled"})
        GenericRequestParameterFilter(req_ne, mapping).filter_queryset(self.queryset)
        self.queryset.exclude.assert_called_with(status="cancelled")

        req_in = self.factory.get("/fhir/Claim", {"status": "active,draft"})
        GenericRequestParameterFilter(req_in, mapping).filter_queryset(self.queryset)
        self.queryset.filter.assert_called_with(status__in=["active", "draft"])

    def test_date_parameter_date_only_and_datetime(self):
        mapping = {"date": lambda: QuerysetDateParameter("date_claimed")}

        req_date = self.factory.get("/fhir/Claim", {"date": "gt2025-03-01"})
        GenericRequestParameterFilter(req_date, mapping).filter_queryset(self.queryset)
        self.queryset.filter.assert_called_with(
            date_claimed__gt=std_datetime.datetime(2025, 3, 1, 0, 0, 0)
        )

        req_dt = self.factory.get("/fhir/Claim", {"date": "le2025-03-01T12:00:00"})
        GenericRequestParameterFilter(req_dt, mapping).filter_queryset(self.queryset)
        self.queryset.filter.assert_called_with(
            date_claimed__lte=std_datetime.datetime(2025, 3, 1, 12, 0, 0)
        )

    def test_number_parameter_comparisons_and_invalid(self):
        mapping = {"total": lambda: QuerysetNumberParameter("claimed")}

        req_ge = self.factory.get("/fhir/Claim", {"total": "ge150.50"})
        GenericRequestParameterFilter(req_ge, mapping).filter_queryset(self.queryset)
        self.queryset.filter.assert_called_with(claimed__gte=Decimal("150.50"))

        req_bad = self.factory.get("/fhir/Claim", {"total": "abc"})
        with self.assertRaises(ValueError) as ctx:
            GenericRequestParameterFilter(req_bad, mapping).filter_queryset(self.queryset)
        self.assertIn("total", str(ctx.exception))

    def test_reference_parameter_extracts_id_and_supports_list(self):
        mapping = {"patient": lambda: QuerysetReferenceParameter("insuree__uuid")}

        req_ref = self.factory.get("/fhir/Claim", {"patient": "Patient/uuid-123"})
        GenericRequestParameterFilter(req_ref, mapping).filter_queryset(self.queryset)
        self.queryset.filter.assert_called_with(insuree__uuid="uuid-123")

        req_multi = self.factory.get(
            "/fhir/Claim", {"patient": "Patient/uuid-1,uuid-2"}
        )
        GenericRequestParameterFilter(req_multi, mapping).filter_queryset(self.queryset)
        self.queryset.filter.assert_called_with(insuree__uuid__in=["uuid-1", "uuid-2"])
