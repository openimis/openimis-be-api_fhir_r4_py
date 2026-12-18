import datetime

from rest_framework.exceptions import ValidationError
from rest_framework.viewsets import GenericViewSet
from django.utils.translation import gettext as _
from api_fhir_r4.mixins import ListModelMixin, RetrieveModelMixin
from api_fhir_r4.permissions import FHIRApiCoverageRequestPermissions
from api_fhir_r4.serializers.coverageSerializer import CoverageSerializer
from api_fhir_r4.views.fhir.base import BaseFHIRView
from api_fhir_r4.mapping.coverageMapping import CoverageStatus
from api_fhir_r4.views.filters.resource_search import (
    ResourceSearchMixin,
    coded,
    identifier,
    logical_id,
    reference,
)
from api_fhir_r4.views.filters import ValidityFromRequestParameterFilter
from policy.models import Policy


coverage_beneficiary = reference(
    "Patient", uuid_field="family__head_insuree__uuid", text_field="family__head_insuree__chf_id"
)


class CoverageRequestQuerySet(
    ResourceSearchMixin,
    BaseFHIRView, RetrieveModelMixin, ListModelMixin, GenericViewSet
):
    lookup_field = "uuid"
    serializer_class = CoverageSerializer
    permission_classes = (FHIRApiCoverageRequestPermissions,)

    search_parameters = {
        "_id": logical_id(),
        "identifier": identifier(numeric_fields=("id",)),
        "patient": coverage_beneficiary,
        "beneficiary": coverage_beneficiary,
        "status": coded("status", lambda: {key: CoverageStatus.map_status(key) for key in (None, 1, 2, 4, 8)}),
    }

    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        refDate = request.GET.get("refDate")
        refEndDate = request.GET.get("refEndDate")
        queryset = queryset.filter(validity_to__isnull=True).order_by(
            "validity_from"
        )
        if refDate is not None:
            try:
                datevar = datetime.datetime.strptime(refDate, "%Y-%m-%d").date()
            except ValueError as error:
                raise ValidationError({"refDate": _("Expected a date in YYYY-MM-DD format.")}) from error
            queryset = queryset.filter(validity_from__gte=datevar)
        if refEndDate is not None:
            try:
                datevar = datetime.datetime.strptime(refEndDate, "%Y-%m-%d").date()
            except ValueError as error:
                raise ValidationError({"refEndDate": _("Expected a date in YYYY-MM-DD format.")}) from error
            queryset = queryset.filter(validity_from__lt=datevar)

        serializer = CoverageSerializer(
            self.paginate_queryset(queryset), many=True, user=request.user
        )
        return self.get_paginated_response(serializer.data)

    def get_queryset(self):
        queryset = Policy.get_queryset(None, self.request.user)
        return ValidityFromRequestParameterFilter(self.request).filter_queryset(
            queryset
        )
