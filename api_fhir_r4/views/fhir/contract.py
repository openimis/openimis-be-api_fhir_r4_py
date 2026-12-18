import datetime

from django.db.models import Prefetch
from rest_framework.viewsets import GenericViewSet
from api_fhir_r4.permissions import FHIRApiCoverageRequestPermissions
from api_fhir_r4.serializers import ContractSerializer
from api_fhir_r4.views.fhir.base import BaseFHIRView
from api_fhir_r4.mixins import RetrieveModelMixin, ListModelMixin
from api_fhir_r4.mapping.contractMapping import ContractStatus
from rest_framework.exceptions import ValidationError
from django.utils.translation import gettext as _
from api_fhir_r4.views.filters.resource_search import (
    ResourceSearchMixin,
    coded,
    identifier,
    logical_id,
    reference,
)
from api_fhir_r4.views.filters import ValidityFromRequestParameterFilter
from insuree.models import InsureePolicy
from policy.models import Policy


class ContractViewSet(ResourceSearchMixin, BaseFHIRView, RetrieveModelMixin, ListModelMixin, GenericViewSet):
    search_parameters = {
        "_id": logical_id(),
        "identifier": identifier(numeric_fields=("id",)),
        "subject": reference("Group", uuid_field="family__uuid"),
        "status": coded("status", {int(key): value for key, value in ContractStatus.contract_status.items()}),
    }

    lookup_field = "uuid"
    serializer_class = ContractSerializer
    permission_classes = (FHIRApiCoverageRequestPermissions,)

    def list(self, request, *args, **kwargs):
        queryset = (
            self.filter_queryset(self.get_queryset())
            .select_related("product")
            .select_related("officer")
            .select_related("family__head_insuree")
            .select_related("family__location")
            .prefetch_related(
                Prefetch(
                    "insuree_policies",
                    queryset=InsureePolicy.objects.filter(
                        validity_to__isnull=True
                    ).select_related("insuree"),
                )
            )
        )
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

        serializer = ContractSerializer(
            self.paginate_queryset(queryset), many=True, user=request.user
        )
        return self.get_paginated_response(serializer.data)

    def get_queryset(self):
        queryset = Policy.get_queryset(None, self.request.user)
        return ValidityFromRequestParameterFilter(self.request).filter_queryset(
            queryset
        )
