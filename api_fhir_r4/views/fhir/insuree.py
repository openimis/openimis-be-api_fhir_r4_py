import datetime

from django.db.models import OuterRef, Exists
from rest_framework import viewsets, status
from rest_framework.response import Response

from api_fhir_r4.converters import OperationOutcomeConverter
from api_fhir_r4.mixins import MultiIdentifierRetrieverMixin, MultiIdentifierUpdateMixin
from api_fhir_r4.model_retrievers import (
    UUIDIdentifierModelRetriever,
    CHFIdentifierModelRetriever,
)
from api_fhir_r4.permissions import FHIRApiInsureePermissions
from api_fhir_r4.serializers import PatientSerializer
from api_fhir_r4.views.fhir.base import BaseFHIRView
from django.db.models import Q
from api_fhir_r4.configurations import GeneralConfiguration, R4IdentifierConfig
from api_fhir_r4.views.filters.resource_search import (
    ResourceSearchMixin,
    coded,
    date_search,
    identifier,
    logical_id,
    string,
)
from api_fhir_r4.views.filters import ValidityFromRequestParameterFilter
from claim.models import Claim
from insuree.models import Insuree


class InsureeViewSet(
    ResourceSearchMixin,
    BaseFHIRView,
    MultiIdentifierRetrieverMixin,
    MultiIdentifierUpdateMixin,
    viewsets.ModelViewSet,
):
    retrievers = [UUIDIdentifierModelRetriever, CHFIdentifierModelRetriever]
    serializer_class = PatientSerializer
    permission_classes = (FHIRApiInsureePermissions,)

    search_parameters = {
        "_id": logical_id(),
        "identifier": identifier(
            "chf_id",
            extra=lambda value: Q(passport=value, type_of_id__isnull=True),
            field_systems={"chf_id": R4IdentifierConfig.get_insuree_identifier_system},
        ),
        "name": string("last_name", "other_names"),
        "family": string("last_name"),
        "given": string("other_names"),
        "birthdate": date_search("dob"),
        "gender": coded("gender__code", lambda: {
            GeneralConfiguration.get_male_gender_code(): "male",
            GeneralConfiguration.get_female_gender_code(): "female",
            GeneralConfiguration.get_other_gender_code(): "other",
            None: "unknown",
        }),
    }

    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        ref_date_str = request.GET.get("refDate")
        claim_date = request.GET.get("claimDateFrom")

        queryset = queryset.filter(validity_to__isnull=True).order_by(
            "validity_from"
        )
        if ref_date_str is not None:
            try:
                ref_date = datetime.datetime.strptime(
                    ref_date_str, "%Y-%m-%d"
                ).date()
                queryset = queryset.filter(validity_from__gte=ref_date)
            except ValueError:
                pass
        if claim_date is not None:
            try:
                claim_parse_dated = datetime.datetime.strptime(
                    claim_date, "%Y-%m-%d"
                ).date()
            except ValueError:
                result = OperationOutcomeConverter.build_for_400_bad_request(
                    "claimDateFrom should be in dd-mm-yyyy format"
                )
                return Response(result.dict(), status.HTTP_400_BAD_REQUEST)
            has_claim_in_range = (
                Claim.objects.filter(date_claimed__gte=claim_parse_dated)
                .filter(insuree_id=OuterRef("id"))
                .values("id")
            )
            queryset = queryset.annotate(
                has_claim_in_range=Exists(has_claim_in_range)
            ).filter(has_claim_in_range=True)

        serializer = PatientSerializer(
            self.paginate_queryset(queryset), many=True, user=request.user
        )
        return self.get_paginated_response(serializer.data)

    def get_queryset(self):
        queryset = (
            Insuree.get_queryset(None, self.request.user)
            .select_related("gender")
            .select_related("photo")
            .select_related("family__location")
        )

        return ValidityFromRequestParameterFilter(self.request).filter_queryset(
            queryset
        )
