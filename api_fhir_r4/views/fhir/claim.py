import datetime

from django.db.models import Prefetch
from rest_framework.response import Response
from rest_framework.serializers import ValidationError
from rest_framework.viewsets import GenericViewSet

from api_fhir_r4.mixins import MultiIdentifierRetrieverMixin, ListModelMixin
from api_fhir_r4.model_retrievers import (
    UUIDIdentifierModelRetriever,
    CodeIdentifierModelRetriever,
)
from api_fhir_r4.permissions import FHIRApiClaimPermissions
from api_fhir_r4.serializers import ClaimSerializer
from api_fhir_r4.views.fhir.base import BaseFHIRView
from api_fhir_r4.views.filters.resource_search import (
    ResourceSearchMixin,
    date_search,
    identifier,
    logical_id,
    reference,
)
from api_fhir_r4.views.filters import ValidityFromRequestParameterFilter
from claim.models import Claim, ClaimItem, ClaimService
from insuree.models import InsureePolicy


class ClaimViewSet(
    ResourceSearchMixin,
    BaseFHIRView, MultiIdentifierRetrieverMixin, ListModelMixin, GenericViewSet
):
    retrievers = [UUIDIdentifierModelRetriever, CodeIdentifierModelRetriever]
    serializer_class = ClaimSerializer
    permission_classes = (FHIRApiClaimPermissions,)

    search_parameters = {
        "_id": logical_id(),
        "identifier": identifier("code"),
        "patient": reference("Patient", uuid_field="insuree__uuid"),
        "provider": reference("Organization", uuid_field="health_facility__uuid"),
        "created": date_search("date_claimed"),
    }

    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        refDate = request.GET.get("refDate")
        contained = bool(request.GET.get("contained"))

        queryset = queryset.filter(validity_to__isnull=True).order_by(
            "validity_from"
        )
        if refDate is not None:
            try:
                date_from = datetime.datetime.strptime(refDate, "%Y-%m-%d").date()
                queryset = queryset.filter(validity_from__gte=date_from)
            except ValueError:
                raise ValidationError(
                    {
                        "refDate": 'Invalid date format, should be in "%Y-%m-%d" format'
                    }
                )

        serializer = ClaimSerializer(
            self.paginate_queryset(queryset),
            many=True,
            context={"contained": contained},
            user=request.user,
        )
        return self.get_paginated_response(serializer.data)

    def retrieve(self, request, *args, **kwargs):
        contained = bool(request.GET.get("contained"))
        ref_type, instance = self._get_object_with_first_valid_retriever(
            kwargs["identifier"]
        )
        serializer = self.get_serializer(
            instance,
            context={"contained": contained},
            reference_type=ref_type,
            user=request.user,
        )
        return Response(serializer.data)

    def get_queryset(self):
        queryset = (
            Claim.get_queryset(None, self.request.user)
            .order_by("validity_from")
            .select_related("insuree")
            .select_related("health_facility")
            .select_related("icd")
            .select_related("icd_1")
            .select_related("icd_2")
            .select_related("icd_3")
            .select_related("icd_4")
            .prefetch_related(
                Prefetch(
                    "items", queryset=ClaimItem.objects.filter(validity_to__isnull=True)
                )
            )
            .prefetch_related(
                Prefetch(
                    "services",
                    queryset=ClaimService.objects.filter(validity_to__isnull=True),
                )
            )
            .prefetch_related(
                Prefetch(
                    "insuree__insuree_policies",
                    queryset=InsureePolicy.objects.filter(
                        validity_to__isnull=True
                    ).select_related("policy"),
                )
            )
        )
        return ValidityFromRequestParameterFilter(self.request).filter_queryset(
            queryset
        )
