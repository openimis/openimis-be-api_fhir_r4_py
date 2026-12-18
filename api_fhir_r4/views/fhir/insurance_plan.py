from rest_framework import viewsets

from api_fhir_r4.mixins import MultiIdentifierRetrieverMixin
from api_fhir_r4.model_retrievers import (
    UUIDIdentifierModelRetriever,
    CodeIdentifierModelRetriever,
)
from api_fhir_r4.permissions import FHIRApiProductPermissions
from api_fhir_r4.serializers import InsurancePlanSerializer
from api_fhir_r4.views.fhir.base import BaseFHIRView
from django.db.models import Q
from core import datetime
from api_fhir_r4.views.filters.resource_search import (
    ResourceSearchMixin,
    identifier,
    logical_id,
    string,
    tokens,
)
from api_fhir_r4.views.filters import ValidityFromRequestParameterFilter
from product.models import Product


def insurance_plan_status(value):
    now = datetime.datetime.now()
    return {
        "draft": Q(date_from__gt=now),
        "active": Q(date_from__lte=now, date_to__gte=now),
        "retired": Q(date_to__lt=now, date_from__lte=now),
    }.get(value, Q(pk__in=[]))


class ProductViewSet(
    ResourceSearchMixin,
    BaseFHIRView, MultiIdentifierRetrieverMixin, viewsets.ReadOnlyModelViewSet
):
    search_parameters = {
        "_id": logical_id(),
        "identifier": identifier("code"),
        "name": string("name"),
        "status": tokens(lambda value: insurance_plan_status(value)),
    }

    retrievers = [UUIDIdentifierModelRetriever, CodeIdentifierModelRetriever]
    serializer_class = InsurancePlanSerializer
    permission_classes = (FHIRApiProductPermissions,)

    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        queryset = queryset.filter(validity_to__isnull=True)
        serializer = InsurancePlanSerializer(
            self.paginate_queryset(queryset), many=True, user=request.user
        )
        return self.get_paginated_response(serializer.data)

    def retrieve(self, *args, **kwargs):
        response = super().retrieve(self, *args, **kwargs)
        return response

    def get_queryset(self):
        queryset = Product.objects.all().order_by("validity_from")
        return ValidityFromRequestParameterFilter(self.request).filter_queryset(
            queryset
        )
